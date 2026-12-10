"""Engine / session factories.

SQLite (local mode) is configured for safe multi-process use: WAL journal,
busy timeout, foreign keys. Write sessions start with ``BEGIN IMMEDIATE`` so
the API process and worker processes never hit lock-upgrade deadlocks
(``SQLITE_BUSY_SNAPSHOT``); read-only sessions use a separate engine with
deferred transactions, so in WAL mode reads never wait for a writer.
PostgreSQL uses one pooled engine for both.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

_engine: Engine | None = None
_read_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None
_ReadSessionLocal: sessionmaker[Session] | None = None


def build_engine(url: str, *, echo: bool = False, pool_size: int = 10, immediate: bool = True) -> Engine:
    if url.startswith("sqlite"):
        path = url.split("///", 1)[-1]
        if path and path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(
            url,
            echo=echo,
            connect_args={"check_same_thread": False, "timeout": 60},
        )

        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _record):  # pragma: no cover - trivial
            dbapi_conn.isolation_level = None  # we emit BEGIN ourselves
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA synchronous=NORMAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA busy_timeout=60000")
            cur.close()

        @event.listens_for(engine, "begin")
        def _sqlite_begin(conn):  # pragma: no cover - trivial
            conn.exec_driver_sql("BEGIN IMMEDIATE" if immediate else "BEGIN")

        return engine

    return create_engine(
        url,
        echo=echo,
        pool_size=pool_size,
        max_overflow=pool_size * 2,
        pool_pre_ping=True,
        pool_recycle=1800,
    )


def get_engine() -> Engine:
    global _engine, _read_engine, _SessionLocal, _ReadSessionLocal
    if _engine is None:
        s = get_settings()
        _engine = build_engine(s.database_url, echo=s.db_echo, pool_size=s.db_pool_size)
        _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False, autoflush=False)
        if s.is_sqlite:
            _read_engine = build_engine(s.database_url, echo=s.db_echo, immediate=False)
        else:
            _read_engine = _engine
        _ReadSessionLocal = sessionmaker(bind=_read_engine, expire_on_commit=False, autoflush=False)
    return _engine


def session_factory() -> sessionmaker[Session]:
    get_engine()
    assert _SessionLocal is not None
    return _SessionLocal


def read_session_factory() -> sessionmaker[Session]:
    get_engine()
    assert _ReadSessionLocal is not None
    return _ReadSessionLocal


def reset_engine() -> None:
    """Dispose the cached engines (used by tests and CLI)."""
    global _engine, _read_engine, _SessionLocal, _ReadSessionLocal
    if _read_engine is not None and _read_engine is not _engine:
        _read_engine.dispose()
    if _engine is not None:
        _engine.dispose()
    _engine = _read_engine = None
    _SessionLocal = _ReadSessionLocal = None


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional write scope: commit on success, rollback on error."""
    session = session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@contextmanager
def read_scope() -> Iterator[Session]:
    session = read_session_factory()()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


def get_db() -> Iterator[Session]:
    """FastAPI dependency (read/write)."""
    session = session_factory()()
    try:
        yield session
    finally:
        session.close()


def get_read_db() -> Iterator[Session]:
    """FastAPI dependency for read-only endpoints (never blocks on SQLite writers)."""
    session = read_session_factory()()
    try:
        yield session
    finally:
        session.rollback()
        session.close()
