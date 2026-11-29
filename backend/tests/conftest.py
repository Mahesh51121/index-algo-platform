import os

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from app.data.calendar import ExchangeCalendar
from app.database.session import make_session_factory

TEST_DB = os.environ.get("TEST_DATABASE_URL")


@pytest.fixture(scope="session")
def calendar():
    return ExchangeCalendar.load()


@pytest.fixture(scope="session")
def alembic_cfg():
    if not TEST_DB:
        pytest.skip("TEST_DATABASE_URL not set (needs a disposable PostgreSQL database)")
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location",
                        os.path.join(os.path.dirname(__file__), "..", "migrations"))
    cfg.set_main_option("sqlalchemy.url", TEST_DB.replace("%", "%%"))
    return cfg


@pytest.fixture()
def db(alembic_cfg):
    """A fresh schema built by the real migration. DESTROYS the target database's contents."""
    engine = create_engine(TEST_DB)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    engine.dispose()
    command.upgrade(alembic_cfg, "head")
    factory = make_session_factory(TEST_DB)
    yield factory
    factory.kw["bind"].dispose()
