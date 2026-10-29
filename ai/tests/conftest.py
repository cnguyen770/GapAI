import pytest


def pytest_collection_modifyitems(config, items):
    """Skip tests marked `live` unless the run selects them with -m live."""
    if "live" in (config.getoption("-m") or ""):
        return
    skip_live = pytest.mark.skip(reason="live test: calls a real provider; run with -m live")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip_live)


@pytest.fixture(scope="session")
def test_database_url():
    import os

    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set")
    from alembic.config import Config

    from alembic import command
    from app.config import REPO_ROOT

    config = Config(str(REPO_ROOT / "ai" / "alembic.ini"))
    config.attributes["database_url"] = url
    command.upgrade(config, "head")
    return url


@pytest.fixture
def db_sessions(test_database_url):
    from sqlalchemy import text

    from app.db import make_session_factory

    sessions = make_session_factory(test_database_url)
    with sessions() as session, session.begin():
        session.execute(text("TRUNCATE postings CASCADE"))
    yield sessions
    sessions.kw["bind"].dispose()
