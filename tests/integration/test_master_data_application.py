"""MDM authorization, state and atomic Audit/Outbox on real PostgreSQL."""

import asyncio
import json
from dataclasses import replace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.admin.contracts import CompanyAccessService, PermissionCode, SecurityContext
from erp.modules.admin.domain import AuthenticatedPrincipal, AuthenticationLevel, Scope, ScopeType
from erp.modules.admin.infrastructure import PostgresCorporateDirectory
from erp.modules.master_data.application.banking import BankingService
from erp.modules.master_data.application.partners import (
    BusinessPartnerService,
    PartnerMasterChanges,
)
from erp.modules.master_data.application.permissions import (
    MdmAuthorization,
    mdm_permission_registry,
)
from erp.modules.master_data.application.ports import MdmCommandMetadata
from erp.modules.master_data.domain import (
    BankAccountType,
    BankCoordinates,
    MasterDataError,
    MasterDataNotFoundError,
    MasterDataVersionConflictError,
    PartnerRole,
    PartnerStatus,
    PixKey,
    PixKeyKind,
)
from erp.modules.master_data.infrastructure import BankAccountRepository, BusinessPartnerRepository
from erp.modules.master_data.infrastructure.unit_of_work import PostgresMdmUnitOfWork
from erp.platform.audit import AuditEvent, AuditEventModel, AuditService
from erp.platform.database import Database
from erp.platform.errors import ApplicationError
from erp.platform.messaging import MessageEnvelope
from erp.platform.outbox import OutboxEventModel, OutboxService
from tests.integration.test_master_data_repository import mdm_fixture

pytestmark = pytest.mark.integration


def context(
    company_id: UUID, *, level: AuthenticationLevel = AuthenticationLevel.LEVEL_3
) -> SecurityContext:
    return SecurityContext(
        AuthenticatedPrincipal(uuid4(), uuid4(), level),
        frozenset(
            {
                *(permission.code for permission in mdm_permission_registry().all()),
                PermissionCode("admin.company.read"),
            }
        ),
        frozenset({Scope(ScopeType.COMPANY, company_id)}),
    )


def metadata() -> MdmCommandMetadata:
    return MdmCommandMetadata(uuid4(), uuid4(), "127.0.0.1")


def services(
    database: Database,
    *,
    audit: AuditService | None = None,
    outbox: OutboxService | None = None,
) -> tuple[BusinessPartnerService, BankingService]:
    authorization = MdmAuthorization(CompanyAccessService(PostgresCorporateDirectory(database)))
    transactions = PostgresMdmUnitOfWork(database, audit=audit, outbox=outbox)
    return BusinessPartnerService(transactions, authorization), BankingService(
        transactions, authorization
    )


async def counts(database: Database, company_id: UUID) -> tuple[int, int]:
    async with database.session() as session:
        audit = await session.scalar(
            select(func.count())
            .select_from(AuditEventModel)
            .where(
                AuditEventModel.module == "master_data", AuditEventModel.company_id == company_id
            )
        )
        outbox = await session.scalar(
            select(func.count())
            .select_from(OutboxEventModel)
            .where(
                OutboxEventModel.source_module == "master_data",
                OutboxEventModel.payload["company_id"].as_string() == str(company_id),
            )
        )
        return int(audit or 0), int(outbox or 0)


def test_authorized_partner_and_banking_mutations_record_correlated_minimal_events() -> None:
    async def scenario() -> None:
        async with mdm_fixture() as data:
            partners, banking = services(data.database)
            ctx, meta = context(data.company_id), metadata()
            partner = await partners.create(ctx, data.partner(), meta)
            partner = await partners.update(
                ctx,
                data.company_id,
                partner.id,
                PartnerMasterChanges(legal_name="Nome sensível fixture"),
                partner.version,
                meta,
            )
            partner = await partners.set_roles(
                ctx,
                data.company_id,
                partner.id,
                frozenset({PartnerRole.SUPPLIER, PartnerRole.CARRIER}),
                partner.version,
                meta,
            )
            partner = await partners.set_addresses(
                ctx,
                data.company_id,
                partner.id,
                (data.address(partner, "MATRIZ"),),
                partner.version,
                meta,
            )
            account = await banking.create(
                ctx,
                data.company_id,
                partner.id,
                BankCoordinates("001", None, "0001", "00999888777", "", "1"),
                BankAccountType.CHECKING,
                (PixKey(PixKeyKind.EMAIL, "private@example.com"),),
                meta,
            )
            account = await banking.add_pix_key(
                ctx,
                data.company_id,
                account.id,
                PixKey(PixKeyKind.PHONE, "+5511988887777"),
                account.version,
                meta,
            )
            account = await banking.update(
                ctx,
                data.company_id,
                account.id,
                replace(account.coordinates, account_digit="2"),
                account.account_type,
                account.version,
                meta,
            )
            account = await banking.set_pix_keys(
                ctx, data.company_id, account.id, (account.pix_keys[0],), account.version, meta
            )
            account = await banking.deactivate(
                ctx, data.company_id, account.id, account.version, meta
            )
            assert await banking.get(ctx, data.company_id, account.id, sensitive=True) == account
            assert (await banking.list(ctx, data.company_id, partner_id=partner.id))[0] == account
            partner = await partners.transition(
                ctx, data.company_id, partner.id, PartnerStatus.BLOCKED, partner.version, meta
            )
            assert await partners.get(ctx, data.company_id, partner.id) == partner
            assert await partners.list(ctx, data.company_id, role=PartnerRole.CARRIER) == (partner,)
            assert await counts(data.database, data.company_id) == (10, 10)
            # No-op requires the current version and produces no duplicate event.
            await partners.set_roles(
                ctx, data.company_id, partner.id, partner.roles, partner.version, meta
            )
            await banking.deactivate(ctx, data.company_id, account.id, account.version, meta)
            assert await counts(data.database, data.company_id) == (10, 10)
            async with data.database.session() as session:
                audits = (
                    await session.scalars(
                        select(AuditEventModel).where(AuditEventModel.company_id == data.company_id)
                    )
                ).all()
                events = (
                    await session.scalars(
                        select(OutboxEventModel).where(
                            OutboxEventModel.source_module == "master_data",
                            OutboxEventModel.payload["company_id"].as_string()
                            == str(data.company_id),
                        )
                    )
                ).all()
                assert all(
                    row.request_id == meta.request_id and row.correlation_id == meta.correlation_id
                    for row in audits
                )
                assert all(row.payload["event_version"] == 1 for row in events)
                assert {row.event_type for row in events} == {
                    "BusinessPartnerCreated",
                    "BusinessPartnerUpdated",
                    "BusinessPartnerRolesChanged",
                    "BusinessPartnerAddressesChanged",
                    "BusinessPartnerStatusChanged",
                    "BankAccountCreated",
                    "BankAccountUpdated",
                    "BankAccountPixKeysChanged",
                    "BankAccountDeactivated",
                }
                evidence = json.dumps([row.payload for row in events], default=str)
                evidence += json.dumps([row.after_snapshot for row in audits], default=str)
                for secret in (
                    "Nome sensível fixture",
                    partner.tax_identity.value,
                    "00999888777",
                    "private@example.com",
                    "+5511988887777",
                ):
                    assert secret not in evidence
                assert all(row.payload["payload"]["state_fingerprint"] for row in events)

    asyncio.run(scenario())


@pytest.mark.parametrize("failed_effect", ["audit", "outbox"])
def test_effect_failure_rolls_back_partner_account_and_effects(failed_effect: str) -> None:
    class FailingAudit(AuditService):
        async def record(self, session: AsyncSession, event: AuditEvent) -> UUID:
            await super().record(session, event)
            raise RuntimeError("Injected audit failure")

    class FailingOutbox(OutboxService):
        async def enqueue(
            self,
            session: AsyncSession,
            envelope: MessageEnvelope,
            *,
            headers: dict[str, Any] | None = None,
        ) -> UUID:
            await super().enqueue(session, envelope, headers=headers)
            raise RuntimeError("Injected outbox failure")

    async def scenario() -> None:
        async with mdm_fixture() as data:
            normal, _ = services(data.database)
            broken, banking = services(
                data.database,
                audit=FailingAudit() if failed_effect == "audit" else None,
                outbox=FailingOutbox() if failed_effect == "outbox" else None,
            )
            ctx = context(data.company_id)
            partner = data.partner()
            with pytest.raises(RuntimeError, match="Injected"):
                await broken.create(ctx, partner, metadata())
            async with data.database.session() as session:
                assert (
                    await BusinessPartnerRepository(session, company_id=data.company_id).get(
                        partner.id
                    )
                    is None
                )
            assert await counts(data.database, data.company_id) == (0, 0)
            await normal.create(ctx, partner, metadata())
            with pytest.raises(RuntimeError, match="Injected"):
                await broken.update(
                    ctx,
                    data.company_id,
                    partner.id,
                    PartnerMasterChanges(legal_name="Rollback"),
                    1,
                    metadata(),
                )
            with pytest.raises(RuntimeError, match="Injected"):
                await banking.create(
                    ctx,
                    data.company_id,
                    partner.id,
                    data.account(partner).coordinates,
                    BankAccountType.CHECKING,
                    (PixKey(PixKeyKind.EMAIL, "rollback@example.com"),),
                    metadata(),
                )
            assert await normal.get(ctx, data.company_id, partner.id) == partner
            async with data.database.session() as session:
                assert await BankAccountRepository(session, company_id=data.company_id).list() == ()
            assert await counts(data.database, data.company_id) == (1, 1)

    asyncio.run(scenario())


def test_unauthorized_scope_step_up_and_stale_noop_have_no_side_effects() -> None:
    async def scenario() -> None:
        async with mdm_fixture() as data:
            partners, banking = services(data.database)
            ctx = context(data.company_id)
            partner = await partners.create(ctx, data.partner(), metadata())
            with pytest.raises(MasterDataError):
                await partners.create(
                    ctx, replace(partner, id=uuid4(), status=PartnerStatus.BLOCKED), metadata()
                )
            low = replace(
                ctx,
                principal=replace(ctx.principal, authentication_level=AuthenticationLevel.LEVEL_2),
            )
            with pytest.raises(ApplicationError) as step_up:
                await partners.set_roles(
                    low,
                    data.company_id,
                    partner.id,
                    frozenset({PartnerRole.CARRIER}),
                    1,
                    metadata(),
                )
            assert step_up.value.code == "STEP_UP_REQUIRED"
            with pytest.raises(ApplicationError):
                await partners.create(
                    replace(ctx, permissions=frozenset({PermissionCode("mdm.partner.create")})),
                    replace(partner, id=uuid4()),
                    metadata(),
                )
            with pytest.raises(ApplicationError):
                await partners.get(ctx, data.other_company_id, partner.id)
            with pytest.raises(MasterDataNotFoundError):
                await partners.get(ctx, data.company_id, uuid4())
            with pytest.raises(MasterDataNotFoundError):
                await banking.get(ctx, data.company_id, uuid4())
            with pytest.raises(MasterDataVersionConflictError):
                await partners.set_roles(
                    ctx, data.company_id, partner.id, partner.roles, 99, metadata()
                )
            assert await counts(data.database, data.company_id) == (1, 1)

    asyncio.run(scenario())
