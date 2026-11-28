"""Persistence ports expose only pure MDM vocabulary and caller-owned units of work."""

from typing import Protocol
from uuid import UUID

from erp.modules.master_data.domain import (
    BankAccount,
    BankAccountStatus,
    BusinessPartner,
    PartnerRole,
    PartnerStatus,
    PixKey,
    TaxIdentity,
)


class BusinessPartnerRepositoryPort(Protocol):
    async def add(self, partner: BusinessPartner, *, actor_id: UUID) -> BusinessPartner: ...

    async def get(
        self, partner_id: UUID, *, for_update: bool = False
    ) -> BusinessPartner | None: ...

    async def list(
        self,
        *,
        role: PartnerRole | None = None,
        tax_identity: TaxIdentity | None = None,
        status: PartnerStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[BusinessPartner, ...]: ...

    async def save(
        self,
        partner: BusinessPartner,
        *,
        expected_version: int,
        actor_id: UUID,
    ) -> BusinessPartner: ...

    async def delete(self, partner_id: UUID, *, expected_version: int, actor_id: UUID) -> None: ...


class BankAccountRepositoryPort(Protocol):
    async def add(self, account: BankAccount, *, actor_id: UUID) -> BankAccount: ...

    async def get(self, account_id: UUID) -> BankAccount | None: ...

    async def list(
        self,
        *,
        partner_id: UUID | None = None,
        status: BankAccountStatus | None = None,
        pix_key: PixKey | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[BankAccount, ...]: ...

    async def save(
        self,
        account: BankAccount,
        *,
        expected_version: int,
        actor_id: UUID,
    ) -> BankAccount: ...

    async def delete(self, account_id: UUID, *, expected_version: int, actor_id: UUID) -> None: ...


__all__ = ["BankAccountRepositoryPort", "BusinessPartnerRepositoryPort"]
