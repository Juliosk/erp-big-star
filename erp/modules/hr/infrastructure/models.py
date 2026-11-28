"""Company-bound ORM mappings for M20 attendance persistence."""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from erp.platform.database import Base


class EmployeeModel(Base):
    __tablename__ = "employee"
    __table_args__ = (
        ForeignKeyConstraint(["company_id"], ["admin.company.id"], ondelete="RESTRICT"),
        Index("uq_hr_employee_registration", "company_id", "registration_number", unique=True),
        CheckConstraint("length(btrim(registration_number)) > 0", name="registration"),
        CheckConstraint("length(btrim(legal_name)) > 0", name="name"),
        CheckConstraint(
            "terminated_on IS NULL OR terminated_on >= hired_on", name="employment_dates"
        ),
        CheckConstraint("version >= 1", name="version"),
        {"schema": "hr"},
    )

    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    employee_id: Mapped[UUID] = mapped_column(primary_key=True)
    person_id: Mapped[UUID] = mapped_column(nullable=False)
    registration_number: Mapped[str] = mapped_column(String(100))
    legal_name: Mapped[str] = mapped_column(String(250))
    hired_on: Mapped[date] = mapped_column(Date)
    terminated_on: Mapped[date | None] = mapped_column(Date)
    version: Mapped[int] = mapped_column(Integer, server_default="1")


class WorkScheduleModel(Base):
    __tablename__ = "work_schedule"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "employee_id"],
            ["hr.employee.company_id", "hr.employee.employee_id"],
            ondelete="RESTRICT",
        ),
        Index("ix_hr_work_schedule_date", "company_id", "work_date", "employee_id"),
        CheckConstraint("jsonb_typeof(snapshot) = 'object'", name="snapshot"),
        CheckConstraint("version >= 1", name="version"),
        {"schema": "hr"},
    )

    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    employee_id: Mapped[UUID] = mapped_column(primary_key=True)
    work_date: Mapped[date] = mapped_column(Date, primary_key=True)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    version: Mapped[int] = mapped_column(Integer, server_default="1")


class RawClockPunchModel(Base):
    __tablename__ = "raw_clock_punch"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "employee_id"],
            ["hr.employee.company_id", "hr.employee.employee_id"],
            ondelete="RESTRICT",
        ),
        Index("ix_hr_punch_employee_instant", "company_id", "employee_id", "occurred_at", "nsr"),
        CheckConstraint("length(btrim(rep_serial)) > 0", name="rep_serial"),
        CheckConstraint("nsr >= 1", name="nsr"),
        CheckConstraint("date_trunc('second', occurred_at) = occurred_at", name="whole_seconds"),
        {"schema": "hr"},
    )

    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    rep_serial: Mapped[str] = mapped_column(String(200), primary_key=True)
    nsr: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    employee_id: Mapped[UUID] = mapped_column(nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MonthlyTimesheetModel(Base):
    __tablename__ = "monthly_timesheet"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "employee_id"],
            ["hr.employee.company_id", "hr.employee.employee_id"],
            ondelete="RESTRICT",
        ),
        Index("ix_hr_timesheet_competence", "company_id", "competence", "closed_by"),
        CheckConstraint("extract(day FROM competence) = 1", name="competence"),
        CheckConstraint("version >= 1", name="version"),
        CheckConstraint("jsonb_typeof(snapshot) = 'object'", name="snapshot"),
        CheckConstraint("jsonb_typeof(adjusted_by) = 'array'", name="adjustment_authors"),
        CheckConstraint(
            "closed_by IS NULL OR (closed_by <> prepared_by "
            "AND NOT (adjusted_by @> jsonb_build_array(closed_by::text)))",
            name="sod",
        ),
        {"schema": "hr"},
    )

    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    employee_id: Mapped[UUID] = mapped_column(primary_key=True)
    competence: Mapped[date] = mapped_column(Date, primary_key=True)
    prepared_by: Mapped[UUID] = mapped_column(nullable=False)
    adjusted_by: Mapped[list[str]] = mapped_column(JSONB)
    closed_by: Mapped[UUID | None] = mapped_column(nullable=True)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    version: Mapped[int] = mapped_column(Integer, server_default="1")


__all__ = ["EmployeeModel", "MonthlyTimesheetModel", "RawClockPunchModel", "WorkScheduleModel"]
