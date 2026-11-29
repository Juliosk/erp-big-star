"""Mutable unconsumed variable events with CAS and immutable consumed revisions."""

from datetime import date
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.payroll.application.persistence import PayrollRecord
from erp.modules.payroll.domain import (
    PayrollError,
    RubricKind,
    VariablePayrollEvent,
    standard_rubrics,
)
from erp.modules.payroll.domain.values import identity, integer
from erp.modules.payroll.infrastructure.codec import restored, snapshot
from erp.modules.payroll.infrastructure.common import changed, constraints, pagination, scope
from erp.modules.payroll.infrastructure.definition_repository import RubricCatalogRepository
from erp.modules.payroll.infrastructure.models import VariableEventModel as Model


def map_variable(row: Model) -> PayrollRecord[VariablePayrollEvent]:
    value = restored(row.payload, VariablePayrollEvent)
    if (value.company_id, value.id, value.employee_id, value.competence, value.rubric_code) != (
        row.company_id,
        row.id,
        row.employee_id,
        row.competence,
        row.rubric_code,
    ):
        raise PayrollError("Stored variable-event scope differs from its snapshot.")
    return PayrollRecord(row.id, row.company_id, row.version, value)


class VariableEventRepository:
    def __init__(self, session: AsyncSession, *, company_id: UUID) -> None:
        identity(company_id)
        self.session, self.company_id = session, company_id

    async def add(
        self, event: VariablePayrollEvent, *, catalog_id: UUID, catalog_version: int
    ) -> PayrollRecord[VariablePayrollEvent]:
        scope(self.company_id, event.company_id)
        await self._catalog(event, catalog_id, catalog_version)
        async with constraints():
            self.session.add(
                Model(
                    company_id=self.company_id,
                    id=event.id,
                    employee_id=event.employee_id,
                    competence=event.competence,
                    catalog_id=catalog_id,
                    catalog_version=catalog_version,
                    rubric_code=event.rubric_code,
                    version=1,
                    payload=snapshot(event),
                )
            )
            await self.session.flush()
        return PayrollRecord(event.id, self.company_id, 1, event)

    async def get(self, id: UUID) -> PayrollRecord[VariablePayrollEvent] | None:
        identity(id)
        row = await self.session.scalar(
            select(Model).where(Model.company_id == self.company_id, Model.id == id)
        )
        return None if row is None else map_variable(row)

    async def list(
        self, *, employee_id: UUID, competence: date, limit: int = 50, offset: int = 0
    ) -> tuple[PayrollRecord[VariablePayrollEvent], ...]:
        identity(employee_id)
        pagination(limit, offset)
        rows = await self.session.scalars(
            select(Model)
            .where(
                Model.company_id == self.company_id,
                Model.employee_id == employee_id,
                Model.competence == competence,
            )
            .order_by(Model.id)
            .limit(limit)
            .offset(offset)
        )
        return tuple(map_variable(row) for row in rows)

    async def save(
        self, event: VariablePayrollEvent, *, expected_version: int
    ) -> PayrollRecord[VariablePayrollEvent]:
        scope(self.company_id, event.company_id)
        integer(expected_version, minimum=1)
        row = await self.session.scalar(
            select(Model).where(Model.company_id == self.company_id, Model.id == event.id)
        )
        changed(row)
        assert row is not None
        if (event.employee_id, event.competence) != (row.employee_id, row.competence):
            raise PayrollError("Variable event employment/competence cannot change.")
        await self._catalog(event, row.catalog_id, row.catalog_version)
        async with constraints():
            changed(
                (
                    await self.session.execute(
                        update(Model)
                        .where(
                            Model.company_id == self.company_id,
                            Model.id == event.id,
                            Model.version == expected_version,
                        )
                        .values(
                            payload=snapshot(event),
                            rubric_code=event.rubric_code,
                            version=expected_version + 1,
                        )
                        .returning(Model.id)
                    )
                ).scalar_one_or_none()
            )
        return PayrollRecord(event.id, self.company_id, expected_version + 1, event)

    async def delete(self, id: UUID, *, expected_version: int) -> None:
        identity(id)
        integer(expected_version, minimum=1)
        async with constraints():
            changed(
                (
                    await self.session.execute(
                        delete(Model)
                        .where(
                            Model.company_id == self.company_id,
                            Model.id == id,
                            Model.version == expected_version,
                        )
                        .returning(Model.id)
                    )
                ).scalar_one_or_none()
            )

    async def _catalog(self, event: VariablePayrollEvent, id: UUID, version: int) -> None:
        record = await RubricCatalogRepository(self.session, company_id=self.company_id).get(
            id, version=version
        )
        if record is None:
            raise PayrollError("The catalog revision does not exist in this company.")
        record.value.require(self.company_id, event.competence)
        rubric = record.value.get(event.rubric_code)
        if rubric.kind is RubricKind.EMPLOYER_CHARGE or rubric.code in {
            r.code for r in standard_rubrics()
        }:
            raise PayrollError("Variable events cannot override reserved payroll formulas.")


__all__ = ["VariableEventRepository", "map_variable"]
