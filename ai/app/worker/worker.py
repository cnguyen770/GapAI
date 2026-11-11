import json
import logging
import os
import socket
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

import redis
from sqlalchemy import delete, func, update
from sqlalchemy.orm import Session, sessionmaker

from app.chunking import chunk_text
from app.db import Chunk, Extraction, ExtractionSkill, Posting
from app.embeddings import Embedder
from app.extract import ExtractionRun, extract
from app.llm import LLMProvider

STREAM = "postings:ingested"
CONSUMER_GROUP = "extractors"
DEAD_LETTER_STREAM = "postings:dead"
MAX_DELIVERIES = 3
STREAM_MAXLEN = 10000
MAX_ERROR_CHARS = 4000
BLOCK_MS = 5000
SOCKET_TIMEOUT_MARGIN_S = 5.0
SOCKET_CONNECT_TIMEOUT_S = 5.0

log = logging.getLogger("app.worker")


class Extractor(Protocol):
    def extract(self, text: str) -> ExtractionRun: ...


class LLMExtractor:
    def __init__(self, provider: LLMProvider, prompt_version: str):
        self.provider = provider
        self.prompt_version = prompt_version

    def extract(self, text: str) -> ExtractionRun:
        return extract(text, self.provider, self.prompt_version)


@dataclass
class MessageResult:
    posting_id: str | None
    outcome: str
    attempts: int | None = None
    extraction_ms: int | None = None
    embedding_ms: int | None = None
    skill_count: int | None = None
    chunk_count: int | None = None
    error: str | None = None


def default_consumer_name() -> str:
    return f"{socket.gethostname()}-{os.getpid()}"


def connect_redis(url: str, block_ms: int = BLOCK_MS) -> redis.Redis:
    return redis.Redis.from_url(
        url,
        decode_responses=True,
        socket_timeout=block_ms / 1000 + SOCKET_TIMEOUT_MARGIN_S,
        socket_connect_timeout=SOCKET_CONNECT_TIMEOUT_S,
    )


def _elapsed_ms(start: float) -> int:
    return round((time.perf_counter() - start) * 1000)


class Worker:
    def __init__(
        self,
        redis_client: redis.Redis,
        session_factory: sessionmaker,
        extractor: Extractor,
        embedder: Embedder,
        *,
        consumer: str | None = None,
        chunk_size: int = 800,
        chunk_overlap: int = 100,
        block_ms: int = BLOCK_MS,
        claim_interval_s: float = 60.0,
        claim_min_idle_ms: int = 300_000,
        max_deliveries: int = MAX_DELIVERIES,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.redis = redis_client
        self.sessions = session_factory
        self.extractor = extractor
        self.embedder = embedder
        self.consumer = consumer or default_consumer_name()
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self.block_ms = block_ms
        self.claim_interval_s = claim_interval_s
        self.claim_min_idle_ms = claim_min_idle_ms
        self.max_deliveries = max_deliveries
        self.clock = clock
        self.stopping = False
        self._last_claim: float | None = None

    def stop(self, *_: object) -> None:
        if not self.stopping:
            log.info("stop requested; finishing current message")
        self.stopping = True

    def ensure_group(self) -> None:
        try:
            self.redis.xgroup_create(STREAM, CONSUMER_GROUP, id="0", mkstream=True)
        except redis.ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    def run(self) -> None:
        self.ensure_group()
        log.info("worker %s consuming %s as group %s", self.consumer, STREAM, CONSUMER_GROUP)
        while not self.stopping:
            try:
                if self._last_claim is None or (
                    self.clock() - self._last_claim >= self.claim_interval_s
                ):
                    self._last_claim = self.clock()
                    self.reclaim()
                if not self.stopping:
                    self.poll_once()
            except (redis.RedisError, OSError) as exc:
                log.error("worker loop error: %s", exc)
                time.sleep(1)
        log.info("worker %s stopped", self.consumer)

    def poll_once(self) -> list[MessageResult]:
        response = self.redis.xreadgroup(
            CONSUMER_GROUP, self.consumer, {STREAM: ">"}, count=1, block=self.block_ms
        )
        if not response:
            return []
        results = []
        for _, messages in response:
            for message_id, fields in messages:
                results.append(self.handle(message_id, fields, deliveries=1))
        return results

    def reclaim(self) -> list[MessageResult]:
        results = []
        start = "0-0"
        while not self.stopping:
            reply = self.redis.xautoclaim(
                STREAM,
                CONSUMER_GROUP,
                self.consumer,
                min_idle_time=self.claim_min_idle_ms,
                start_id=start,
                count=10,
            )
            start, messages = reply[0], reply[1]
            for message_id, fields in messages:
                if self.stopping:
                    break
                results.append(self.handle(message_id, fields, self._deliveries(message_id)))
            if start in ("0-0", b"0-0"):
                break
        return results

    def _deliveries(self, message_id: str) -> int:
        pending = self.redis.xpending_range(
            STREAM, CONSUMER_GROUP, min=message_id, max=message_id, count=1
        )
        return int(pending[0]["times_delivered"]) if pending else 1

    def _ack(self, message_id: str) -> None:
        self.redis.xack(STREAM, CONSUMER_GROUP, message_id)

    def handle(self, message_id: str, fields: dict | None, deliveries: int) -> MessageResult:
        try:
            result = self._handle(message_id, fields or {}, deliveries)
        except Exception as exc:
            log.exception("unexpected error handling message %s", message_id)
            result = MessageResult(
                (fields or {}).get("posting_id"), "error", error=f"{type(exc).__name__}: {exc}"
            )
        self._log(result, message_id, deliveries)
        return result

    def _handle(self, message_id: str, fields: dict, deliveries: int) -> MessageResult:
        raw_id = fields.get("posting_id")
        try:
            posting_id = uuid.UUID(str(raw_id))
        except ValueError:
            self._ack(message_id)
            return MessageResult(raw_id, "invalid_message")

        with self.sessions() as session:
            posting = session.get(Posting, posting_id)
            if posting is None:
                self._ack(message_id)
                return MessageResult(str(posting_id), "skipped_missing")
            if posting.status == "done":
                self._ack(message_id)
                return MessageResult(str(posting_id), "skipped_done", posting.attempts)
            if deliveries > self.max_deliveries:
                error = posting.error or f"exceeded {self.max_deliveries} deliveries"
                self._dead_letter(message_id, posting_id, error)
                return MessageResult(
                    str(posting_id), "dead_lettered", posting.attempts, error=error
                )

            posting.status = "processing"
            posting.attempts += 1
            posting.updated_at = func.now()
            session.commit()
            attempts = posting.attempts
            clean_text = posting.clean_text

        result = MessageResult(str(posting_id), "done", attempts)
        try:
            start = time.perf_counter()
            run = self.extractor.extract(clean_text)
            result.extraction_ms = _elapsed_ms(start)

            chunks = chunk_text(clean_text, self.chunk_size, self.chunk_overlap)
            start = time.perf_counter()
            vectors = self.embedder.embed_documents([c.text for c in chunks]) if chunks else []
            result.embedding_ms = _elapsed_ms(start)

            with self.sessions() as session, session.begin():
                skill_count = self._replace_rows(session, posting_id, run, chunks, vectors)
            result.skill_count = skill_count
            result.chunk_count = len(chunks)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"[:MAX_ERROR_CHARS]
            log.warning(
                "posting %s failed on delivery %d: %s",
                posting_id,
                deliveries,
                error,
                exc_info=True,
            )
            result.error = error
            if deliveries >= self.max_deliveries:
                self._dead_letter(message_id, posting_id, error)
                result.outcome = "dead_lettered"
            else:
                self._record_failure(posting_id, error)
                result.outcome = "failed_will_retry"
            return result

        self._ack(message_id)
        return result

    def _replace_rows(
        self, session: Session, posting_id, run: ExtractionRun, chunks, vectors
    ) -> int:
        session.execute(delete(Extraction).where(Extraction.posting_id == posting_id))
        session.execute(delete(Chunk).where(Chunk.posting_id == posting_id))

        data = run.extraction
        skills = [
            ExtractionSkill(name=s.name, requirement="required", evidence=s.evidence)
            for s in data.required_skills
        ] + [
            ExtractionSkill(name=s.name, requirement="preferred", evidence=s.evidence)
            for s in data.preferred_skills
        ]
        session.add(
            Extraction(
                posting_id=posting_id,
                provider=run.provider,
                model=run.model,
                prompt_version=run.prompt_version,
                min_years_experience=data.min_years_experience,
                degree=data.degree,
                clearance=data.clearance,
                role_type=data.role_type,
                skills=skills,
            )
        )
        session.add_all(
            Chunk(
                posting_id=posting_id,
                chunk_index=chunk.index,
                text=chunk.text,
                char_start=chunk.char_start,
                char_end=chunk.char_end,
                embedding=vector,
                embedding_model=self.embedder.model,
                chunk_size=self.chunk_size,
                chunk_overlap=self.chunk_overlap,
            )
            for chunk, vector in zip(chunks, vectors, strict=True)
        )
        session.execute(
            update(Posting)
            .where(Posting.id == posting_id)
            .values(status="done", error=None, updated_at=func.now())
        )
        return len(skills)

    def _record_failure(self, posting_id: uuid.UUID, error: str) -> None:
        with self.sessions() as session, session.begin():
            session.execute(
                update(Posting)
                .where(Posting.id == posting_id)
                .values(status="queued", error=error, updated_at=func.now())
            )

    def _dead_letter(self, message_id: str, posting_id: uuid.UUID, error: str) -> None:
        with self.sessions() as session, session.begin():
            session.execute(
                update(Posting)
                .where(Posting.id == posting_id)
                .values(status="failed", error=error, updated_at=func.now())
            )
        self.redis.xadd(
            DEAD_LETTER_STREAM,
            {"posting_id": str(posting_id), "error": error},
            maxlen=STREAM_MAXLEN,
            approximate=True,
        )
        self._ack(message_id)

    def _log(self, result: MessageResult, message_id: str, deliveries: int) -> None:
        record = {
            "event": "posting_processed",
            "posting_id": result.posting_id,
            "outcome": result.outcome,
            "attempts": result.attempts,
            "deliveries": deliveries,
            "extraction_ms": result.extraction_ms,
            "embedding_ms": result.embedding_ms,
            "skill_count": result.skill_count,
            "chunk_count": result.chunk_count,
            "message_id": message_id,
        }
        if result.error:
            record["error"] = result.error[:300]
        level = logging.INFO if result.error is None else logging.WARNING
        log.log(level, json.dumps(record))
