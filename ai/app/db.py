import uuid
from datetime import datetime
from functools import lru_cache

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CHAR,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    Uuid,
    create_engine,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

EMBEDDING_DIM = 768
POSTING_STATUSES = ("pending", "queued", "processing", "done", "failed")


class Base(DeclarativeBase):
    pass


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, primary_key=True, server_default=text("gen_random_uuid()"))


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Posting(Base):
    __tablename__ = "postings"
    __table_args__ = (
        UniqueConstraint("content_hash", name="uq_postings_content_hash"),
        UniqueConstraint("external_id", name="uq_postings_external_id"),
        CheckConstraint(
            "status IN ('pending', 'queued', 'processing', 'done', 'failed')",
            name="ck_postings_status",
        ),
        Index("ix_postings_status", "status"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    source_url: Mapped[str | None] = mapped_column(Text)
    raw_html: Mapped[str | None] = mapped_column(Text)
    clean_text: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="pending")
    error: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    company: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    external_id: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Extraction(Base):
    __tablename__ = "extractions"
    __table_args__ = (UniqueConstraint("posting_id", name="uq_extractions_posting_id"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    posting_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("postings.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    prompt_version: Mapped[str] = mapped_column(Text, nullable=False)
    min_years_experience: Mapped[int | None] = mapped_column(Integer)
    degree: Mapped[str] = mapped_column(Text, nullable=False)
    clearance: Mapped[str] = mapped_column(Text, nullable=False)
    role_type: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = _created_at()

    skills: Mapped[list["ExtractionSkill"]] = relationship(
        back_populates="extraction", cascade="all, delete-orphan", passive_deletes=True
    )


class ExtractionSkill(Base):
    __tablename__ = "extraction_skills"
    __table_args__ = (
        CheckConstraint(
            "requirement IN ('required', 'preferred')",
            name="ck_extraction_skills_requirement",
        ),
        Index("ix_extraction_skills_name", "name"),
        Index("ix_extraction_skills_extraction_id", "extraction_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    extraction_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("extractions.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    requirement: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[str] = mapped_column(Text, nullable=False)

    extraction: Mapped[Extraction] = relationship(back_populates="skills")


class Chunk(Base):
    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint("posting_id", "chunk_index", name="uq_chunks_posting_id_chunk_index"),
        Index(
            "ix_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_chunks_text_search", "text_search", postgresql_using="gin"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    posting_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("postings.id", ondelete="CASCADE"), nullable=False
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM), nullable=False)
    embedding_model: Mapped[str] = mapped_column(Text, nullable=False)
    chunk_size: Mapped[int | None] = mapped_column(Integer)
    chunk_overlap: Mapped[int | None] = mapped_column(Integer)
    text_search: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', text)", persisted=True), nullable=False
    )
    created_at: Mapped[datetime] = _created_at()


def make_session_factory(database_url: str) -> sessionmaker:
    if not database_url:
        raise RuntimeError("DATABASE_URL is not set (add it to the repo root .env)")
    engine = create_engine(database_url, pool_pre_ping=True)
    return sessionmaker(engine, expire_on_commit=False)


@lru_cache
def get_session_factory() -> sessionmaker:
    from app.config import get_settings

    return make_session_factory(get_settings().database_url)
