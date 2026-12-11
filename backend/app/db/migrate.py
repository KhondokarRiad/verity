"""Schema management: run Alembic migrations programmatically (API/worker startup, tests, CLI)."""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from alembic import command
from alembic.config import Config

from app.core.config import get_settings
from app.db.session import get_engine

log = logging.getLogger(__name__)
_lock = threading.Lock()
_done: set[str] = set()

BACKEND_DIR = Path(__file__).resolve().parents[2]


def alembic_config() -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    return cfg


def ensure_schema(force: bool = False) -> None:
    """Upgrade the database to the latest revision (idempotent, once per process and URL)."""
    s = get_settings()
    if not s.auto_migrate and not force:
        return
    with _lock:
        if s.database_url in _done and not force:
            return
        engine = get_engine()
        cfg = alembic_config()
        with engine.begin() as conn:
            if conn.dialect.name == "postgresql":
                # several API / worker replicas may start at once: let one migrate, the others wait
                conn.exec_driver_sql("SELECT pg_advisory_xact_lock(724917)")
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "head")
        _done.add(s.database_url)
        log.info("database schema is up to date")


def reset_migration_state() -> None:
    _done.clear()
