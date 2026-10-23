import json
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from app.extract import ExtractionError, check_evidence, extract, strip_code_fences
from app.llm.base import LLMResponse, ProviderStats, post_json
from app.schemas import PostingExtraction, Skill
from app.skills import normalize_extraction, normalize_skill_name

FIXTURE = Path(__file__).parent / "fixtures" / "sample_posting.txt"

GOOD = {
    "required_skills": [{"name": "Python", "evidence": "Strong Python skills"}],
    "preferred_skills": [{"name": "Kubernetes", "evidence": "Experience with Kubernetes (k8s)"}],
    "min_years_experience": 3,
    "degree": "bachelors",
    "clearance": "none",
    "role_type": "backend",
}


class FakeProvider:
    """Returns canned replies in order and records the prompts it was sent."""

    name = "fake"
    model = "fake-model"

    def __init__(self, replies: list[str]):
        self.replies = list(replies)
        self.user_prompts: list[str] = []

    def complete_json(self, system_prompt, user_prompt, json_schema):
        self.user_prompts.append(user_prompt)
        return LLMResponse(
            text=self.replies.pop(0),
            provider=self.name,
            model=self.model,
            latency_ms=10,
            input_tokens=100,
            output_tokens=20,
        )


def test_schema_accepts_good_data():
    parsed = PostingExtraction.model_validate(GOOD)
    assert parsed.required_skills[0].name == "Python"
    assert parsed.min_years_experience == 3


def test_schema_accepts_null_years():
    parsed = PostingExtraction.model_validate({**GOOD, "min_years_experience": None})
    assert parsed.min_years_experience is None


@pytest.mark.parametrize(
    "field,value",
    [("degree", "associate"), ("clearance", "secret"), ("role_type", "manager")],
)
def test_schema_rejects_bad_enums(field, value):
    with pytest.raises(ValidationError):
        PostingExtraction.model_validate({**GOOD, field: value})


def test_schema_rejects_extra_fields():
    with pytest.raises(ValidationError):
        PostingExtraction.model_validate({**GOOD, "salary": "100k"})


def test_json_schema_is_strict_mode_compatible():
    schema = PostingExtraction.model_json_schema()
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(schema["properties"])
    skill = schema["$defs"]["Skill"]
    assert skill["additionalProperties"] is False
    assert set(skill["required"]) == set(skill["properties"])


@pytest.mark.parametrize(
    "raw,canonical",
    [
        ("postgres", "PostgreSQL"),
        ("PostgreSQL", "PostgreSQL"),
        ("js", "JavaScript"),
        ("k8s", "Kubernetes"),
        ("TS", "TypeScript"),
        ("golang", "Go"),
        ("aws", "AWS"),
        ("  Rust  ", "Rust"),  # unknown names pass through, trimmed
    ],
)
def test_normalize_skill_name(raw, canonical):
    assert normalize_skill_name(raw) == canonical


def test_dedupe_and_required_wins():
    extraction = PostingExtraction.model_validate(
        {
            **GOOD,
            "required_skills": [
                {"name": "postgres", "evidence": "Postgres schema"},
                {"name": "PostgreSQL", "evidence": "Experience with PostgreSQL"},
                {"name": "Python", "evidence": "Strong Python skills"},
            ],
            "preferred_skills": [
                {"name": "python", "evidence": "Strong Python skills"},
                {"name": "k8s", "evidence": "Kubernetes (k8s)"},
            ],
        }
    )
    result = normalize_extraction(extraction)
    assert [s.name for s in result.required_skills] == ["PostgreSQL", "Python"]
    assert result.required_skills[0].evidence == "Postgres schema"  # first one kept
    assert [s.name for s in result.preferred_skills] == ["Kubernetes"]


def test_evidence_check_drops_made_up_quote():
    posting = FIXTURE.read_text()
    extraction = PostingExtraction.model_validate(
        {
            **GOOD,
            "required_skills": [
                # different case and collapsed whitespace still match
                {"name": "Python", "evidence": "STRONG   python\nskills"},
                {"name": "Java", "evidence": "10 years of enterprise Java"},
            ],
        }
    )
    checked, dropped, kept_by_name = check_evidence(extraction, posting)
    assert [s.name for s in checked.required_skills] == ["Python"]
    assert [(d.name, d.list_name) for d in dropped] == [("Java", "required_skills")]
    assert kept_by_name == []


def test_evidence_check_keeps_paraphrased_quote_when_name_in_posting():
    extraction = PostingExtraction.model_validate(
        {
            **GOOD,
            "preferred_skills": [
                # posting says "Some exposure to Go or TypeScript"
                {"name": "TypeScript", "evidence": "Some exposure to TypeScript"},
                # name matches through an alias: posting says "Kubernetes (k8s)"
                {"name": "k8s", "evidence": "Kubernetes experience"},
            ],
        }
    )
    checked, dropped, kept_by_name = check_evidence(extraction, FIXTURE.read_text())
    assert [s.name for s in checked.preferred_skills] == ["TypeScript", "k8s"]
    assert [(k.name, k.list_name) for k in kept_by_name] == [
        ("TypeScript", "preferred_skills"),
        ("k8s", "preferred_skills"),
    ]
    assert dropped == []


def test_evidence_check_drops_skill_absent_from_posting():
    extraction = PostingExtraction.model_validate(
        {**GOOD, "preferred_skills": [{"name": "Rust", "evidence": "Some exposure to Rust"}]}
    )
    checked, dropped, kept_by_name = check_evidence(extraction, FIXTURE.read_text())
    assert checked.preferred_skills == []
    assert [d.name for d in dropped] == ["Rust"]
    assert kept_by_name == []


def test_name_match_is_whole_word():
    # "Java" must not match inside "JavaScript"
    extraction = PostingExtraction.model_validate(
        {
            **GOOD,
            "required_skills": [{"name": "Java", "evidence": "made up"}],
            "preferred_skills": [],
        }
    )
    _, dropped, kept_by_name = check_evidence(extraction, "We use JavaScript daily.")
    assert [d.name for d in dropped] == ["Java"]
    assert kept_by_name == []


def test_evidence_check_drops_empty_evidence():
    extraction = PostingExtraction.model_validate(
        {**GOOD, "required_skills": [Skill(name="Java", evidence="  ").model_dump()]}
    )
    checked, dropped, _ = check_evidence(extraction, FIXTURE.read_text())
    assert checked.required_skills == []
    assert len(dropped) == 1


@pytest.mark.parametrize(
    "text",
    [
        '{"a": 1}',
        '```json\n{"a": 1}\n```',
        '```\n{"a": 1}\n```',
        '  ```JSON\n{"a": 1}```  ',
    ],
)
def test_strip_code_fences(text):
    assert json.loads(strip_code_fences(text)) == {"a": 1}


def test_retry_after_invalid_json_then_valid():
    provider = FakeProvider(["this is not json {", json.dumps(GOOD)])
    run = extract(FIXTURE.read_text(), provider)

    assert run.retries == 1
    assert run.extraction.required_skills[0].name == "Python"
    assert run.latency_ms == 10
    assert run.wall_ms == 20
    assert run.input_tokens == 200
    assert run.output_tokens == 40
    # the second prompt carries the bad output and the error back to the model
    assert "this is not json {" in provider.user_prompts[1]
    assert "Error:" in provider.user_prompts[1]


def test_retry_after_validation_error_then_valid():
    bad = json.dumps({**GOOD, "degree": "associate"})
    provider = FakeProvider([bad, f"```json\n{json.dumps(GOOD)}\n```"])
    run = extract(FIXTURE.read_text(), provider)
    assert run.retries == 1
    assert "degree" in provider.user_prompts[1]


def test_gives_up_after_two_retries():
    provider = FakeProvider(["nope", "still nope", "nope again", json.dumps(GOOD)])
    with pytest.raises(ExtractionError, match="after 2 retries"):
        extract(FIXTURE.read_text(), provider)
    assert len(provider.user_prompts) == 3


def _client(statuses: list[tuple[int, dict]]) -> httpx.Client:
    queue = list(statuses)

    def handler(request):
        status, headers = queue.pop(0)
        return httpx.Response(status, headers=headers, json={})

    return httpx.Client(transport=httpx.MockTransport(handler), base_url="http://test")


def test_429_uses_retry_after_then_succeeds(capsys):
    sleeps: list[float] = []
    stats = ProviderStats()
    client = _client([(429, {"retry-after": "3"}), (429, {}), (200, {})])
    response, _ = post_json(client, "/x", {}, sleep=sleeps.append, stats=stats)
    assert response.status_code == 200
    assert sleeps == [3.0, 4.0]
    assert (stats.rate_limit_waits, stats.rate_limit_wait_s) == (2, 7.0)
    err = capsys.readouterr().err
    assert "[rate limit] waiting 3s" in err
    assert "[rate limit] waiting 4s" in err


def test_429_gives_up_after_five_attempts():
    sleeps: list[float] = []
    client = _client([(429, {})] * 5)
    response, _ = post_json(client, "/x", {}, sleep=sleeps.append)
    assert response.status_code == 429
    assert sleeps == [2.0, 4.0, 8.0, 16.0]
