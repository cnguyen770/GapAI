from typing import Protocol

import httpx

from app.db import EMBEDDING_DIM

DOCUMENT_PREFIX = "search_document: "
QUERY_PREFIX = "search_query: "


class EmbeddingError(RuntimeError):
    pass


class Embedder(Protocol):
    model: str

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class OllamaEmbedder:
    def __init__(
        self,
        base_url: str,
        model: str = "nomic-embed-text",
        *,
        batch_size: int = 32,
        dimension: int = EMBEDDING_DIM,
        client: httpx.Client | None = None,
        timeout_s: float = 120.0,
    ):
        self.model = model
        self.batch_size = batch_size
        self.dimension = dimension
        self._url = base_url.rstrip("/") + "/api/embed"
        self._client = client or httpx.Client(timeout=timeout_s)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            batch = [DOCUMENT_PREFIX + t for t in texts[i : i + self.batch_size]]
            vectors.extend(self._embed(batch))
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return self._embed([QUERY_PREFIX + text])[0]

    def _embed(self, inputs: list[str]) -> list[list[float]]:
        try:
            response = self._client.post(self._url, json={"model": self.model, "input": inputs})
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise EmbeddingError(f"embedding request to {self._url} failed: {exc}") from exc
        embeddings = response.json().get("embeddings")
        if not isinstance(embeddings, list) or len(embeddings) != len(inputs):
            raise EmbeddingError(
                f"expected {len(inputs)} embeddings from {self.model}, "
                f"got {len(embeddings) if isinstance(embeddings, list) else 'none'}"
            )
        for vector in embeddings:
            if len(vector) != self.dimension:
                raise EmbeddingError(
                    f"{self.model} returned dimension {len(vector)}, expected {self.dimension}"
                )
        return embeddings
