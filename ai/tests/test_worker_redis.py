import logging

import fakeredis
import pytest

from app.worker import BLOCK_MS, Worker, connect_redis


def socket_settings(client):
    kwargs = client.connection_pool.connection_kwargs
    return kwargs["socket_timeout"], kwargs["socket_connect_timeout"]


@pytest.mark.parametrize("block_ms", [BLOCK_MS, 1000, 30_000])
def test_socket_timeout_exceeds_block_time(block_ms):
    socket_timeout, connect_timeout = socket_settings(
        connect_redis("redis://localhost:6380/0", block_ms)
    )

    assert socket_timeout >= block_ms / 1000 + 5
    assert connect_timeout <= 5


def test_default_client_matches_worker_block_time():
    socket_timeout, _ = socket_settings(connect_redis("redis://localhost:6380/0"))

    assert socket_timeout > Worker.__init__.__kwdefaults__["block_ms"] / 1000


def idle_worker():
    worker = Worker(
        fakeredis.FakeRedis(decode_responses=True),
        session_factory=None,
        extractor=None,
        embedder=None,
        consumer="idle-consumer",
        block_ms=10,
    )
    worker.ensure_group()
    return worker


def test_empty_read_returns_nothing_and_logs_nothing(caplog):
    worker = idle_worker()

    with caplog.at_level(logging.DEBUG, logger="app.worker"):
        assert worker.poll_once() == []

    assert caplog.records == []


def test_idle_run_loop_logs_no_errors(caplog):
    worker = idle_worker()
    polls = 0
    original = worker.poll_once

    def poll_then_stop():
        nonlocal polls
        polls += 1
        results = original()
        if polls == 3:
            worker.stop()
        return results

    worker.poll_once = poll_then_stop
    with caplog.at_level(logging.INFO, logger="app.worker"):
        worker.run()

    assert polls == 3
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
