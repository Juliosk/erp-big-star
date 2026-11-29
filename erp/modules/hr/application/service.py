"""Authorized M20 use cases with a single state/Audit/Outbox transaction."""

from datetime import date, datetime
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from erp.modules.admin.contracts import SecurityContext
from erp.modules.hr.application.attendance import assess, restore_policy
from erp.modules.hr.application.payroll_summary import allocation_from_snapshot, payroll_summary
from erp.modules.hr.application.permissions import (
    HR_CONTRACT_MANAGE,
    HR_EMPLOYEE_READ,
    HR_TIME_ADJUSTMENT_CREATE,
    HR_TIME_PERIOD_CLOSE,
    HR_TIME_PERIOD_READ,
    HR_TIME_PUNCH_INGEST,
    HR_TIME_SCHEDULE_MANAGE,
    HrAuthorization,
)
from erp.modules.hr.application.persistence import HrRecord
from erp.modules.hr.application.ports import HrCommandMetadata, HrUnitOfWork
from erp.modules.hr.application.rep import RepBatch, RepSource
from erp.modules.hr.domain import Employee, MonthlyTimesheet, RawClockPunch, WorkSchedule
from erp.modules.hr.domain.attendance_policy import AttendancePolicy
from erp.modules.hr.domain.payroll_summary import PayrollAttendanceAllocation
from erp.modules.hr.domain.persistence_errors import (
    HrConflictError,
    HrScopeError,
    HrVersionConflictError,
    ImmutableTimesheetError,
)


class HrApplicationService:
    def __init__(self, transactions: HrUnitOfWork, authorization: HrAuthorization) -> None:
        self._transactions, self._authorization = transactions, authorization

    async def employee(
        self, context: SecurityContext, company_id: UUID, employee_id: UUID
    ) -> HrRecord[Employee] | None:
        await self._authorization.require(context, company_id, HR_EMPLOYEE_READ)
        async with self._transactions.open(company_id) as tx:
            return await tx.employees.get(employee_id)

    async def save_employee(
        self,
        context: SecurityContext,
        employee: Employee,
        metadata: HrCommandMetadata,
        *,
        expected_version: int | None = None,
    ) -> HrRecord[Employee]:
        await self._authorization.require(context, employee.company_id, HR_CONTRACT_MANAGE)
        event: str | None
        async with self._transactions.open(employee.company_id) as tx:
            if expected_version is None:
                saved = await tx.employees.add(employee)
                before = None
                event = "EmployeeAdmitted"
            else:
                await tx.attendance.lock_employee(employee.employee_id)
                current = await tx.employees.get(employee.employee_id)
                assert current is not None
                before = {
                    "version": current.version,
                    "terminated_on": str(current.value.terminated_on),
                }
                saved = await tx.employees.save(employee, expected_version=expected_version)
                event = (
                    "EmployeeTerminated"
                    if current.value.terminated_on is None and employee.terminated_on is not None
                    else None
                )
            await tx.effects.record(
                entity_id=employee.employee_id,
                operation="EmploymentSaved",
                actor_id=context.principal.user_id,
                metadata=metadata,
                before=before,
                after={
                    "employee_id": str(employee.employee_id),
                    "company_id": str(employee.company_id),
                    "person_id": str(employee.person_id),
                    "hired_on": employee.hired_on.isoformat(),
                    "terminated_on": None
                    if employee.terminated_on is None
                    else employee.terminated_on.isoformat(),
                    "version": saved.version,
                },
                event=event,
                version=saved.version,
            )
            return saved

    async def save_schedule(
        self,
        context: SecurityContext,
        schedule: WorkSchedule,
        metadata: HrCommandMetadata,
        *,
        expected_version: int | None = None,
    ) -> HrRecord[WorkSchedule]:
        await self._authorization.require(context, schedule.company_id, HR_TIME_SCHEDULE_MANAGE)
        async with self._transactions.open(schedule.company_id) as tx:
            await tx.attendance.lock_employee(schedule.employee_id)
            employee = await tx.employees.get(schedule.employee_id)
            assert employee is not None
            if schedule.work_date < employee.value.hired_on or (
                employee.value.terminated_on is not None
                and schedule.work_date > employee.value.terminated_on
            ):
                raise HrConflictError("The work schedule is outside employment validity.")
            if schedule.work_date.replace(day=1) in await tx.attendance.closed_periods(
                schedule.employee_id
            ):
                raise ImmutableTimesheetError("The work schedule belongs to a closed competence.")
            current = await tx.schedules.get(schedule.employee_id, schedule.work_date)
            saved = (
                await tx.schedules.add(schedule)
                if expected_version is None
                else await tx.schedules.save(schedule, expected_version=expected_version)
            )
            await tx.effects.record(
                entity_id=schedule.employee_id,
                operation="WorkScheduleSaved",
                actor_id=context.principal.user_id,
                metadata=metadata,
                before=None if current is None else _schedule_state(current),
                after=_schedule_state(saved),
            )
            return saved

    async def bind_rep_employee(
        self,
        context: SecurityContext,
        source: RepSource,
        employee_id: UUID,
        worker_id: str,
        valid_from: date,
        valid_until: date | None,
        metadata: HrCommandMetadata,
    ) -> bool:
        await self._authorization.require(context, source.company_id, HR_CONTRACT_MANAGE)
        if (
            len(worker_id) != 11
            or not worker_id.isascii()
            or not worker_id.isdigit()
            or (valid_until is not None and valid_until < valid_from)
        ):
            raise ValueError("An 11-digit REP worker identity and ordered validity are required.")
        async with self._transactions.open(source.company_id) as tx:
            await tx.attendance.lock_employee(employee_id)
            employee = await tx.employees.get(employee_id)
            assert employee is not None
            if valid_from < employee.value.hired_on or (
                employee.value.terminated_on is not None
                and (valid_until is None or valid_until > employee.value.terminated_on)
            ):
                raise HrConflictError("The binding is outside employment validity.")
            changed = await tx.attendance.bind(
                rep_serial=source.rep_serial,
                worker_id=worker_id,
                employee_id=employee_id,
                valid_from=valid_from,
                valid_until=valid_until,
            )
            if changed:
                await tx.effects.record(
                    entity_id=employee_id,
                    operation="RepEmployeeBound",
                    actor_id=context.principal.user_id,
                    metadata=metadata,
                    before=None,
                    after={"rep_serial": source.rep_serial, "valid_from": valid_from.isoformat()},
                )
            return changed

    async def ingest(
        self,
        context: SecurityContext,
        company_id: UUID,
        batch: RepBatch,
        metadata: HrCommandMetadata,
    ) -> dict[str, Any]:
        await self._authorization.require(context, company_id, HR_TIME_PUNCH_INGEST)
        if batch.source.company_id != company_id:
            raise HrScopeError("The registered REP belongs to another company.")
        async with self._transactions.open(company_id) as tx:
            resolved = [
                (
                    mark,
                    await tx.attendance.resolve(
                        batch.source.rep_serial, mark.worker_id, mark.occurred_at.date()
                    ),
                )
                for mark in batch.punches
            ]
            for employee_id in sorted({employee for _, employee in resolved}, key=str):
                await tx.attendance.lock_employee(employee_id)
            inserted = 0
            late: set[UUID] = set()
            for mark, employee_id in resolved:
                employee = await tx.employees.get(employee_id)
                assert employee is not None
                on = mark.occurred_at.date()
                if on < employee.value.hired_on or (
                    employee.value.terminated_on is not None and on > employee.value.terminated_on
                ):
                    raise HrConflictError(
                        "The REP binding references an inactive employment period."
                    )
                new = await tx.punches.add(
                    RawClockPunch(
                        company_id, employee_id, batch.source.rep_serial, mark.nsr, mark.occurred_at
                    )
                )
                inserted += int(new)
                if new:
                    for competence in await tx.attendance.closed_periods(employee_id):
                        assessment = await tx.attendance.assessment(employee_id, competence)
                        if assessment is not None and datetime.fromisoformat(
                            assessment["period_start"]
                        ) <= mark.occurred_at < datetime.fromisoformat(assessment["period_end"]):
                            late.add(employee_id)
            digest, archived = await tx.attendance.archive(
                batch.source.rep_serial, batch.original, batch.layout
            )
            result = {
                "sha256": digest,
                "rep_serial": batch.source.rep_serial,
                "layout": batch.layout,
                "signature_verification": "NOT_PERFORMED",
                "inserted": inserted,
                "replayed": len(batch.punches) - inserted,
                "late_employee_ids": sorted(str(employee) for employee in late),
            }
            if inserted or archived:
                await tx.effects.record(
                    entity_id=uuid5(
                        NAMESPACE_URL, f"hr/{company_id}/{batch.source.rep_serial}/{digest}"
                    ),
                    operation="RepBatchImported",
                    actor_id=context.principal.user_id,
                    metadata=metadata,
                    before=None,
                    after=result,
                )
            return result

    async def assess_month(
        self,
        context: SecurityContext,
        company_id: UUID,
        employee_id: UUID,
        competence: date,
        policy: AttendancePolicy,
        metadata: HrCommandMetadata,
        *,
        expected_version: int | None = None,
        payroll_allocation: PayrollAttendanceAllocation | None = None,
    ) -> dict[str, Any]:
        await self._authorization.require(context, company_id, HR_TIME_ADJUSTMENT_CREATE)
        async with self._transactions.open(company_id) as tx:
            await tx.attendance.lock_employee(employee_id)
            current = await tx.sheets.get(employee_id, competence)
            if current is not None and current.value.closed_by is not None:
                raise ImmutableTimesheetError("The attendance competence is closed.")
            if (current is None and expected_version is not None) or (
                current is not None and current.version != expected_version
            ):
                raise HrVersionConflictError(
                    "An assessment requires the current timesheet revision."
                )
            sheet, snapshot = await assess(
                tx, employee_id, competence, policy, context.principal.user_id
            )
            snapshot["payroll_summary"] = payroll_summary(
                snapshot,
                competence,
                allocation=payroll_allocation,
                authorized_by=context.principal.user_id,
            )
            saved = (
                await tx.sheets.add(sheet)
                if current is None
                else await tx.sheets.save(sheet, expected_version=current.version)
            )
            snapshot["sheet_version"] = saved.version
            await tx.attendance.save_assessment(employee_id, competence, snapshot)
            await tx.effects.record(
                entity_id=_period_id(company_id, employee_id, competence),
                operation="TimesheetAssessed",
                actor_id=context.principal.user_id,
                metadata=metadata,
                before=None if current is None else {"version": current.version},
                after=snapshot,
            )
            return snapshot

    async def close_month(
        self,
        context: SecurityContext,
        company_id: UUID,
        employee_id: UUID,
        competence: date,
        expected_version: int,
        metadata: HrCommandMetadata,
    ) -> HrRecord[MonthlyTimesheet]:
        await self._authorization.require(context, company_id, HR_TIME_PERIOD_CLOSE)
        async with self._transactions.open(company_id) as tx:
            await tx.attendance.lock_employee(employee_id)
            current = await tx.sheets.get(employee_id, competence)
            if current is None or current.version != expected_version:
                raise HrVersionConflictError("The timesheet revision is stale.")
            if current.value.closed_by is not None:
                return current
            closed = current.value.close(context.principal.user_id)
            snapshot = await tx.attendance.assessment(employee_id, competence)
            if snapshot is None or snapshot["sheet_version"] != current.version:
                raise HrConflictError("The timesheet has no current assessment.")
            if any(item["blocking"] for item in snapshot["occurrences"]):
                raise HrConflictError("The attendance assessment contains unresolved occurrences.")
            _, refreshed = await assess(
                tx,
                employee_id,
                competence,
                restore_policy(snapshot["policy"]),
                context.principal.user_id,
            )
            if refreshed["source_hash"] != snapshot["source_hash"]:
                raise HrConflictError("Attendance sources changed and require reassessment.")
            saved = await tx.sheets.save(closed, expected_version=current.version)
            await tx.attendance.post_bank(employee_id, competence, snapshot["bank_entries"])
            period_id = _period_id(company_id, employee_id, competence)
            summary = snapshot.get("payroll_summary")
            enriched = payroll_summary(
                snapshot,
                competence,
                allocation=None
                if summary is None or summary["allocation"] is None
                else allocation_from_snapshot(summary["allocation"]),
                authorized_by=None
                if summary is None or summary["authorized_by"] is None
                else UUID(summary["authorized_by"]),
            )
            await tx.effects.record(
                entity_id=period_id,
                operation="TimePeriodClosed",
                actor_id=context.principal.user_id,
                metadata=metadata,
                before={"version": current.version, "closed": False},
                after={
                    "period_id": str(period_id),
                    "company_id": str(company_id),
                    "employee_id": str(employee_id),
                    "competence": competence.isoformat(),
                    "closed_by": str(context.principal.user_id),
                    "version": saved.version,
                    "source_hash": snapshot["source_hash"],
                    "bank_seconds": sum(entry["seconds"] for entry in snapshot["bank_entries"]),
                    "payroll_summary": enriched,
                },
                event="TimePeriodClosed",
                version=saved.version,
            )
            return saved

    async def time_bank(
        self, context: SecurityContext, company_id: UUID, employee_id: UUID
    ) -> tuple[dict[str, Any], ...]:
        await self._authorization.require(context, company_id, HR_TIME_PERIOD_READ)
        async with self._transactions.open(company_id) as tx:
            return await tx.attendance.bank(employee_id)


def _period_id(company_id: UUID, employee_id: UUID, competence: date) -> UUID:
    return uuid5(NAMESPACE_URL, f"hr/{company_id}/{employee_id}/{competence.isoformat()}")


def _schedule_state(record: HrRecord[WorkSchedule]) -> dict[str, Any]:
    return {
        "work_date": record.value.work_date.isoformat(),
        "zone": str(record.value.zone),
        "intervals": [
            {"start": interval.start.isoformat(), "end": interval.end.isoformat()}
            for interval in record.value.intervals
        ],
        "version": record.version,
    }


__all__ = ["HrApplicationService"]
