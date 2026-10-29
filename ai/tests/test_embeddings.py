import json

import httpx
import pytest

from app.embeddings import EmbeddingError, OllamaEmbedder


def make_embedder(dimension_returned=768, batch_size=2):
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        requests.append((request, body))
        vectors = [[0.5] * dimension_returned for _ in body["input"]]
        return httpx.Response(200, json={"model": body["model"], "embeddings": vectors})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    embedder = OllamaEmbedder(
        "http://ollama:11434/", "nomic-embed-text", batch_size=batch_size, client=client
    )
    return embedder, requests


def test_documents_are_prefixed_and_batched():
    embedder, requests = make_embedder(batch_size=2)

    vectors = embedder.embed_documents(["a", "b", "c"])

    assert len(vectors) == 3
    assert all(len(v) == 768 for v in vectors)
    assert [str(r.url) for r, _ in requests] == ["http://ollama:11434/api/embed"] * 2
    assert [r.method for r, _ in requests] == ["POST", "POST"]
    assert [body for _, body in requests] == [
        {"model": "nomic-embed-text", "input": ["search_document: a", "search_document: b"]},
        {"model": "nomic-embed-text", "input": ["search_document: c"]},
    ]


def test_query_is_prefixed():
    embedder, requests = make_embedder()

    vector = embedder.embed_query("python backend roles")

    assert len(vector) == 768
    assert requests[0][1] == {
        "model": "nomic-embed-text",
        "input": ["search_query: python backend roles"],
    }


def test_wrong_dimension_raises():
    embedder, _ = make_embedder(dimension_returned=384)

    with pytest.raises(EmbeddingError, match="dimension 384"):
        embedder.embed_documents(["a"])


def test_wrong_count_raises():
    client = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"embeddings": []}))
    )
    embedder = OllamaEmbedder("http://ollama:11434", client=client)

    with pytest.raises(EmbeddingError, match="expected 1 embeddings"):
        embedder.embed_documents(["a"])


def test_http_error_raises():
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    embedder = OllamaEmbedder("http://ollama:11434", client=client)

    with pytest.raises(EmbeddingError, match="failed"):
        embedder.embed_query("a")
