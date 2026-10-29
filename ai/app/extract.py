"""Extract validated skills/requirements from a job posting.

CLI: python -m app.extract <file> [--provider groq|ollama] [--prompt-version v1|v2]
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
    PROMPT_VERSION,
    PROMPT_VERSIONS,
    extraction_system_prompt,
    extraction_user_prompt,
    retry_user_prompt,
)
from app.schemas import PostingExtraction, Skill, extraction_json_schema
from app.skills import normalize_extraction, skill_aliases

MAX_VALIDATION_RETRIES = 2

_FENCE_RE = re.compile(r"^\s*```[a-zA-Z0-9_-]*\s*\n?(.*?)\n?\s*```\s*$", re.DOTALL)


class ExtractionError(RuntimeError):
    """Raised when the model never produced valid output."""


@dataclass
class EvidenceMiss:
    """A skill whose evidence quote was not found verbatim in the posting."""

    name: str
    evidence: str
    list_name: str  # "required_skills" or "preferred_skills"


@dataclass
class ExtractionRun:
    extraction: PostingExtraction
    provider: str
    model: str
    prompt_version: str
    latency_ms: int
    wall_ms: int
    input_tokens: int | None
    output_tokens: int | None
    retries: int
    raw_extraction: PostingExtraction
    raw_text: str
    repaired: bool = False
    dropped_skills: list[EvidenceMiss] = field(default_factory=list)
    kept_by_name: list[EvidenceMiss] = field(default_factory=list)


def strip_code_fences(text: str) -> str:
    match = _FENCE_RE.match(text)
    return match.group(1).strip() if match else text.strip()


def parse_extraction(text: str) -> PostingExtraction:
    """Parse raw model output; raises ValueError or ValidationError."""
    return PostingExtraction.model_validate_json(strip_code_fences(text))


def _normalize_ws(text: str) -> str:
    return " ".join(text.split()).lower()


def _mentions_skill(name: str, haystack: str) -> bool:
    """True if the skill name or an alias appears as a whole word in the haystack."""
    for term in skill_aliases(name):
        term = _normalize_ws(term)
        # Lookarounds instead of \b so names like "C#", ".NET" and "Node.js" work.
        if term and re.search(rf"(?<!\w){re.escape(term)}(?!\w)", haystack):
            return True
    return False


def check_evidence(
    extraction: PostingExtraction, posting_text: str
) -> tuple[PostingExtraction, list[EvidenceMiss], list[EvidenceMiss]]:
    """Verify each skill against the posting (case/whitespace-insensitive).

    A skill whose evidence quote is found is kept. If the quote isn't found but the
    skill name or one of its aliases appears as a whole word, the skill is kept and
    reported in `kept_by_name`. Otherwise it is dropped.

    Returns (checked_extraction, dropped, kept_by_name).
    """
    haystack = _normalize_ws(posting_text)
    dropped: list[EvidenceMiss] = []
    kept_by_name: list[EvidenceMiss] = []

    def keep(skills: list[Skill], list_name: str) -> list[Skill]:
        kept = []
        for skill in skills:
            needle = _normalize_ws(skill.evidence)
            if needle and needle in haystack:
                kept.append(skill)
            elif _mentions_skill(skill.name, haystack):
                kept.append(skill)
                kept_by_name.append(EvidenceMiss(skill.name, skill.evidence, list_name))
            else:
                dropped.append(EvidenceMiss(skill.name, skill.evidence, list_name))
        return kept

    checked = extraction.model_copy(
        update={
            "required_skills": keep(extraction.required_skills, "required_skills"),
            "preferred_skills": keep(extraction.preferred_skills, "preferred_skills"),
        }
    )
    return checked, dropped, kept_by_name


def _add(total: int | None, value: int | None) -> int | None:
    if value is None:
        return total
    return (total or 0) + value


def extract(
    posting_text: str, provider: LLMProvider, prompt_version: str = PROMPT_VERSION
) -> ExtractionRun:
    system_prompt = extraction_system_prompt(prompt_version)
    schema = extraction_json_schema()
    user_prompt = extraction_user_prompt(posting_text)
    wall_ms = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    model = provider.model
    last_error = ""

    for attempt in range(MAX_VALIDATION_RETRIES + 1):
        response = provider.complete_json(system_prompt, user_prompt, schema)
        wall_ms += response.wall_ms if response.wall_ms is not None else response.latency_ms
        input_tokens = _add(input_tokens, response.input_tokens)
        output_tokens = _add(output_tokens, response.output_tokens)
        model = response.model

        try:
            extraction = parse_extraction(response.text)
        except (ValueError, ValidationError) as exc:
            last_error = str(exc)
            user_prompt = retry_user_prompt(posting_text, response.text, last_error)
            continue

        checked, dropped, kept_by_name = check_evidence(extraction, posting_text)
        return ExtractionRun(
            extraction=normalize_extraction(checked),
            provider=response.provider,
            model=model,
            prompt_version=prompt_version,
            latency_ms=response.latency_ms,
            wall_ms=wall_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            retries=attempt,
            raw_extraction=extraction,
            raw_text=response.text,
            repaired=response.repaired,
            dropped_skills=dropped,
            kept_by_name=kept_by_name,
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
        f"latency_ms:     {run.latency_ms} (final request)",
        f"wall_ms:        {run.wall_ms} (incl. retries and waits)",
        f"repaired:       {run.repaired}",
        f"input_tokens:   {tokens(run.input_tokens)}",
        f"output_tokens:  {tokens(run.output_tokens)}",
        f"retries:        {run.retries}",
        f"kept_by_name:   {len(run.kept_by_name)}",
    ]
    for k in run.kept_by_name:
        lines.append(
            f"  - {k.name} ({k.list_name}): quote not found, name in posting: {k.evidence!r}"
        )
    lines.append(f"dropped_skills: {len(run.dropped_skills)}")
    for d in run.dropped_skills:
        lines.append(f"  - {d.name} ({d.list_name}): evidence not found: {d.evidence!r}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.extract", description=__doc__)
    parser.add_argument("file", type=Path, help="text file containing the job posting")
    parser.add_argument("--provider", choices=PROVIDERS, default="groq")
    parser.add_argument("--prompt-version", choices=PROMPT_VERSIONS, default=PROMPT_VERSION)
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
        run = extract(posting_text, provider, args.prompt_version)
    except (LLMError, ExtractionError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(run.extraction.model_dump(), indent=2))
    print(_summary(run), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
