"""Groq provider (OpenAI-compatible chat completions API)."""

import time

import httpx

from app.llm.base import LLMError, LLMResponse, post_json

GROQ_BASE_URL = "https://api.groq.com/openai/v1"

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


class GroqProvider:
    name = "groq"

    def __init__(self, api_key: str, model: str, timeout: float = 60.0):
        if not api_key:
            raise LLMError("GROQ_API_KEY is not set (add it to the repo root .env)")
        self.model = model
        self._client = httpx.Client(
            base_url=GROQ_BASE_URL,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
        )

    def _payload(self, system_prompt: str, user_prompt: str, response_format: dict) -> dict:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0,
            "response_format": response_format,
        }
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
        start = time.perf_counter()
        response = post_json(
            self._client,
            "/chat/completions",
            self._payload(system_prompt, user_prompt, strict_format),
        )
        if _rejects_json_schema(response):
            response = post_json(
                self._client,
                "/chat/completions",
                self._payload(system_prompt, user_prompt, {"type": "json_object"}),
            )
        latency_ms = int((time.perf_counter() - start) * 1000)

        if response.status_code != 200:
            raise LLMError(f"Groq returned HTTP {response.status_code}: {response.text[:500]}")

        body = response.json()
        usage = body.get("usage") or {}
        return LLMResponse(
            text=body["choices"][0]["message"].get("content") or "",
            provider=self.name,
            model=body.get("model", self.model),
            latency_ms=latency_ms,
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
        )
