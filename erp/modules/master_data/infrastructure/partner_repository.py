"""Company-bound partner aggregate persistence, with single-statement reads."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Row, Select, and_, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.master_data.domain import (
    AddressUse,
    BusinessPartner,
    MasterDataError,
    PartnerAddress,
    PartnerRole,
    PartnerStatus,
    PostalAddress,
    TaxIdentity,
    TaxIdentityKind,
    TaxRegime,
)
from erp.modules.master_data.domain.validation import identity, version
from erp.modules.master_data.infrastructure.common import (
    advancing,
    changed,
    constraints,
    pagination,
    scope,
)
from erp.modules.master_data.infrastructure.models import (
    BusinessPartnerModel as Partner,
)
from erp.modules.master_data.infrastructure.models import (
    BusinessPartnerRoleModel as Role,
)
from erp.modules.master_data.infrastructure.models import (
    PartnerAddressModel as Address,
)


class BusinessPartnerRepository:
    def __init__(self, session: AsyncSession, *, company_id: UUID) -> None:
        identity(company_id)
        self.session = session
        self.company_id = company_id

    async def add(self, partner: BusinessPartner, *, actor_id: UUID) -> BusinessPartner:
        scope(self.company_id, partner.company_id, actor_id)
        async with constraints():
            self.session.add(
                Partner(
                    company_id=self.company_id,
                    id=partner.id,
                    identity_kind=partner.tax_identity.kind.value,
                    identity_country_code=partner.tax_identity.country_code,
                    identity_value=partner.tax_identity.value,
                    legal_name=partner.legal_name,
                    trade_name=partner.trade_name,
                    tax_regime=partner.tax_regime.value,
                    status=partner.status.value,
                    version=partner.version,
                    created_by=actor_id,
                    updated_by=actor_id,
                )
            )
            await self.session.flush()
            await self._children(partner)
        return partner

    async def get(self, partner_id: UUID, *, for_update: bool = False) -> BusinessPartner | None:
        identity(partner_id)
        records = await self._read((partner_id,), for_update=for_update)
        return records[0] if records else None

    async def list(
        self,
        *,
        role: PartnerRole | None = None,
        tax_identity: TaxIdentity | None = None,
        status: PartnerStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[BusinessPartner, ...]:
        pagination(limit, offset)
        if role is not None and not isinstance(role, PartnerRole):
            raise MasterDataError("A typed role filter is required.")
        if status is not None and not isinstance(status, PartnerStatus):
            raise MasterDataError("A typed status filter is required.")
        if tax_identity is not None and not isinstance(tax_identity, TaxIdentity):
            raise MasterDataError("A typed tax identity filter is required.")
        identifiers = select(Partner.id).where(Partner.company_id == self.company_id)
        if role is not None:
            identifiers = identifiers.where(
                select(Role.partner_id)
                .where(
                    Role.company_id == self.company_id,
                    Role.partner_id == Partner.id,
                    Role.role == role.value,
                )
                .exists()
            )
        if status is not None:
            identifiers = identifiers.where(Partner.status == status.value)
        if tax_identity is not None:
            identifiers = identifiers.where(
                Partner.identity_kind == tax_identity.kind.value,
                Partner.identity_country_code == tax_identity.country_code,
                Partner.identity_value == tax_identity.value,
            )
        # Paginate roots before joining collections; one PostgreSQL snapshot per aggregate read.
        selected = identifiers.order_by(Partner.legal_name, Partner.id).limit(limit).offset(offset)
        statement = self._statement().where(Partner.id.in_(selected))
        return self._map((await self.session.execute(statement)).all())

    async def save(
        self,
        partner: BusinessPartner,
        *,
        expected_version: int,
        actor_id: UUID,
    ) -> BusinessPartner:
        scope(self.company_id, partner.company_id, actor_id)
        advancing(partner.version, expected_version)
        async with constraints():
            result = await self.session.execute(
                update(Partner)
                .where(
                    Partner.company_id == self.company_id,
                    Partner.id == partner.id,
                    Partner.version == expected_version,
                    Partner.identity_kind == partner.tax_identity.kind.value,
                    Partner.identity_country_code == partner.tax_identity.country_code,
                    Partner.identity_value == partner.tax_identity.value,
                )
                .values(
                    legal_name=partner.legal_name,
                    trade_name=partner.trade_name,
                    tax_regime=partner.tax_regime.value,
                    status=partner.status.value,
                    version=partner.version,
                    updated_at=func.now(),
                    updated_by=actor_id,
                )
                .returning(Partner.id)
            )
            changed(result.scalar_one_or_none())
            await self.session.execute(
                delete(Role).where(
                    Role.company_id == self.company_id,
                    Role.partner_id == partner.id,
                )
            )
            await self.session.execute(
                delete(Address).where(
                    Address.company_id == self.company_id,
                    Address.partner_id == partner.id,
                )
            )
            await self._children(partner)
        return partner

    async def delete(self, partner_id: UUID, *, expected_version: int, actor_id: UUID) -> None:
        identity(partner_id)
        identity(actor_id)
        version(expected_version)
        async with constraints():
            result = await self.session.execute(
                delete(Partner)
                .where(
                    Partner.company_id == self.company_id,
                    Partner.id == partner_id,
                    Partner.version == expected_version,
                )
                .returning(Partner.id)
            )
            changed(result.scalar_one_or_none())

    def _statement(self) -> Select[tuple[Partner, str, Address]]:
        return (
            select(Partner, Role.role, Address)
            .outerjoin(
                Role,
                and_(
                    Role.company_id == Partner.company_id,
                    Role.partner_id == Partner.id,
                ),
            )
            .outerjoin(
                Address,
                and_(
                    Address.company_id == Partner.company_id,
                    Address.partner_id == Partner.id,
                ),
            )
            .where(Partner.company_id == self.company_id)
            .order_by(
                Partner.legal_name,
                Partner.id,
                Role.role,
                Address.position,
            )
            .execution_options(populate_existing=True)
        )

    async def _read(
        self,
        identifiers: tuple[UUID, ...],
        *,
        for_update: bool = False,
    ) -> tuple[BusinessPartner, ...]:
        statement = self._statement().where(Partner.id.in_(identifiers))
        if for_update:
            statement = statement.with_for_update(of=Partner)
        return self._map((await self.session.execute(statement)).all())

    @staticmethod
    def _map(
        rows: Sequence[Row[tuple[Partner, str, Address]]],
    ) -> tuple[BusinessPartner, ...]:
        roots: dict[UUID, Partner] = {}
        roles: dict[UUID, set[PartnerRole]] = {}
        addresses: dict[UUID, dict[UUID, PartnerAddress]] = {}
        for root, role, address in rows:
            roots[root.id] = root
            roles.setdefault(root.id, set())
            addresses.setdefault(root.id, {})
            if role is not None:
                roles[root.id].add(PartnerRole(role))
            if address is not None:
                addresses[root.id][address.id] = PartnerAddress(
                    address.id,
                    address.company_id,
                    address.partner_id,
                    address.code,
                    AddressUse(address.address_use),
                    PostalAddress(
                        address.street,
                        address.number,
                        address.district,
                        address.city,
                        address.region,
                        address.postal_code,
                        address.country_code,
                        address.complement,
                    ),
                    address.is_primary,
                )
        return tuple(
            BusinessPartner(
                root.id,
                root.company_id,
                TaxIdentity(
                    TaxIdentityKind(root.identity_kind),
                    root.identity_value,
                    root.identity_country_code,
                ),
                root.legal_name,
                frozenset(roles[root.id]),
                TaxRegime(root.tax_regime),
                root.trade_name,
                PartnerStatus(root.status),
                tuple(addresses[root.id].values()),
                root.version,
            )
            for root in roots.values()
        )

    async def _children(self, partner: BusinessPartner) -> None:
        self.session.add_all(
            Role(
                company_id=self.company_id,
                partner_id=partner.id,
                role=role.value,
            )
            for role in sorted(partner.roles)
        )
        self.session.add_all(
            Address(
                company_id=self.company_id,
                id=item.id,
                partner_id=partner.id,
                code=item.code,
                position=position,
                address_use=item.use.value,
                is_primary=item.is_primary,
                street=item.address.street,
                number=item.address.number,
                district=item.address.district,
                city=item.address.city,
                region=item.address.region,
                postal_code=item.address.postal_code,
                country_code=item.address.country_code,
                complement=item.address.complement,
            )
            for position, item in enumerate(partner.addresses)
        )
        await self.session.flush()


__all__ = ["BusinessPartnerRepository"]
