# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import Settings, get_settings
from .models import Base

log = logging.getLogger(__name__)

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None
_engine_url: str | None = None


def _make_engine(settings: Settings) -> Engine:
    settings.ensure_dirs()
    engine = create_engine(
        settings.database_url,
        connect_args={"check_same_thread": False, "timeout": 30},
        pool_pre_ping=True,
    )

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA journal_size_limit=67108864")
        cursor.close()

    return engine


def get_engine() -> Engine:
    global _engine, _session_factory, _engine_url
    settings = get_settings()
    if _engine is None or _engine_url != settings.database_url:
        if _engine is not None:
            _engine.dispose()
        _engine = _make_engine(settings)
        _session_factory = sessionmaker(bind=_engine, expire_on_commit=False, autoflush=False)
        _engine_url = settings.database_url
    return _engine


def SessionLocal() -> Session:
    get_engine()
    assert _session_factory is not None
    return _session_factory()


def reset_engine() -> None:
    """Dispose the cached engine (tests and config reloads)."""
    global _engine, _session_factory, _engine_url
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None
    _engine_url = None


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _backup_sqlite(source: Path, destination: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True, timeout=30)
    try:
        dst = sqlite3.connect(destination, timeout=30)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    return destination


def _prune_old_backups(directory: Path, keep: int = 3) -> None:
    files = sorted(directory.glob("pre-migration-*.sqlite3"), reverse=True)
    for old in files[keep:]:
        try:
            old.unlink()
        except OSError:
            log.warning("could not remove old backup %s", old)


def run_migrations(settings: Settings | None = None) -> None:
    from alembic import command
    from alembic.config import Config
    from alembic.migration import MigrationContext
    from alembic.script import ScriptDirectory

    settings = settings or get_settings()
    settings.ensure_dirs()
    migration_dir = Path(__file__).resolve().parent / "migrations"
    cfg = Config()
    cfg.set_main_option("script_location", str(migration_dir))
    cfg.set_main_option("sqlalchemy.url", settings.database_url)
    engine = get_engine()

    script = ScriptDirectory.from_config(cfg)
    head = script.get_current_head()
    with engine.connect() as connection:
        current = MigrationContext.configure(connection).get_current_revision()

    if current == head:
        return

    if current is not None and settings.db_path.exists():
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = settings.backup_dir / f"pre-migration-{stamp}.sqlite3"
        try:
            _backup_sqlite(settings.db_path, target)
            log.info("pre-migration backup written to %s", target)
        except Exception:
            log.exception("pre-migration backup failed; aborting migration")
            raise
        _prune_old_backups(settings.backup_dir)

    log.info("running database migrations (%s -> %s)", current or "empty", head)
    command.upgrade(cfg, "head")
    _prune_old_backups(settings.backup_dir)


def create_all_for_tests() -> None:
    """Create the schema directly for isolated unit tests that do not exercise Alembic."""
    Base.metadata.create_all(get_engine())
