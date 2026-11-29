"""Append-only definition revisions. Referenced statutory/catalog versions never drift."""

from typing import cast
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.payroll.application.persistence import PayrollRecord
from erp.modules.payroll.domain import PayrollError, PayrollTaxRules, RubricCatalog
from erp.modules.payroll.domain.values import identity, integer
from erp.modules.payroll.infrastructure.codec import digest, restored, snapshot
from erp.modules.payroll.infrastructure.common import changed, constraints, scope
from erp.modules.payroll.infrastructure.models import (
    RubricCatalogModel,
    RubricModel,
    TaxRuleSetModel,
)


class _DefinitionRepository[T: (PayrollTaxRules, RubricCatalog)]:
    model: type[TaxRuleSetModel] | type[RubricCatalogModel]
    kind: type[T]

    def __init__(self, session: AsyncSession, *, company_id: UUID) -> None:
        identity(company_id)
        self.session, self.company_id = session, company_id

    async def get(self, id: UUID, *, version: int | None = None) -> PayrollRecord[T] | None:
        identity(id)
        query = select(self.model).where(
            self.model.company_id == self.company_id, self.model.id == id
        )
        if version is not None:
            integer(version, minimum=1)
            query = query.where(self.model.version == version)
        row = cast(
            TaxRuleSetModel | RubricCatalogModel | None,
            await self.session.scalar(query.order_by(self.model.version.desc()).limit(1)),
        )
        if row is None:
            return None
        if digest(row.payload) != row.payload_hash:
            raise PayrollError("Corrupt payroll definition snapshot.")
        value = restored(row.payload, self.kind)
        if isinstance(value, RubricCatalog):
            scope(self.company_id, value.company_id)
            if value.version != row.version:
                raise PayrollError("Stored catalog revision differs from its snapshot.")
        return PayrollRecord(id, self.company_id, row.version, value)

    async def add(self, id: UUID, value: T, *, actor_id: UUID) -> PayrollRecord[T]:
        return await self._insert(id, value, version=1, actor_id=actor_id)

    async def save(
        self, id: UUID, value: T, *, expected_version: int, actor_id: UUID
    ) -> PayrollRecord[T]:
        integer(expected_version, minimum=1)
        current = await self.get(id)
        changed(current if current is not None and current.version == expected_version else None)
        return await self._insert(
            id, value, version=expected_version + 1, actor_id=actor_id, versioned=True
        )

    async def _insert(
        self, id: UUID, value: T, *, version: int, actor_id: UUID, versioned: bool = False
    ) -> PayrollRecord[T]:
        identity(id)
        identity(actor_id)
        if not isinstance(value, self.kind):
            raise PayrollError("Typed payroll definition required.")
        if isinstance(value, RubricCatalog):
            scope(self.company_id, value.company_id)
            if value.version != version:
                raise PayrollError("Catalog version must match its persistent revision.")
            start, end = value.valid_from, value.valid_until
        else:
            rules = value
            start, end = (
                min(rules.inss.valid_from, rules.irrf.valid_from),
                max(rules.inss.valid_until, rules.irrf.valid_until),
            )
            # Index envelope only: competence and cash payment have independent validity axes.
        payload = snapshot(value)
        async with constraints(versioned=versioned):
            self.session.add(
                self.model(
                    company_id=self.company_id,
                    id=id,
                    version=version,
                    valid_from=start,
                    valid_until=end,
                    payload=payload,
                    payload_hash=digest(payload),
                    created_by=actor_id,
                )
            )
            await self.session.flush()
            if isinstance(value, RubricCatalog):
                self.session.add_all(
                    RubricModel(
                        company_id=self.company_id,
                        catalog_id=id,
                        catalog_version=version,
                        code=r.code,
                        kind=r.kind.value,
                        payload=snapshot(r),
                    )
                    for r in value.rubrics
                )
                await self.session.flush()
        return PayrollRecord(id, self.company_id, version, value)


class TaxRuleRepository(_DefinitionRepository[PayrollTaxRules]):
    model = TaxRuleSetModel
    kind = PayrollTaxRules


class RubricCatalogRepository(_DefinitionRepository[RubricCatalog]):
    model = RubricCatalogModel
    kind = RubricCatalog


__all__ = ["RubricCatalogRepository", "TaxRuleRepository"]
