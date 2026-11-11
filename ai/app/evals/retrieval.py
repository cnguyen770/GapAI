import argparse
import json
import random
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.config import get_settings
from app.db import Chunk, get_session_factory
from app.embeddings import OllamaEmbedder
from app.evals.labels import EVALS_DIR, SplitError
from app.retrieval import MODES, Retriever, SearchFilters, SearchResult

QUESTIONS_PATH = EVALS_DIR / "retrieval" / "questions.jsonl"
RESULTS_DIR = EVALS_DIR / "results"
QuestionType = Literal["specific", "keyword", "semantic", "multi", "unanswerable"]
SWEEP_SIZES = (400, 800, 1200)
SWEEP_OVERLAP = 100
SELECTION_K = 5
TYPE_GROUPS = ("overall", "keyword", "semantic", "specific", "multi")
HELDOUT_WARNING = (
    "WARNING: running on the held-out split. Held-out results are for final comparisons "
    "only; do not tune chunking or prompts on them."
)


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    question: str
    relevant: list[str]
    type: QuestionType
    split: Literal["dev", "heldout"] | None = None

    @property
    def answerable(self) -> bool:
        return self.type != "unanswerable"


def load_questions(path: Path = QUESTIONS_PATH) -> list[Question]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [Question.model_validate_json(line) for line in lines if line.strip()]


def save_questions(questions: Sequence[Question], path: Path = QUESTIONS_PATH) -> None:
    path.write_text(
        "".join(json.dumps(q.model_dump(), ensure_ascii=False) + "\n" for q in questions),
        encoding="utf-8",
    )


def _heldout_targets(questions: Sequence[Question], heldout: int) -> dict[str, float]:
    counts = Counter(q.type for q in questions)
    return {t: heldout * n / len(questions) for t, n in counts.items()}


def assign_splits(questions: Sequence[Question], heldout: int, seed: int) -> list[Question]:
    current = Counter(q.type for q in questions if q.split == "heldout")
    if heldout < sum(current.values()):
        raise SplitError(
            f"{sum(current.values())} questions are already heldout; refusing to move any of "
            f"them (asked for {heldout})"
        )
    unassigned: dict[str, list[Question]] = {}
    for q in sorted(questions, key=lambda q: q.id):
        if q.split is None:
            unassigned.setdefault(q.type, []).append(q)
    needed = heldout - sum(current.values())
    available = sum(len(v) for v in unassigned.values())
    if needed > available:
        raise SplitError(
            f"need {needed} more heldout questions but only {available} have no split yet"
        )

    targets = _heldout_targets(questions, heldout)
    totals = Counter(q.type for q in questions)
    picks: Counter[str] = Counter()
    for _ in range(needed):

        def priority(t: str) -> tuple:
            heldout_now = current[t] + picks[t]
            dev_room = totals[t] - heldout_now - 1
            return (heldout_now == 0, dev_room > 0, targets[t] - heldout_now, t)

        candidates = [t for t, qs in unassigned.items() if len(qs) > picks[t]]
        picks[max(candidates, key=priority)] += 1

    rng = random.Random(seed)
    chosen = {q.id for t in sorted(picks) for q in rng.sample(unassigned[t], picks[t])}
    changed = []
    for q in questions:
        if q.split is not None:
            continue
        changed.append(q.model_copy(update={"split": "heldout" if q.id in chosen else "dev"}))
    return changed


def collapse_to_postings(results: Sequence[SearchResult]) -> list[str]:
    postings: list[str] = []
    for result in results:
        key = result.external_id or str(result.posting_id)
        if key not in postings:
            postings.append(key)
    return postings


def hit_at(ranked: Sequence[str], relevant: Sequence[str]) -> float:
    return 1.0 if set(ranked) & set(relevant) else 0.0


def recall_at(ranked: Sequence[str], relevant: Sequence[str]) -> float:
    return len(set(ranked) & set(relevant)) / len(set(relevant)) if relevant else 0.0


def reciprocal_rank(ranked: Sequence[str], relevant: Sequence[str]) -> float:
    for rank, posting in enumerate(ranked, start=1):
        if posting in relevant:
            return 1.0 / rank
    return 0.0


def score_question(results: Sequence[SearchResult], relevant: Sequence[str], k: int) -> dict:
    ranked = collapse_to_postings(results[:k])
    return {
        "hit": hit_at(ranked, relevant),
        "recall": recall_at(ranked, relevant),
        "mrr": reciprocal_rank(ranked, relevant),
        "postings": ranked,
    }


def _mean(values: Sequence[float]) -> float | None:
    return sum(values) / len(values) if values else None


def summarize(per_question: Sequence[dict], ks: Sequence[int]) -> dict:
    groups: dict[str, list[dict]] = {"overall": []}
    for row in per_question:
        if row["type"] == "unanswerable":
            continue
        groups["overall"].append(row)
        groups.setdefault(row["type"], []).append(row)
    summary = {}
    for group, rows in groups.items():
        summary[group] = {"n": len(rows)}
        for k in ks:
            scores = [r["scores"][str(k)] for r in rows]
            summary[group][str(k)] = {
                metric: _mean([s[metric] for s in scores]) for metric in ("hit", "recall", "mrr")
            }
    return summary


def evaluate(
    questions: Sequence[Question], retriever: Retriever, ks: Sequence[int], mode: str
) -> dict:
    max_k = max(ks)
    filters = SearchFilters(external_only=True)
    per_question = []
    for q in questions:
        results, info = retriever.search_with_info(q.question, k=max_k, mode=mode, filters=filters)
        per_question.append(
            {
                "id": q.id,
                "type": q.type,
                "relevant": q.relevant,
                "retrieved": collapse_to_postings(results),
                "tsquery": info.tsquery,
                "fulltext_candidates": info.fulltext_candidates,
                "scores": {str(k): score_question(results, q.relevant, k) for k in ks},
            }
        )
    return {
        "summary": summarize(per_question, ks),
        "fulltext_coverage": fulltext_coverage(per_question),
        "questions": per_question,
    }


def fulltext_coverage(per_question: Sequence[dict]) -> dict | None:
    counts = [row["fulltext_candidates"] for row in per_question]
    if any(c is None for c in counts):
        return None
    with_candidates = sum(c > 0 for c in counts)
    return {
        "questions": len(counts),
        "with_candidates": with_candidates,
        "share": with_candidates / len(counts) if counts else None,
    }


def format_coverage(coverage: dict | None) -> str:
    if coverage is None:
        return "full-text coverage: n/a (vector mode)"
    return (
        f"full-text coverage: {coverage['with_candidates']}/{coverage['questions']} questions "
        f"({coverage['share']:.1%}) have at least one full-text candidate"
    )


def chunk_settings(sessions: sessionmaker) -> dict:
    with sessions() as session:
        rows = session.execute(
            select(Chunk.chunk_size, Chunk.chunk_overlap, Chunk.embedding_model, func.count())
            .group_by(Chunk.chunk_size, Chunk.chunk_overlap, Chunk.embedding_model)
            .order_by(func.count().desc())
        ).all()
    return {
        "chunk_size": rows[0][0] if len(rows) == 1 else [r[0] for r in rows],
        "chunk_overlap": rows[0][1] if len(rows) == 1 else [r[1] for r in rows],
        "embedding_model": rows[0][2] if len(rows) == 1 else [r[2] for r in rows],
        "chunk_count": sum(r[3] for r in rows),
    }


def format_table(rows: Sequence[tuple[str, dict]], ks: Sequence[int], label: str) -> str:
    headers = [label, "n"]
    for metric in ("hit", "recall", "mrr"):
        headers += [f"{metric}@{k}" for k in ks]
    lines = [
        "| " + " | ".join(headers) + " |",
        "|" + "|".join("---" for _ in headers) + "|",
    ]
    for name, summary in rows:
        cells = [name, str(summary["n"])]
        for metric in ("hit", "recall", "mrr"):
            for k in ks:
                value = summary[str(k)][metric]
                cells.append("-" if value is None else f"{value:.3f}")
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _type_rows(summary: dict) -> list[tuple[str, dict]]:
    order = ["overall", "specific", "keyword", "semantic", "multi"]
    return [(g, summary[g]) for g in order if g in summary] + [
        (g, s) for g, s in summary.items() if g not in order
    ]


def write_results(payload: dict, results_dir: Path) -> Path:
    results_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    settings = payload["settings"]
    name = (
        f"{stamp}_retrieval_{payload['split']}_{payload['mode']}"
        f"_size{settings['chunk_size']}_overlap{settings['chunk_overlap']}.json"
    )
    path = results_dir / name
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def run(
    split: str,
    ks: Sequence[int],
    modes: Sequence[str],
    *,
    retriever: Retriever,
    sessions: sessionmaker,
    questions_path: Path = QUESTIONS_PATH,
    results_dir: Path = RESULTS_DIR,
    out: Callable[[str], None] = print,
) -> dict[str, dict]:
    if split == "heldout":
        print(HELDOUT_WARNING, file=sys.stderr)
    questions = [q for q in load_questions(questions_path) if q.split == split]
    if not questions:
        raise SplitError(f"no questions in split {split!r}; run the split command first")
    settings = chunk_settings(sessions)
    summaries = {}
    for mode in modes:
        result = evaluate(questions, retriever, ks, mode)
        payload = {
            "split": split,
            "mode": mode,
            "ks": list(ks),
            "settings": settings,
            "external_only": True,
            "question_count": len(questions),
            "excluded_unanswerable": sum(not q.answerable for q in questions),
            "created_at": datetime.now(UTC).isoformat(),
            **result,
        }
        path = write_results(payload, results_dir)
        out(
            f"\n{mode} (split {split}, chunk size {settings['chunk_size']}, overlap "
            f"{settings['chunk_overlap']}, {settings['embedding_model']})"
        )
        out(format_table(_type_rows(result["summary"]), ks, "type"))
        if mode == "hybrid":
            out(format_coverage(result["fulltext_coverage"]))
        out(f"wrote {path}")
        summaries[mode] = {**result["summary"], "fulltext_coverage": result["fulltext_coverage"]}
    return summaries


def selection_key(summary: dict, k: int = SELECTION_K) -> tuple[float, float]:
    overall = summary["overall"][str(k)]
    return (overall["recall"] or 0.0, overall["mrr"] or 0.0)


def pick_winner(results: dict[tuple[int, str], dict], k: int = SELECTION_K) -> tuple[int, str]:
    order = list(results)
    return max(order, key=lambda key: (selection_key(results[key], k), -order.index(key)))


def _default_retriever() -> tuple[Retriever, sessionmaker]:
    settings = get_settings()
    sessions = get_session_factory()
    embedder = OllamaEmbedder(
        settings.ollama_base_url, settings.embedding_model, batch_size=settings.embedding_batch_size
    )
    return Retriever(sessions, embedder), sessions


def cmd_split(args: argparse.Namespace) -> int:
    try:
        questions = load_questions(args.questions)
        changed = {q.id: q for q in assign_splits(questions, args.heldout, args.seed)}
    except SplitError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    updated = [changed.get(q.id, q) for q in questions]
    save_questions(updated, args.questions)
    for q in changed.values():
        print(f"{q.id}: {q.split} ({q.type})")
    counts = Counter((q.type, q.split) for q in updated)
    for t in sorted({q.type for q in updated}):
        print(f"{t}: dev {counts[(t, 'dev')]}, heldout {counts[(t, 'heldout')]}")
    print(f"{len(changed)} questions updated")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    retriever, sessions = _default_retriever()
    try:
        run(args.split, args.k, args.mode, retriever=retriever, sessions=sessions)
    except SplitError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_sweep(args: argparse.Namespace) -> int:
    from app.chunks.rebuild import rebuild_chunks

    if SELECTION_K not in args.k:
        print(f"error: --k must include {SELECTION_K} to pick a winner", file=sys.stderr)
        return 1
    retriever, sessions = _default_retriever()
    results: dict[tuple[int, str], dict] = {}
    restore_size = get_settings().chunk_size
    try:
        for size in args.sizes:
            postings, chunks = rebuild_chunks(sessions, retriever.embedder, size, args.overlap)
            print(
                f"\n== chunk size {size}, overlap {args.overlap}: {chunks} chunks, {postings} postings"
            )
            summaries = run(args.split, args.k, args.mode, retriever=retriever, sessions=sessions)
            for mode, summary in summaries.items():
                results[(size, mode)] = summary
        winner_size, winner_mode = pick_winner(results)
        restore_size = winner_size
    except SplitError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        rebuild_chunks(sessions, retriever.embedder, restore_size, args.overlap)
        print(f"\nchunks rebuilt at size {restore_size}, overlap {args.overlap}")

    for group in TYPE_GROUPS:
        rows = [
            (f"{size} / {mode}", summary[group])
            for (size, mode), summary in results.items()
            if group in summary
        ]
        print(f"\nSweep comparison (split {args.split}, overlap {args.overlap}, {group})")
        print(format_table(rows, args.k, "size / mode"))

    print("\nFull-text coverage (hybrid)")
    for (size, mode), summary in results.items():
        if mode == "hybrid":
            print(f"  size {size}: {format_coverage(summary['fulltext_coverage'])}")

    recall, mrr = selection_key(results[(winner_size, winner_mode)])
    print(
        f"\nwinner by recall@{SELECTION_K} (ties: MRR@{SELECTION_K}): chunk size {winner_size}, "
        f"mode {winner_mode} (recall {recall:.3f}, MRR {mrr:.3f})"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.evals.retrieval")
    parser.add_argument("--questions", type=Path, default=QUESTIONS_PATH)
    sub = parser.add_subparsers(dest="command", required=True)

    split = sub.add_parser("split", help="assign questions to dev/heldout")
    split.add_argument("--heldout", type=int, required=True)
    split.add_argument("--seed", type=int, default=42)
    split.set_defaults(func=cmd_split)

    for name, func_ in (("run", cmd_run), ("sweep", cmd_sweep)):
        p = sub.add_parser(name)
        p.add_argument("--split", choices=("dev", "heldout"), default="dev")
        p.add_argument("--k", type=int, nargs="+", default=[3, 5, 10])
        p.add_argument("--mode", choices=MODES, nargs="+", default=list(MODES))
        p.set_defaults(func=func_)
        if name == "sweep":
            p.add_argument("--sizes", type=int, nargs="+", default=list(SWEEP_SIZES))
            p.add_argument("--overlap", type=int, default=SWEEP_OVERLAP)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
