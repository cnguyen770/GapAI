import json

import httpx
import pytest

from app.evals import run as run_cli
from app.llm import LLMError, LLMResponse, ProviderStats, SchemaValidationError
from app.llm.groq import GroqProvider
from tests.test_evals import POSTING, make_label, write_posting

GOOD_BODY = {
    "required_skills": [
        {"name": "Python", "evidence": "Python"},
        {"name": "PostgreSQL", "evidence": "PostgreSQL"},
        {"name": "Docker", "evidence": "Docker"},
    ],
    "preferred_skills": [{"name": "Kubernetes", "evidence": "Kubernetes"}],
    "min_years_experience": 2,
    "degree": "bachelors",
    "clearance": "unspecified",
    "role_type": "backend",
}
BAD_GENERATION = '{"required_skills": ["Python", "Docker"]}'


def _ok() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": "openai/gpt-oss-20b",
            "choices": [{"message": {"content": json.dumps(GOOD_BODY)}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 50},
        },
    )


def _schema_failure() -> httpx.Response:
    return httpx.Response(
        400,
        json={
            "error": {
                "message": "Failed to validate JSON. Please adjust your prompt.",
                "type": "invalid_request_error",
                "code": "json_validate_failed",
                "failed_generation": BAD_GENERATION,
            }
        },
    )


def _rate_limited() -> httpx.Response:
    return httpx.Response(429, headers={"retry-after": "1"}, json={})


class ScriptedGroq:
    def __init__(self, scripts: dict[str, list]):
        self.scripts = {marker: list(steps) for marker, steps in scripts.items()}
        self.requests: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        user_prompt = json.loads(request.content)["messages"][1]["content"]
        marker = next(m for m in self.scripts if m in user_prompt)
        self.requests.append(marker)
        steps = self.scripts[marker]
        step = steps.pop(0) if len(steps) > 1 else steps[0]
        return step()

    def provider(self) -> GroqProvider:
        return GroqProvider(
            "test-key",
            "openai/gpt-oss-20b",
            transport=httpx.MockTransport(self.handler),
            sleep=lambda seconds: None,
        )


def test_groq_retries_schema_failure_then_succeeds():
    groq = ScriptedGroq({"Requirements": [_schema_failure, _ok]})
    provider = groq.provider()
    response = provider.complete_json("system", POSTING, {})
    assert json.loads(response.text) == GOOD_BODY
    assert provider.stats == ProviderStats(attempts=2, schema_failures=1, schema_retries=1)


def test_groq_raises_after_all_schema_failures():
    groq = ScriptedGroq({"Requirements": [_schema_failure]})
    provider = groq.provider()
    with pytest.raises(SchemaValidationError) as info:
        provider.complete_json("system", POSTING, {})
    assert info.value.failed_generation == BAD_GENERATION
    assert len(groq.requests) == 3
    assert provider.stats == ProviderStats(attempts=3, schema_failures=3, schema_retries=2)
    info.value.posting_id = "p1"
    assert str(info.value).startswith("posting p1: ")
    assert BAD_GENERATION in str(info.value)


def test_run_continues_after_schema_failures(tmp_path, capsys):
    evals_dir = tmp_path / "evals"
    write_posting(evals_dir, make_label("broken"), POSTING + "BROKEN\n")
    write_posting(evals_dir, make_label("flaky"), POSTING + "FLAKY\n")
    groq = ScriptedGroq(
        {
            "BROKEN": [_schema_failure],
            "FLAKY": [_rate_limited, _schema_failure, _ok],
        }
    )
    provider = groq.provider()
    argv = ["--provider", "groq", "--runs", "1"]
    kwargs = {"evals_dir": evals_dir, "cache_dir": tmp_path / "cache", "provider": provider}

    assert run_cli.main(argv, **kwargs) == 0
    captured = capsys.readouterr()
    assert "broken: FAILED (schema)" in captured.err
    assert "flaky: FAILED" not in captured.err
    assert "[rate limit] waiting 1s" in captured.err
    assert "schema_failures:     4 (80.0% of attempts)" in captured.out

    result = json.loads(next((evals_dir / "results").glob("*.json")).read_text())
    assert result["failures"] == 1
    assert result["failures_by_type"] == {"schema": 1, "error": 0}
    assert result["provider_stats"] == {
        "attempts": 5,
        "schema_failures": 4,
        "schema_retries": 3,
        "repaired": 0,
        "rate_limited": 1,
        "rate_limit_waits": 1,
        "rate_limit_wait_s": 1.0,
        "pacing_waits": 0,
        "pacing_wait_s": 0.0,
        "schema_failures_pct": 80.0,
        "repaired_pct": 0.0,
    }
    assert result["metrics"]["skill_recall"]["mean"] == pytest.approx(0.5)
    broken = next(row for row in result["per_posting"] if row["id"] == "broken")
    assert broken["failed"] is True
    assert broken["error_type"] == "schema"
    assert broken["failed_generation"] == BAD_GENERATION
    assert broken["false_negatives"] == ["Docker", "Kubernetes", "PostgreSQL", "Python"]
    flaky = next(row for row in result["per_posting"] if row["id"] == "flaky")
    assert flaky["failed"] is False
    assert flaky["error_type"] is None

    groq.requests.clear()
    assert run_cli.main(argv, **kwargs) == 0
    assert groq.requests == ["BROKEN"] * 3


class ErrorProvider:
    name = "fake"
    model = "fake-model"

    def __init__(self):
        self.stats = ProviderStats()

    def complete_json(self, system_prompt, user_prompt, json_schema):
        self.stats.attempts += 1
        if "BOOM" in user_prompt:
            raise LLMError("Groq returned HTTP 500: upstream exploded")
        return LLMResponse(json.dumps(GOOD_BODY), self.name, self.model, 5, 10, 5)


def test_run_continues_after_other_provider_error(tmp_path, capsys):
    evals_dir = tmp_path / "evals"
    write_posting(evals_dir, make_label("boom"), POSTING + "BOOM\n")
    write_posting(evals_dir, make_label("fine"), POSTING)
    kwargs = {"evals_dir": evals_dir, "cache_dir": tmp_path / "cache", "provider": ErrorProvider()}

    assert run_cli.main(["--provider", "groq", "--runs", "1"], **kwargs) == 0
    assert "boom: FAILED (error) Groq returned HTTP 500" in capsys.readouterr().err
    result = json.loads(next((evals_dir / "results").glob("*.json")).read_text())
    assert result["failures_by_type"] == {"schema": 0, "error": 1}
    boom = next(row for row in result["per_posting"] if row["id"] == "boom")
    assert boom["error"] == "Groq returned HTTP 500: upstream exploded"
    assert boom["failed_generation"] is None
