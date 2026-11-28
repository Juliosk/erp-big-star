"""Tenant-bound banking aggregate; the partner identity is revalidated under lock."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Row, Select, and_, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.master_data.domain import (
    BankAccount,
    BankAccountStatus,
    BankAccountType,
    BankCoordinates,
    MasterDataError,
    MasterDataScopeError,
    PixKey,
    PixKeyKind,
    TaxIdentity,
    TaxIdentityKind,
)
from erp.modules.master_data.domain.validation import identity, version
from erp.modules.master_data.infrastructure.common import (
    advancing,
    changed,
    constraints,
    pagination,
    scope,
)
from erp.modules.master_data.infrastructure.models import BankAccountModel as Bank
from erp.modules.master_data.infrastructure.models import PixKeyModel as Key
from erp.modules.master_data.infrastructure.partner_repository import BusinessPartnerRepository


class BankAccountRepository:
    def __init__(self, session: AsyncSession, *, company_id: UUID) -> None:
        identity(company_id)
        self.session = session
        self.company_id = company_id

    async def add(self, account: BankAccount, *, actor_id: UUID) -> BankAccount:
        scope(self.company_id, account.company_id, actor_id)
        await self._owner(account)
        async with constraints():
            self.session.add(
                Bank(
                    company_id=self.company_id,
                    id=account.id,
                    partner_id=account.partner_id,
                    holder_kind=account.holder_identity.kind.value,
                    holder_country_code=account.holder_identity.country_code,
                    holder_value=account.holder_identity.value,
                    bank_code=account.coordinates.bank_code,
                    ispb=account.coordinates.ispb,
                    branch_number=account.coordinates.branch_number,
                    account_number=account.coordinates.account_number,
                    branch_digit=account.coordinates.branch_digit,
                    account_digit=account.coordinates.account_digit,
                    account_type=account.account_type.value,
                    status=account.status.value,
                    version=account.version,
                    created_by=actor_id,
                    updated_by=actor_id,
                )
            )
            await self.session.flush()
            await self._keys(account)
        return account

    async def get(self, account_id: UUID) -> BankAccount | None:
        identity(account_id)
        records = self._map(
            (await self.session.execute(self._statement().where(Bank.id == account_id))).all()
        )
        return records[0] if records else None

    async def list(
        self,
        *,
        partner_id: UUID | None = None,
        status: BankAccountStatus | None = None,
        pix_key: PixKey | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[BankAccount, ...]:
        pagination(limit, offset)
        identifiers = select(Bank.id).where(Bank.company_id == self.company_id)
        if partner_id is not None:
            identity(partner_id)
            identifiers = identifiers.where(Bank.partner_id == partner_id)
        if status is not None:
            if not isinstance(status, BankAccountStatus):
                raise MasterDataError("A typed bank status filter is required.")
            identifiers = identifiers.where(Bank.status == status.value)
        if pix_key is not None:
            if not isinstance(pix_key, PixKey):
                raise MasterDataError("A typed PIX filter is required.")
            identifiers = identifiers.where(
                select(Key.bank_account_id)
                .where(
                    Key.company_id == self.company_id,
                    Key.bank_account_id == Bank.id,
                    Key.kind == pix_key.kind.value,
                    Key.value == pix_key.value,
                )
                .exists()
            )
        selected = identifiers.order_by(Bank.id).limit(limit).offset(offset)
        return self._map(
            (await self.session.execute(self._statement().where(Bank.id.in_(selected)))).all()
        )

    async def save(
        self,
        account: BankAccount,
        *,
        expected_version: int,
        actor_id: UUID,
    ) -> BankAccount:
        scope(self.company_id, account.company_id, actor_id)
        advancing(account.version, expected_version)
        await self._owner(account)
        async with constraints():
            result = await self.session.execute(
                update(Bank)
                .where(
                    Bank.company_id == self.company_id,
                    Bank.id == account.id,
                    Bank.version == expected_version,
                    Bank.partner_id == account.partner_id,
                    Bank.holder_kind == account.holder_identity.kind.value,
                    Bank.holder_country_code == account.holder_identity.country_code,
                    Bank.holder_value == account.holder_identity.value,
                )
                .values(
                    bank_code=account.coordinates.bank_code,
                    ispb=account.coordinates.ispb,
                    branch_number=account.coordinates.branch_number,
                    account_number=account.coordinates.account_number,
                    branch_digit=account.coordinates.branch_digit,
                    account_digit=account.coordinates.account_digit,
                    account_type=account.account_type.value,
                    status=account.status.value,
                    version=account.version,
                    updated_by=actor_id,
                    updated_at=func.now(),
                )
                .returning(Bank.id)
            )
            changed(result.scalar_one_or_none())
            await self.session.execute(
                delete(Key).where(
                    Key.company_id == self.company_id,
                    Key.bank_account_id == account.id,
                )
            )
            await self._keys(account)
        return account

    async def delete(self, account_id: UUID, *, expected_version: int, actor_id: UUID) -> None:
        identity(account_id)
        identity(actor_id)
        version(expected_version)
        async with constraints():
            result = await self.session.execute(
                delete(Bank)
                .where(
                    Bank.company_id == self.company_id,
                    Bank.id == account_id,
                    Bank.version == expected_version,
                )
                .returning(Bank.id)
            )
            changed(result.scalar_one_or_none())

    async def _owner(self, account: BankAccount) -> None:
        owner = await BusinessPartnerRepository(self.session, company_id=self.company_id).get(
            account.partner_id,
            for_update=True,
        )
        if owner is None:
            raise MasterDataScopeError("An accessible partner is required for this account.")
        account.validate_partner(owner)

    def _statement(self) -> Select[tuple[Bank, Key]]:
        return (
            select(Bank, Key)
            .outerjoin(
                Key,
                and_(
                    Key.company_id == Bank.company_id,
                    Key.bank_account_id == Bank.id,
                ),
            )
            .where(Bank.company_id == self.company_id)
            .order_by(
                Bank.id,
                Key.position,
            )
            .execution_options(populate_existing=True)
        )

    @staticmethod
    def _map(rows: Sequence[Row[tuple[Bank, Key]]]) -> tuple[BankAccount, ...]:
        roots: dict[UUID, Bank] = {}
        keys: dict[UUID, list[PixKey]] = {}
        for root, key in rows:
            roots[root.id] = root
            keys.setdefault(root.id, [])
            if key is not None:
                keys[root.id].append(PixKey(PixKeyKind(key.kind), key.value))
        return tuple(
            BankAccount(
                root.id,
                root.company_id,
                root.partner_id,
                TaxIdentity(
                    TaxIdentityKind(root.holder_kind), root.holder_value, root.holder_country_code
                ),
                BankCoordinates(
                    root.bank_code,
                    root.ispb,
                    root.branch_number,
                    root.account_number,
                    root.branch_digit,
                    root.account_digit,
                ),
                BankAccountType(root.account_type),
                tuple(keys[root.id]),
                BankAccountStatus(root.status),
                root.version,
            )
            for root in roots.values()
        )

    async def _keys(self, account: BankAccount) -> None:
        self.session.add_all(
            Key(
                company_id=self.company_id,
                bank_account_id=account.id,
                kind=key.kind.value,
                value=key.value,
                position=position,
            )
            for position, key in enumerate(account.pix_keys)
        )
        await self.session.flush()


__all__ = ["BankAccountRepository"]
