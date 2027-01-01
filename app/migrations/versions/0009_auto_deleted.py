# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Count deleted episodes per station; the global low-storage switch goes (ADR 0033).

Revision ID: 0009
Revises: 0008
Create Date: 2027-01-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | Sequence[str] | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("stations") as batch:
        batch.add_column(
            sa.Column("auto_deleted", sa.Integer(), nullable=False, server_default=sa.text("0"))
        )
    # Global switch off meant: delete nothing. Keep that promise on every station.
    op.execute(
        "UPDATE stations SET prune_on_low_storage = 0 WHERE EXISTS (SELECT 1 FROM settings "
        "WHERE key = 'prune_on_low_storage' AND lower(value) NOT IN ('1', 'true', 'yes', 'on'))"
    )
    op.execute("DELETE FROM settings WHERE key = 'prune_on_low_storage'")


def downgrade() -> None:
    # Older versions do not know this status; the feed refresh adds the episodes again.
    op.execute("DELETE FROM episodes WHERE status = 'deleted'")
    with op.batch_alter_table("stations") as batch:
        batch.drop_column("auto_deleted")
