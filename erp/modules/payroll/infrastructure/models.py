"""Payroll-owned tenant-bound relational snapshots; triggers enforce evidence immutability."""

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


class DefinitionColumns:
    company_id: Mapped[UUID] = mapped_column(
        ForeignKey("admin.company.id", ondelete="RESTRICT"), primary_key=True
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    valid_from: Mapped[date] = mapped_column(Date)
    valid_until: Mapped[date] = mapped_column(Date)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    payload_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[UUID] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TaxRuleSetModel(DefinitionColumns, Base):
    __tablename__ = "tax_rule_set"
    __table_args__ = (
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("valid_until >= valid_from", name="validity"),
        CheckConstraint("payload_hash ~ '^[0-9a-f]{64}$'", name="hash"),
        Index("ix_payroll_tax_validity", "company_id", "valid_from", "valid_until"),
        {"schema": "payroll"},
    )


class RubricCatalogModel(DefinitionColumns, Base):
    __tablename__ = "rubric_catalog"
    __table_args__ = (
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("valid_until >= valid_from", name="validity"),
        CheckConstraint("payload_hash ~ '^[0-9a-f]{64}$'", name="hash"),
        Index("ix_payroll_rubric_validity", "company_id", "valid_from", "valid_until"),
        {"schema": "payroll"},
    )


class RubricModel(Base):
    __tablename__ = "rubric"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "catalog_id", "catalog_version"],
            [
                "payroll.rubric_catalog.company_id",
                "payroll.rubric_catalog.id",
                "payroll.rubric_catalog.version",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint("kind IN ('EARNING','DEDUCTION','EMPLOYER_CHARGE')", name="kind"),
        {"schema": "payroll"},
    )
    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    catalog_id: Mapped[UUID] = mapped_column(primary_key=True)
    catalog_version: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(50), primary_key=True)
    kind: Mapped[str] = mapped_column(String(24))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)


class VariableEventModel(Base):
    __tablename__ = "variable_event"
    __table_args__ = (
        UniqueConstraint("company_id", "id", "version", name="uq_payroll_variable_revision"),
        ForeignKeyConstraint(
            ["company_id", "catalog_id", "catalog_version", "rubric_code"],
            [
                "payroll.rubric.company_id",
                "payroll.rubric.catalog_id",
                "payroll.rubric.catalog_version",
                "payroll.rubric.code",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("extract(day from competence) = 1", name="competence"),
        Index("ix_payroll_variable_employee_period", "company_id", "employee_id", "competence"),
        {"schema": "payroll"},
    )
    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    id: Mapped[UUID] = mapped_column(primary_key=True)
    employee_id: Mapped[UUID] = mapped_column()
    competence: Mapped[date] = mapped_column(Date)
    catalog_id: Mapped[UUID] = mapped_column()
    catalog_version: Mapped[int] = mapped_column(Integer)
    rubric_code: Mapped[str] = mapped_column(String(50))
    version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)


class PayStubModel(Base):
    __tablename__ = "pay_stub"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "rules_id", "rules_version"],
            [
                "payroll.tax_rule_set.company_id",
                "payroll.tax_rule_set.id",
                "payroll.tax_rule_set.version",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "catalog_id", "catalog_version"],
            [
                "payroll.rubric_catalog.company_id",
                "payroll.rubric_catalog.id",
                "payroll.rubric_catalog.version",
            ],
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "company_id", "id", "employee_id", "competence", name="uq_payroll_stub_scope"
        ),
        CheckConstraint("fingerprint ~ '^[0-9a-f]{64}$'", name="fingerprint"),
        CheckConstraint(
            "extract(day from competence) = 1 AND payment_date >= competence", name="dates"
        ),
        Index("ix_payroll_stub_employee_period", "company_id", "employee_id", "competence"),
        {"schema": "payroll"},
    )
    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    id: Mapped[UUID] = mapped_column(primary_key=True)
    employee_id: Mapped[UUID] = mapped_column()
    competence: Mapped[date] = mapped_column(Date)
    payment_date: Mapped[date] = mapped_column(Date)
    rules_id: Mapped[UUID] = mapped_column()
    rules_version: Mapped[int] = mapped_column(Integer)
    catalog_id: Mapped[UUID] = mapped_column()
    catalog_version: Mapped[int] = mapped_column(Integer)
    fingerprint: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PayrollBatchModel(Base):
    __tablename__ = "payroll_batch"
    __table_args__ = (
        UniqueConstraint("company_id", "id", "competence", name="uq_payroll_batch_period"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("extract(day from competence) = 1", name="competence"),
        CheckConstraint("status IN ('DRAFT','PENDING_APPROVAL','CLOSED')", name="status"),
        CheckConstraint("(status = 'CLOSED') = (closed_by IS NOT NULL)", name="closure"),
        Index("ix_payroll_batch_period_status", "company_id", "competence", "status", "id"),
        {"schema": "payroll"},
    )
    company_id: Mapped[UUID] = mapped_column(
        ForeignKey("admin.company.id", ondelete="RESTRICT"), primary_key=True
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    competence: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(24))
    version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    prepared_by: Mapped[UUID] = mapped_column()
    closed_by: Mapped[UUID | None] = mapped_column()
    contributors: Mapped[list[str]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class StubVariableModel(Base):
    __tablename__ = "stub_variable"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "stub_id"],
            ["payroll.pay_stub.company_id", "payroll.pay_stub.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["company_id", "event_id", "event_version"],
            [
                "payroll.variable_event.company_id",
                "payroll.variable_event.id",
                "payroll.variable_event.version",
            ],
            ondelete="RESTRICT",
        ),
        {"schema": "payroll"},
    )
    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    stub_id: Mapped[UUID] = mapped_column(primary_key=True)
    event_id: Mapped[UUID] = mapped_column(primary_key=True)
    event_version: Mapped[int] = mapped_column(Integer)


class BatchStubModel(Base):
    __tablename__ = "batch_stub"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "batch_id", "competence"],
            [
                "payroll.payroll_batch.company_id",
                "payroll.payroll_batch.id",
                "payroll.payroll_batch.competence",
            ],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["company_id", "stub_id", "employee_id", "competence"],
            [
                "payroll.pay_stub.company_id",
                "payroll.pay_stub.id",
                "payroll.pay_stub.employee_id",
                "payroll.pay_stub.competence",
            ],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("company_id", "stub_id", name="uq_payroll_stub_batch"),
        UniqueConstraint("company_id", "batch_id", "position", name="uq_payroll_batch_position"),
        CheckConstraint("position >= 0", name="position"),
        {"schema": "payroll"},
    )
    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    batch_id: Mapped[UUID] = mapped_column(primary_key=True)
    employee_id: Mapped[UUID] = mapped_column(primary_key=True)
    competence: Mapped[date] = mapped_column(Date)
    stub_id: Mapped[UUID] = mapped_column()
    position: Mapped[int] = mapped_column(Integer)


class TimePeriodInboxModel(Base):
    __tablename__ = "time_period_inbox"
    __table_args__ = (
        UniqueConstraint(
            "company_id", "period_id", "source_version", name="uq_payroll_inbox_period_version"
        ),
        CheckConstraint("source_version >= 1", name="version_positive"),
        CheckConstraint(
            "readiness IN ('READY','CLASSIFICATION_REQUIRED','LEGACY')", name="readiness"
        ),
        CheckConstraint("payload_hash ~ '^[0-9a-f]{64}$'", name="hash"),
        CheckConstraint("extract(day from competence) = 1", name="competence"),
        Index("ix_payroll_inbox_employee_period", "company_id", "employee_id", "competence"),
        {"schema": "payroll"},
    )
    company_id: Mapped[UUID] = mapped_column(
        ForeignKey("admin.company.id", ondelete="RESTRICT"), primary_key=True
    )
    event_id: Mapped[UUID] = mapped_column(primary_key=True)
    period_id: Mapped[UUID] = mapped_column()
    employee_id: Mapped[UUID] = mapped_column()
    competence: Mapped[date] = mapped_column(Date)
    source_version: Mapped[int] = mapped_column(Integer)
    readiness: Mapped[str] = mapped_column(String(32))
    payload_hash: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


__all__ = [
    "BatchStubModel",
    "PayStubModel",
    "PayrollBatchModel",
    "RubricCatalogModel",
    "RubricModel",
    "StubVariableModel",
    "TaxRuleSetModel",
    "TimePeriodInboxModel",
    "VariableEventModel",
]
