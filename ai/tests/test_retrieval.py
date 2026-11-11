import hashlib
import uuid

import pytest
from sqlalchemy.dialects import postgresql

from app.db import Chunk, Extraction, ExtractionSkill, Posting
from app.retrieval import (
    Retriever,
    SearchFilters,
    fulltext_statement,
    or_tsquery,
    reciprocal_rank_fusion,
    vector_statement,
)

A, B, C, D = (uuid.UUID(int=i) for i in range(1, 5))


def compile_sql(stmt) -> str:
    return str(stmt.compile(dialect=postgresql.dialect()))


def test_rrf_rewards_items_ranked_by_both_lists():
    fused = reciprocal_rank_fusion([[A, B, C], [C, D, A]], k=60)

    assert [item for item, _ in fused] == [A, C, B, D]
    scores = dict(fused)
    assert scores[A] == pytest.approx(1 / 61 + 1 / 63)
    assert scores[C] == pytest.approx(1 / 63 + 1 / 61)
    assert scores[B] == pytest.approx(1 / 62)


def test_rrf_breaks_ties_by_best_rank():
    fused = reciprocal_rank_fusion([[A, B], [B, A]], k=60)

    assert fused[0][1] == pytest.approx(fused[1][1])
    assert {fused[0][0], fused[1][0]} == {A, B}
    assert reciprocal_rank_fusion([[A], [], [C, B]])[0][0] in {A, C}


def test_rrf_single_list_keeps_order():
    assert [item for item, _ in reciprocal_rank_fusion([[D, C, B]])] == [D, C, B]


def test_no_filters_adds_no_where_clause():
    sql = compile_sql(vector_statement([0.1] * 768, 5))

    assert "WHERE" not in sql
    assert "ORDER BY chunks.embedding <=>" in sql
    assert "LIMIT" in sql


def test_filters_build_expected_sql():
    filters = SearchFilters(
        role_type="backend", company=" Acme ", skill="postgres", external_only=True
    )
    stmt = vector_statement([0.1] * 768, 5, filters)
    sql = compile_sql(stmt)
    params = stmt.compile(dialect=postgresql.dialect()).params

    assert (
        "EXISTS (SELECT * \nFROM extractions \nWHERE extractions.posting_id = chunks.posting_id"
        in sql
    )
    assert "extractions.role_type = %(role_type_1)s" in sql
    assert "lower(postings.company) = %(lower_1)s" in sql
    assert "extraction_skills.extraction_id = extractions.id" in sql
    assert "lower(extraction_skills.name) = %(lower_2)s" in sql
    assert "postings.external_id IS NOT NULL" in sql
    assert params["role_type_1"] == "backend"
    assert params["lower_1"] == "acme"
    assert params["lower_2"] == "postgresql"


def test_fulltext_statement_uses_simple_tsquery_of_lexemes():
    stmt = fulltext_statement("'spring' | 'boot'", 50, SearchFilters(company="Acme"))
    sql = compile_sql(stmt)
    params = stmt.compile(dialect=postgresql.dialect()).params

    assert "to_tsquery(%(to_tsquery_1)s::REGCONFIG" in sql
    assert "websearch_to_tsquery" not in sql
    assert params["to_tsquery_1"] == "simple"
    assert params["to_tsquery_2"] == "'spring' | 'boot'"
    assert "chunks.text_search @@ to_tsquery" in sql
    assert "ORDER BY ts_rank_cd" in sql
    assert "lower(postings.company)" in sql


def test_or_tsquery_drops_stop_lexemes_and_ors_the_rest():
    query = or_tsquery(["boot", "job", "mention", "spring"], ["job", "mention", "post"])

    assert query == "'boot' | 'spring'"


def test_or_tsquery_dedupes_and_keeps_order():
    assert or_tsquery(["ros", "2", "ros", "rosbag"]) == "'ros' | '2' | 'rosbag'"


def test_or_tsquery_quotes_special_characters():
    assert or_tsquery(["node.js", "ci/cd", "o'reilly", "a\\b"]) == (
        "'node.js' | 'ci/cd' | 'o''reilly' | 'a\\\\b'"
    )


@pytest.mark.parametrize("lexemes", [[], ["job", "post"], [""]])
def test_or_tsquery_returns_none_when_nothing_remains(lexemes):
    assert or_tsquery(lexemes, ["job", "post"]) is None


def unit(index: int) -> list[float]:
    vector = [0.01] * 768
    vector[index] = 1.0
    return vector


class QueryEmbedder:
    model = "fake-embed"

    def __init__(self, vectors: dict[str, list[float]]):
        self.vectors = vectors

    def embed_documents(self, texts):
        return [unit(0) for _ in texts]

    def embed_query(self, text):
        return self.vectors[text]


def add_posting(session, *, external_id, company, title, chunks, role_type, skills):
    posting_id = uuid.uuid4()
    body = "\n".join(text for text, _ in chunks)
    session.add(
        Posting(
            id=posting_id,
            clean_text=body,
            content_hash=hashlib.sha256(body.encode()).hexdigest(),
            status="done",
            company=company,
            title=title,
            external_id=external_id,
        )
    )
    session.flush()
    session.add(
        Extraction(
            posting_id=posting_id,
            provider="fake",
            model="fake",
            prompt_version="v2",
            degree="none",
            clearance="none",
            role_type=role_type,
            skills=[
                ExtractionSkill(name=name, requirement="required", evidence=name) for name in skills
            ],
        )
    )
    offset = 0
    for index, (text, vector) in enumerate(chunks):
        session.add(
            Chunk(
                posting_id=posting_id,
                chunk_index=index,
                text=text,
                char_start=offset,
                char_end=offset + len(text),
                embedding=vector,
                embedding_model="fake-embed",
                chunk_size=800,
                chunk_overlap=100,
            )
        )
        offset += len(text) + 1
    return posting_id


@pytest.fixture
def corpus(db_sessions):
    with db_sessions() as session, session.begin():
        add_posting(
            session,
            external_id="acme-backend",
            company="Acme",
            title="Backend Engineer",
            chunks=[("Build Python APIs on PostgreSQL.", unit(1))],
            role_type="backend",
            skills=["Python", "PostgreSQL"],
        )
        add_posting(
            session,
            external_id="robo-autonomy",
            company="Robo",
            title="Autonomy Engineer",
            chunks=[
                ("Process rosbag files from ROS 2 robots.", unit(2)),
                ("Write C++ for embedded targets.", unit(3)),
            ],
            role_type="embedded_systems",
            skills=["ROS", "C++"],
        )
        add_posting(
            session,
            external_id=None,
            company="Pasted",
            title="Python Developer",
            chunks=[("Python scripting for pasted posting.", unit(1))],
            role_type="backend",
            skills=["Python"],
        )
    embedder = QueryEmbedder(
        {
            "python apis": unit(1),
            "rosbag": unit(3),
            "Which postings mention rosbag or Kubernetes?": unit(3),
            "embedded c++": unit(3),
        }
    )
    return Retriever(db_sessions, embedder)


def test_vector_search_orders_by_cosine_distance(corpus):
    results = corpus.search("python apis", k=3, mode="vector")

    assert {r.company for r in results[:2]} == {"Acme", "Pasted"}
    assert results[2].company == "Robo"
    assert results[0].score == pytest.approx(1.0, abs=1e-6)
    assert results[0].score >= results[1].score >= results[2].score
    first = results[0]
    assert first.text and first.char_end > first.char_start
    assert first.title in {"Backend Engineer", "Python Developer"}


def test_external_only_filter(corpus):
    results = corpus.search(
        "python apis", k=5, mode="vector", filters=SearchFilters(external_only=True)
    )

    assert {r.external_id for r in results} == {"acme-backend", "robo-autonomy"}


def test_company_role_and_skill_filters(corpus):
    by_company = corpus.search("python apis", k=5, filters=SearchFilters(company="acme"))
    by_role = corpus.search("python apis", k=5, filters=SearchFilters(role_type="embedded_systems"))
    by_skill = corpus.search("python apis", k=5, filters=SearchFilters(skill="postgres"))
    none = corpus.search("python apis", k=5, filters=SearchFilters(skill="Rust"))

    assert {r.company for r in by_company} == {"Acme"}
    assert {r.external_id for r in by_role} == {"robo-autonomy"}
    assert {r.external_id for r in by_skill} == {"acme-backend"}
    assert none == []


def test_hybrid_promotes_keyword_matches(corpus):
    vector = corpus.search("rosbag", k=1, mode="vector")
    hybrid = corpus.search("rosbag", k=1, mode="hybrid")

    assert vector[0].text == "Write C++ for embedded targets."
    assert hybrid[0].text == "Process rosbag files from ROS 2 robots."
    assert 1 / 61 + 1 / 64 <= hybrid[0].score <= 1 / 61 + 1 / 62


def test_hybrid_respects_filters(corpus):
    results = corpus.search(
        "python apis", k=5, mode="hybrid", filters=SearchFilters(external_only=True)
    )

    assert all(r.external_id is not None for r in results)


def test_stoplist_and_question_lexemes_are_stemmed(corpus, db_sessions):
    with db_sessions() as session:
        stop = corpus.stop_lexemes(session)
        query = corpus.fulltext_query(session, "Which jobs mention ROS 2 rosbag files?")

    assert {"post", "job", "mention", "requir", "experi", "compani", "candid"} <= set(stop)
    assert query == "'2' | 'file' | 'ros' | 'rosbag'"


def test_hybrid_ors_terms_so_partial_matches_count(corpus):
    results, info = corpus.search_with_info(
        "Which postings mention rosbag or Kubernetes?", k=1, mode="hybrid"
    )

    assert info.tsquery == "'kubernet' | 'rosbag'"
    assert info.fulltext_candidates == 1
    assert results[0].text == "Process rosbag files from ROS 2 robots."


def test_hybrid_with_only_stopwords_falls_back_to_vector(corpus):
    corpus.embedder.vectors["Which jobs require experience?"] = unit(3)

    results, info = corpus.search_with_info("Which jobs require experience?", k=2, mode="hybrid")
    vector = corpus.search("Which jobs require experience?", k=2, mode="vector")

    assert info.tsquery is None
    assert info.fulltext_candidates == 0
    assert [r.chunk_id for r in results] == [r.chunk_id for r in vector]
