import uuid

import pytest
from fastapi.testclient import TestClient

from app.api import main as api
from app.ask import Asker, parse_answer, split_sentences
from app.llm import LLMResponse
from app.prompts import ABSTAIN_ANSWER
from app.retrieval import SearchResult


def result(n: int, external_id: str = "acme") -> SearchResult:
    return SearchResult(
        chunk_id=uuid.UUID(int=n),
        posting_id=uuid.UUID(int=100 + n),
        external_id=f"{external_id}-{n}",
        company=f"Company {n}",
        title=f"Title {n}",
        text=f"Excerpt {n} text about Python and PostgreSQL.",
        char_start=0,
        char_end=44,
        score=1.0 / n,
    )


class FakeRetriever:
    def __init__(self, results):
        self.results = results
        self.calls = []

    def search(self, query, k=5, mode="vector", filters=None):
        self.calls.append((query, k, mode, filters))
        return self.results[:k]


class FakeLLM:
    name = "fake"
    model = "fake-model"

    def __init__(self, text: str):
        self.text = text
        self.prompts = []

    def chat(self, system_prompt, user_prompt):
        self.prompts.append((system_prompt, user_prompt))
        return LLMResponse(text=self.text, provider="fake", model="fake-model", latency_ms=1)


def test_parse_all_sentences_cited():
    parsed = parse_answer("Acme uses Python [1]. Robo uses ROS 2 [2][3].", 3)

    assert parsed.cited == [1, 2, 3]
    assert parsed.invalid_citations == []
    assert parsed.uncited_sentences == []
    assert len(parsed.sentences) == 2
    assert not parsed.abstained


def test_parse_out_of_range_citation_is_invalid():
    parsed = parse_answer("Acme uses Python [1]. Robo uses Rust [7]. Also Go [0, 2].", 3)

    assert parsed.cited == [1, 2]
    assert parsed.invalid_citations == [7, 0]
    assert parsed.uncited_sentences == ["Robo uses Rust [7]."]


def test_parse_finds_uncited_sentences():
    parsed = parse_answer(
        "Two postings match.\n- Acme wants Python [1].\n- Robo wants C++.\nBoth are remote [1, 2].",
        2,
    )

    assert parsed.uncited_sentences == ["Two postings match.", "Robo wants C++."]
    assert len(parsed.sentences) == 4


def test_citation_after_period_belongs_to_sentence():
    assert split_sentences("Acme uses Python. [1] Robo uses Go.[2]") == [
        "Acme uses Python. [1]",
        "Robo uses Go.[2]",
    ]


def test_full_width_citations_are_accepted():
    parsed = parse_answer("Acme uses Scala\u30102\u3011. Robo uses Go \u30101, 3\u3011.", 3)

    assert parsed.cited == [2, 1, 3]
    assert parsed.uncited_sentences == []
    assert parse_answer("Rust \u30109\u3011.", 2).invalid_citations == [9]


def test_list_intro_sentences_are_flagged():
    text = (
        "Two postings match:\n\n- **Acme** wants Python [1].\n- **Robo** wants C++ [2].\n"
        "Note the following:\nBoth are onsite [1]."
    )

    parsed = parse_answer(text, 2)

    assert parsed.list_intros == ["Two postings match:"]
    assert parsed.uncited_sentences == ["Two postings match:", "Note the following:"]


def test_list_intro_must_end_its_line():
    parsed = parse_answer("Location: Philadelphia [1]. Skills:\n1. Python [1]", 1)

    assert parsed.list_intros == ["Skills:"]
    assert parsed.sentences[0] == "Location: Philadelphia [1]."


def test_abbreviations_do_not_split_sentences():
    parsed = parse_answer("It requires a U.S. security clearance, e.g. Secret [2].", 2)

    assert parsed.sentences == ["It requires a U.S. security clearance, e.g. Secret [2]."]
    assert parsed.uncited_sentences == []


@pytest.mark.parametrize(
    "text",
    [
        ABSTAIN_ANSWER,
        f"  {ABSTAIN_ANSWER}\n",
        "I couldn’t find that in the saved postings.",
        f"**{ABSTAIN_ANSWER}**",
    ],
)
def test_abstention_string(text):
    parsed = parse_answer(text, 5)

    assert parsed.abstained
    assert parsed.uncited_sentences == []


def test_abstention_with_extra_text_is_not_abstention():
    assert not parse_answer(f"{ABSTAIN_ANSWER} But Acme uses Python [1].", 2).abstained


def test_asker_numbers_excerpts_and_maps_citations():
    retriever = FakeRetriever([result(1), result(2), result(3)])
    llm = FakeLLM("Company 2 wants PostgreSQL [2]. Company 1 is remote. Bad [9].")

    answer = Asker(retriever, llm).ask("Who wants PostgreSQL?", k=3, mode="hybrid")

    _, user_prompt = llm.prompts[0]
    assert "[1] Company 1 — Title 1\nExcerpt 1" in user_prompt
    assert "[3] Company 3 — Title 3" in user_prompt
    assert user_prompt.endswith("Question: Who wants PostgreSQL?")
    assert retriever.calls[0][1:3] == (3, "hybrid")
    assert [c.n for c in answer.citations] == [2]
    assert answer.citations[0].chunk_id == uuid.UUID(int=2)
    assert answer.citations[0].external_id == "acme-2"
    assert answer.invalid_citations == [9]
    assert answer.uncited_sentences == ["Company 1 is remote.", "Bad [9]."]
    assert not answer.abstained


def test_asker_abstains_without_calling_llm_when_nothing_retrieved():
    llm = FakeLLM("should not be called")

    answer = Asker(FakeRetriever([]), llm).ask("Anything?")

    assert answer.abstained
    assert answer.answer == ABSTAIN_ANSWER
    assert llm.prompts == []


@pytest.fixture
def client():
    yield TestClient(api.app)
    api.app.dependency_overrides.clear()


def test_ask_endpoint_with_fakes(client):
    retriever = FakeRetriever([result(1), result(2)])
    api.app.dependency_overrides[api.get_retriever] = lambda: retriever
    api.app.dependency_overrides[api.get_llm] = lambda: FakeLLM("Company 1 uses Python [1].")

    response = client.post(
        "/ask",
        json={"question": "Who uses Python?", "k": 2, "filters": {"external_only": True}},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["answer"] == "Company 1 uses Python [1]."
    assert body["abstained"] is False
    assert body["invalid_citations"] == []
    assert body["uncited_sentences"] == []
    [citation] = body["citations"]
    assert citation["n"] == 1
    assert citation["chunk_id"] == str(uuid.UUID(int=1))
    assert citation["posting_id"] == str(uuid.UUID(int=101))
    assert citation["external_id"] == "acme-1"
    assert citation["company"] == "Company 1"
    assert citation["title"] == "Title 1"
    assert citation["snippet"].startswith("Excerpt 1")
    assert len(body["retrieved"]) == 2
    assert retriever.calls[0][2] == api.DEFAULT_MODE
    assert retriever.calls[0][3].external_only is True


def test_ask_endpoint_abstains(client):
    api.app.dependency_overrides[api.get_retriever] = lambda: FakeRetriever([result(1)])
    api.app.dependency_overrides[api.get_llm] = lambda: FakeLLM(ABSTAIN_ANSWER)

    body = client.post("/ask", json={"question": "What is the CEO's name?"}).json()

    assert body["abstained"] is True
    assert body["citations"] == []


def test_search_endpoint_with_fake_retriever(client):
    api.app.dependency_overrides[api.get_retriever] = lambda: FakeRetriever([result(1)])

    response = client.post("/search", json={"query": "python", "k": 1, "mode": "vector"})

    assert response.status_code == 200
    assert response.json()["results"][0]["external_id"] == "acme-1"


def test_request_validation(client):
    api.app.dependency_overrides[api.get_retriever] = lambda: FakeRetriever([])

    assert client.post("/search", json={"query": ""}).status_code == 422
    assert client.post("/search", json={"query": "x", "mode": "bm25"}).status_code == 422
    assert client.post("/search", json={"query": "x", "filters": {"nope": 1}}).status_code == 422
