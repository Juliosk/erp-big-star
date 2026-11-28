"""Partner use cases; state, audit and events share a caller-neutral transaction port."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from uuid import UUID

from erp.modules.admin.contracts import PermissionCode, SecurityContext
from erp.modules.master_data.application.permissions import (
    MDM_PARTNER_CREATE,
    MDM_PARTNER_READ,
    MDM_PARTNER_ROLE_MANAGE,
    MDM_PARTNER_STATUS_MANAGE,
    MDM_PARTNER_UPDATE,
    MdmAuthorization,
)
from erp.modules.master_data.application.ports import MdmCommandMetadata, MdmUnitOfWork
from erp.modules.master_data.application.snapshots import snapshot
from erp.modules.master_data.domain import (
    BusinessPartner,
    MasterDataError,
    MasterDataNotFoundError,
    MasterDataVersionConflictError,
    PartnerAddress,
    PartnerRole,
    PartnerStatus,
    TaxIdentity,
    TaxRegime,
)
from erp.modules.master_data.domain.validation import version


@dataclass(frozen=True, slots=True)
class PartnerMasterChanges:
    legal_name: str | None = None
    trade_name: str | None = None
    clear_trade_name: bool = False
    tax_regime: TaxRegime | None = None

    def apply(self, current: BusinessPartner) -> BusinessPartner:
        return current.update_master(
            legal_name=current.legal_name if self.legal_name is None else self.legal_name,
            trade_name=None
            if self.clear_trade_name
            else (current.trade_name if self.trade_name is None else self.trade_name),
            tax_regime=current.tax_regime if self.tax_regime is None else self.tax_regime,
        )


class BusinessPartnerService:
    def __init__(self, transactions: MdmUnitOfWork, authorization: MdmAuthorization) -> None:
        self.transactions, self.authorization = transactions, authorization

    async def create(
        self,
        context: SecurityContext,
        partner: BusinessPartner,
        metadata: MdmCommandMetadata,
    ) -> BusinessPartner:
        await self.authorization.require(context, partner.company_id, MDM_PARTNER_CREATE)
        # Initial roles are grants too: creation must not bypass role governance/MFA.
        await self.authorization.require(context, partner.company_id, MDM_PARTNER_ROLE_MANAGE)
        if partner.version != 1 or partner.status is not PartnerStatus.ACTIVE:
            raise MasterDataError("A new partner must be active at version one.")
        async with self.transactions.open(partner.company_id) as tx:
            await tx.partners.add(partner, actor_id=context.principal.user_id)
            await tx.effects.record(
                entity_type="business_partner",
                entity_id=partner.id,
                event="BusinessPartnerCreated",
                version=partner.version,
                actor_id=context.principal.user_id,
                metadata=metadata,
                before=None,
                after=snapshot(partner),
            )
        return partner

    async def get(
        self, context: SecurityContext, company_id: UUID, partner_id: UUID
    ) -> BusinessPartner:
        await self.authorization.require(context, company_id, MDM_PARTNER_READ)
        async with self.transactions.open(company_id) as tx:
            value = await tx.partners.get(partner_id)
            if value is None:
                raise MasterDataNotFoundError("Partner not found.")
            return value

    async def list(
        self,
        context: SecurityContext,
        company_id: UUID,
        *,
        role: PartnerRole | None = None,
        tax_identity: TaxIdentity | None = None,
        status: PartnerStatus | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> tuple[BusinessPartner, ...]:
        await self.authorization.require(context, company_id, MDM_PARTNER_READ)
        async with self.transactions.open(company_id) as tx:
            return await tx.partners.list(
                role=role, tax_identity=tax_identity, status=status, limit=limit, offset=offset
            )

    async def update(
        self,
        context: SecurityContext,
        company_id: UUID,
        partner_id: UUID,
        changes: PartnerMasterChanges,
        expected_version: int,
        metadata: MdmCommandMetadata,
    ) -> BusinessPartner:
        return await self._change(
            context,
            company_id,
            partner_id,
            expected_version,
            metadata,
            MDM_PARTNER_UPDATE,
            "BusinessPartnerUpdated",
            changes.apply,
        )

    async def set_roles(
        self,
        context: SecurityContext,
        company_id: UUID,
        partner_id: UUID,
        roles: frozenset[PartnerRole],
        expected_version: int,
        metadata: MdmCommandMetadata,
    ) -> BusinessPartner:
        return await self._change(
            context,
            company_id,
            partner_id,
            expected_version,
            metadata,
            MDM_PARTNER_ROLE_MANAGE,
            "BusinessPartnerRolesChanged",
            lambda value: (
                value
                if value.roles == roles
                else replace(value, roles=roles, version=value.version + 1)
            ),
        )

    async def set_addresses(
        self,
        context: SecurityContext,
        company_id: UUID,
        partner_id: UUID,
        addresses: tuple[PartnerAddress, ...],
        expected_version: int,
        metadata: MdmCommandMetadata,
    ) -> BusinessPartner:
        return await self._change(
            context,
            company_id,
            partner_id,
            expected_version,
            metadata,
            MDM_PARTNER_UPDATE,
            "BusinessPartnerAddressesChanged",
            lambda value: (
                value
                if value.addresses == addresses
                else replace(value, addresses=addresses, version=value.version + 1)
            ),
        )

    async def transition(
        self,
        context: SecurityContext,
        company_id: UUID,
        partner_id: UUID,
        target: PartnerStatus,
        expected_version: int,
        metadata: MdmCommandMetadata,
    ) -> BusinessPartner:
        return await self._change(
            context,
            company_id,
            partner_id,
            expected_version,
            metadata,
            MDM_PARTNER_STATUS_MANAGE,
            "BusinessPartnerStatusChanged",
            lambda value: value.transition(target),
        )

    async def _change(
        self,
        context: SecurityContext,
        company_id: UUID,
        partner_id: UUID,
        expected_version: int,
        metadata: MdmCommandMetadata,
        permission: PermissionCode,
        event: str,
        change: Callable[[BusinessPartner], BusinessPartner],
    ) -> BusinessPartner:
        await self.authorization.require(context, company_id, permission)
        version(expected_version)
        async with self.transactions.open(company_id) as tx:
            current = await tx.partners.get(partner_id)
            if current is None:
                raise MasterDataNotFoundError("Partner not found.")
            if current.version != expected_version:
                raise MasterDataVersionConflictError("The partner revision has changed.")
            candidate = change(current)
            if candidate == current:
                return current
            await tx.partners.save(
                candidate, expected_version=expected_version, actor_id=context.principal.user_id
            )
            await tx.effects.record(
                entity_type="business_partner",
                entity_id=partner_id,
                event=event,
                version=candidate.version,
                actor_id=context.principal.user_id,
                metadata=metadata,
                before=snapshot(current),
                after=snapshot(candidate),
            )
            return candidate


__all__ = ["BusinessPartnerService", "PartnerMasterChanges"]
