from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker


def make_session_factory(url: str) -> sessionmaker[Session]:
    return sessionmaker(create_engine(url, pool_pre_ping=True), expire_on_commit=False)


@contextmanager
def transaction(factory: sessionmaker[Session]):
    """One atomic unit of work."""
    with factory() as session:
        with session.begin():
            yield session
