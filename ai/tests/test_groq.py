import json

import httpx
import pytest

from app.evals import run as run_cli
from app.llm import ProviderStats
from app.llm.groq import GroqProvider, RateLimitPacer, parse_reset_duration
from app.schemas import salvage_extraction
from tests.test_evals import POSTING, make_label, write_posting
from tests.test_schema_failures import GOOD_BODY, _ok, _schema_failure

SALVAGEABLE = json.dumps(
    {
        **GOOD_BODY,
        "required_skills": ["Python", *GOOD_BODY["required_skills"], {"name": " "}],
        "preferred_skills": [{"evidence": "Kubernetes"}, *GOOD_BODY["preferred_skills"]],
    }
)


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class Scripted:
    def __init__(self, steps, clock: FakeClock, request_s: float = 0.25):
        self.steps = list(steps)
        self.clock = clock
        self.request_s = request_s
        self.calls = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        self.clock.now += self.request_s
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        return step()

    def provider(self, salvage=salvage_extraction) -> GroqProvider:
        return GroqProvider(
            "test-key",
            "openai/gpt-oss-20b",
            transport=httpx.MockTransport(self.handler),
            sleep=self.clock.sleep,
            clock=self.clock,
            salvage=salvage,
        )


def _salvageable_failure() -> httpx.Response:
    return httpx.Response(
        400,
        json={"error": {"code": "json_validate_failed", "failed_generation": SALVAGEABLE}},
    )


def _rate_limited() -> httpx.Response:
    return httpx.Response(429, headers={"retry-after": "2"}, json={})


def _ok_with_headers(headers: dict[str, str]):
    def step() -> httpx.Response:
        response = _ok()
        response.headers.update(headers)
        return response

    return step


def test_salvage_drops_unnamed_items_and_validates():
    repaired = json.loads(salvage_extraction(SALVAGEABLE))
    assert repaired["required_skills"] == GOOD_BODY["required_skills"]
    assert repaired["preferred_skills"] == GOOD_BODY["preferred_skills"]


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[]",
        json.dumps({**GOOD_BODY, "degree": "associate"}),
        json.dumps({"required_skills": ["Python"]}),
        json.dumps({**GOOD_BODY, "required_skills": [{"name": "Python"}]}),
    ],
)
def test_salvage_returns_none_when_still_invalid(text):
    assert salvage_extraction(text) is None


def test_groq_uses_salvaged_generation_without_retrying():
    clock = FakeClock()
    groq = Scripted([_salvageable_failure, _ok], clock)
    provider = groq.provider()
    response = provider.complete_json("system", POSTING, {})
    assert response.repaired is True
    assert json.loads(response.text)["required_skills"] == GOOD_BODY["required_skills"]
    assert groq.calls == 1
    assert provider.stats == ProviderStats(attempts=1, repaired=1)


def test_groq_retries_when_salvage_fails():
    clock = FakeClock()
    groq = Scripted([_schema_failure, _ok], clock)
    provider = groq.provider()
    response = provider.complete_json("system", POSTING, {})
    assert response.repaired is False
    assert provider.stats == ProviderStats(attempts=2, schema_failures=1, schema_retries=1)


def test_latency_excludes_rate_limit_waits_and_retries():
    clock = FakeClock()
    groq = Scripted([_rate_limited, _schema_failure, _ok], clock, request_s=0.25)
    response = groq.provider().complete_json("system", POSTING, {})
    assert response.latency_ms == 250
    assert response.wall_ms == 2750


def test_pacer_waits_for_token_reset_before_next_request(capsys):
    clock = FakeClock()
    headers = {
        "x-ratelimit-remaining-tokens": "10",
        "x-ratelimit-reset-tokens": "1.5s",
        "x-ratelimit-remaining-requests": "999",
        "x-ratelimit-reset-requests": "2m59.56s",
    }
    groq = Scripted([_ok_with_headers(headers)], clock, request_s=0.0)
    provider = groq.provider()
    provider.complete_json("system", POSTING, {})
    assert provider.stats.pacing_waits == 0

    before = clock.now
    provider.complete_json("system", POSTING, {})
    assert provider.stats.pacing_waits == 1
    assert provider.stats.pacing_wait_s == pytest.approx(1.75)
    assert clock.now - before == pytest.approx(1.75)
    assert provider.stats.rate_limited == 0
    assert "[rate limit] pacing: waiting 1.75s (remaining tokens 10" in capsys.readouterr().err


def test_pacer_waits_for_request_reset():
    pacer = RateLimitPacer()
    pacer.update(
        {"x-ratelimit-remaining-requests": "0", "x-ratelimit-reset-requests": "3s"}, now=10.0
    )
    delay, reason = pacer.delay(100, now=11.0)
    assert delay == pytest.approx(2.25)
    assert reason == "remaining requests 0"


def test_pacer_does_not_wait_with_enough_budget():
    pacer = RateLimitPacer()
    pacer.update({"x-ratelimit-remaining-tokens": "5000", "x-ratelimit-reset-tokens": "9s"}, 0.0)
    assert pacer.delay(1000, now=0.0) == (0.0, "")


@pytest.mark.parametrize(
    "value,seconds",
    [
        ("7.66s", 7.66),
        ("2m59.56s", 179.56),
        ("1h2m3s", 3723.0),
        ("400ms", 0.4),
        ("12", 12.0),
        ("soon", None),
        (None, None),
    ],
)
def test_parse_reset_duration(value, seconds):
    result = parse_reset_duration(value)
    assert result == (None if seconds is None else pytest.approx(seconds))


def test_eval_caches_and_reports_repaired(tmp_path, capsys):
    evals_dir = tmp_path / "evals"
    write_posting(evals_dir, make_label("salvaged"))
    clock = FakeClock()
    groq = Scripted([_salvageable_failure], clock)
    kwargs = {"evals_dir": evals_dir, "cache_dir": tmp_path / "cache", "provider": groq.provider()}
    argv = ["--provider", "groq", "--runs", "1"]

    assert run_cli.main(argv, **kwargs) == 0
    captured = capsys.readouterr()
    assert "salvaged: 250 ms (repaired)" in captured.err
    assert "repaired:            1 (100.0% of attempts)" in captured.out
    result = json.loads(next((evals_dir / "results").glob("*.json")).read_text())
    assert result["failures"] == 0
    assert result["repaired_postings"] == 1
    assert result["provider_stats"]["schema_failures"] == 0
    assert result["metrics"]["skill_recall"]["mean"] == 1.0
    assert result["request_latency_ms"] == {"mean": 250.0, "p50": 250, "count": 1}

    assert run_cli.main(argv, **kwargs) == 0
    assert groq.calls == 1
    assert "salvaged: 250 ms (cached) (repaired)" in capsys.readouterr().err
