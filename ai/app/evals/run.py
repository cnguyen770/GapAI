import argparse
import json
import re
import statistics
import sys
import time
from collections import Counter
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from app.config import get_settings
from app.evals.cache import ResponseCache, cache_key
from app.evals.labels import CACHE_DIR, EVALS_DIR, Label, load_labels, read_posting
from app.evals.scoring import RunScore, score_run, summarize
from app.extract import ExtractionError, check_evidence, extract
from app.llm import (
    PROVIDERS,
    LLMError,
    LLMProvider,
    ProviderStats,
    SchemaValidationError,
    get_provider,
)
from app.prompts import PROMPT_VERSION, PROMPT_VERSIONS
from app.schemas import PostingExtraction
from app.skills import normalize_extraction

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
    parser.add_argument("--prompt-version", choices=PROMPT_VERSIONS, default=PROMPT_VERSION)
    return parser


def run_extraction(
    provider: LLMProvider,
    cache: ResponseCache,
    posting_text: str,
    run: int,
    prompt_version: str = PROMPT_VERSION,
) -> tuple[dict, bool]:
    key = cache_key(provider.name, provider.model, prompt_version, posting_text, run)
    cached = cache.get(key)
    if cached is not None:
        return cached, True
    result = extract(posting_text, provider, prompt_version)
    record = {
        "raw_text": result.raw_text,
        "raw_extraction": result.raw_extraction.model_dump(),
        "model": result.model,
        "latency_ms": result.latency_ms,
        "wall_ms": result.wall_ms,
        "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens,
        "retries": result.retries,
        "repaired": result.repaired,
    }
    cache.put(key, record)
    return record, False


def prediction_from_record(
    record: dict, posting_text: str
) -> tuple[PostingExtraction, list[dict], list[dict]]:
    if "raw_extraction" in record:
        raw = PostingExtraction.model_validate(record["raw_extraction"])
        checked, dropped, kept_by_name = check_evidence(raw, posting_text)
        return (
            normalize_extraction(checked),
            [asdict(d) for d in dropped],
            [asdict(k) for k in kept_by_name],
        )
    extraction = PostingExtraction.model_validate(record["extraction"])
    return (
        normalize_extraction(extraction),
        record.get("dropped_skills", []),
        record.get("kept_by_name", []),
    )


def record_latencies(record: dict) -> tuple[int | None, int]:
    if "wall_ms" in record:
        return record["latency_ms"], record["wall_ms"]
    return None, record["latency_ms"]


def latency_summary(values: list[int | None]) -> dict:
    present = [value for value in values if value is not None]
    if not present:
        return {"mean": None, "p50": None, "count": 0}
    return {
        "mean": sum(present) / len(present),
        "p50": statistics.median(present),
        "count": len(present),
    }


def _mean(values: list[int | None]) -> float | None:
    present = [value for value in values if value is not None]
    return sum(present) / len(present) if present else None


def _fmt(value: float | None, digits: int = 3) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def _fmt_range(stats: dict | None) -> str:
    if stats is None:
        return "n/a"
    return f"{stats['mean']:.3f} ({stats['min']:.3f}-{stats['max']:.3f})"


def _failure(exc: Exception, posting_id: str) -> dict:
    if isinstance(exc, SchemaValidationError):
        exc.posting_id = posting_id
        return {
            "error_type": "schema",
            "error": exc.message,
            "failed_generation": exc.failed_generation,
        }
    return {"error_type": "error", "error": str(exc), "failed_generation": None}


def provider_stats_delta(before: ProviderStats, after: ProviderStats) -> dict:
    delta = {key: value - asdict(before)[key] for key, value in asdict(after).items()}
    attempts = delta["attempts"]
    delta["rate_limit_wait_s"] = round(delta["rate_limit_wait_s"], 3)
    delta["pacing_wait_s"] = round(delta["pacing_wait_s"], 3)
    for name in ("schema_failures", "repaired"):
        delta[f"{name}_pct"] = round(100 * delta[name] / attempts, 1) if attempts else None
    return delta


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1f}%"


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
            f"Failures: {result['failures']} "
            f"({result['failures_by_type']['schema']} schema, "
            f"{result['failures_by_type']['error']} error)"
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

    request = result["request_latency_ms"]
    wall = result["wall_ms_per_posting"]
    lines += [
        "",
        (
            f"Request latency: mean {_fmt(request['mean'], 0)} ms, "
            f"p50 {_fmt(request['p50'], 0)} ms ({request['count']} postings)"
        ),
        (
            f"Wall time per posting: mean {_fmt(wall['mean'], 0)} ms "
            f"(incl. retries and rate-limit waits)"
        ),
        f"Eval wall time: {result['eval_wall_s']:.1f}s",
        (
            f"Avg tokens per posting: input {_fmt(result['avg_input_tokens'], 0)}, "
            f"output {_fmt(result['avg_output_tokens'], 0)}"
        ),
        f"Total retries: {result['total_retries']}",
    ]
    stats = result["provider_stats"]
    lines += [
        "",
        f"Provider {result['provider']} (live requests this run):",
        f"  attempts:            {stats['attempts']}",
        (
            f"  schema_failures:     {stats['schema_failures']} "
            f"({_pct(stats['schema_failures_pct'])} of attempts)"
        ),
        f"  repaired:            {stats['repaired']} ({_pct(stats['repaired_pct'])} of attempts)",
        f"  schema retries used: {stats['schema_retries']}",
        f"  extraction retries:  {result['total_retries']}",
        f"  429 responses:       {stats['rate_limited']}",
        (
            f"  rate-limit waits:    {stats['rate_limit_waits']} "
            f"({stats['rate_limit_wait_s']:g}s total)"
        ),
        (f"  pacing waits:        {stats['pacing_waits']} ({stats['pacing_wait_s']:g}s total)"),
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
        f"| {_fmt(result['request_latency_ms']['mean'], 0)} |\n"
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
    stats_before = replace(provider.stats)
    eval_start = time.perf_counter()
    run_scores: list[RunScore] = []
    posting_rows: list[dict] = []
    request_latencies: list[int | None] = []
    wall_latencies: list[int | None] = []
    repaired_count = 0
    input_tokens: list[int | None] = []
    output_tokens: list[int | None] = []
    total_retries = 0
    cached_count = 0
    failures: Counter[str] = Counter()
    false_positives: Counter[str] = Counter()
    false_negatives: Counter[str] = Counter()

    for run in range(1, args.runs + 1):
        pairs: list[tuple[Label, PostingExtraction | None]] = []
        records: dict[str, dict | None] = {}
        errors: dict[str, dict] = {}
        for label in labels:
            try:
                record, cached = run_extraction(
                    provider, cache, texts[label.id], run, args.prompt_version
                )
            except (ExtractionError, LLMError) as exc:
                failure = _failure(exc, label.id)
                failures[failure["error_type"]] += 1
                errors[label.id] = failure
                records[label.id] = None
                pairs.append((label, None))
                first_line = failure["error"].splitlines()[0] if failure["error"] else ""
                print(
                    f"[run {run}/{args.runs}] {label.id}: FAILED ({failure['error_type']}) "
                    f"{first_line[:160]}",
                    file=sys.stderr,
                )
                continue
            cached_count += cached
            extraction, dropped, kept_by_name = prediction_from_record(record, texts[label.id])
            records[label.id] = {**record, "dropped_skills": dropped, "kept_by_name": kept_by_name}
            pairs.append((label, extraction))
            request_ms, wall_ms = record_latencies(record)
            request_latencies.append(request_ms)
            wall_latencies.append(wall_ms)
            input_tokens.append(record["input_tokens"])
            output_tokens.append(record["output_tokens"])
            total_retries += record["retries"]
            repaired = record.get("repaired", False)
            repaired_count += repaired
            shown = f"{request_ms} ms" if request_ms is not None else f"{wall_ms} ms wall"
            print(
                f"[run {run}/{args.runs}] {label.id}: {shown}"
                f"{' (cached)' if cached else ''}{' (repaired)' if repaired else ''}",
                file=sys.stderr,
            )

        score = score_run(pairs)
        run_scores.append(score)
        for posting in score.postings:
            false_positives.update(posting.false_positives)
            false_negatives.update(posting.false_negatives)
            record = records[posting.id]
            failure = errors.get(posting.id, {})
            posting_rows.append(
                {
                    "id": posting.id,
                    "run": run,
                    "failed": record is None,
                    "repaired": bool(record and record.get("repaired")),
                    "error_type": failure.get("error_type"),
                    "error": failure.get("error"),
                    "failed_generation": failure.get("failed_generation"),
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
        "prompt_version": args.prompt_version,
        "split": args.split,
        "runs": args.runs,
        "postings": [label.id for label in labels],
        "total_extractions": len(labels) * args.runs,
        "cached_responses": cached_count,
        "failures": sum(failures.values()),
        "failures_by_type": {"schema": failures["schema"], "error": failures["error"]},
        "provider_stats": provider_stats_delta(stats_before, provider.stats),
        "metrics": metrics,
        "per_skill": per_skill,
        "repaired_postings": repaired_count,
        "request_latency_ms": latency_summary(request_latencies),
        "wall_ms_per_posting": latency_summary(wall_latencies),
        "eval_wall_s": round(time.perf_counter() - eval_start, 3),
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
    name = f"{stamp}_{_slug(provider.name)}_{_slug(provider.model)}_{_slug(args.prompt_version)}"
    out_path = results_dir / f"{name}.json"
    out_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    append_summary(results_dir / "summary.md", result)

    print(format_report(result))
    print(f"\nResults: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
