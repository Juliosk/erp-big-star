"""Append-only payslips with exact, immutable definition and variable-event references."""

from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.payroll.domain import PayrollError, PayStub
from erp.modules.payroll.domain.values import identity
from erp.modules.payroll.infrastructure.codec import restored, snapshot
from erp.modules.payroll.infrastructure.common import constraints, pagination, scope
from erp.modules.payroll.infrastructure.definition_repository import (
    RubricCatalogRepository,
    TaxRuleRepository,
)
from erp.modules.payroll.infrastructure.models import PayStubModel as Model
from erp.modules.payroll.infrastructure.models import StubVariableModel
from erp.modules.payroll.infrastructure.variable_repository import VariableEventRepository


def map_stub(row: Model) -> PayStub:
    value = restored(row.payload, PayStub)
    if (
        value.source.id,
        value.source.employee.company_id,
        value.source.employee.employee_id,
        value.source.attendance.competence,
        value.source.payment_date,
        value.fingerprint,
    ) != (
        row.id,
        row.company_id,
        row.employee_id,
        row.competence,
        row.payment_date,
        row.fingerprint,
    ):
        raise PayrollError("Stored payslip scope or fingerprint is inconsistent.")
    return value


class PayStubRepository:
    def __init__(self, session: AsyncSession, *, company_id: UUID) -> None:
        identity(company_id)
        self.session, self.company_id = session, company_id

    async def add(
        self,
        stub: PayStub,
        *,
        rules_id: UUID,
        rules_version: int,
        catalog_id: UUID,
        catalog_version: int,
    ) -> PayStub:
        scope(self.company_id, stub.source.employee.company_id)
        rules = await TaxRuleRepository(self.session, company_id=self.company_id).get(
            rules_id, version=rules_version
        )
        catalog = await RubricCatalogRepository(self.session, company_id=self.company_id).get(
            catalog_id, version=catalog_version
        )
        if (
            rules is None
            or rules.value != stub.rules
            or catalog is None
            or catalog.value != stub.source.catalog
        ):
            raise PayrollError("Payslip definitions do not match the persisted company revisions.")
        events = VariableEventRepository(self.session, company_id=self.company_id)
        links = []
        for event in stub.source.variables:
            stored = await events.get(event.id)
            if stored is None or stored.value != event:
                raise PayrollError("Payslip variable evidence is missing or has changed.")
            links.append(
                StubVariableModel(
                    company_id=self.company_id,
                    stub_id=stub.source.id,
                    event_id=event.id,
                    event_version=stored.version,
                )
            )
        async with constraints():
            self.session.add(
                Model(
                    company_id=self.company_id,
                    id=stub.source.id,
                    employee_id=stub.source.employee.employee_id,
                    competence=stub.source.attendance.competence,
                    payment_date=stub.source.payment_date,
                    rules_id=rules_id,
                    rules_version=rules_version,
                    catalog_id=catalog_id,
                    catalog_version=catalog_version,
                    fingerprint=stub.fingerprint,
                    payload=snapshot(stub),
                )
            )
            await self.session.flush()
            self.session.add_all(links)
            await self.session.flush()
        return stub

    async def get(self, id: UUID) -> PayStub | None:
        identity(id)
        row = await self.session.scalar(
            select(Model).where(Model.company_id == self.company_id, Model.id == id)
        )
        return None if row is None else map_stub(row)

    async def list(
        self,
        *,
        employee_id: UUID | None = None,
        competence: date | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[PayStub, ...]:
        pagination(limit, offset)
        query = select(Model).where(Model.company_id == self.company_id)
        if employee_id is not None:
            identity(employee_id)
            query = query.where(Model.employee_id == employee_id)
        if competence is not None:
            query = query.where(Model.competence == competence)
        return tuple(
            map_stub(row)
            for row in await self.session.scalars(
                query.order_by(Model.competence, Model.id).limit(limit).offset(offset)
            )
        )


__all__ = ["PayStubRepository", "map_stub"]
