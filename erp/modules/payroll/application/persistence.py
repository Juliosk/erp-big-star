"""Framework-free persistence envelopes and repository ports."""

from dataclasses import dataclass, field
from datetime import date
from typing import Protocol
from uuid import UUID

from erp.modules.payroll.application.time_period import TimePeriodDelivery
from erp.modules.payroll.domain import (
    PayrollBatch,
    PayrollTaxRules,
    PayStub,
    RubricCatalog,
    VariablePayrollEvent,
)
from erp.platform.messaging import MessageEnvelope


@dataclass(frozen=True, slots=True)
class PayrollRecord[T]:
    id: UUID
    company_id: UUID
    version: int
    value: T = field(repr=False)


class TaxRuleRepositoryPort(Protocol):
    async def add(
        self, id: UUID, value: PayrollTaxRules, *, actor_id: UUID
    ) -> PayrollRecord[PayrollTaxRules]: ...
    async def get(
        self, id: UUID, *, version: int | None = None
    ) -> PayrollRecord[PayrollTaxRules] | None: ...
    async def save(
        self, id: UUID, value: PayrollTaxRules, *, expected_version: int, actor_id: UUID
    ) -> PayrollRecord[PayrollTaxRules]: ...


class RubricCatalogRepositoryPort(Protocol):
    async def add(
        self, id: UUID, value: RubricCatalog, *, actor_id: UUID
    ) -> PayrollRecord[RubricCatalog]: ...
    async def get(
        self, id: UUID, *, version: int | None = None
    ) -> PayrollRecord[RubricCatalog] | None: ...
    async def save(
        self, id: UUID, value: RubricCatalog, *, expected_version: int, actor_id: UUID
    ) -> PayrollRecord[RubricCatalog]: ...


class VariableEventRepositoryPort(Protocol):
    async def list(
        self, *, employee_id: UUID, competence: date, limit: int = 50, offset: int = 0
    ) -> tuple[PayrollRecord[VariablePayrollEvent], ...]: ...
    async def add(
        self, event: VariablePayrollEvent, *, catalog_id: UUID, catalog_version: int
    ) -> PayrollRecord[VariablePayrollEvent]: ...
    async def get(self, id: UUID) -> PayrollRecord[VariablePayrollEvent] | None: ...
    async def save(
        self, event: VariablePayrollEvent, *, expected_version: int
    ) -> PayrollRecord[VariablePayrollEvent]: ...
    async def delete(self, id: UUID, *, expected_version: int) -> None: ...


class PayStubRepositoryPort(Protocol):
    async def add(
        self,
        stub: PayStub,
        *,
        rules_id: UUID,
        rules_version: int,
        catalog_id: UUID,
        catalog_version: int,
    ) -> PayStub: ...
    async def get(self, id: UUID) -> PayStub | None: ...


class PayrollBatchRepositoryPort(Protocol):
    async def add(self, batch: PayrollBatch) -> PayrollBatch: ...
    async def get(self, id: UUID) -> PayrollBatch | None: ...
    async def save(self, batch: PayrollBatch, *, expected_version: int) -> PayrollBatch: ...
    async def delete(self, id: UUID, *, expected_version: int) -> None: ...
    async def list(
        self, *, competence: date | None = None, limit: int = 50, offset: int = 0
    ) -> tuple[PayrollBatch, ...]: ...


class PayrollInboxRepositoryPort(Protocol):
    async def receive(self, event: MessageEnvelope) -> tuple[bool, TimePeriodDelivery]: ...
    async def get(self, event_id: UUID) -> TimePeriodDelivery | None: ...


__all__ = [
    "PayStubRepositoryPort",
    "PayrollBatchRepositoryPort",
    "PayrollInboxRepositoryPort",
    "PayrollRecord",
    "RubricCatalogRepositoryPort",
    "TaxRuleRepositoryPort",
    "VariableEventRepositoryPort",
]
