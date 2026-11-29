"""RH-owned read contracts for the payroll composition root, scoped and transaction-bound."""

from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.hr.contracts import ClosedAttendanceEvidence, EmploymentReference
from erp.modules.hr.infrastructure.attendance_store import PostgresAttendanceStore
from erp.modules.hr.infrastructure.models import EmployeeModel
from erp.modules.hr.infrastructure.repositories import (
    EmployeeRepository,
    MonthlyTimesheetRepository,
)
from erp.platform.messaging import MessageEnvelope
from erp.platform.outbox import OutboxEventModel


class PostgresPayrollHrDirectory:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, company_id: UUID, employee_id: UUID) -> EmploymentReference | None:
        await self.session.execute(
            select(EmployeeModel.employee_id)
            .where(EmployeeModel.company_id == company_id, EmployeeModel.employee_id == employee_id)
            .with_for_update()
        )
        employee = await EmployeeRepository(self.session, company_id=company_id).get(employee_id)
        if employee is None:
            return None
        value = employee.value
        return EmploymentReference(
            company_id,
            employee_id,
            value.person_id,
            employee.version,
            value.legal_name,
            value.hired_on,
            value.terminated_on,
        )

    async def options(self, company_id: UUID) -> tuple[EmploymentReference, ...]:
        rows = await self.session.scalars(
            select(EmployeeModel)
            .where(EmployeeModel.company_id == company_id)
            .order_by(EmployeeModel.legal_name, EmployeeModel.employee_id)
            .limit(100)
        )
        return tuple(
            EmploymentReference(
                company_id,
                row.employee_id,
                row.person_id,
                row.version,
                row.legal_name,
                row.hired_on,
                row.terminated_on,
            )
            for row in rows
        )

    async def event(self, company_id: UUID, event_id: UUID) -> MessageEnvelope | None:
        row = await self.session.scalar(
            select(OutboxEventModel).where(
                OutboxEventModel.event_id == event_id,
                OutboxEventModel.event_type == "TimePeriodClosed",
                OutboxEventModel.source_module == "hr",
                OutboxEventModel.payload["company_id"].astext == str(company_id),
            )
        )
        return None if row is None else MessageEnvelope.model_validate(row.payload)

    async def evidence(
        self, company_id: UUID, employee_id: UUID, competence: date
    ) -> ClosedAttendanceEvidence | None:
        sheet = await MonthlyTimesheetRepository(self.session, company_id=company_id).get(
            employee_id, competence
        )
        data = await PostgresAttendanceStore(self.session, company_id).assessment(
            employee_id, competence
        )
        if sheet is None or sheet.value.closed_by is None or data is None:
            return None
        return ClosedAttendanceEvidence(
            company_id,
            employee_id,
            competence,
            sheet.version,
            data["source_hash"],
            sheet.value.closed_by,
            data["policy"]["reference"],
            len(data["days"]),
            sum(d["worked_seconds"] for d in data["days"]),
            sum(d["credited_seconds"] for d in data["days"]),
            sum(d["night_seconds"] for d in data["days"]),
            sum(max(0, d["balance_seconds"]) for d in data["days"]),
            sum(max(0, -d["balance_seconds"]) for d in data["days"]),
            sum(max(0, e["seconds"]) for e in data["bank_entries"]),
            sum(max(0, -e["seconds"]) for e in data["bank_entries"]),
        )

    async def events(
        self, company_id: UUID, limit: int, offset: int
    ) -> tuple[dict[str, object], ...]:
        rows = await self.session.scalars(
            select(OutboxEventModel)
            .where(
                OutboxEventModel.event_type == "TimePeriodClosed",
                OutboxEventModel.source_module == "hr",
                OutboxEventModel.payload["company_id"].astext == str(company_id),
            )
            .order_by(OutboxEventModel.occurred_at.desc(), OutboxEventModel.id)
            .limit(limit)
            .offset(offset)
        )
        return tuple(
            {
                "id": str(row.event_id),
                "employee_id": row.payload["payload"]["employee_id"],
                "competence": row.payload["payload"]["competence"],
                "version": row.payload["payload"]["version"],
            }
            for row in rows
        )


__all__ = ["PostgresPayrollHrDirectory"]
