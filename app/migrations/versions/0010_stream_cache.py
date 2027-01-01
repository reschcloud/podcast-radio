# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Episodes that are loaded only while somebody listens (ADR 0034).

Revision ID: 0010
Revises: 0009
Create Date: 2027-01-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | Sequence[str] | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("episodes") as batch:
        batch.add_column(sa.Column("cached_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("streamed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    # Older versions do not know cached files; they delete them as unused at the start.
    op.execute(
        "UPDATE episodes SET filename = NULL, size_bytes = NULL, duration_seconds = NULL "
        "WHERE cached_at IS NOT NULL"
    )
    with op.batch_alter_table("episodes") as batch:
        batch.drop_column("streamed_at")
        batch.drop_column("cached_at")
