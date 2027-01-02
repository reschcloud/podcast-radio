# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class Station(Base):
    __tablename__ = "stations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    feed_url: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    image_url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_mix: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Episodes of this station may be deleted to make room for newer ones (ADR 0033).
    prune_on_low_storage: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Downloaded episodes that the app deleted so far (episode limit and low storage).
    auto_deleted: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_refresh_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    episodes: Mapped[list[Episode]] = relationship(
        back_populates="station",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    state: Mapped[StationState | None] = relationship(
        back_populates="station",
        cascade="all, delete-orphan",
        uselist=False,
    )

    @property
    def own_files(self) -> bool:
        """A station without a feed: the operator uploads its episodes (ADR 0032)."""
        return not self.feed_url and not self.is_mix


class Episode(Base):
    __tablename__ = "episodes"
    __table_args__ = (UniqueConstraint("station_id", "guid", name="uq_episode_guid"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    station_id: Mapped[int] = mapped_column(
        ForeignKey("stations.id", ondelete="CASCADE"), index=True, nullable=False
    )
    guid: Mapped[str] = mapped_column(String(512), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    filename: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    duration_seconds: Mapped[float | None] = mapped_column(Float)
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # Automatic retries after temporary download errors (ADR 0018).
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Bytes this episode needs above the reserve; set when it did not fit (ADR 0035).
    needed_bytes: Mapped[int | None] = mapped_column(BigInteger)
    # Format of the stored normalized file; None on episodes from older versions.
    bitrate_kbps: Mapped[int | None] = mapped_column(Integer)
    channels: Mapped[int | None] = mapped_column(Integer)
    # Set when the operator asks to convert this ready episode to the current format.
    reencode: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # In the stream cache since (ADR 0034): the file exists only for the live timeline, the
    # status stays "deleted" or "pending".
    cached_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Last time the stream cache took this episode; the one with the longest wait is next.
    streamed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    downloaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    station: Mapped[Station] = relationship(back_populates="episodes")


class StationState(Base):
    __tablename__ = "station_states"

    station_id: Mapped[int] = mapped_column(
        ForeignKey("stations.id", ondelete="CASCADE"), primary_key=True
    )
    playlist_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    position: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    station: Mapped[Station] = relationship(back_populates="state")


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="", nullable=False)


class Event(Base):
    """Important events for the system log in Settings (ADR 0026)."""

    __tablename__ = "events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    level: Mapped[str] = mapped_column(String(16), default="info", nullable=False)
    data: Mapped[str] = mapped_column(Text, default="{}", nullable=False)


class Stat(Base):
    """One system sample every 5 minutes for the charts (ADR 0027)."""

    __tablename__ = "stats"

    ts: Mapped[int] = mapped_column(Integer, primary_key=True)
    cpu_pct: Mapped[float | None] = mapped_column(Float)
    load: Mapped[float | None] = mapped_column(Float)
    mem_pct: Mapped[float | None] = mapped_column(Float)
    temp_c: Mapped[float | None] = mapped_column(Float)
    disk_pct: Mapped[float | None] = mapped_column(Float)


class Passkey(Base):
    """A passkey of the operator; valid only for the domain ``rp_id`` (ADR 0030)."""

    __tablename__ = "passkeys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    rp_id: Mapped[str] = mapped_column(String(255), nullable=False)
    credential_id: Mapped[str] = mapped_column(String(1400), unique=True, nullable=False)
    public_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    sign_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
