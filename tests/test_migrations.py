# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config

from app.config import get_settings


def test_migrations_match_models(isolated):
    settings = get_settings()
    cfg = Config()
    cfg.set_main_option(
        "script_location", str(Path(__file__).resolve().parent.parent / "app" / "migrations")
    )
    cfg.set_main_option("sqlalchemy.url", settings.database_url)
    command.check(cfg)
