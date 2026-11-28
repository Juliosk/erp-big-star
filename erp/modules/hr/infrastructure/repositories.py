"""Tenant-bound repositories, with transactions owned by their caller."""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.hr.application.persistence import HrRecord
from erp.modules.hr.domain import Employee, MonthlyTimesheet, RawClockPunch, WorkSchedule
from erp.modules.hr.domain.persistence_errors import (
    HrConflictError,
    HrScopeError,
    HrVersionConflictError,
    ImmutableTimesheetError,
)
from erp.modules.hr.domain.time_attendance import PunchConflictError
from erp.modules.hr.infrastructure.models import (
    EmployeeModel,
    MonthlyTimesheetModel,
    RawClockPunchModel,
    WorkScheduleModel,
)
from erp.modules.hr.infrastructure.snapshots import (
    employee_values,
    schedule_from_snapshot,
    schedule_snapshot,
    timesheet_from_snapshot,
    timesheet_snapshot,
)


class _ScopedRepository:
    def __init__(self, session: AsyncSession, *, company_id: UUID) -> None:
        if not isinstance(company_id, UUID) or company_id.int == 0:
            raise ValueError("An explicit non-zero company UUID is required.")
        self._session = session
        self._company_id = company_id

    def _scope(self, company_id: UUID) -> None:
        if company_id != self._company_id:
            raise HrScopeError("The aggregate is outside the selected company.")

    async def _insert(self, model: Any) -> None:
        self._session.add(model)
        try:
            await self._session.flush()
        except IntegrityError as error:
            raise HrConflictError("HR identity, registration or reference conflicts.") from error


class EmployeeRepository(_ScopedRepository):
    async def add(self, employee: Employee) -> HrRecord[Employee]:
        self._scope(employee.company_id)
        await self._insert(
            EmployeeModel(
                company_id=employee.company_id,
                employee_id=employee.employee_id,
                version=1,
                **employee_values(employee),
            )
        )
        return HrRecord(employee, 1)

    async def get(self, employee_id: UUID) -> HrRecord[Employee] | None:
        model = await self._session.scalar(
            select(EmployeeModel)
            .where(
                EmployeeModel.company_id == self._company_id,
                EmployeeModel.employee_id == employee_id,
            )
            .execution_options(populate_existing=True)
        )
        if model is None:
            return None
        return HrRecord(
            Employee(
                model.company_id,
                model.employee_id,
                model.person_id,
                model.registration_number,
                model.legal_name,
                model.hired_on,
                model.terminated_on,
            ),
            model.version,
        )

    async def save(self, employee: Employee, *, expected_version: int) -> HrRecord[Employee]:
        self._scope(employee.company_id)
        _version(expected_version)
        try:
            revision = await self._session.scalar(
                update(EmployeeModel)
                .where(
                    EmployeeModel.company_id == self._company_id,
                    EmployeeModel.employee_id == employee.employee_id,
                    EmployeeModel.version == expected_version,
                )
                .values(**employee_values(employee), version=expected_version + 1)
                .returning(EmployeeModel.version)
            )
        except IntegrityError as error:
            raise HrConflictError("Employee registration conflicts.") from error
        return HrRecord(employee, _updated_version(revision))


class WorkScheduleRepository(_ScopedRepository):
    async def add(self, schedule: WorkSchedule) -> HrRecord[WorkSchedule]:
        self._scope(schedule.company_id)
        await self._insert(
            WorkScheduleModel(
                company_id=schedule.company_id,
                employee_id=schedule.employee_id,
                work_date=schedule.work_date,
                snapshot=schedule_snapshot(schedule),
                version=1,
            )
        )
        return HrRecord(schedule, 1)

    async def get(self, employee_id: UUID, work_date: date) -> HrRecord[WorkSchedule] | None:
        model = await self._session.scalar(
            select(WorkScheduleModel)
            .where(
                WorkScheduleModel.company_id == self._company_id,
                WorkScheduleModel.employee_id == employee_id,
                WorkScheduleModel.work_date == work_date,
            )
            .execution_options(populate_existing=True)
        )
        if model is None:
            return None
        return HrRecord(
            schedule_from_snapshot(model.company_id, model.employee_id, model.snapshot),
            model.version,
        )

    async def save(
        self, schedule: WorkSchedule, *, expected_version: int
    ) -> HrRecord[WorkSchedule]:
        self._scope(schedule.company_id)
        _version(expected_version)
        revision = await self._session.scalar(
            update(WorkScheduleModel)
            .where(
                WorkScheduleModel.company_id == self._company_id,
                WorkScheduleModel.employee_id == schedule.employee_id,
                WorkScheduleModel.work_date == schedule.work_date,
                WorkScheduleModel.version == expected_version,
            )
            .values(snapshot=schedule_snapshot(schedule), version=expected_version + 1)
            .returning(WorkScheduleModel.version)
        )
        return HrRecord(schedule, _updated_version(revision))


class RawClockPunchRepository(_ScopedRepository):
    async def add(self, punch: RawClockPunch) -> bool:
        """Return true for a new mark, false for an identical concurrent-safe replay."""
        self._scope(punch.company_id)
        try:
            inserted = await self._session.scalar(
                insert(RawClockPunchModel)
                .values(
                    company_id=punch.company_id,
                    employee_id=punch.employee_id,
                    rep_serial=punch.rep_serial,
                    nsr=punch.nsr,
                    occurred_at=punch.occurred_at,
                )
                .on_conflict_do_nothing(index_elements=["company_id", "rep_serial", "nsr"])
                .returning(RawClockPunchModel.nsr)
            )
        except IntegrityError as error:
            raise HrConflictError("The punch references an invalid employment record.") from error
        if inserted is not None:
            return True
        existing = await self.get(punch.rep_serial, punch.nsr)
        if existing != punch:
            raise PunchConflictError("The REP key already identifies a different original mark.")
        return False

    async def get(self, rep_serial: str, nsr: int) -> RawClockPunch | None:
        model = await self._session.scalar(
            select(RawClockPunchModel).where(
                RawClockPunchModel.company_id == self._company_id,
                RawClockPunchModel.rep_serial == rep_serial,
                RawClockPunchModel.nsr == nsr,
            )
        )
        return _punch(model) if model is not None else None

    async def list(
        self, employee_id: UUID, *, start: datetime, end: datetime
    ) -> tuple[RawClockPunch, ...]:
        if start.utcoffset() is None or end.utcoffset() is None or end <= start:
            raise ValueError("An ordered, timezone-aware half-open period is required.")
        models = await self._session.scalars(
            select(RawClockPunchModel)
            .where(
                RawClockPunchModel.company_id == self._company_id,
                RawClockPunchModel.employee_id == employee_id,
                RawClockPunchModel.occurred_at >= start,
                RawClockPunchModel.occurred_at < end,
            )
            .order_by(
                RawClockPunchModel.occurred_at,
                RawClockPunchModel.rep_serial,
                RawClockPunchModel.nsr,
            )
        )
        return tuple(_punch(model) for model in models)


class MonthlyTimesheetRepository(_ScopedRepository):
    async def add(self, sheet: MonthlyTimesheet) -> HrRecord[MonthlyTimesheet]:
        self._scope(sheet.employee.company_id)
        await self._validate_evidence(sheet)
        await self._insert(
            MonthlyTimesheetModel(
                company_id=self._company_id,
                employee_id=sheet.employee.employee_id,
                competence=sheet.competence,
                version=1,
                **_sheet_values(sheet),
            )
        )
        return HrRecord(sheet, 1)

    async def get(self, employee_id: UUID, competence: date) -> HrRecord[MonthlyTimesheet] | None:
        model = await self._session.scalar(
            select(MonthlyTimesheetModel)
            .where(
                MonthlyTimesheetModel.company_id == self._company_id,
                MonthlyTimesheetModel.employee_id == employee_id,
                MonthlyTimesheetModel.competence == competence,
            )
            .execution_options(populate_existing=True)
        )
        if model is None:
            return None
        return HrRecord(
            timesheet_from_snapshot(
                model.company_id,
                model.employee_id,
                model.competence,
                model.prepared_by,
                model.adjusted_by,
                model.closed_by,
                model.snapshot,
            ),
            model.version,
        )

    async def save(
        self, sheet: MonthlyTimesheet, *, expected_version: int
    ) -> HrRecord[MonthlyTimesheet]:
        self._scope(sheet.employee.company_id)
        _version(expected_version)
        current = await self.get(sheet.employee.employee_id, sheet.competence)
        if current is None or current.version != expected_version:
            raise HrVersionConflictError("Timesheet revision is stale.")
        if current.value.closed_by is not None:
            raise ImmutableTimesheetError("A closed attendance snapshot cannot be replaced.")
        if current.value.prepared_by != sheet.prepared_by or not current.value.adjusted_by.issubset(
            sheet.adjusted_by
        ):
            raise HrConflictError("Preparation and adjustment authors must be preserved.")
        await self._validate_evidence(sheet)
        revision = await self._session.scalar(
            update(MonthlyTimesheetModel)
            .where(
                MonthlyTimesheetModel.company_id == self._company_id,
                MonthlyTimesheetModel.employee_id == sheet.employee.employee_id,
                MonthlyTimesheetModel.competence == sheet.competence,
                MonthlyTimesheetModel.version == expected_version,
                MonthlyTimesheetModel.closed_by.is_(None),
            )
            .values(**_sheet_values(sheet), version=expected_version + 1)
            .returning(MonthlyTimesheetModel.version)
        )
        return HrRecord(sheet, _updated_version(revision))

    async def _validate_evidence(self, sheet: MonthlyTimesheet) -> None:
        # Raw marks are immutable in PostgreSQL, so their values cannot drift after this check.
        punches = RawClockPunchRepository(self._session, company_id=self._company_id)
        for day in sheet.days:
            for punch in day.punches:
                if await punches.get(punch.rep_serial, punch.nsr) != punch:
                    raise PunchConflictError(
                        "The timesheet must reference persisted original marks."
                    )


def _punch(model: RawClockPunchModel) -> RawClockPunch:
    return RawClockPunch(
        model.company_id, model.employee_id, model.rep_serial, model.nsr, model.occurred_at
    )


def _sheet_values(sheet: MonthlyTimesheet) -> dict[str, Any]:
    return {
        "prepared_by": sheet.prepared_by,
        "adjusted_by": sorted(str(actor) for actor in sheet.adjusted_by),
        "closed_by": sheet.closed_by,
        "snapshot": timesheet_snapshot(sheet),
    }


def _version(expected: int) -> None:
    if type(expected) is not int or expected < 1:
        raise ValueError("A positive expected version is required.")


def _updated_version(revision: int | None) -> int:
    if revision is None:
        raise HrVersionConflictError(
            "The expected revision is stale or outside the selected company."
        )
    return revision


__all__ = [
    "EmployeeRepository",
    "MonthlyTimesheetRepository",
    "RawClockPunchRepository",
    "WorkScheduleRepository",
]
