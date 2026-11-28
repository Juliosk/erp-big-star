"""Bounded HTTP inputs; pure domain validation remains authoritative."""

from datetime import date, datetime, time
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

from erp.modules.hr.domain import Employee, WorkInterval, WorkSchedule
from erp.modules.hr.domain.attendance_policy import (
    AttendancePolicy,
    TimeBankAgreement,
    TimeBankKind,
)
from erp.modules.hr.domain.time_attendance import NightExtensionPolicy


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EmployeeInput(Input):
    employee_id: UUID = Field(default_factory=uuid4)
    person_id: UUID
    registration_number: str = Field(min_length=1, max_length=100)
    legal_name: str = Field(min_length=1, max_length=250)
    hired_on: date
    terminated_on: date | None = None

    def domain(self, company_id: UUID) -> Employee:
        return Employee(company_id=company_id, **self.model_dump())


class EmployeePatch(Input):
    legal_name: str | None = Field(default=None, min_length=1, max_length=250)
    terminated_on: date | None = None


class IntervalInput(Input):
    start: datetime
    end: datetime


class ScheduleInput(Input):
    work_date: date
    zone: str = Field(default="America/Sao_Paulo", max_length=100)
    intervals: list[IntervalInput] = Field(default_factory=list, max_length=16)

    def domain(self, company_id: UUID, employee_id: UUID) -> WorkSchedule:
        return WorkSchedule(
            company_id,
            employee_id,
            self.work_date,
            ZoneInfo(self.zone),
            tuple(WorkInterval(item.start, item.end) for item in self.intervals),
        )


class BindingInput(Input):
    profile_id: str = Field(min_length=1, max_length=100)
    worker_id: str = Field(pattern=r"^[0-9]{11}$", repr=False)
    valid_from: date
    valid_until: date | None = None


class BankInput(Input):
    reference: str = Field(min_length=1, max_length=200)
    kind: TimeBankKind
    valid_from: date
    valid_until: date
    compensation_months: int = Field(ge=0, le=12)
    allow_debits: bool = False


class PolicyInput(Input):
    reference: str = Field(min_length=1, max_length=200)
    zone: str = Field(default="America/Sao_Paulo", max_length=100)
    day_boundary: time = time(0)
    night_extension: NightExtensionPolicy = NightExtensionPolicy.REVIEW
    night_justification: str = Field(default="", max_length=2000)
    bank: BankInput | None = None

    def domain(self) -> AttendancePolicy:
        return AttendancePolicy(
            self.reference,
            ZoneInfo(self.zone),
            self.day_boundary,
            self.night_extension,
            self.night_justification,
            None if self.bank is None else TimeBankAgreement(**self.bank.model_dump()),
        )


class SyncInput(Input):
    profile_id: str = Field(min_length=1, max_length=100)
    initial_nsr: int = Field(default=1, ge=1, le=999_999_999)
