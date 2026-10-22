"""Extract validated skills/requirements from a job posting.

CLI: python -m app.extract <file> [--provider groq|ollama]
"""

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import ValidationError

from app.config import get_settings
from app.llm import PROVIDERS, LLMError, LLMProvider, get_provider
from app.prompts import (
    EXTRACTION_SYSTEM_PROMPT,
    PROMPT_VERSION,
    extraction_user_prompt,
    retry_user_prompt,
)
from app.schemas import PostingExtraction, Skill, extraction_json_schema
from app.skills import normalize_extraction

MAX_VALIDATION_RETRIES = 2

_FENCE_RE = re.compile(r"^\s*```[a-zA-Z0-9_-]*\s*\n?(.*?)\n?\s*```\s*$", re.DOTALL)


class ExtractionError(RuntimeError):
    """Raised when the model never produced valid output."""


@dataclass
class DroppedSkill:
    name: str
    evidence: str
    list_name: str  # "required_skills" or "preferred_skills"


@dataclass
class ExtractionRun:
    extraction: PostingExtraction
    provider: str
    model: str
    prompt_version: str
    latency_ms: int  # summed over every attempt
    input_tokens: int | None
    output_tokens: int | None
    retries: int
    dropped_skills: list[DroppedSkill] = field(default_factory=list)


def strip_code_fences(text: str) -> str:
    match = _FENCE_RE.match(text)
    return match.group(1).strip() if match else text.strip()


def parse_extraction(text: str) -> PostingExtraction:
    """Parse raw model output; raises ValueError or ValidationError."""
    return PostingExtraction.model_validate_json(strip_code_fences(text))


def _normalize_ws(text: str) -> str:
    return " ".join(text.split()).lower()


def check_evidence(
    extraction: PostingExtraction, posting_text: str
) -> tuple[PostingExtraction, list[DroppedSkill]]:
    """Drop skills whose evidence isn't in the posting (case/whitespace-insensitive)."""
    haystack = _normalize_ws(posting_text)
    dropped: list[DroppedSkill] = []

    def keep(skills: list[Skill], list_name: str) -> list[Skill]:
        kept = []
        for skill in skills:
            needle = _normalize_ws(skill.evidence)
            if needle and needle in haystack:
                kept.append(skill)
            else:
                dropped.append(DroppedSkill(skill.name, skill.evidence, list_name))
        return kept

    checked = extraction.model_copy(
        update={
            "required_skills": keep(extraction.required_skills, "required_skills"),
            "preferred_skills": keep(extraction.preferred_skills, "preferred_skills"),
        }
    )
    return checked, dropped


def _add(total: int | None, value: int | None) -> int | None:
    if value is None:
        return total
    return (total or 0) + value


def extract(posting_text: str, provider: LLMProvider) -> ExtractionRun:
    schema = extraction_json_schema()
    user_prompt = extraction_user_prompt(posting_text)
    latency_ms = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    model = provider.model
    last_error = ""

    for attempt in range(MAX_VALIDATION_RETRIES + 1):
        response = provider.complete_json(EXTRACTION_SYSTEM_PROMPT, user_prompt, schema)
        latency_ms += response.latency_ms
        input_tokens = _add(input_tokens, response.input_tokens)
        output_tokens = _add(output_tokens, response.output_tokens)
        model = response.model

        try:
            extraction = parse_extraction(response.text)
        except (ValueError, ValidationError) as exc:
            last_error = str(exc)
            user_prompt = retry_user_prompt(posting_text, response.text, last_error)
            continue

        checked, dropped = check_evidence(extraction, posting_text)
        return ExtractionRun(
            extraction=normalize_extraction(checked),
            provider=response.provider,
            model=model,
            prompt_version=PROMPT_VERSION,
            latency_ms=latency_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            retries=attempt,
            dropped_skills=dropped,
        )

    raise ExtractionError(
        f"{provider.name} returned invalid output after {MAX_VALIDATION_RETRIES} retries. "
        f"Last error:\n{last_error}"
    )


def _summary(run: ExtractionRun) -> str:
    def tokens(value: int | None) -> str:
        return "n/a" if value is None else str(value)

    lines = [
        f"provider:       {run.provider}",
        f"model:          {run.model}",
        f"prompt_version: {run.prompt_version}",
        f"latency_ms:     {run.latency_ms}",
        f"input_tokens:   {tokens(run.input_tokens)}",
        f"output_tokens:  {tokens(run.output_tokens)}",
        f"retries:        {run.retries}",
        f"dropped_skills: {len(run.dropped_skills)}",
    ]
    for d in run.dropped_skills:
        lines.append(f"  - {d.name} ({d.list_name}): evidence not found: {d.evidence!r}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.extract", description=__doc__)
    parser.add_argument("file", type=Path, help="text file containing the job posting")
    parser.add_argument("--provider", choices=PROVIDERS, default="groq")
    args = parser.parse_args(argv)

    try:
        posting_text = args.file.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"error: cannot read {args.file}: {exc}", file=sys.stderr)
        return 1
    if not posting_text.strip():
        print(f"error: {args.file} is empty", file=sys.stderr)
        return 1

    try:
        provider = get_provider(args.provider, get_settings())
        run = extract(posting_text, provider)
    except (LLMError, ExtractionError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(run.extraction.model_dump(), indent=2))
    print(_summary(run), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
