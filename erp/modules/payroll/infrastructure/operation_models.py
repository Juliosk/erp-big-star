"""Operational append-only approvals and frozen calculation/payment bindings."""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from erp.platform.database import Base


class RevisionModel(Base):
    __tablename__ = "operational_revision"
    __table_args__ = (
        ForeignKeyConstraint(["company_id"], ["admin.company.id"], ondelete="RESTRICT"),
        CheckConstraint("kind IN ('ENROLLMENT','CLASSIFICATION','VARIABLE')", name="kind"),
        CheckConstraint("version >= 1", name="version"),
        CheckConstraint("status IN ('DRAFT','APPROVED')", name="status"),
        CheckConstraint("(status = 'APPROVED') = (approved_by IS NOT NULL)", name="approval"),
        CheckConstraint("approved_by IS NULL OR approved_by <> prepared_by", name="sod"),
        Index("ix_payroll_operations_latest", "company_id", "kind", "id", "version"),
        {"schema": "payroll"},
    )
    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(24), primary_key=True)
    id: Mapped[UUID] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    status: Mapped[str] = mapped_column(String(16))
    prepared_by: Mapped[UUID] = mapped_column()
    approved_by: Mapped[UUID | None] = mapped_column()
    contributors: Mapped[list[str]] = mapped_column(JSONB)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CalculationBindingModel(Base):
    __tablename__ = "calculation_binding"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "stub_id"],
            ["payroll.pay_stub.company_id", "payroll.pay_stub.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "event_id"],
            ["payroll.time_period_inbox.company_id", "payroll.time_period_inbox.event_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "enrollment_kind", "employee_id", "enrollment_version"],
            [
                "payroll.operational_revision.company_id",
                "payroll.operational_revision.kind",
                "payroll.operational_revision.id",
                "payroll.operational_revision.version",
            ],
            ondelete="RESTRICT",
            name="fk_payroll_calculation_enrollment",
        ),
        ForeignKeyConstraint(
            ["company_id", "classification_kind", "event_id", "classification_version"],
            [
                "payroll.operational_revision.company_id",
                "payroll.operational_revision.kind",
                "payroll.operational_revision.id",
                "payroll.operational_revision.version",
            ],
            ondelete="RESTRICT",
            name="fk_payroll_calculation_classification",
        ),
        CheckConstraint(
            "enrollment_kind = 'ENROLLMENT' AND classification_kind = 'CLASSIFICATION'",
            name="kinds",
        ),
        {"schema": "payroll"},
    )
    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    stub_id: Mapped[UUID] = mapped_column(primary_key=True)
    employee_id: Mapped[UUID] = mapped_column()
    enrollment_kind: Mapped[str] = mapped_column(String(24))
    enrollment_version: Mapped[int] = mapped_column(Integer)
    event_id: Mapped[UUID] = mapped_column()
    classification_kind: Mapped[str] = mapped_column(String(24))
    classification_version: Mapped[int | None] = mapped_column(Integer)
    history_reference: Mapped[str] = mapped_column(String(250))


class PaymentHandoffModel(Base):
    __tablename__ = "payment_handoff"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "batch_id"],
            ["payroll.payroll_batch.company_id", "payroll.payroll_batch.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "stub_id"],
            ["payroll.pay_stub.company_id", "payroll.pay_stub.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("company_id", "request_id", name="uq_payroll_payment_request"),
        {"schema": "payroll"},
    )
    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    stub_id: Mapped[UUID] = mapped_column(primary_key=True)
    batch_id: Mapped[UUID] = mapped_column()
    request_id: Mapped[UUID] = mapped_column()
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PeriodAssignmentModel(Base):
    __tablename__ = "period_assignment"
    __table_args__ = (
        UniqueConstraint(
            "company_id",
            "employee_id",
            "competence",
            name="uq_payroll_employee_competence_assignment",
        ),
        ForeignKeyConstraint(
            ["company_id", "event_id"],
            ["payroll.time_period_inbox.company_id", "payroll.time_period_inbox.event_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "batch_id"],
            ["payroll.payroll_batch.company_id", "payroll.payroll_batch.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["company_id", "stub_id"],
            ["payroll.pay_stub.company_id", "payroll.pay_stub.id"],
            ondelete="RESTRICT",
        ),
        {"schema": "payroll"},
    )
    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    event_id: Mapped[UUID] = mapped_column(primary_key=True)
    employee_id: Mapped[UUID] = mapped_column()
    competence: Mapped[date] = mapped_column()
    batch_id: Mapped[UUID] = mapped_column()
    stub_id: Mapped[UUID] = mapped_column()


__all__ = [
    "CalculationBindingModel",
    "PaymentHandoffModel",
    "PeriodAssignmentModel",
    "RevisionModel",
]
