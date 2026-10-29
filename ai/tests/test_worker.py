import hashlib
import uuid

import fakeredis
import pytest
from sqlalchemy import func, select

from app.chunking import chunk_text
from app.db import Chunk, Extraction, ExtractionSkill, Posting
from app.extract import ExtractionRun
from app.schemas import PostingExtraction, Skill
from app.worker import CONSUMER_GROUP, DEAD_LETTER_STREAM, STREAM, Worker
from app.worker.enqueue import enqueue

POSTING_TEXT = "\n".join(
    f"Requirement {i}: build Python services on PostgreSQL and Redis at scale." for i in range(30)
)


class FakeExtractor:
    def __init__(self, error: Exception | None = None):
        self.error = error
        self.calls = 0

    def extract(self, text: str) -> ExtractionRun:
        self.calls += 1
        if self.error:
            raise self.error
        extraction = PostingExtraction(
            required_skills=[
                Skill(name="Python", evidence="Python services"),
                Skill(name="PostgreSQL", evidence="PostgreSQL"),
            ],
            preferred_skills=[Skill(name="Redis", evidence="Redis")],
            min_years_experience=3,
            degree="bachelors",
            clearance="none",
            role_type="backend",
        )
        return ExtractionRun(
            extraction=extraction,
            provider="fake",
            model="fake-model",
            prompt_version="v2",
            latency_ms=1,
            wall_ms=1,
            input_tokens=None,
            output_tokens=None,
            retries=0,
            raw_extraction=extraction,
            raw_text="{}",
        )


class FakeEmbedder:
    model = "fake-embed"

    def embed_documents(self, texts):
        return [[0.1 + i / 1000] * 768 for i in range(len(texts))]

    def embed_query(self, text):
        return [0.1] * 768


@pytest.fixture
def redis_client():
    return fakeredis.FakeRedis(decode_responses=True)


def make_worker(redis_client, sessions, extractor=None):
    worker = Worker(
        redis_client,
        sessions,
        extractor or FakeExtractor(),
        FakeEmbedder(),
        consumer="test-consumer",
        chunk_size=800,
        chunk_overlap=100,
        block_ms=10,
        claim_min_idle_ms=0,
    )
    worker.ensure_group()
    return worker


def add_posting(sessions, text=POSTING_TEXT) -> uuid.UUID:
    posting_id = uuid.uuid4()
    with sessions() as session, session.begin():
        session.add(
            Posting(
                id=posting_id,
                clean_text=text,
                content_hash=hashlib.sha256(text.lower().encode()).hexdigest(),
                status="queued",
            )
        )
    return posting_id


def publish(redis_client, posting_id) -> str:
    return redis_client.xadd(STREAM, {"posting_id": str(posting_id), "enqueued_at": "now"})


def pending_count(redis_client) -> int:
    return redis_client.xpending(STREAM, CONSUMER_GROUP)["pending"]


def counts(sessions, posting_id):
    with sessions() as session:
        extractions = session.scalar(
            select(func.count()).select_from(Extraction).where(Extraction.posting_id == posting_id)
        )
        skills = session.scalar(
            select(func.count())
            .select_from(ExtractionSkill)
            .join(Extraction)
            .where(Extraction.posting_id == posting_id)
        )
        chunks = session.scalar(
            select(func.count()).select_from(Chunk).where(Chunk.posting_id == posting_id)
        )
    return extractions, skills, chunks


def get_posting(sessions, posting_id) -> Posting:
    with sessions() as session:
        return session.get(Posting, posting_id)


def test_happy_path_writes_rows_and_marks_done(db_sessions, redis_client):
    worker = make_worker(redis_client, db_sessions)
    posting_id = add_posting(db_sessions)
    publish(redis_client, posting_id)

    [result] = worker.poll_once()

    expected_chunks = len(chunk_text(POSTING_TEXT, 800, 100))
    assert result.outcome == "done"
    assert (result.skill_count, result.chunk_count) == (3, expected_chunks)
    assert counts(db_sessions, posting_id) == (1, 3, expected_chunks)
    posting = get_posting(db_sessions, posting_id)
    assert (posting.status, posting.attempts, posting.error) == ("done", 1, None)
    assert pending_count(redis_client) == 0
    with db_sessions() as session:
        extraction = session.scalars(select(Extraction)).one()
        assert (extraction.provider, extraction.model, extraction.prompt_version) == (
            "fake",
            "fake-model",
            "v2",
        )
        requirements = {s.name: s.requirement for s in session.scalars(select(ExtractionSkill))}
        assert requirements == {
            "Python": "required",
            "PostgreSQL": "required",
            "Redis": "preferred",
        }
        chunk = session.scalars(select(Chunk).order_by(Chunk.chunk_index)).first()
        assert POSTING_TEXT[chunk.char_start : chunk.char_end] == chunk.text
        assert len(chunk.embedding) == 768
        assert chunk.embedding_model == "fake-embed"


def test_processing_twice_leaves_one_set_of_rows(db_sessions, redis_client):
    worker = make_worker(redis_client, db_sessions)
    posting_id = add_posting(db_sessions)
    publish(redis_client, posting_id)
    worker.poll_once()
    first = counts(db_sessions, posting_id)

    assert enqueue("done", redis_client, db_sessions) == 1
    assert get_posting(db_sessions, posting_id).status == "queued"
    [result] = worker.poll_once()

    assert result.outcome == "done"
    assert counts(db_sessions, posting_id) == first
    assert get_posting(db_sessions, posting_id).attempts == 2


def test_already_done_posting_is_acked_and_skipped(db_sessions, redis_client):
    extractor = FakeExtractor()
    worker = make_worker(redis_client, db_sessions, extractor)
    posting_id = add_posting(db_sessions)
    publish(redis_client, posting_id)
    worker.poll_once()
    publish(redis_client, posting_id)

    [result] = worker.poll_once()

    assert result.outcome == "skipped_done"
    assert extractor.calls == 1
    assert pending_count(redis_client) == 0


def test_failing_extractor_leaves_message_unacked(db_sessions, redis_client):
    worker = make_worker(redis_client, db_sessions, FakeExtractor(RuntimeError("groq is down")))
    posting_id = add_posting(db_sessions)
    publish(redis_client, posting_id)

    [result] = worker.poll_once()

    assert result.outcome == "failed_will_retry"
    assert pending_count(redis_client) == 1
    posting = get_posting(db_sessions, posting_id)
    assert posting.status == "queued"
    assert posting.attempts == 1
    assert "groq is down" in posting.error
    assert counts(db_sessions, posting_id) == (0, 0, 0)


def test_third_delivery_marks_failed_and_dead_letters(db_sessions, redis_client):
    worker = make_worker(redis_client, db_sessions, FakeExtractor(RuntimeError("bad output")))
    posting_id = add_posting(db_sessions)
    publish(redis_client, posting_id)

    outcomes = [r.outcome for r in worker.poll_once()]
    outcomes += [r.outcome for r in worker.reclaim()]
    outcomes += [r.outcome for r in worker.reclaim()]

    assert outcomes == ["failed_will_retry", "failed_will_retry", "dead_lettered"]
    posting = get_posting(db_sessions, posting_id)
    assert (posting.status, posting.attempts) == ("failed", 3)
    assert "bad output" in posting.error
    [(_, fields)] = redis_client.xrange(DEAD_LETTER_STREAM)
    assert fields["posting_id"] == str(posting_id)
    assert "bad output" in fields["error"]
    assert pending_count(redis_client) == 0
    assert worker.reclaim() == []


def test_missing_posting_is_acked_and_skipped(db_sessions, redis_client):
    extractor = FakeExtractor()
    worker = make_worker(redis_client, db_sessions, extractor)
    publish(redis_client, uuid.uuid4())

    [result] = worker.poll_once()

    assert result.outcome == "skipped_missing"
    assert extractor.calls == 0
    assert pending_count(redis_client) == 0


def test_stop_ends_run_loop(db_sessions, redis_client):
    worker = make_worker(redis_client, db_sessions)
    posting_id = add_posting(db_sessions)
    publish(redis_client, posting_id)
    original = worker.poll_once

    def poll_then_stop():
        results = original()
        worker.stop()
        return results

    worker.poll_once = poll_then_stop
    worker.run()

    assert get_posting(db_sessions, posting_id).status == "done"


def test_models_match_migrations(test_database_url):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from sqlalchemy import create_engine

    from app.db import Base

    engine = create_engine(test_database_url)
    with engine.connect() as connection:
        assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []
    engine.dispose()
