"""Tenant-local inbox, monotonic source cursor and durable re-evaluation queue."""

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Index, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from erp.modules.analytics.infrastructure.models import AnalyticsBase


class AnalyticsInboxModel(AnalyticsBase):
    __tablename__ = "inbox_event"
    __table_args__ = (
        CheckConstraint("payload_hash ~ '^[a-f0-9]{64}$'", name="hash"),
        CheckConstraint("outcome IN ('ACCEPTED','STALE')", name="outcome"),
        {"schema": "analytics_admin"},
    )
    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    message_id: Mapped[UUID] = mapped_column(primary_key=True)
    payload_hash: Mapped[str] = mapped_column(String(64))
    message_type: Mapped[str] = mapped_column(String(100))
    correlation_id: Mapped[UUID]
    outcome: Mapped[str] = mapped_column(String(12))
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class AnalyticsCursorModel(AnalyticsBase):
    __tablename__ = "source_cursor"
    __table_args__ = (
        CheckConstraint("version >= 1", name="version"),
        {"schema": "analytics_admin"},
    )
    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(100), primary_key=True)
    aggregate_id: Mapped[UUID] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(BigInteger)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AnalyticsRefreshModel(AnalyticsBase):
    __tablename__ = "refresh_job"
    __table_args__ = (
        CheckConstraint(
            "period_end >= period_start AND requested_version >= 1 AND completed_version >= 0 AND completed_version <= requested_version",
            name="versions",
        ),
        Index(
            "ix_analytics_refresh_pending",
            "company_id",
            "requested_version",
            "completed_version",
            "id",
        ),
        {"schema": "analytics_admin"},
    )
    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    id: Mapped[UUID] = mapped_column(primary_key=True)
    period_start: Mapped[date]
    period_end: Mapped[date]
    currency: Mapped[str] = mapped_column(String(3))
    timezone: Mapped[str] = mapped_column(String(64))
    uom: Mapped[str] = mapped_column(String(16))
    requested_version: Mapped[int] = mapped_column(Integer)
    completed_version: Mapped[int] = mapped_column(Integer)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
