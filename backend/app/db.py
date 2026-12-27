from datetime import datetime, timezone

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from .config import get_settings

_url = get_settings().sqlalchemy_url
_is_sqlite = _url.startswith("sqlite")

if _is_sqlite:
    engine = create_engine(_url, connect_args={"check_same_thread": False, "timeout": 15})

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA journal_mode=WAL")
else:
    # Neon drops idle connections when it scales to zero: pre-ping swaps a dead one out
    # before a request sees it. prepare_threshold=None keeps us safe behind PgBouncer.
    engine = create_engine(_url, pool_size=5, max_overflow=5, pool_pre_ping=True,
                           pool_recycle=280, connect_args={"prepare_threshold": None})

SessionLocal = sessionmaker(engine, expire_on_commit=False)


def utcnow() -> datetime:
    """Naive UTC everywhere: SQLite has no timezone type, so we never mix the two."""
    return datetime.now(timezone.utc).replace(tzinfo=None)
