import argparse
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from app.api.main import DEFAULT_MODE
from app.ask import Asker, AskResult
from app.config import get_settings
from app.db import get_session_factory
from app.embeddings import OllamaEmbedder
from app.evals.retrieval import (
    HELDOUT_WARNING,
    QUESTIONS_PATH,
    RESULTS_DIR,
    Question,
    chunk_settings,
    load_questions,
)
from app.llm import get_provider
from app.prompts import ASK_PROMPT_VERSIONS
from app.retrieval import MODES, Retriever, SearchFilters


def _rate(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def summarize(rows: Sequence[tuple[Question, AskResult]]) -> dict:
    answerable = [(q, r) for q, r in rows if q.answerable]
    unanswerable = [(q, r) for q, r in rows if not q.answerable]
    answered = [r for _, r in rows if not r.abstained]
    sentences = sum(r.sentence_count for r in answered)
    uncited = sum(len(r.uncited_sentences) for r in answered)
    intros = sum(len(r.list_intro_sentences) for r in answered)
    uncited_intros = sum(
        sum(s in r.uncited_sentences for s in r.list_intro_sentences) for r in answered
    )
    body_sentences = sentences - intros
    body_cited = body_sentences - (uncited - uncited_intros)
    relevant_cited = sum(
        any(c.external_id in q.relevant for c in r.citations)
        for q, r in answerable
        if not r.abstained
    )
    answered_answerable = sum(not r.abstained for _, r in answerable)
    return {
        "questions": len(rows),
        "answered": len(answered),
        "sentences": sentences,
        "cited_sentences": sentences - uncited,
        "citation_coverage": _rate(sentences - uncited, sentences),
        "list_intros": intros,
        "body_sentences": body_sentences,
        "body_cited_sentences": body_cited,
        "citation_coverage_excl_intros": _rate(body_cited, body_sentences),
        "invalid_citations": sum(len(r.invalid_citations) for _, r in rows),
        "unanswerable": len(unanswerable),
        "abstention_rate_unanswerable": _rate(
            sum(r.abstained for _, r in unanswerable), len(unanswerable)
        ),
        "answerable": len(answerable),
        "false_abstention_rate": _rate(sum(r.abstained for _, r in answerable), len(answerable)),
        "relevant_posting_cited_rate": _rate(relevant_cited, answered_answerable),
    }


def _pct(value: float | None) -> str:
    return "-" if value is None else f"{value:.1%}"


def format_summary(summary: dict) -> str:
    return "\n".join(
        [
            (
                f"questions:                     {summary['questions']} "
                f"({summary['answerable']} answerable, {summary['unanswerable']} unanswerable)"
            ),
            (
                f"citation coverage (all):       {_pct(summary['citation_coverage'])} "
                f"({summary['cited_sentences']}/{summary['sentences']} sentences in "
                f"{summary['answered']} answers)"
            ),
            (
                f"citation coverage (no intros): "
                f"{_pct(summary['citation_coverage_excl_intros'])} "
                f"({summary['body_cited_sentences']}/{summary['body_sentences']}; "
                f"{summary['list_intros']} list intros excluded)"
            ),
            f"invalid citations:             {summary['invalid_citations']}",
            f"abstention on unanswerable:    {_pct(summary['abstention_rate_unanswerable'])}",
            f"false abstention (answerable): {_pct(summary['false_abstention_rate'])}",
            (
                f"relevant posting cited:        {_pct(summary['relevant_posting_cited_rate'])} "
                "of answered answerable questions"
            ),
        ]
    )


def render_markdown(rows: Sequence[tuple[Question, AskResult]], summary: dict, meta: dict) -> str:
    lines = [
        f"# Answer review ({meta['split']})",
        "",
        f"- created: {meta['created_at']}",
        f"- provider/model: {meta['provider']} / {meta['model']}",
        (
            f"- prompt: {meta['prompt_version']}; retrieval: {meta['mode']}, k={meta['k']}, "
            f"chunk size {meta.get('chunk_size')}, "
            "external_only"
        ),
        "",
        "## Summary",
        "",
        "```",
        format_summary(summary),
        "```",
    ]
    for q, r in rows:
        lines += [
            "",
            f"## {q.id} ({q.type})",
            "",
            f"**Q:** {q.question}",
            "",
            f"**Relevant:** {', '.join(q.relevant) or '(none)'}",
            "",
            f"**Answer{' (abstained)' if r.abstained else ''}:**",
            "",
            *[f"> {line}" if line else ">" for line in r.answer.splitlines()],
            "",
        ]
        if r.citations:
            lines.append("**Citations:**")
            lines.append("")
            for c in r.citations:
                mark = " ✓" if c.external_id in q.relevant else ""
                lines.append(
                    f"- [{c.n}] {c.company} — {c.title} (`{c.external_id}`){mark}: {c.snippet}"
                )
            lines.append("")
        if r.invalid_citations:
            lines.append(f"**Invalid citations:** {r.invalid_citations}")
            lines.append("")
        if r.uncited_sentences:
            lines.append("**Uncited sentences:**")
            lines.append("")
            lines += [f"- {s}" for s in r.uncited_sentences]
            lines.append("")
        retrieved = ", ".join(dict.fromkeys(x.external_id or "?" for x in r.retrieved))
        lines.append(f"_Retrieved postings: {retrieved or '(none)'}_")
    return "\n".join(lines) + "\n"


COMPARISON_COLUMNS = (
    ("coverage (all)", "citation_coverage", _pct),
    ("coverage (no intros)", "citation_coverage_excl_intros", _pct),
    ("invalid", "invalid_citations", str),
    ("abstain (unanswerable)", "abstention_rate_unanswerable", _pct),
    ("false abstain (answerable)", "false_abstention_rate", _pct),
    ("relevant cited", "relevant_posting_cited_rate", _pct),
)


def format_comparison(runs: Sequence[tuple[str, int, dict]]) -> str:
    headers = ["prompt", "k", *(name for name, _, _ in COMPARISON_COLUMNS)]
    lines = [
        "| " + " | ".join(headers) + " |",
        "|" + "|".join("---" for _ in headers) + "|",
    ]
    for prompt_version, k, summary in runs:
        cells = [prompt_version, str(k), *(fmt(summary[key]) for _, key, fmt in COMPARISON_COLUMNS)]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def run_answers(
    questions: Sequence[Question],
    retriever: Retriever,
    llm,
    prompt_version: str,
    k: int,
    mode: str,
) -> list[tuple[Question, AskResult]]:
    asker = Asker(retriever, llm, prompt_version)
    filters = SearchFilters(external_only=True)
    rows = []
    for i, q in enumerate(questions, start=1):
        result = asker.ask(q.question, k=k, mode=mode, filters=filters)
        rows.append((q, result))
        state = "abstained" if result.abstained else f"{len(result.citations)} citations"
        print(f"[{prompt_version} k={k} {i}/{len(questions)}] {q.id}: {state}", file=sys.stderr)
    return rows


def main(argv: list[str] | None = None) -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(prog="python -m app.evals.answers")
    parser.add_argument("--split", choices=("dev", "heldout"), default="dev")
    parser.add_argument("--k", type=int, nargs="+", default=[5])
    parser.add_argument("--mode", choices=MODES, default=DEFAULT_MODE)
    parser.add_argument(
        "--prompt-version",
        choices=ASK_PROMPT_VERSIONS,
        nargs="+",
        default=[settings.ask_prompt_version],
    )
    parser.add_argument("--questions", type=Path, default=QUESTIONS_PATH)
    args = parser.parse_args(argv)
    if args.split == "heldout":
        print(HELDOUT_WARNING, file=sys.stderr)

    questions = [q for q in load_questions(args.questions) if q.split == args.split]
    if not questions:
        print(f"error: no questions in split {args.split!r}", file=sys.stderr)
        return 1

    embedder = OllamaEmbedder(
        settings.ollama_base_url, settings.embedding_model, batch_size=settings.embedding_batch_size
    )
    retriever = Retriever(get_session_factory(), embedder)
    llm = get_provider(settings.ask_provider, settings)
    chunks = chunk_settings(retriever.sessions)

    comparison = []
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    for prompt_version in args.prompt_version:
        for k in args.k:
            rows = run_answers(questions, retriever, llm, prompt_version, k, args.mode)
            summary = summarize(rows)
            now = datetime.now(UTC)
            meta = {
                "split": args.split,
                "created_at": now.isoformat(),
                "provider": settings.ask_provider,
                "model": next((r.model for _, r in rows if r.model), llm.model),
                "prompt_version": prompt_version,
                "mode": args.mode,
                "k": k,
                "chunk_size": chunks["chunk_size"],
                "chunk_overlap": chunks["chunk_overlap"],
            }
            stamp = now.strftime("%Y%m%dT%H%M%SZ")
            path = RESULTS_DIR / f"answers_{stamp}_{prompt_version}_k{k}.md"
            path.write_text(render_markdown(rows, summary, meta), encoding="utf-8")
            print(f"\n{prompt_version}, k={k}, {args.mode}, chunk size {chunks['chunk_size']}")
            print(format_summary(summary))
            print(f"wrote {path}")
            comparison.append((prompt_version, k, summary))

    print(
        f"\nAnswers comparison (split {args.split}, {args.mode}, chunk size {chunks['chunk_size']})"
    )
    print(format_comparison(comparison))
    return 0


if __name__ == "__main__":
    sys.exit(main())
