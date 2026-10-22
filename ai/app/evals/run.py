import argparse
import json
import re
import sys
from collections import Counter
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from app.config import get_settings
from app.evals.cache import ResponseCache, cache_key
from app.evals.labels import CACHE_DIR, EVALS_DIR, Label, load_labels, read_posting
from app.evals.scoring import RunScore, score_run, summarize
from app.extract import ExtractionError, extract
from app.llm import PROVIDERS, LLMError, LLMProvider, get_provider
from app.prompts import PROMPT_VERSION
from app.schemas import PostingExtraction

HELDOUT_WARNING = (
    "WARNING: running on the held-out split. Held-out results are for final comparisons "
    "only; never use them to tune prompts."
)
SUMMARY_HEADER = (
    "| Date | Provider | Model | Prompt | Split | Postings | Runs | Skill F1 | Strict F1 "
    "| Latency (ms) |\n"
    "|---|---|---|---|---|---|---|---|---|---|\n"
)
TOP_N = 10


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.evals.run")
    parser.add_argument("--provider", choices=PROVIDERS, required=True)
    parser.add_argument("--split", choices=("dev", "heldout"), default="dev")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--limit", type=int)
    return parser


def run_extraction(
    provider: LLMProvider, cache: ResponseCache, posting_text: str, run: int
) -> tuple[dict, bool]:
    key = cache_key(provider.name, provider.model, PROMPT_VERSION, posting_text, run)
    cached = cache.get(key)
    if cached is not None:
        return cached, True
    result = extract(posting_text, provider)
    record = {
        "extraction": result.extraction.model_dump(),
        "model": result.model,
        "latency_ms": result.latency_ms,
        "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens,
        "retries": result.retries,
        "dropped_skills": [asdict(d) for d in result.dropped_skills],
        "kept_by_name": [asdict(k) for k in result.kept_by_name],
    }
    cache.put(key, record)
    return record, False


def _mean(values: list[int | None]) -> float | None:
    present = [value for value in values if value is not None]
    return sum(present) / len(present) if present else None


def _fmt(value: float | None, digits: int = 3) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def _fmt_range(stats: dict | None) -> str:
    if stats is None:
        return "n/a"
    return f"{stats['mean']:.3f} ({stats['min']:.3f}-{stats['max']:.3f})"


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-")


def aggregate(run_scores: list[RunScore]) -> tuple[dict, dict]:
    metrics = {
        name: summarize([score.metrics[name] for score in run_scores])
        for name in run_scores[0].metrics
    }
    per_skill: dict[str, dict] = {}
    for name in sorted({skill for score in run_scores for skill in score.per_skill}):
        rows = [score.per_skill[name] for score in run_scores if name in score.per_skill]
        per_skill[name] = {
            "support": rows[0]["support"],
            "precision": summarize([row["precision"] for row in rows]),
            "recall": summarize([row["recall"] for row in rows]),
        }
    return metrics, per_skill


def format_report(result: dict) -> str:
    lines = [
        (
            f"Eval: {result['provider']} {result['model']} | prompt {result['prompt_version']} | "
            f"split {result['split']} | {len(result['postings'])} postings x {result['runs']} runs"
        ),
        (
            f"Cached responses: {result['cached_responses']}/{result['total_extractions']}   "
            f"Failures: {result['failures']}"
        ),
        "",
        f"{'metric':<32}{'mean':>8}{'min':>8}{'max':>8}",
    ]
    for name, stats in result["metrics"].items():
        if stats is None:
            lines.append(f"{name:<32}{'n/a':>8}")
        else:
            lines.append(f"{name:<32}{stats['mean']:>8.3f}{stats['min']:>8.3f}{stats['max']:>8.3f}")

    lines += ["", "Per-skill (in >= 3 labels): precision / recall, mean (min-max)"]
    if not result["per_skill"]:
        lines.append("  (no skill appears in 3 or more labels)")
    for name, row in result["per_skill"].items():
        lines.append(
            f"  {name:<24} n={row['support']:<3} P {_fmt_range(row['precision'])}  "
            f"R {_fmt_range(row['recall'])}"
        )

    lines += [
        "",
        (
            f"Avg per posting: latency {_fmt(result['avg_latency_ms'], 0)} ms, "
            f"input tokens {_fmt(result['avg_input_tokens'], 0)}, "
            f"output tokens {_fmt(result['avg_output_tokens'], 0)}"
        ),
        f"Total retries: {result['total_retries']}",
    ]
    for title, key in (
        ("Top false positives", "top_false_positives"),
        ("Top false negatives", "top_false_negatives"),
    ):
        lines += ["", f"{title}:"]
        if not result[key]:
            lines.append("  (none)")
        for name, count in result[key]:
            lines.append(f"  {count:>3}  {name}")
    return "\n".join(lines)


def append_summary(path: Path, result: dict) -> None:
    if not path.exists():
        path.write_text("# Eval results\n\n" + SUMMARY_HEADER, encoding="utf-8")
    row = (
        f"| {result['date'][:10]} | {result['provider']} | {result['model']} "
        f"| {result['prompt_version']} | {result['split']} | {len(result['postings'])} "
        f"| {result['runs']} | {_fmt_range(result['metrics']['skill_f1'])} "
        f"| {_fmt_range(result['metrics']['strict_f1'])} "
        f"| {_fmt(result['avg_latency_ms'], 0)} |\n"
    )
    with path.open("a", encoding="utf-8") as handle:
        handle.write(row)


def main(
    argv: list[str] | None = None,
    *,
    evals_dir: Path = EVALS_DIR,
    cache_dir: Path = CACHE_DIR,
    provider: LLMProvider | None = None,
) -> int:
    args = build_parser().parse_args(argv)
    if args.runs < 1:
        print("error: --runs must be at least 1", file=sys.stderr)
        return 1
    if args.split == "heldout":
        print(HELDOUT_WARNING, file=sys.stderr)

    try:
        all_labels = load_labels(evals_dir)
    except (ValidationError, ValueError) as exc:
        print(f"error: {exc}\nrun `python -m app.evals.label check`", file=sys.stderr)
        return 1
    unassigned = [label for label in all_labels if label.status == "done" and label.split is None]
    if unassigned:
        print(
            f"note: {len(unassigned)} done labels have no split; run "
            "`python -m app.evals.label split` to include them",
            file=sys.stderr,
        )
    labels = [label for label in all_labels if label.status == "done" and label.split == args.split]
    if args.limit is not None:
        labels = labels[: args.limit]
    if not labels:
        print(f"error: no done labels in split {args.split!r}", file=sys.stderr)
        return 1

    try:
        provider = provider or get_provider(args.provider, get_settings())
        texts = {label.id: read_posting(evals_dir, label.id) for label in labels}
    except (LLMError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    cache = ResponseCache(cache_dir)
    run_scores: list[RunScore] = []
    posting_rows: list[dict] = []
    latencies: list[int | None] = []
    input_tokens: list[int | None] = []
    output_tokens: list[int | None] = []
    total_retries = 0
    cached_count = 0
    failures = 0
    false_positives: Counter[str] = Counter()
    false_negatives: Counter[str] = Counter()

    for run in range(1, args.runs + 1):
        pairs: list[tuple[Label, PostingExtraction | None]] = []
        records: dict[str, dict | None] = {}
        for label in labels:
            try:
                record, cached = run_extraction(provider, cache, texts[label.id], run)
            except ExtractionError as exc:
                failures += 1
                records[label.id] = None
                pairs.append((label, None))
                print(f"[run {run}/{args.runs}] {label.id}: FAILED: {exc}", file=sys.stderr)
                continue
            except LLMError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
            cached_count += cached
            records[label.id] = record
            pairs.append((label, PostingExtraction.model_validate(record["extraction"])))
            latencies.append(record["latency_ms"])
            input_tokens.append(record["input_tokens"])
            output_tokens.append(record["output_tokens"])
            total_retries += record["retries"]
            print(
                f"[run {run}/{args.runs}] {label.id}: {record['latency_ms']} ms"
                f"{' (cached)' if cached else ''}",
                file=sys.stderr,
            )

        score = score_run(pairs)
        run_scores.append(score)
        for posting in score.postings:
            false_positives.update(posting.false_positives)
            false_negatives.update(posting.false_negatives)
            record = records[posting.id]
            posting_rows.append(
                {
                    "id": posting.id,
                    "run": run,
                    "failed": record is None,
                    "false_positives": posting.false_positives,
                    "false_negatives": posting.false_negatives,
                    "category_mismatches": posting.category_mismatches,
                    "field_mismatches": posting.field_mismatches,
                    "dropped_skills": record["dropped_skills"] if record else [],
                    "kept_by_name": record["kept_by_name"] if record else [],
                }
            )

    metrics, per_skill = aggregate(run_scores)
    now = datetime.now(UTC)
    result = {
        "date": now.isoformat(timespec="seconds"),
        "provider": provider.name,
        "model": provider.model,
        "prompt_version": PROMPT_VERSION,
        "split": args.split,
        "runs": args.runs,
        "postings": [label.id for label in labels],
        "total_extractions": len(labels) * args.runs,
        "cached_responses": cached_count,
        "failures": failures,
        "metrics": metrics,
        "per_skill": per_skill,
        "avg_latency_ms": _mean(latencies),
        "avg_input_tokens": _mean(input_tokens),
        "avg_output_tokens": _mean(output_tokens),
        "total_retries": total_retries,
        "top_false_positives": false_positives.most_common(TOP_N),
        "top_false_negatives": false_negatives.most_common(TOP_N),
        "per_run": [
            {"run": index, "metrics": score.metrics}
            for index, score in enumerate(run_scores, start=1)
        ],
        "per_posting": posting_rows,
    }

    results_dir = evals_dir / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    name = f"{stamp}_{_slug(provider.name)}_{_slug(provider.model)}_{_slug(PROMPT_VERSION)}"
    out_path = results_dir / f"{name}.json"
    out_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    append_summary(results_dir / "summary.md", result)

    print(format_report(result))
    print(f"\nResults: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
