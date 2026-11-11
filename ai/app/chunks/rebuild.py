import argparse
import sys
import time
from collections.abc import Callable

from sqlalchemy import delete, select
from sqlalchemy.orm import sessionmaker

from app.chunking import chunk_text
from app.config import get_settings
from app.db import Chunk, Posting, get_session_factory
from app.embeddings import Embedder, OllamaEmbedder


def rebuild_chunks(
    sessions: sessionmaker,
    embedder: Embedder,
    size: int,
    overlap: int,
    log: Callable[[str], None] = lambda _: None,
) -> tuple[int, int]:
    with sessions() as session:
        postings = session.execute(
            select(Posting.id, Posting.clean_text).order_by(Posting.created_at, Posting.id)
        ).all()

    total_chunks = 0
    for posting_id, clean_text in postings:
        chunks = chunk_text(clean_text, size, overlap)
        vectors = embedder.embed_documents([c.text for c in chunks]) if chunks else []
        with sessions() as session, session.begin():
            session.execute(delete(Chunk).where(Chunk.posting_id == posting_id))
            session.add_all(
                Chunk(
                    posting_id=posting_id,
                    chunk_index=chunk.index,
                    text=chunk.text,
                    char_start=chunk.char_start,
                    char_end=chunk.char_end,
                    embedding=vector,
                    embedding_model=embedder.model,
                    chunk_size=size,
                    chunk_overlap=overlap,
                )
                for chunk, vector in zip(chunks, vectors, strict=True)
            )
        total_chunks += len(chunks)
        log(f"{posting_id}: {len(chunks)} chunks")
    return len(postings), total_chunks


def main(argv: list[str] | None = None) -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(
        prog="python -m app.chunks.rebuild",
        description="Re-chunk and re-embed every posting, replacing its chunks.",
    )
    parser.add_argument("--size", type=int, default=settings.chunk_size)
    parser.add_argument("--overlap", type=int, default=settings.chunk_overlap)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    if args.size <= 0 or not 0 <= args.overlap < args.size:
        parser.error("need size > 0 and 0 <= overlap < size")

    embedder = OllamaEmbedder(
        settings.ollama_base_url, settings.embedding_model, batch_size=settings.embedding_batch_size
    )
    start = time.perf_counter()
    postings, chunks = rebuild_chunks(
        get_session_factory(),
        embedder,
        args.size,
        args.overlap,
        log=print if args.verbose else (lambda _: None),
    )
    print(
        f"rebuilt {chunks} chunks for {postings} postings "
        f"(size {args.size}, overlap {args.overlap}, {embedder.model}) "
        f"in {time.perf_counter() - start:.1f}s",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
