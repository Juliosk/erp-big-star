"""Company-scoped ingestion and assessment persistence under caller transactions."""

import hashlib
from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.hr.domain.persistence_errors import HrConflictError
from erp.modules.hr.infrastructure.attendance_models import (
    AttendanceAssessmentModel,
    RepBindingModel,
    RepImportModel,
    TimeBankEntryModel,
)
from erp.modules.hr.infrastructure.models import EmployeeModel, MonthlyTimesheetModel


class PostgresAttendanceStore:
    def __init__(self, session: AsyncSession, company_id: UUID) -> None:
        self._session, self._company_id = session, company_id

    async def lock_employee(self, employee_id: UUID) -> None:
        employee = await self._session.scalar(
            select(EmployeeModel.employee_id)
            .where(
                EmployeeModel.company_id == self._company_id,
                EmployeeModel.employee_id == employee_id,
            )
            .with_for_update()
        )
        if employee is None:
            raise HrConflictError("The employment record was not found in this company.")

    async def bind(
        self,
        *,
        rep_serial: str,
        worker_id: str,
        employee_id: UUID,
        valid_from: date,
        valid_until: date | None,
    ) -> bool:
        lock = int.from_bytes(
            hashlib.sha256(f"{self._company_id}/{rep_serial}/{worker_id}".encode()).digest()[:8],
            signed=True,
        )
        await self._session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock})
        existing = tuple(
            await self._session.scalars(
                select(RepBindingModel).where(
                    RepBindingModel.company_id == self._company_id,
                    RepBindingModel.rep_serial == rep_serial,
                    RepBindingModel.worker_id == worker_id,
                )
            )
        )
        for binding in existing:
            if (binding.employee_id, binding.valid_from, binding.valid_until) == (
                employee_id,
                valid_from,
                valid_until,
            ):
                return False
            if valid_from <= (binding.valid_until or date.max) and binding.valid_from <= (
                valid_until or date.max
            ):
                raise HrConflictError("REP employee bindings overlap.")
        self._session.add(
            RepBindingModel(
                company_id=self._company_id,
                rep_serial=rep_serial,
                worker_id=worker_id,
                employee_id=employee_id,
                valid_from=valid_from,
                valid_until=valid_until,
            )
        )
        await self._session.flush()
        return True

    async def resolve(self, rep_serial: str, worker_id: str, on: date) -> UUID:
        employees = tuple(
            await self._session.scalars(
                select(RepBindingModel.employee_id).where(
                    RepBindingModel.company_id == self._company_id,
                    RepBindingModel.rep_serial == rep_serial,
                    RepBindingModel.worker_id == worker_id,
                    RepBindingModel.valid_from <= on,
                    (RepBindingModel.valid_until.is_(None)) | (RepBindingModel.valid_until >= on),
                )
            )
        )
        if len(employees) != 1:
            raise HrConflictError("The REP worker identity has no unique effective binding.")
        return employees[0]

    async def archive(self, rep_serial: str, original: bytes, layout: str) -> tuple[str, bool]:
        digest = hashlib.sha256(original).hexdigest()
        inserted = await self._session.scalar(
            insert(RepImportModel)
            .values(
                company_id=self._company_id,
                rep_serial=rep_serial,
                sha256=digest,
                original=original,
                layout=layout,
            )
            .on_conflict_do_nothing()
            .returning(RepImportModel.sha256)
        )
        return digest, inserted is not None

    async def assessment(self, employee_id: UUID, competence: date) -> dict[str, Any] | None:
        return await self._session.scalar(
            select(AttendanceAssessmentModel.snapshot).where(
                AttendanceAssessmentModel.company_id == self._company_id,
                AttendanceAssessmentModel.employee_id == employee_id,
                AttendanceAssessmentModel.competence == competence,
            )
        )

    async def save_assessment(
        self, employee_id: UUID, competence: date, snapshot: dict[str, Any]
    ) -> None:
        statement = insert(AttendanceAssessmentModel).values(
            company_id=self._company_id,
            employee_id=employee_id,
            competence=competence,
            snapshot=snapshot,
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=["company_id", "employee_id", "competence"],
                set_={"snapshot": statement.excluded.snapshot},
            )
        )

    async def post_bank(
        self, employee_id: UUID, competence: date, entries: list[dict[str, Any]]
    ) -> None:
        for entry in entries:
            self._session.add(
                TimeBankEntryModel(
                    company_id=self._company_id,
                    employee_id=employee_id,
                    competence=competence,
                    work_date=date.fromisoformat(entry["work_date"]),
                    seconds=entry["seconds"],
                    expires_on=date.fromisoformat(entry["expires_on"]),
                    agreement_reference=entry["agreement_reference"],
                )
            )
        await self._session.flush()

    async def bank(self, employee_id: UUID) -> tuple[dict[str, Any], ...]:
        entries = await self._session.scalars(
            select(TimeBankEntryModel)
            .where(
                TimeBankEntryModel.company_id == self._company_id,
                TimeBankEntryModel.employee_id == employee_id,
            )
            .order_by(TimeBankEntryModel.work_date)
        )
        return tuple(
            {
                "competence": entry.competence.isoformat(),
                "work_date": entry.work_date.isoformat(),
                "seconds": entry.seconds,
                "expires_on": entry.expires_on.isoformat(),
                "agreement_reference": entry.agreement_reference,
            }
            for entry in entries
        )

    async def closed_periods(self, employee_id: UUID) -> tuple[date, ...]:
        return tuple(
            await self._session.scalars(
                select(MonthlyTimesheetModel.competence).where(
                    MonthlyTimesheetModel.company_id == self._company_id,
                    MonthlyTimesheetModel.employee_id == employee_id,
                    MonthlyTimesheetModel.closed_by.is_not(None),
                )
            )
        )
