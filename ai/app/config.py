"""Settings loaded from the repo root .env (and the process environment)."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

from app.prompts import ASK_PROMPT_VERSION, PROMPT_VERSION

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-20b"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:7b"
    database_url: str = ""
    redis_url: str = "redis://localhost:6380/0"
    worker_provider: str = "groq"
    worker_prompt_version: str = PROMPT_VERSION
    embedding_model: str = "nomic-embed-text"
    embedding_batch_size: int = 32
    chunk_size: int = 400
    chunk_overlap: int = 100
    ask_provider: str = "groq"
    ask_prompt_version: str = ASK_PROMPT_VERSION


@lru_cache
def get_settings() -> Settings:
    return Settings()
