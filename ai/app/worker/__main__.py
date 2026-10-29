import logging
import signal
import sys

from app.config import get_settings
from app.db import get_session_factory
from app.embeddings import OllamaEmbedder
from app.llm import get_provider
from app.worker.worker import BLOCK_MS, LLMExtractor, Worker, connect_redis


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        stream=sys.stderr,
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = get_settings()
    worker = Worker(
        connect_redis(settings.redis_url, BLOCK_MS),
        get_session_factory(),
        LLMExtractor(
            get_provider(settings.worker_provider, settings), settings.worker_prompt_version
        ),
        OllamaEmbedder(
            settings.ollama_base_url,
            settings.embedding_model,
            batch_size=settings.embedding_batch_size,
        ),
        chunk_size=settings.chunk_size,
        chunk_overlap=settings.chunk_overlap,
        block_ms=BLOCK_MS,
    )
    signal.signal(signal.SIGTERM, worker.stop)
    signal.signal(signal.SIGINT, worker.stop)
    worker.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
