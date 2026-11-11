"""Groq provider (OpenAI-compatible chat completions API)."""

import json
import re
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass

import httpx

from app.llm.base import (
    LLMError,
    LLMResponse,
    ProviderStats,
    SchemaValidationError,
    post_json,
)

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
SCHEMA_RETRIES = 2
MAX_PACING_WAIT_S = 120.0
PACING_MARGIN_S = 0.25
_DURATION_RE = re.compile(r"(\d+(?:\.\d+)?)(ms|h|m|s)")
_DURATION_UNITS = {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 0.001}

# Models Groq documents as supporting reasoning_effort (low/medium/high).
_REASONING_EFFORT_MODELS = {"openai/gpt-oss-20b", "openai/gpt-oss-120b"}


def _rejects_json_schema(response: httpx.Response) -> bool:
    """True when a 400 says the model doesn't support json_schema response_format.

    A json_validate_failed 400 means the model ran but its output missed the
    schema; that isn't a reason to downgrade the format.
    """
    if response.status_code != 400:
        return False
    text = response.text
    return "json_validate_failed" not in text and (
        "json_schema" in text or "response_format" in text
    )


def _failed_generation(response: httpx.Response) -> str | None:
    if response.status_code != 400:
        return None
    try:
        error = response.json().get("error") or {}
    except ValueError:
        return None
    if error.get("code") != "json_validate_failed":
        return None
    return error.get("failed_generation") or ""


def parse_reset_duration(value: str | None) -> float | None:
    if not value:
        return None
    parts = _DURATION_RE.findall(value)
    if parts and "".join(number + unit for number, unit in parts) == value.strip():
        return sum(float(number) * _DURATION_UNITS[unit] for number, unit in parts)
    try:
        return float(value)
    except ValueError:
        return None


def _int_header(headers: Mapping[str, str], name: str) -> int | None:
    try:
        return int(float(headers[name]))
    except (KeyError, ValueError):
        return None


@dataclass
class RateLimitPacer:
    remaining_requests: int | None = None
    remaining_tokens: int | None = None
    requests_reset_at: float | None = None
    tokens_reset_at: float | None = None

    def update(self, headers: Mapping[str, str], now: float) -> None:
        requests = _int_header(headers, "x-ratelimit-remaining-requests")
        tokens = _int_header(headers, "x-ratelimit-remaining-tokens")
        requests_reset = parse_reset_duration(headers.get("x-ratelimit-reset-requests"))
        tokens_reset = parse_reset_duration(headers.get("x-ratelimit-reset-tokens"))
        if requests is not None:
            self.remaining_requests = requests
            self.requests_reset_at = None if requests_reset is None else now + requests_reset
        if tokens is not None:
            self.remaining_tokens = tokens
            self.tokens_reset_at = None if tokens_reset is None else now + tokens_reset

    def delay(self, tokens_needed: int, now: float) -> tuple[float, str]:
        delay = 0.0
        reason = ""
        if (
            self.remaining_requests is not None
            and self.remaining_requests < 1
            and self.requests_reset_at is not None
        ):
            delay = self.requests_reset_at - now
            reason = "remaining requests 0"
        if (
            self.remaining_tokens is not None
            and self.remaining_tokens < tokens_needed
            and self.tokens_reset_at is not None
            and self.tokens_reset_at - now > delay
        ):
            delay = self.tokens_reset_at - now
            reason = f"remaining tokens {self.remaining_tokens}, need ~{tokens_needed}"
        if delay <= 0:
            return 0.0, ""
        return delay + PACING_MARGIN_S, reason

    def waited(self) -> None:
        self.remaining_requests = None
        self.remaining_tokens = None
        self.requests_reset_at = None
        self.tokens_reset_at = None


class GroqProvider:
    name = "groq"

    def __init__(
        self,
        api_key: str,
        model: str,
        timeout: float = 60.0,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep=time.sleep,
        clock=time.perf_counter,
        salvage: Callable[[str], str | None] | None = None,
    ):
        if not api_key:
            raise LLMError("GROQ_API_KEY is not set (add it to the repo root .env)")
        self.model = model
        self.stats = ProviderStats()
        self.pacer = RateLimitPacer()
        self._sleep = sleep
        self._clock = clock
        self._salvage = salvage
        self._token_estimate = 0
        self._client = httpx.Client(
            base_url=GROQ_BASE_URL,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
            transport=transport,
        )

    def _pace(self, payload: dict) -> None:
        tokens_needed = max(self._token_estimate, len(json.dumps(payload)) // 4)
        delay, reason = self.pacer.delay(tokens_needed, self._clock())
        if delay <= 0:
            return
        if delay > MAX_PACING_WAIT_S:
            raise LLMError(f"Groq rate limit exhausted ({reason}); resets in {delay:.0f}s")
        print(f"[rate limit] pacing: waiting {delay:.2f}s ({reason})", file=sys.stderr)
        self.stats.pacing_waits += 1
        self.stats.pacing_wait_s += delay
        self._sleep(delay)
        self.pacer.waited()

    def _post(self, payload: dict) -> tuple[httpx.Response, float]:
        self._pace(payload)
        self.stats.attempts += 1
        response, elapsed = post_json(
            self._client,
            "/chat/completions",
            payload,
            sleep=self._sleep,
            clock=self._clock,
            stats=self.stats,
        )
        self.pacer.update(response.headers, self._clock())
        return response, elapsed

    def _payload(
        self, system_prompt: str, user_prompt: str, response_format: dict | None = None
    ) -> dict:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0,
        }
        if response_format is not None:
            payload["response_format"] = response_format
        if self.model in _REASONING_EFFORT_MODELS:
            payload["reasoning_effort"] = "low"
            # gpt-oss returns reasoning in a separate message.reasoning field; we
            # don't use it, so skip sending it back.
            payload["include_reasoning"] = False
        return payload

    def complete_json(self, system_prompt: str, user_prompt: str, json_schema: dict) -> LLMResponse:
        # Groq documents gpt-oss-20b as supporting strict json_schema (constrained
        # decoding). If a model rejects json_schema with a 400, fall back to
        # json_object mode; extract.py still validates the output with Pydantic.
        strict_format = {
            "type": "json_schema",
            "json_schema": {"name": "posting_extraction", "strict": True, "schema": json_schema},
        }
        payload = self._payload(system_prompt, user_prompt, strict_format)
        start = self._clock()
        for attempt in range(SCHEMA_RETRIES + 1):
            response, elapsed = self._post(payload)
            if _rejects_json_schema(response):
                payload = self._payload(system_prompt, user_prompt, {"type": "json_object"})
                response, elapsed = self._post(payload)
            failed_generation = _failed_generation(response)
            if failed_generation is None:
                break
            repaired = self._salvage(failed_generation) if self._salvage else None
            if repaired is not None:
                self.stats.repaired += 1
                return LLMResponse(
                    text=repaired,
                    provider=self.name,
                    model=self.model,
                    latency_ms=int(elapsed * 1000),
                    wall_ms=int((self._clock() - start) * 1000),
                    repaired=True,
                )
            self.stats.schema_failures += 1
            if attempt < SCHEMA_RETRIES:
                self.stats.schema_retries += 1
        else:
            raise SchemaValidationError(
                f"Groq output failed schema validation (json_validate_failed) "
                f"on all {SCHEMA_RETRIES + 1} attempts",
                failed_generation,
            )
        wall_ms = int((self._clock() - start) * 1000)

        if response.status_code != 200:
            raise LLMError(f"Groq returned HTTP {response.status_code}: {response.text[:500]}")

        return self._response(response.json(), elapsed, wall_ms)

    def chat(self, system_prompt: str, user_prompt: str) -> LLMResponse:
        payload = self._payload(system_prompt, user_prompt)
        start = self._clock()
        response, elapsed = self._post(payload)
        wall_ms = int((self._clock() - start) * 1000)
        if response.status_code != 200:
            raise LLMError(f"Groq returned HTTP {response.status_code}: {response.text[:500]}")
        return self._response(response.json(), elapsed, wall_ms)

    def _response(self, body: dict, elapsed: float, wall_ms: int) -> LLMResponse:
        usage = body.get("usage") or {}
        total_tokens = (usage.get("prompt_tokens") or 0) + (usage.get("completion_tokens") or 0)
        if total_tokens:
            self._token_estimate = total_tokens
        return LLMResponse(
            text=body["choices"][0]["message"].get("content") or "",
            provider=self.name,
            model=body.get("model", self.model),
            latency_ms=int(elapsed * 1000),
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
            wall_ms=wall_ms,
        )
