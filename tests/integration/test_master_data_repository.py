"""MDM aggregates and transaction ownership against real PostgreSQL."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, insert, select, text, update
from sqlalchemy.exc import IntegrityError

from erp.modules.master_data.application.repositories import (
    BankAccountRepositoryPort,
    BusinessPartnerRepositoryPort,
)
from erp.modules.master_data.domain import (
    AddressUse,
    BankAccount,
    BankAccountStatus,
    BankAccountType,
    BankCoordinates,
    BusinessPartner,
    InvalidBankAccountError,
    InvalidMasterDataStateError,
    MasterDataConflictError,
    MasterDataError,
    MasterDataScopeError,
    MasterDataVersionConflictError,
    PartnerAddress,
    PartnerRole,
    PartnerStatus,
    PixKey,
    PixKeyKind,
    PostalAddress,
    TaxIdentity,
    TaxIdentityKind,
    TaxRegime,
)
from erp.modules.master_data.infrastructure import (
    BankAccountModel,
    BankAccountRepository,
    BusinessPartnerModel,
    BusinessPartnerRepository,
    BusinessPartnerRoleModel,
    PartnerAddressModel,
    PixKeyModel,
)
from erp.platform.database import Database
from tests.integration.test_procurement_supplier_repository import procurement_fixture

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class MdmFixture:
    database: Database
    company_id: UUID
    other_company_id: UUID
    actor_id: UUID

    def partner(
        self,
        *,
        company_id: UUID | None = None,
        name: str = "Parceiro MDM",
        tax: TaxIdentity | None = None,
    ) -> BusinessPartner:
        return BusinessPartner.create(
            company_id=company_id or self.company_id,
            tax_identity=tax or TaxIdentity(TaxIdentityKind.CNPJ, "12ABC34501DE35"),
            legal_name=name,
            roles=frozenset({PartnerRole.SUPPLIER, PartnerRole.CUSTOMER}),
            tax_regime=TaxRegime.NORMAL
            if tax is None or tax.kind is TaxIdentityKind.CNPJ
            else TaxRegime.NOT_APPLICABLE,
        )

    def address(
        self, partner: BusinessPartner, code: str, *, primary: bool = False
    ) -> PartnerAddress:
        return PartnerAddress(
            uuid4(),
            partner.company_id,
            partner.id,
            code,
            AddressUse.SHIPPING,
            PostalAddress(
                "Rua Teste", "010", "Centro", "São Paulo", "SP", "01001-000", complement="Galpão 2"
            ),
            primary,
        )

    def account(self, partner: BusinessPartner, *, number: str = "0000123456") -> BankAccount:
        return BankAccount.create(
            partner=partner,
            coordinates=BankCoordinates("001", "00000000", "0001", number, "X", "09"),
            account_type=BankAccountType.CHECKING,
        )


@asynccontextmanager
async def mdm_fixture() -> AsyncIterator[MdmFixture]:
    # Reuse only the M1 fixture's creation/cleanup; MDM never imports other private adapters.
    async with procurement_fixture() as corporate:
        data = MdmFixture(
            corporate.database, corporate.company_id, corporate.other_company_id, corporate.actor_id
        )
        try:
            yield data
        finally:
            async with data.database.session() as session, session.begin():
                companies = (data.company_id, data.other_company_id)
                await session.execute(
                    delete(BankAccountModel).where(BankAccountModel.company_id.in_(companies))
                )
                await session.execute(
                    delete(BusinessPartnerModel).where(
                        BusinessPartnerModel.company_id.in_(companies)
                    )
                )


def test_full_round_trip_preserves_roles_address_order_and_bank_pix_order() -> None:
    async def scenario() -> None:
        async with mdm_fixture() as data:
            partner = data.partner(name="Razão Social Alfanumérica")
            partner = partner.add_address(data.address(partner, "Z", primary=True))
            partner = partner.add_address(data.address(partner, "A"))
            account = data.account(partner).add_pix_key(PixKey(PixKeyKind.PHONE, "+5511999999999"))
            account = account.add_pix_key(PixKey(PixKeyKind.EMAIL, "MDM@Example.com"))
            async with data.database.session() as session, session.begin():
                partners: BusinessPartnerRepositoryPort = BusinessPartnerRepository(
                    session, company_id=data.company_id
                )
                banks: BankAccountRepositoryPort = BankAccountRepository(
                    session, company_id=data.company_id
                )
                assert await partners.add(partner, actor_id=data.actor_id) == partner
                assert await banks.add(account, actor_id=data.actor_id) == account
            async with data.database.session() as session:
                assert (
                    await BusinessPartnerRepository(session, company_id=data.company_id).get(
                        partner.id
                    )
                    == partner
                )
                assert (
                    await BankAccountRepository(session, company_id=data.company_id).get(account.id)
                    == account
                )
                root = await session.get(BusinessPartnerModel, (data.company_id, partner.id))
                assert root is not None
                assert root.created_by == root.updated_by == data.actor_id
                assert root.created_at.tzinfo is not None
                assert root.version == partner.version
                bank = await session.get(BankAccountModel, (data.company_id, account.id))
                assert bank is not None
                assert bank.account_number == "0000123456"

    asyncio.run(scenario())


def test_filters_pagination_and_same_uuid_are_company_bound() -> None:
    async def scenario() -> None:
        async with mdm_fixture() as data, data.database.session() as session, session.begin():
            own = data.partner(name="A")
            foreign = replace(own, company_id=data.other_company_id)
            second = data.partner(name="B", tax=TaxIdentity(TaxIdentityKind.CPF, "52998224725"))
            second = replace(
                second, roles=frozenset({PartnerRole.CARRIER}), status=PartnerStatus.INACTIVE
            )
            partners = BusinessPartnerRepository(session, company_id=data.company_id)
            others = BusinessPartnerRepository(session, company_id=data.other_company_id)
            await partners.add(own, actor_id=data.actor_id)
            await partners.add(second, actor_id=data.actor_id)
            await others.add(foreign, actor_id=data.actor_id)
            assert await partners.list(
                role=PartnerRole.SUPPLIER, tax_identity=own.tax_identity
            ) == (own,)
            assert await partners.list(role=PartnerRole.CARRIER, status=PartnerStatus.INACTIVE) == (
                second,
            )
            assert await partners.list(status=PartnerStatus.BLOCKED) == ()
            assert await partners.list(limit=1, offset=1) == (second,)
            assert await partners.list(limit=1, offset=2) == ()
            assert await others.get(own.id) == foreign
            assert await partners.get(uuid4()) is None
            bank = data.account(own).add_pix_key(PixKey(PixKeyKind.EMAIL, "mdm@example.com"))
            other_bank = replace(bank, company_id=data.other_company_id)
            banks = BankAccountRepository(session, company_id=data.company_id)
            await banks.add(bank, actor_id=data.actor_id)
            await BankAccountRepository(session, company_id=data.other_company_id).add(
                other_bank, actor_id=data.actor_id
            )
            assert await banks.list(
                partner_id=own.id, status=BankAccountStatus.ACTIVE, pix_key=bank.pix_keys[0]
            ) == (bank,)
            assert await banks.list(status=BankAccountStatus.INACTIVE) == ()
            assert await banks.list(pix_key=PixKey(PixKeyKind.EMAIL, "missing@example.com")) == ()
            assert await banks.list(partner_id=uuid4()) == ()
            assert await banks.list(limit=1, offset=1) == ()
            assert await banks.get(uuid4()) is None

    asyncio.run(scenario())


def test_update_replaces_collections_versions_and_supports_foreign_identity() -> None:
    async def scenario() -> None:
        async with mdm_fixture() as data, data.database.session() as session, session.begin():
            partner = data.partner()
            partner = partner.add_address(data.address(partner, "OLD", primary=True))
            partners = BusinessPartnerRepository(session, company_id=data.company_id)
            banks = BankAccountRepository(session, company_id=data.company_id)
            await partners.add(partner, actor_id=data.actor_id)
            account = data.account(partner).add_pix_key(
                PixKey(PixKeyKind.CNPJ, partner.tax_identity.value)
            )
            await banks.add(account, actor_id=data.actor_id)
            updated = partner.update_master(
                legal_name="Nova razão", trade_name="Fantasia", tax_regime=TaxRegime.MEI
            )
            updated = replace(
                updated,
                roles=frozenset({PartnerRole.REPRESENTATIVE}),
                addresses=(data.address(partner, "NEW", primary=True),),
            )
            assert (
                await partners.save(
                    updated, expected_version=partner.version, actor_id=data.actor_id
                )
                == updated
            )
            assert await partners.get(partner.id) == updated
            new_account = replace(
                account,
                coordinates=replace(account.coordinates, account_digit="X"),
                pix_keys=(PixKey(PixKeyKind.EMAIL, "novo@example.com"),),
                version=account.version + 1,
            )
            await banks.save(new_account, expected_version=account.version, actor_id=data.actor_id)
            inactive = new_account.deactivate()
            await banks.save(inactive, expected_version=new_account.version, actor_id=data.actor_id)
            assert await banks.get(account.id) == inactive
            assert await banks.list(status=BankAccountStatus.INACTIVE) == (inactive,)
            blocked = updated.transition(PartnerStatus.BLOCKED)
            await partners.save(blocked, expected_version=updated.version, actor_id=data.actor_id)
            with pytest.raises(InvalidMasterDataStateError):
                await banks.save(
                    replace(inactive, version=inactive.version + 1),
                    expected_version=inactive.version,
                    actor_id=data.actor_id,
                )
            exterior = data.partner(tax=TaxIdentity(TaxIdentityKind.FOREIGN, "REG-001", "US"))
            exterior = replace(
                exterior,
                addresses=(
                    PartnerAddress(
                        uuid4(),
                        data.company_id,
                        exterior.id,
                        "US",
                        AddressUse.REGISTERED,
                        PostalAddress("Main", "1", "Downtown", "Boston", "MA", "02101", "US"),
                    ),
                ),
            )
            await partners.add(exterior, actor_id=data.actor_id)
            assert await partners.list(tax_identity=exterior.tax_identity) == (exterior,)

    asyncio.run(scenario())


def test_duplicate_tax_bank_coordinates_and_pix_are_translated_without_pii() -> None:
    async def scenario() -> None:
        async with mdm_fixture() as data, data.database.session() as session, session.begin():
            partners = BusinessPartnerRepository(session, company_id=data.company_id)
            banks = BankAccountRepository(session, company_id=data.company_id)
            partner = data.partner()
            await partners.add(partner, actor_id=data.actor_id)
            bank = data.account(partner).add_pix_key(PixKey(PixKeyKind.EMAIL, "unique@example.com"))
            await banks.add(bank, actor_id=data.actor_id)
            duplicates = (
                (partners, replace(partner, id=uuid4())),
                (banks, replace(bank, id=uuid4(), pix_keys=())),
                (
                    banks,
                    replace(
                        bank,
                        id=uuid4(),
                        coordinates=replace(bank.coordinates, bank_code=None),
                        pix_keys=(),
                    ),
                ),
                (
                    banks,
                    replace(
                        bank,
                        id=uuid4(),
                        coordinates=replace(bank.coordinates, account_number="9999"),
                    ),
                ),
            )

            async def add_duplicate(duplicate: BusinessPartner | BankAccount) -> None:
                if isinstance(duplicate, BusinessPartner):
                    await partners.add(duplicate, actor_id=data.actor_id)
                else:
                    await banks.add(duplicate, actor_id=data.actor_id)

            for _repository, duplicate in duplicates:
                async with session.begin_nested() as savepoint:
                    with pytest.raises(MasterDataConflictError) as captured:
                        await add_duplicate(duplicate)
                    assert captured.value.code == "MDM_CONFLICT"
                    assert partner.tax_identity.value not in str(captured.value)
                    assert "unique@example.com" not in str(captured.value)
                    await savepoint.rollback()
            assert await partners.get(partner.id) == partner
            assert await banks.get(bank.id) == bank

    asyncio.run(scenario())


def test_cross_company_forged_identity_and_owner_changes_are_blocked() -> None:
    async def scenario() -> None:
        async with mdm_fixture() as data, data.database.session() as session, session.begin():
            partners = BusinessPartnerRepository(session, company_id=data.company_id)
            banks = BankAccountRepository(session, company_id=data.company_id)
            foreign = data.partner(company_id=data.other_company_id)
            await BusinessPartnerRepository(session, company_id=data.other_company_id).add(
                foreign, actor_id=data.actor_id
            )
            assert await partners.get(foreign.id) is None
            with pytest.raises(MasterDataScopeError):
                await partners.add(foreign, actor_id=data.actor_id)
            with pytest.raises(MasterDataScopeError):
                await partners.save(
                    replace(foreign, version=2), expected_version=1, actor_id=data.actor_id
                )
            with pytest.raises(MasterDataVersionConflictError):
                await partners.delete(foreign.id, expected_version=1, actor_id=data.actor_id)
            with pytest.raises(MasterDataVersionConflictError):
                await partners.save(
                    replace(foreign, company_id=data.company_id, version=2),
                    expected_version=1,
                    actor_id=data.actor_id,
                )
            bank = data.account(foreign)
            with pytest.raises(MasterDataScopeError):
                await banks.add(bank, actor_id=data.actor_id)
            with pytest.raises(MasterDataScopeError):
                await banks.add(replace(bank, company_id=data.company_id), actor_id=data.actor_id)
            own = data.partner()
            await partners.add(own, actor_id=data.actor_id)
            account = data.account(own)
            await banks.add(account, actor_id=data.actor_id)
            with pytest.raises(InvalidBankAccountError):
                await banks.add(
                    replace(
                        account,
                        id=uuid4(),
                        holder_identity=TaxIdentity(TaxIdentityKind.CPF, "52998224725"),
                    ),
                    actor_id=data.actor_id,
                )
            with pytest.raises(MasterDataVersionConflictError):
                await partners.save(
                    replace(
                        own,
                        tax_identity=TaxIdentity(TaxIdentityKind.CNPJ, "11222333000181"),
                        version=2,
                    ),
                    expected_version=1,
                    actor_id=data.actor_id,
                )
            other_owner = data.partner(tax=TaxIdentity(TaxIdentityKind.CPF, "52998224725"))
            await partners.add(other_owner, actor_id=data.actor_id)
            with pytest.raises(MasterDataVersionConflictError):
                await banks.save(
                    replace(
                        account,
                        partner_id=other_owner.id,
                        holder_identity=other_owner.tax_identity,
                        version=2,
                    ),
                    expected_version=1,
                    actor_id=data.actor_id,
                )
            assert await banks.get(account.id) == account

    asyncio.run(scenario())


def test_child_conflicts_rollback_root_version_and_all_collections_in_caller_savepoint() -> None:
    async def scenario() -> None:
        async with mdm_fixture() as data, data.database.session() as session, session.begin():
            partners = BusinessPartnerRepository(session, company_id=data.company_id)
            banks = BankAccountRepository(session, company_id=data.company_id)
            first = data.partner()
            first = first.add_address(data.address(first, "FIRST"))
            second = data.partner(tax=TaxIdentity(TaxIdentityKind.CPF, "52998224725"))
            await partners.add(first, actor_id=data.actor_id)
            await partners.add(second, actor_id=data.actor_id)
            stolen_address = replace(first.addresses[0], partner_id=second.id)
            second_update = second.add_address(stolen_address)
            async with session.begin_nested() as savepoint:
                with pytest.raises(MasterDataConflictError):
                    await partners.save(
                        second_update, expected_version=second.version, actor_id=data.actor_id
                    )
                await savepoint.rollback()
            assert await partners.get(first.id) == first
            assert await partners.get(second.id) == second

            first_bank = data.account(first).add_pix_key(
                PixKey(PixKeyKind.EMAIL, "reserved@example.com")
            )
            second_bank = data.account(second, number="987654321")
            await banks.add(first_bank, actor_id=data.actor_id)
            await banks.add(second_bank, actor_id=data.actor_id)
            bank_update = second_bank.add_pix_key(first_bank.pix_keys[0])
            async with session.begin_nested() as savepoint:
                with pytest.raises(MasterDataConflictError):
                    await banks.save(
                        bank_update, expected_version=second_bank.version, actor_id=data.actor_id
                    )
                await savepoint.rollback()
            assert await banks.get(first_bank.id) == first_bank
            assert await banks.get(second_bank.id) == second_bank

    asyncio.run(scenario())


@pytest.mark.parametrize("banking", [False, True])
def test_concurrent_updates_have_one_winner_and_one_version_conflict(banking: bool) -> None:
    async def scenario() -> None:
        async with mdm_fixture() as data:
            partner = data.partner()
            bank = data.account(partner)
            async with data.database.session() as session, session.begin():
                await BusinessPartnerRepository(session, company_id=data.company_id).add(
                    partner, actor_id=data.actor_id
                )
                await BankAccountRepository(session, company_id=data.company_id).add(
                    bank, actor_id=data.actor_id
                )
            barrier = asyncio.Barrier(2)

            async def change(
                label: str,
            ) -> BusinessPartner | BankAccount | MasterDataVersionConflictError:
                try:
                    async with data.database.session() as session, session.begin():
                        if banking:
                            bank_repo = BankAccountRepository(session, company_id=data.company_id)
                            old_bank = await bank_repo.get(bank.id)
                            assert old_bank is not None
                            await asyncio.wait_for(barrier.wait(), 10)
                            candidate = old_bank.add_pix_key(
                                PixKey(PixKeyKind.EMAIL, f"{label}@example.com")
                            )
                            return await bank_repo.save(
                                candidate, expected_version=old_bank.version, actor_id=data.actor_id
                            )
                        partner_repo = BusinessPartnerRepository(
                            session, company_id=data.company_id
                        )
                        old = await partner_repo.get(partner.id)
                        assert old is not None
                        await asyncio.wait_for(barrier.wait(), 10)
                        return await partner_repo.save(
                            old.update_master(
                                legal_name=label, trade_name=None, tax_regime=old.tax_regime
                            ),
                            expected_version=old.version,
                            actor_id=data.actor_id,
                        )
                except MasterDataVersionConflictError as error:
                    return error

            results = await asyncio.wait_for(asyncio.gather(change("a"), change("b")), 20)
            assert sum(isinstance(item, MasterDataVersionConflictError) for item in results) == 1
            assert sum(isinstance(item, (BankAccount, BusinessPartner)) for item in results) == 1

    asyncio.run(scenario())


def test_caller_owns_commit_and_rollback_for_create_save_delete() -> None:
    async def scenario() -> None:
        async with mdm_fixture() as data:
            partner = data.partner()
            bank = data.account(partner).add_pix_key(
                PixKey(PixKeyKind.EMAIL, "rollback@example.com")
            )
            async with data.database.session() as writer, writer.begin() as transaction:
                partners = BusinessPartnerRepository(writer, company_id=data.company_id)
                banks = BankAccountRepository(writer, company_id=data.company_id)
                await partners.add(partner, actor_id=data.actor_id)
                await banks.add(bank, actor_id=data.actor_id)
                async with data.database.session() as observer:
                    assert (
                        await BusinessPartnerRepository(observer, company_id=data.company_id).get(
                            partner.id
                        )
                        is None
                    )
                    assert (
                        await BankAccountRepository(observer, company_id=data.company_id).get(
                            bank.id
                        )
                        is None
                    )
                await transaction.rollback()
            async with data.database.session() as session, session.begin():
                assert (
                    await BusinessPartnerRepository(session, company_id=data.company_id).get(
                        partner.id
                    )
                    is None
                )
                await BusinessPartnerRepository(session, company_id=data.company_id).add(
                    partner, actor_id=data.actor_id
                )
                await BankAccountRepository(session, company_id=data.company_id).add(
                    bank, actor_id=data.actor_id
                )
            async with data.database.session() as session, session.begin() as transaction:
                partners = BusinessPartnerRepository(session, company_id=data.company_id)
                banks = BankAccountRepository(session, company_id=data.company_id)
                await partners.save(
                    partner.grant_role(PartnerRole.CARRIER),
                    expected_version=1,
                    actor_id=data.actor_id,
                )
                await banks.save(
                    bank.deactivate(), expected_version=bank.version, actor_id=data.actor_id
                )
                await banks.delete(
                    bank.id, expected_version=bank.version + 1, actor_id=data.actor_id
                )
                await partners.delete(partner.id, expected_version=2, actor_id=data.actor_id)
                await transaction.rollback()
            async with data.database.session() as session, session.begin():
                partners = BusinessPartnerRepository(session, company_id=data.company_id)
                banks = BankAccountRepository(session, company_id=data.company_id)
                assert await partners.get(partner.id) == partner
                assert await banks.get(bank.id) == bank
                async with session.begin_nested() as savepoint:
                    with pytest.raises(MasterDataConflictError):
                        await partners.delete(
                            partner.id, expected_version=1, actor_id=data.actor_id
                        )
                    await savepoint.rollback()
                for repository, identifier in ((partners, partner.id), (banks, bank.id)):
                    with pytest.raises(MasterDataVersionConflictError):
                        await repository.delete(
                            identifier, expected_version=99, actor_id=data.actor_id
                        )
                await banks.delete(bank.id, expected_version=bank.version, actor_id=data.actor_id)
                await partners.delete(partner.id, expected_version=1, actor_id=data.actor_id)
                assert await partners.get(partner.id) is None
                assert await banks.get(bank.id) is None

    asyncio.run(scenario())


@pytest.mark.parametrize(("limit", "offset"), [(0, 0), (101, 0), (True, 0), (1, -1), (1, True)])
def test_pagination_is_bounded_for_both_aggregates(limit: int, offset: int) -> None:
    async def scenario() -> None:
        async with mdm_fixture() as data, data.database.session() as session:
            for repository in (
                BusinessPartnerRepository(session, company_id=data.company_id),
                BankAccountRepository(session, company_id=data.company_id),
            ):
                with pytest.raises(MasterDataError):
                    await repository.list(limit=limit, offset=offset)

    asyncio.run(scenario())


def test_context_filters_actor_and_versions_are_validated_before_sql() -> None:
    async def scenario() -> None:
        async with mdm_fixture() as data, data.database.session() as session:
            partners = BusinessPartnerRepository(session, company_id=data.company_id)
            banks = BankAccountRepository(session, company_id=data.company_id)
            partner = data.partner()
            account = data.account(partner)
            for cls in (BusinessPartnerRepository, BankAccountRepository):
                with pytest.raises(MasterDataError):
                    cls(session, company_id=UUID(int=0))
            with pytest.raises(MasterDataError):
                await partners.add(partner, actor_id=UUID(int=0))
            with pytest.raises(MasterDataError):
                await banks.add(account, actor_id=UUID(int=0))
            with pytest.raises(MasterDataError):
                await partners.save(partner, expected_version=1, actor_id=data.actor_id)
            with pytest.raises(MasterDataError):
                await banks.save(account, expected_version=True, actor_id=data.actor_id)
            with pytest.raises(MasterDataError):
                await partners.list(role="BAD")  # type: ignore[arg-type]
            with pytest.raises(MasterDataError):
                await partners.list(status="BAD")  # type: ignore[arg-type]
            with pytest.raises(MasterDataError):
                await partners.list(tax_identity="BAD")  # type: ignore[arg-type]
            with pytest.raises(MasterDataError):
                await banks.list(status="BAD")  # type: ignore[arg-type]
            with pytest.raises(MasterDataError):
                await banks.list(pix_key="BAD")  # type: ignore[arg-type]

    asyncio.run(scenario())


def test_sql_constraints_reject_cross_tenant_children_and_wrong_account_holder() -> None:
    async def scenario() -> None:
        async with mdm_fixture() as data, data.database.session() as session, session.begin():
            partner = data.partner()
            partner = partner.add_address(data.address(partner, "PRIMARY", primary=True))
            bank = data.account(partner)
            await BusinessPartnerRepository(session, company_id=data.company_id).add(
                partner, actor_id=data.actor_id
            )
            await BankAccountRepository(session, company_id=data.company_id).add(
                bank, actor_id=data.actor_id
            )
            attacks = (
                insert(BusinessPartnerRoleModel).values(
                    company_id=data.other_company_id, partner_id=partner.id, role="CARRIER"
                ),
                update(PartnerAddressModel)
                .where(
                    PartnerAddressModel.company_id == data.company_id,
                    PartnerAddressModel.id == partner.addresses[0].id,
                )
                .values(company_id=data.other_company_id),
                insert(PixKeyModel).values(
                    company_id=data.other_company_id,
                    bank_account_id=bank.id,
                    kind="EMAIL",
                    value="foreign@example.com",
                    position=0,
                ),
                update(BankAccountModel)
                .where(
                    BankAccountModel.company_id == data.company_id, BankAccountModel.id == bank.id
                )
                .values(company_id=data.other_company_id),
                update(BankAccountModel)
                .where(
                    BankAccountModel.company_id == data.company_id, BankAccountModel.id == bank.id
                )
                .values(holder_value="11222333000181"),
            )
            for statement in attacks:
                async with session.begin_nested() as savepoint:
                    with pytest.raises(IntegrityError):
                        await session.execute(statement)
                    await savepoint.rollback()
            assert (
                await BankAccountRepository(session, company_id=data.company_id).get(bank.id)
                == bank
            )

    asyncio.run(scenario())


def test_database_rejects_duplicate_address_codes_primary_addresses_and_roleless_partner() -> None:
    async def scenario() -> None:
        async with mdm_fixture() as data, data.database.session() as session, session.begin():
            partner = data.partner()
            partner = partner.add_address(data.address(partner, "FIRST", primary=True))
            partner = partner.add_address(data.address(partner, "SECOND"))
            await BusinessPartnerRepository(session, company_id=data.company_id).add(
                partner, actor_id=data.actor_id
            )
            for values in ({"code": "FIRST"}, {"is_primary": True}):
                async with session.begin_nested() as savepoint:
                    with pytest.raises(IntegrityError):
                        await session.execute(
                            update(PartnerAddressModel)
                            .where(
                                PartnerAddressModel.company_id == data.company_id,
                                PartnerAddressModel.id == partner.addresses[1].id,
                            )
                            .values(**values)
                        )
                    await savepoint.rollback()
            async with session.begin_nested() as savepoint:
                await session.execute(
                    delete(BusinessPartnerRoleModel).where(
                        BusinessPartnerRoleModel.company_id == data.company_id,
                        BusinessPartnerRoleModel.partner_id == partner.id,
                    )
                )
                with pytest.raises(IntegrityError):
                    await session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
                await savepoint.rollback()
            assert (
                (
                    await session.execute(
                        select(BusinessPartnerRoleModel.role).where(
                            BusinessPartnerRoleModel.company_id == data.company_id,
                            BusinessPartnerRoleModel.partner_id == partner.id,
                        )
                    )
                )
                .scalars()
                .all()
            )

    asyncio.run(scenario())
