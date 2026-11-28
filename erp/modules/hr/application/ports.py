"""Framework-neutral transaction and persistence contracts for M20 use cases."""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Protocol
from uuid import UUID

from erp.modules.hr.application.persistence import HrRecord
from erp.modules.hr.domain import Employee, MonthlyTimesheet, RawClockPunch, WorkSchedule


@dataclass(frozen=True, slots=True)
class HrCommandMetadata:
    request_id: UUID
    correlation_id: UUID
    source_ip: str | None = None


class EmployeeStore(Protocol):
    async def add(self, employee: Employee) -> HrRecord[Employee]: ...
    async def get(self, employee_id: UUID) -> HrRecord[Employee] | None: ...
    async def save(self, employee: Employee, *, expected_version: int) -> HrRecord[Employee]: ...


class ScheduleStore(Protocol):
    async def add(self, schedule: WorkSchedule) -> HrRecord[WorkSchedule]: ...
    async def get(self, employee_id: UUID, work_date: date) -> HrRecord[WorkSchedule] | None: ...
    async def save(
        self, schedule: WorkSchedule, *, expected_version: int
    ) -> HrRecord[WorkSchedule]: ...


class PunchStore(Protocol):
    async def add(self, punch: RawClockPunch) -> bool: ...
    async def list(
        self, employee_id: UUID, *, start: datetime, end: datetime
    ) -> tuple[RawClockPunch, ...]: ...


class TimesheetStore(Protocol):
    async def add(self, sheet: MonthlyTimesheet) -> HrRecord[MonthlyTimesheet]: ...
    async def get(
        self, employee_id: UUID, competence: date
    ) -> HrRecord[MonthlyTimesheet] | None: ...
    async def save(
        self, sheet: MonthlyTimesheet, *, expected_version: int
    ) -> HrRecord[MonthlyTimesheet]: ...


class AttendanceStore(Protocol):
    async def lock_employee(self, employee_id: UUID) -> None: ...
    async def bind(
        self,
        *,
        rep_serial: str,
        worker_id: str,
        employee_id: UUID,
        valid_from: date,
        valid_until: date | None,
    ) -> bool: ...
    async def resolve(self, rep_serial: str, worker_id: str, on: date) -> UUID: ...
    async def archive(self, rep_serial: str, original: bytes, layout: str) -> tuple[str, bool]: ...
    async def assessment(self, employee_id: UUID, competence: date) -> dict[str, Any] | None: ...
    async def save_assessment(
        self, employee_id: UUID, competence: date, snapshot: dict[str, Any]
    ) -> None: ...
    async def post_bank(
        self, employee_id: UUID, competence: date, entries: list[dict[str, Any]]
    ) -> None: ...
    async def bank(self, employee_id: UUID) -> tuple[dict[str, Any], ...]: ...
    async def closed_periods(self, employee_id: UUID) -> tuple[date, ...]: ...


class HrEffects(Protocol):
    async def record(
        self,
        *,
        entity_id: UUID,
        operation: str,
        actor_id: UUID,
        metadata: HrCommandMetadata,
        before: dict[str, Any] | None,
        after: dict[str, Any],
        event: str | None = None,
        version: int = 1,
    ) -> None: ...


@dataclass(frozen=True)
class HrTransaction:
    employees: EmployeeStore
    schedules: ScheduleStore
    punches: PunchStore
    sheets: TimesheetStore
    attendance: AttendanceStore
    effects: HrEffects


class HrUnitOfWork(Protocol):
    def open(self, company_id: UUID) -> AbstractAsyncContextManager[HrTransaction]: ...


__all__ = ["HrCommandMetadata", "HrEffects", "HrTransaction", "HrUnitOfWork"]
