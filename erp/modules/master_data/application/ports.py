"""MDM units of work expose pure stores and transaction-bound effects."""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from erp.modules.master_data.application.repositories import (
    BankAccountRepositoryPort,
    BusinessPartnerRepositoryPort,
)


@dataclass(frozen=True, slots=True)
class MdmCommandMetadata:
    request_id: UUID
    correlation_id: UUID
    source_ip: str | None = None


class MdmEffects(Protocol):
    async def record(
        self,
        *,
        entity_type: str,
        entity_id: UUID,
        event: str,
        version: int,
        actor_id: UUID,
        metadata: MdmCommandMetadata,
        before: dict[str, object] | None,
        after: dict[str, object],
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class MdmTransaction:
    partners: BusinessPartnerRepositoryPort
    accounts: BankAccountRepositoryPort
    effects: MdmEffects


class MdmUnitOfWork(Protocol):
    def open(self, company_id: UUID) -> AbstractAsyncContextManager[MdmTransaction]: ...


__all__ = ["MdmCommandMetadata", "MdmEffects", "MdmTransaction", "MdmUnitOfWork"]
