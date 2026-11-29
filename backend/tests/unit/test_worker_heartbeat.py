import os
import time

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.worker import heartbeat_is_fresh, write_heartbeat


def test_heartbeat_written_when_db_answers(tmp_path):
    path = tmp_path / "hb"
    factory = sessionmaker(create_engine("sqlite://"))
    assert not heartbeat_is_fresh(path)
    assert write_heartbeat(factory, path)
    assert heartbeat_is_fresh(path)


def test_no_heartbeat_when_db_unreachable(tmp_path):
    path = tmp_path / "hb"
    factory = sessionmaker(create_engine("sqlite:////nonexistent-dir/x.db"))
    assert not write_heartbeat(factory, path)
    assert not heartbeat_is_fresh(path)


def test_stale_heartbeat_is_unhealthy(tmp_path):
    path = tmp_path / "hb"
    path.write_text("0")
    old = time.time() - 120
    os.utime(path, (old, old))
    assert not heartbeat_is_fresh(path, max_age=60)
