"""Provider interface shared by every LLM backend."""

import time
from dataclasses import dataclass
from typing import Protocol

import httpx

MAX_RATE_LIMIT_RETRIES = 3


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    latency_ms: int
    input_tokens: int | None = None
    output_tokens: int | None = None


class LLMProvider(Protocol):
    name: str
    model: str

    def complete_json(self, system_prompt: str, user_prompt: str, json_schema: dict) -> LLMResponse:
        """Return the model's raw text for a schema-constrained JSON request."""
        ...


class LLMError(RuntimeError):
    """Raised when a provider request fails."""


def _retry_delay(response: httpx.Response, attempt: int) -> float:
    retry_after = response.headers.get("retry-after")
    if retry_after is not None:
        try:
            return max(float(retry_after), 0.0)
        except ValueError:
            pass
    return float(2**attempt)  # 1s, 2s, 4s


def post_json(
    client: httpx.Client,
    url: str,
    payload: dict,
    *,
    sleep=time.sleep,
) -> httpx.Response:
    """POST, retrying HTTP 429 up to MAX_RATE_LIMIT_RETRIES times.

    Returns the final response (which may still be an error); callers decide how
    to handle non-2xx statuses.
    """
    for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
        try:
            response = client.post(url, json=payload)
        except httpx.HTTPError as exc:
            raise LLMError(f"request to {url} failed: {exc}") from exc
        if response.status_code != 429 or attempt == MAX_RATE_LIMIT_RETRIES:
            return response
        sleep(_retry_delay(response, attempt))
    raise AssertionError("unreachable")
