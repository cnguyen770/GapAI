import argparse
import sys
from datetime import UTC, datetime

import redis
from sqlalchemy import select, update

from app.config import get_settings
from app.db import Posting, get_session_factory
from app.worker.worker import STREAM, STREAM_MAXLEN, connect_redis

STATUS_CHOICES = ("failed", "pending", "done", "all")


def enqueue(status: str, redis_client: redis.Redis, sessions) -> int:
    with sessions() as session, session.begin():
        query = select(Posting.id)
        if status != "all":
            query = query.where(Posting.status == status)
        ids = list(session.scalars(query.order_by(Posting.created_at)))
        if ids:
            session.execute(
                update(Posting).where(Posting.id.in_(ids)).values(status="pending", error=None)
            )

    for posting_id in ids:
        redis_client.xadd(
            STREAM,
            {"posting_id": str(posting_id), "enqueued_at": datetime.now(UTC).isoformat()},
            maxlen=STREAM_MAXLEN,
            approximate=True,
        )
        with sessions() as session, session.begin():
            session.execute(
                update(Posting)
                .where(Posting.id == posting_id, Posting.status == "pending")
                .values(status="queued")
            )
    return len(ids)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.worker.enqueue",
        description="Re-publish postings to the ingest stream for reprocessing.",
    )
    parser.add_argument("--status", choices=STATUS_CHOICES, required=True)
    args = parser.parse_args(argv)
    settings = get_settings()
    count = enqueue(
        args.status,
        connect_redis(settings.redis_url),
        get_session_factory(),
    )
    print(f"re-published {count} posting(s) with status {args.status} to {STREAM}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
