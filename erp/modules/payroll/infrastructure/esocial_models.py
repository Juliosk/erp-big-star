"""Append-only tenant-bound normalized returns and frozen reconciliation reports."""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from erp.platform.database import Base


class EsocialReturnModel(Base):
    __tablename__ = "esocial_return"
    __table_args__ = (
        UniqueConstraint("company_id", "event_id", name="uq_payroll_esocial_event"),
        CheckConstraint(
            "event_type IN ('S-5001','S-5002','S-5003','S-5011','S-5013')", name="event_type"
        ),
        CheckConstraint("version = 1", name="immutable_version"),
        CheckConstraint(
            "source_sha256 ~ '^[a-f0-9]{64}$' AND payload_hash ~ '^[a-f0-9]{64}$'", name="hash"
        ),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload"),
        Index("ix_payroll_esocial_period", "company_id", "assessment_period", "event_type", "id"),
        Index("ix_payroll_esocial_source", "company_id", "source_sha256"),
        {"schema": "payroll"},
    )
    company_id: Mapped[UUID] = mapped_column(
        ForeignKey("admin.company.id", ondelete="RESTRICT"), primary_key=True
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    event_id: Mapped[str] = mapped_column(String(100))
    event_type: Mapped[str] = mapped_column(String(6))
    assessment_period: Mapped[str] = mapped_column(String(7))
    version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    source_sha256: Mapped[str] = mapped_column(String(64))
    payload_hash: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    imported_by: Mapped[UUID] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EsocialReconciliationModel(Base):
    __tablename__ = "esocial_reconciliation"
    __table_args__ = (
        CheckConstraint("version = 1", name="immutable_version"),
        CheckConstraint("status IN ('MATCHED','INCOMPLETE','DISCREPANCY_DETECTED')", name="status"),
        CheckConstraint("extract(day from competence) = 1", name="competence"),
        CheckConstraint(
            "payload_hash ~ '^[a-f0-9]{64}$' AND jsonb_typeof(payload) = 'object'", name="snapshot"
        ),
        Index(
            "ix_payroll_esocial_reconciliation_period",
            "company_id",
            "competence",
            "created_at",
            "id",
        ),
        {"schema": "payroll"},
    )
    company_id: Mapped[UUID] = mapped_column(
        ForeignKey("admin.company.id", ondelete="RESTRICT"), primary_key=True
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    competence: Mapped[date] = mapped_column(Date)
    version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    status: Mapped[str] = mapped_column(String(24))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    payload_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[UUID] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EsocialSourceModel(Base):
    __tablename__ = "esocial_reconciliation_source"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "report_id"],
            ["payroll.esocial_reconciliation.company_id", "payroll.esocial_reconciliation.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "return_id"],
            ["payroll.esocial_return.company_id", "payroll.esocial_return.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "batch_id"],
            ["payroll.payroll_batch.company_id", "payroll.payroll_batch.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "position >= 0 AND ((return_id IS NULL) <> (batch_id IS NULL))", name="source"
        ),
        {"schema": "payroll"},
    )
    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    report_id: Mapped[UUID] = mapped_column(primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    return_id: Mapped[UUID | None] = mapped_column()
    batch_id: Mapped[UUID | None] = mapped_column()
