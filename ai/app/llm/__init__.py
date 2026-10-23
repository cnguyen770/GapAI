"""LLM providers behind a single interface."""

from app.config import Settings
from app.llm.base import (
    LLMError,
    LLMProvider,
    LLMResponse,
    ProviderStats,
    SchemaValidationError,
)

PROVIDERS = ("groq", "ollama")


def get_provider(name: str, settings: Settings) -> LLMProvider:
    if name == "groq":
        from app.llm.groq import GroqProvider
        from app.schemas import salvage_extraction

        return GroqProvider(settings.groq_api_key, settings.groq_model, salvage=salvage_extraction)
    if name == "ollama":
        from app.llm.ollama import OllamaProvider

        return OllamaProvider(settings.ollama_base_url, settings.ollama_model)
    raise ValueError(f"unknown provider {name!r}; expected one of {PROVIDERS}")


__all__ = [
    "PROVIDERS",
    "LLMError",
    "LLMProvider",
    "LLMResponse",
    "ProviderStats",
    "SchemaValidationError",
    "get_provider",
]
