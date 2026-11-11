"""Ollama provider (native /api/chat endpoint, runs on the host)."""

import time

import httpx

from app.llm.base import LLMError, LLMResponse, ProviderStats, post_json


class OllamaProvider:
    name = "ollama"

    def __init__(self, base_url: str, model: str, timeout: float = 300.0):
        self.model = model
        self.stats = ProviderStats()
        self._client = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout)

    def complete_json(self, system_prompt: str, user_prompt: str, json_schema: dict) -> LLMResponse:
        return self._chat(system_prompt, user_prompt, json_schema)

    def chat(self, system_prompt: str, user_prompt: str) -> LLMResponse:
        return self._chat(system_prompt, user_prompt, None)

    def _chat(self, system_prompt: str, user_prompt: str, json_schema: dict | None) -> LLMResponse:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": False,
            "options": {"temperature": 0},
        }
        if json_schema is not None:
            payload["format"] = json_schema
        start = time.perf_counter()
        self.stats.attempts += 1
        response, elapsed = post_json(self._client, "/api/chat", payload, stats=self.stats)
        wall_ms = int((time.perf_counter() - start) * 1000)

        if response.status_code != 200:
            raise LLMError(f"Ollama returned HTTP {response.status_code}: {response.text[:500]}")

        body = response.json()
        return LLMResponse(
            text=body["message"].get("content") or "",
            provider=self.name,
            model=body.get("model", self.model),
            latency_ms=int(elapsed * 1000),
            input_tokens=body.get("prompt_eval_count"),
            output_tokens=body.get("eval_count"),
            wall_ms=wall_ms,
        )
