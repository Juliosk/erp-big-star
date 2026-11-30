"""M21-only metadata, composite tenant references and immutable analytical versions."""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class AnalyticsBase(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_name)s",
            "pk": "pk_%(table_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
        }
    )


class EvidenceModel(AnalyticsBase):
    __tablename__ = "evidence_snapshot"
    __table_args__ = (
        CheckConstraint("period_end >= period_start", name="period"),
        CheckConstraint("version = 1", name="immutable_version"),
        CheckConstraint(
            "payload_hash ~ '^[a-f0-9]{64}$' AND jsonb_typeof(payload) = 'object'", name="payload"
        ),
        Index("ix_evidence_period", "company_id", "period_start", "period_end", "as_of"),
        {"schema": "fact"},
    )
    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    id: Mapped[UUID] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    period_start: Mapped[date]
    period_end: Mapped[date]
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    currency: Mapped[str] = mapped_column(String(3))
    timezone: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    payload_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[UUID]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProjectionModel(AnalyticsBase):
    __tablename__ = "projection"
    __table_args__ = (CheckConstraint("version >= 1", name="version"), {"schema": "semantic"})
    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    id: Mapped[UUID] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(Integer)


class SnapshotModel(AnalyticsBase):
    __tablename__ = "kpi_snapshot"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "projection_id"],
            ["semantic.projection.company_id", "semantic.projection.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "evidence_id"],
            ["fact.evidence_snapshot.company_id", "fact.evidence_snapshot.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("version >= 1 AND period_end >= period_start", name="version_period"),
        CheckConstraint(
            "payload_hash ~ '^[a-f0-9]{64}$' AND jsonb_typeof(payload) = 'object'", name="payload"
        ),
        Index(
            "ix_kpi_period",
            "company_id",
            "period_start",
            "period_end",
            "as_of",
            "projection_id",
            "version",
        ),
        {"schema": "semantic"},
    )
    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    projection_id: Mapped[UUID] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    evidence_id: Mapped[UUID]
    period_start: Mapped[date]
    period_end: Mapped[date]
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    currency: Mapped[str] = mapped_column(String(3))
    timezone: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    payload_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[UUID]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AnalyticsAuditModel(AnalyticsBase):
    __tablename__ = "audit_log"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "evidence_id"],
            ["fact.evidence_snapshot.company_id", "fact.evidence_snapshot.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "projection_id", "projection_version"],
            [
                "semantic.kpi_snapshot.company_id",
                "semantic.kpi_snapshot.projection_id",
                "semantic.kpi_snapshot.version",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint("action IN ('EVIDENCE_IMPORTED','PROJECTION_CALCULATED')", name="action"),
        CheckConstraint("payload_hash ~ '^[a-f0-9]{64}$'", name="hash"),
        Index("ix_analytics_audit_resource", "company_id", "evidence_id", "created_at"),
        {"schema": "analytics_admin"},
    )
    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    id: Mapped[UUID] = mapped_column(primary_key=True)
    evidence_id: Mapped[UUID]
    projection_id: Mapped[UUID | None]
    projection_version: Mapped[int | None] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(32))
    actor_id: Mapped[UUID]
    payload_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
