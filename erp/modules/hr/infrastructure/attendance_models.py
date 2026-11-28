"""Ingestion provenance, external identities and time-bank evidence."""

from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, Date, ForeignKeyConstraint, Integer, LargeBinary, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from erp.platform.database import Base


class RepBindingModel(Base):
    __tablename__ = "rep_employee_binding"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "employee_id"],
            ["hr.employee.company_id", "hr.employee.employee_id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("valid_until IS NULL OR valid_until >= valid_from", name="validity"),
        {"schema": "hr"},
    )
    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    rep_serial: Mapped[str] = mapped_column(String(200), primary_key=True)
    worker_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    valid_from: Mapped[date] = mapped_column(Date, primary_key=True)
    valid_until: Mapped[date | None] = mapped_column(Date)
    employee_id: Mapped[UUID] = mapped_column(nullable=False)


class RepImportModel(Base):
    __tablename__ = "rep_import"
    __table_args__ = (
        ForeignKeyConstraint(["company_id"], ["admin.company.id"], ondelete="RESTRICT"),
        {"schema": "hr"},
    )
    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    rep_serial: Mapped[str] = mapped_column(String(200), primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    original: Mapped[bytes] = mapped_column(LargeBinary)
    layout: Mapped[str] = mapped_column(String(3))


class AttendanceAssessmentModel(Base):
    __tablename__ = "attendance_assessment"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "employee_id", "competence"],
            [
                "hr.monthly_timesheet.company_id",
                "hr.monthly_timesheet.employee_id",
                "hr.monthly_timesheet.competence",
            ],
            ondelete="RESTRICT",
        ),
        {"schema": "hr"},
    )
    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    employee_id: Mapped[UUID] = mapped_column(primary_key=True)
    competence: Mapped[date] = mapped_column(Date, primary_key=True)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)


class TimeBankEntryModel(Base):
    __tablename__ = "time_bank_entry"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "employee_id", "competence"],
            [
                "hr.monthly_timesheet.company_id",
                "hr.monthly_timesheet.employee_id",
                "hr.monthly_timesheet.competence",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint("seconds <> 0 AND expires_on >= work_date", name="entry"),
        {"schema": "hr"},
    )
    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    employee_id: Mapped[UUID] = mapped_column(primary_key=True)
    competence: Mapped[date] = mapped_column(Date, primary_key=True)
    work_date: Mapped[date] = mapped_column(Date, primary_key=True)
    seconds: Mapped[int] = mapped_column(Integer)
    expires_on: Mapped[date] = mapped_column(Date)
    agreement_reference: Mapped[str] = mapped_column(String(200))


__all__ = ["AttendanceAssessmentModel", "RepBindingModel", "RepImportModel", "TimeBankEntryModel"]
