"""Transaction-neutral ports for operational revisions, queries, Audit/Outbox and deduplication."""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Protocol
from uuid import UUID

from erp.modules.hr.contracts import ClosedAttendanceEvidence, EmploymentReference
from erp.modules.payroll.application.persistence import (
    PayrollBatchRepositoryPort,
    PayrollInboxRepositoryPort,
    PayStubRepositoryPort,
    RubricCatalogRepositoryPort,
    TaxRuleRepositoryPort,
    VariableEventRepositoryPort,
)
from erp.platform.messaging import MessageEnvelope


@dataclass(frozen=True, slots=True)
class PayrollMetadata:
    request_id: UUID
    correlation_id: UUID
    source_ip: str | None = None


@dataclass(frozen=True, slots=True)
class OperationalRevision:
    id: UUID
    company_id: UUID
    kind: str
    version: int
    status: str
    prepared_by: UUID
    approved_by: UUID | None
    contributors: frozenset[UUID]
    payload: dict[str, Any] = field(repr=False)


class RevisionStore(Protocol):
    async def get(
        self, kind: str, id: UUID, *, version: int | None = None
    ) -> OperationalRevision | None: ...
    async def append(
        self,
        kind: str,
        id: UUID,
        *,
        payload: dict[str, Any],
        actor: UUID,
        expected_version: int | None,
        approve: bool = False,
    ) -> OperationalRevision: ...


class PayrollDirectory(Protocol):
    async def events(
        self, company_id: UUID, limit: int, offset: int
    ) -> tuple[dict[str, object], ...]: ...
    async def employees(self, company_id: UUID) -> tuple[dict[str, Any], ...]: ...
    async def beneficiaries(self, company_id: UUID, cpf: str) -> tuple[dict[str, Any], ...]: ...
    async def receipts(self, company_id: UUID, batch_id: UUID) -> tuple[dict[str, Any], ...]: ...
    async def employment(
        self, company_id: UUID, employee_id: UUID
    ) -> EmploymentReference | None: ...
    async def event(self, company_id: UUID, event_id: UUID) -> MessageEnvelope | None: ...
    async def evidence(
        self, company_id: UUID, employee_id: UUID, competence: date
    ) -> ClosedAttendanceEvidence | None: ...
    async def banking(
        self, company_id: UUID, partner_id: UUID, account_id: UUID, cpf: str, pix_key: str | None
    ) -> dict[str, Any]: ...


class PayrollOperations(Protocol):
    async def assign(self, *, batch_id: UUID, event_id: UUID, stub_id: UUID) -> None: ...
    async def list(
        self, kind: str, *, filters: dict[str, Any], limit: int, offset: int
    ) -> tuple[dict[str, Any], ...]: ...
    async def bind_calculation(
        self,
        *,
        stub_id: UUID,
        employee_id: UUID,
        enrollment_version: int,
        event_id: UUID,
        classification_version: int | None,
        history_reference: str,
    ) -> None: ...
    async def calculation(self, stub_id: UUID) -> dict[str, Any]: ...
    async def handoff(
        self, *, batch_id: UUID, stub_id: UUID, request_id: UUID, payload: dict[str, Any]
    ) -> None: ...
    async def record(
        self,
        *,
        entity_id: UUID,
        operation: str,
        actor_id: UUID | None,
        metadata: PayrollMetadata,
        after: dict[str, Any],
        version: int,
        event_payload: dict[str, Any] | None = None,
    ) -> None: ...
    async def claim(
        self, *, actor: UUID, operation: str, key: str, payload: dict[str, Any]
    ) -> tuple[UUID, dict[str, Any] | None]: ...
    async def complete(self, id: UUID, body: dict[str, Any]) -> None: ...


@dataclass(frozen=True)
class PayrollTransaction:
    taxes: TaxRuleRepositoryPort
    catalogs: RubricCatalogRepositoryPort
    variables: VariableEventRepositoryPort
    batches: PayrollBatchRepositoryPort
    stubs: PayStubRepositoryPort
    inbox: PayrollInboxRepositoryPort
    revisions: RevisionStore
    directory: PayrollDirectory
    operations: PayrollOperations


class PayrollUnitOfWork(Protocol):
    def open(self, company_id: UUID) -> AbstractAsyncContextManager[PayrollTransaction]: ...


__all__ = [
    "OperationalRevision",
    "PayrollDirectory",
    "PayrollMetadata",
    "PayrollOperations",
    "PayrollTransaction",
    "PayrollUnitOfWork",
    "RevisionStore",
]
