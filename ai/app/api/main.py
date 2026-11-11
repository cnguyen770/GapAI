from functools import lru_cache
from typing import Annotated

import redis
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from app.ask import Asker
from app.config import get_settings
from app.db import EMBEDDING_DIM, get_session_factory
from app.embeddings import Embedder, EmbeddingError, OllamaEmbedder
from app.llm import LLMError, LLMProvider, get_provider
from app.retrieval import Mode, Retriever, SearchFilters

DEFAULT_MODE: Mode = "hybrid"

app = FastAPI(title="GapAI")


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1)
    k: int = Field(default=5, ge=1, le=50)
    mode: Mode = DEFAULT_MODE
    filters: SearchFilters | None = None


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1)
    k: int = Field(default=5, ge=1, le=20)
    mode: Mode = DEFAULT_MODE
    filters: SearchFilters | None = None


@lru_cache
def get_embedder() -> Embedder:
    settings = get_settings()
    return OllamaEmbedder(
        settings.ollama_base_url, settings.embedding_model, batch_size=settings.embedding_batch_size
    )


@lru_cache
def get_redis() -> redis.Redis:
    return redis.Redis.from_url(
        get_settings().redis_url, socket_timeout=5, socket_connect_timeout=5
    )


@lru_cache
def get_llm() -> LLMProvider:
    settings = get_settings()
    return get_provider(settings.ask_provider, settings)


def get_sessions() -> sessionmaker:
    return get_session_factory()


Sessions = Annotated[sessionmaker, Depends(get_sessions)]
EmbedderDep = Annotated[Embedder, Depends(get_embedder)]
RedisDep = Annotated[redis.Redis, Depends(get_redis)]
LLMDep = Annotated[LLMProvider, Depends(get_llm)]


def get_retriever(sessions: Sessions, embedder: EmbedderDep) -> Retriever:
    return Retriever(sessions, embedder)


RetrieverDep = Annotated[Retriever, Depends(get_retriever)]


def get_asker(retriever: RetrieverDep, llm: LLMDep) -> Asker:
    return Asker(retriever, llm, get_settings().ask_prompt_version)


AskerDep = Annotated[Asker, Depends(get_asker)]
HEALTH_ERRORS = (SQLAlchemyError, redis.RedisError, EmbeddingError, OSError)


@app.exception_handler(EmbeddingError)
async def embedding_error(request: Request, exc: EmbeddingError) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": f"embedder unavailable: {exc}"})


@app.exception_handler(LLMError)
async def llm_error(request: Request, exc: LLMError) -> JSONResponse:
    return JSONResponse(status_code=502, content={"detail": f"LLM provider error: {exc}"})


def _check(fn) -> dict:
    try:
        fn()
    except HEALTH_ERRORS as exc:
        return {"status": "unhealthy", "error": f"{type(exc).__name__}: {exc}"}
    return {"status": "healthy", "error": None}


@app.get("/health")
def health(sessions: Sessions, redis_client: RedisDep, embedder: EmbedderDep) -> JSONResponse:
    def postgres() -> None:
        with sessions() as session:
            session.execute(text("SELECT 1"))

    def embed() -> None:
        if len(embedder.embed_query("health check")) != EMBEDDING_DIM:
            raise EmbeddingError("unexpected embedding dimension")

    checks = {
        "postgres": _check(postgres),
        "redis": _check(redis_client.ping),
        "embedder": _check(embed),
    }
    healthy = all(c["status"] == "healthy" for c in checks.values())
    return JSONResponse(
        status_code=200 if healthy else 503,
        content={"status": "healthy" if healthy else "unhealthy", "checks": checks},
    )


@app.post("/search")
def search(request: SearchRequest, retriever: RetrieverDep) -> dict:
    results = retriever.search(request.query, request.k, request.mode, request.filters)
    return {
        "query": request.query,
        "mode": request.mode,
        "k": request.k,
        "results": [r.to_dict() for r in results],
    }


@app.post("/ask")
def ask(request: AskRequest, asker: AskerDep) -> dict:
    return asker.ask(request.question, request.k, request.mode, request.filters).to_dict()
