"""Banking mutations require LEVEL_3 authorization and never execute payments."""

from collections.abc import Callable
from dataclasses import replace
from uuid import UUID

from erp.modules.admin.contracts import SecurityContext
from erp.modules.master_data.application.permissions import (
    MDM_BANKING_MANAGE,
    MDM_BANKING_READ,
    MDM_BANKING_READ_SENSITIVE,
    MdmAuthorization,
)
from erp.modules.master_data.application.ports import MdmCommandMetadata, MdmUnitOfWork
from erp.modules.master_data.application.snapshots import snapshot
from erp.modules.master_data.domain import (
    BankAccount,
    BankAccountStatus,
    BankAccountType,
    BankCoordinates,
    InvalidMasterDataStateError,
    MasterDataNotFoundError,
    MasterDataVersionConflictError,
    PixKey,
)
from erp.modules.master_data.domain.validation import version


class BankingService:
    def __init__(self, transactions: MdmUnitOfWork, authorization: MdmAuthorization) -> None:
        self.transactions, self.authorization = transactions, authorization

    async def create(
        self,
        context: SecurityContext,
        company_id: UUID,
        partner_id: UUID,
        coordinates: BankCoordinates,
        account_type: BankAccountType,
        pix_keys: tuple[PixKey, ...],
        metadata: MdmCommandMetadata,
    ) -> BankAccount:
        await self.authorization.require(context, company_id, MDM_BANKING_MANAGE)
        async with self.transactions.open(company_id) as tx:
            owner = await tx.partners.get(partner_id, for_update=True)
            if owner is None:
                raise MasterDataNotFoundError("Partner not found.")
            account = replace(
                BankAccount.create(
                    partner=owner, coordinates=coordinates, account_type=account_type
                ),
                pix_keys=pix_keys,
            )
            await tx.accounts.add(account, actor_id=context.principal.user_id)
            await tx.effects.record(
                entity_type="bank_account",
                entity_id=account.id,
                event="BankAccountCreated",
                version=account.version,
                actor_id=context.principal.user_id,
                metadata=metadata,
                before=None,
                after=snapshot(account),
            )
            return account

    async def get(
        self,
        context: SecurityContext,
        company_id: UUID,
        account_id: UUID,
        *,
        sensitive: bool = False,
    ) -> BankAccount:
        await self.authorization.require(context, company_id, MDM_BANKING_READ)
        if sensitive:
            await self.authorization.require(context, company_id, MDM_BANKING_READ_SENSITIVE)
        async with self.transactions.open(company_id) as tx:
            value = await tx.accounts.get(account_id)
            if value is None:
                raise MasterDataNotFoundError("Bank account not found.")
            return value

    async def list(
        self,
        context: SecurityContext,
        company_id: UUID,
        *,
        partner_id: UUID | None = None,
        status: BankAccountStatus | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> tuple[BankAccount, ...]:
        await self.authorization.require(context, company_id, MDM_BANKING_READ)
        async with self.transactions.open(company_id) as tx:
            return await tx.accounts.list(
                partner_id=partner_id, status=status, limit=limit, offset=offset
            )

    async def update(
        self,
        context: SecurityContext,
        company_id: UUID,
        account_id: UUID,
        coordinates: BankCoordinates,
        account_type: BankAccountType,
        expected_version: int,
        metadata: MdmCommandMetadata,
    ) -> BankAccount:
        def change(current: BankAccount) -> BankAccount:
            if current.status is not BankAccountStatus.ACTIVE:
                raise InvalidMasterDataStateError("Inactive accounts cannot be edited.")
            candidate = replace(current, coordinates=coordinates, account_type=account_type)
            return (
                current if candidate == current else replace(candidate, version=current.version + 1)
            )

        return await self._change(
            context,
            company_id,
            account_id,
            expected_version,
            metadata,
            "BankAccountUpdated",
            change,
        )

    async def set_pix_keys(
        self,
        context: SecurityContext,
        company_id: UUID,
        account_id: UUID,
        keys: tuple[PixKey, ...],
        expected_version: int,
        metadata: MdmCommandMetadata,
    ) -> BankAccount:
        def change(current: BankAccount) -> BankAccount:
            if current.status is not BankAccountStatus.ACTIVE:
                raise InvalidMasterDataStateError("Inactive accounts retain their PIX bindings.")
            return (
                current
                if keys == current.pix_keys
                else replace(current, pix_keys=keys, version=current.version + 1)
            )

        return await self._change(
            context,
            company_id,
            account_id,
            expected_version,
            metadata,
            "BankAccountPixKeysChanged",
            change,
        )

    async def deactivate(
        self,
        context: SecurityContext,
        company_id: UUID,
        account_id: UUID,
        expected_version: int,
        metadata: MdmCommandMetadata,
    ) -> BankAccount:
        return await self._change(
            context,
            company_id,
            account_id,
            expected_version,
            metadata,
            "BankAccountDeactivated",
            lambda current: current.deactivate(),
        )

    async def add_pix_key(
        self,
        context: SecurityContext,
        company_id: UUID,
        account_id: UUID,
        key: PixKey,
        expected_version: int,
        metadata: MdmCommandMetadata,
    ) -> BankAccount:
        return await self._change(
            context,
            company_id,
            account_id,
            expected_version,
            metadata,
            "BankAccountPixKeysChanged",
            lambda current: current.add_pix_key(key),
        )

    async def _change(
        self,
        context: SecurityContext,
        company_id: UUID,
        account_id: UUID,
        expected_version: int,
        metadata: MdmCommandMetadata,
        event: str,
        change: Callable[[BankAccount], BankAccount],
    ) -> BankAccount:
        await self.authorization.require(context, company_id, MDM_BANKING_MANAGE)
        version(expected_version)
        async with self.transactions.open(company_id) as tx:
            current = await tx.accounts.get(account_id)
            if current is None:
                raise MasterDataNotFoundError("Bank account not found.")
            if current.version != expected_version:
                raise MasterDataVersionConflictError("The bank account revision has changed.")
            candidate = change(current)
            if candidate == current:
                return current
            await tx.accounts.save(
                candidate, expected_version=expected_version, actor_id=context.principal.user_id
            )
            await tx.effects.record(
                entity_type="bank_account",
                entity_id=account_id,
                event=event,
                version=candidate.version,
                actor_id=context.principal.user_id,
                metadata=metadata,
                before=snapshot(current),
                after=snapshot(candidate),
            )
            return candidate


__all__ = ["BankingService"]
