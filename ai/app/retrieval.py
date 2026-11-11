import uuid
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Select, exists, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.db import Chunk, Extraction, ExtractionSkill, Posting
from app.embeddings import Embedder
from app.skills import normalize_skill_name

Mode = Literal["vector", "hybrid"]
MODES: tuple[Mode, ...] = ("vector", "hybrid")
CANDIDATES_PER_RANKER = 50
RRF_K = 60
FULLTEXT_STOPWORDS = (
    "posting",
    "postings",
    "job",
    "jobs",
    "role",
    "roles",
    "position",
    "mention",
    "mentions",
    "require",
    "requires",
    "required",
    "experience",
    "which",
    "work",
    "works",
    "company",
    "candidate",
)


class SearchFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role_type: str | None = None
    company: str | None = None
    skill: str | None = None
    external_only: bool = False


@dataclass
class SearchResult:
    chunk_id: uuid.UUID
    posting_id: uuid.UUID
    external_id: str | None
    company: str | None
    title: str | None
    text: str
    char_start: int
    char_end: int
    score: float

    def to_dict(self) -> dict:
        data = asdict(self)
        data["chunk_id"] = str(self.chunk_id)
        data["posting_id"] = str(self.posting_id)
        return data


def _columns() -> tuple:
    return (
        Chunk.id,
        Chunk.posting_id,
        Posting.external_id,
        Posting.company,
        Posting.title,
        Chunk.text,
        Chunk.char_start,
        Chunk.char_end,
    )


def apply_filters(stmt: Select, filters: SearchFilters | None) -> Select:
    if filters is None:
        return stmt
    if filters.role_type:
        stmt = stmt.where(
            exists().where(
                Extraction.posting_id == Chunk.posting_id,
                Extraction.role_type == filters.role_type,
            )
        )
    if filters.company:
        stmt = stmt.where(func.lower(Posting.company) == filters.company.strip().lower())
    if filters.skill:
        stmt = stmt.where(
            exists().where(
                Extraction.posting_id == Chunk.posting_id,
                ExtractionSkill.extraction_id == Extraction.id,
                func.lower(ExtractionSkill.name) == normalize_skill_name(filters.skill).lower(),
            )
        )
    if filters.external_only:
        stmt = stmt.where(Posting.external_id.is_not(None))
    return stmt


def vector_statement(
    query_vector: Sequence[float], limit: int, filters: SearchFilters | None = None
) -> Select:
    distance = Chunk.embedding.cosine_distance(query_vector)
    stmt = (
        select(*_columns(), (1 - distance).label("score"))
        .join(Posting, Posting.id == Chunk.posting_id)
        .order_by(distance, Chunk.id)
        .limit(limit)
    )
    return apply_filters(stmt, filters)


@dataclass
class SearchInfo:
    tsquery: str | None = None
    fulltext_candidates: int | None = None


def _quote_lexeme(lexeme: str) -> str:
    return "'" + lexeme.replace("\\", "\\\\").replace("'", "''") + "'"


def or_tsquery(lexemes: Sequence[str], stop_lexemes: Sequence[str] = ()) -> str | None:
    stop = set(stop_lexemes)
    kept = [lex for lex in dict.fromkeys(lexemes) if lex and lex not in stop]
    if not kept:
        return None
    return " | ".join(_quote_lexeme(lex) for lex in kept)


def lexemes(session: Session, text_: str) -> list[str]:
    return list(session.scalar(select(func.tsvector_to_array(func.to_tsvector("english", text_)))))


def fulltext_statement(
    tsquery_text: str, limit: int, filters: SearchFilters | None = None
) -> Select:
    tsquery = func.to_tsquery("simple", tsquery_text)
    rank = func.ts_rank_cd(Chunk.text_search, tsquery)
    stmt = (
        select(*_columns(), rank.label("score"))
        .join(Posting, Posting.id == Chunk.posting_id)
        .where(Chunk.text_search.op("@@")(tsquery))
        .order_by(rank.desc(), Chunk.id)
        .limit(limit)
    )
    return apply_filters(stmt, filters)


def reciprocal_rank_fusion(
    rankings: Sequence[Sequence[uuid.UUID]], k: int = RRF_K
) -> list[tuple[uuid.UUID, float]]:
    scores: dict[uuid.UUID, float] = {}
    best_rank: dict[uuid.UUID, int] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
            best_rank[item] = min(best_rank.get(item, rank), rank)
    return sorted(scores.items(), key=lambda kv: (-kv[1], best_rank[kv[0]], str(kv[0])))


def _row_to_result(row, score: float | None = None) -> SearchResult:
    return SearchResult(
        chunk_id=row.id,
        posting_id=row.posting_id,
        external_id=row.external_id,
        company=row.company,
        title=row.title,
        text=row.text,
        char_start=row.char_start,
        char_end=row.char_end,
        score=float(row.score if score is None else score),
    )


class Retriever:
    def __init__(self, session_factory: sessionmaker, embedder: Embedder):
        self.sessions = session_factory
        self.embedder = embedder
        self._stop_lexemes: list[str] | None = None

    def stop_lexemes(self, session: Session) -> list[str]:
        if self._stop_lexemes is None:
            self._stop_lexemes = lexemes(session, " ".join(FULLTEXT_STOPWORDS))
        return self._stop_lexemes

    def fulltext_query(self, session: Session, query: str) -> str | None:
        return or_tsquery(lexemes(session, query), self.stop_lexemes(session))

    def search(
        self,
        query: str,
        k: int = 5,
        mode: Mode = "vector",
        filters: SearchFilters | None = None,
    ) -> list[SearchResult]:
        return self.search_with_info(query, k, mode, filters)[0]

    def search_with_info(
        self,
        query: str,
        k: int = 5,
        mode: Mode = "vector",
        filters: SearchFilters | None = None,
    ) -> tuple[list[SearchResult], SearchInfo]:
        if mode not in MODES:
            raise ValueError(f"unknown mode {mode!r}; expected one of {MODES}")
        query_vector = self.embedder.embed_query(query)
        with self.sessions() as session:
            if mode == "vector":
                rows = session.execute(vector_statement(query_vector, k, filters)).all()
                return [_row_to_result(row) for row in rows], SearchInfo()

            vector_rows = session.execute(
                vector_statement(query_vector, CANDIDATES_PER_RANKER, filters)
            ).all()
            tsquery_text = self.fulltext_query(session, query)
            text_rows = (
                session.execute(
                    fulltext_statement(tsquery_text, CANDIDATES_PER_RANKER, filters)
                ).all()
                if tsquery_text
                else []
            )
        info = SearchInfo(tsquery_text, len(text_rows))

        by_id = {row.id: row for row in [*vector_rows, *text_rows]}
        fused = reciprocal_rank_fusion(
            [[row.id for row in vector_rows], [row.id for row in text_rows]]
        )
        return [_row_to_result(by_id[chunk_id], score) for chunk_id, score in fused[:k]], info
