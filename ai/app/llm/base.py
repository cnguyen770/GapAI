"""Provider interface shared by every LLM backend."""

import sys
import time
from dataclasses import dataclass
from typing import Protocol

import httpx

MAX_RATE_LIMIT_ATTEMPTS = 5
RATE_LIMIT_BASE_DELAY_S = 2.0


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    latency_ms: int
    input_tokens: int | None = None
    output_tokens: int | None = None
    wall_ms: int | None = None
    repaired: bool = False


@dataclass
class ProviderStats:
    attempts: int = 0
    schema_failures: int = 0
    schema_retries: int = 0
    repaired: int = 0
    rate_limited: int = 0
    rate_limit_waits: int = 0
    rate_limit_wait_s: float = 0.0
    pacing_waits: int = 0
    pacing_wait_s: float = 0.0


class LLMProvider(Protocol):
    name: str
    model: str
    stats: ProviderStats

    def complete_json(self, system_prompt: str, user_prompt: str, json_schema: dict) -> LLMResponse:
        """Return the model's raw text for a schema-constrained JSON request."""
        ...

    def chat(self, system_prompt: str, user_prompt: str) -> LLMResponse: ...


class LLMError(RuntimeError):
    """Raised when a provider request fails."""


class SchemaValidationError(LLMError):
    def __init__(self, message: str, failed_generation: str, posting_id: str | None = None):
        super().__init__(message)
        self.message = message
        self.failed_generation = failed_generation
        self.posting_id = posting_id

    def __str__(self) -> str:
        prefix = f"posting {self.posting_id}: " if self.posting_id else ""
        return f"{prefix}{self.message}\nfailed_generation: {self.failed_generation[:500]}"


def _retry_delay(response: httpx.Response, attempt: int) -> float:
    retry_after = response.headers.get("retry-after")
    if retry_after is not None:
        try:
            return max(float(retry_after), 0.0)
        except ValueError:
            pass
    return RATE_LIMIT_BASE_DELAY_S * 2**attempt


def post_json(
    client: httpx.Client,
    url: str,
    payload: dict,
    *,
    sleep=time.sleep,
    clock=time.perf_counter,
    stats: ProviderStats | None = None,
) -> tuple[httpx.Response, float]:
    """POST, retrying HTTP 429 for up to MAX_RATE_LIMIT_ATTEMPTS attempts in total.

    Returns the final response (which may still be an error) and how long that
    single request took in seconds, excluding earlier 429 attempts and waits.
    """
    for attempt in range(MAX_RATE_LIMIT_ATTEMPTS):
        start = clock()
        try:
            response = client.post(url, json=payload)
        except httpx.HTTPError as exc:
            raise LLMError(f"request to {url} failed: {exc}") from exc
        elapsed = clock() - start
        if response.status_code == 429 and stats is not None:
            stats.rate_limited += 1
        if response.status_code != 429 or attempt == MAX_RATE_LIMIT_ATTEMPTS - 1:
            return response, elapsed
        delay = _retry_delay(response, attempt)
        print(f"[rate limit] waiting {delay:g}s", file=sys.stderr)
        if stats is not None:
            stats.rate_limit_waits += 1
            stats.rate_limit_wait_s += delay
        sleep(delay)
    raise AssertionError("unreachable")
