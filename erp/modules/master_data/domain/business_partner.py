"""One company-scoped party with compositional commercial roles."""

from dataclasses import dataclass, field, replace
from enum import StrEnum
from uuid import UUID, uuid4

from erp.modules.master_data.domain.address import PartnerAddress
from erp.modules.master_data.domain.exceptions import (
    InvalidMasterDataStateError,
    MasterDataConflictError,
    MasterDataError,
    MasterDataScopeError,
)
from erp.modules.master_data.domain.tax_identity import TaxIdentity, TaxIdentityKind
from erp.modules.master_data.domain.validation import identity, text, version


class PartnerRole(StrEnum):
    CUSTOMER = "CUSTOMER"
    SUPPLIER = "SUPPLIER"
    CARRIER = "CARRIER"
    REPRESENTATIVE = "REPRESENTATIVE"
    EMPLOYEE = "EMPLOYEE"


class PartnerStatus(StrEnum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"
    BLOCKED = "BLOCKED"


class TaxRegime(StrEnum):
    NOT_APPLICABLE = "NOT_APPLICABLE"
    SIMPLES_NACIONAL = "1"
    SIMPLES_EXCESS_REVENUE = "2"
    NORMAL = "3"
    MEI = "4"


@dataclass(frozen=True, slots=True)
class BusinessPartner:
    id: UUID
    company_id: UUID
    tax_identity: TaxIdentity = field(repr=False)
    legal_name: str = field(repr=False)
    roles: frozenset[PartnerRole]
    tax_regime: TaxRegime
    trade_name: str | None = field(default=None, repr=False)
    status: PartnerStatus = PartnerStatus.ACTIVE
    addresses: tuple[PartnerAddress, ...] = field(default=(), repr=False)
    version: int = 1

    def __post_init__(self) -> None:
        identity(self.id)
        identity(self.company_id)
        version(self.version)
        if not isinstance(self.tax_identity, TaxIdentity):
            raise MasterDataError("A validated tax identity is required.")
        if (
            not isinstance(self.roles, frozenset)
            or not self.roles
            or any(not isinstance(role, PartnerRole) for role in self.roles)
        ):
            raise MasterDataError("At least one typed compositional partner role is required.")
        if not isinstance(self.tax_regime, TaxRegime) or not isinstance(self.status, PartnerStatus):
            raise MasterDataError("Typed tax regime and partner status are required.")
        company_identity = self.tax_identity.kind is TaxIdentityKind.CNPJ
        if company_identity == (self.tax_regime is TaxRegime.NOT_APPLICABLE):
            raise MasterDataError(
                "CNPJ partners require a tax regime; other identities use NOT_APPLICABLE."
            )
        object.__setattr__(self, "legal_name", text(self.legal_name, "legal_name", 250))
        if self.trade_name is not None:
            object.__setattr__(self, "trade_name", text(self.trade_name, "trade_name", 250))
        _addresses(self.id, self.company_id, self.addresses)

    @classmethod
    def create(
        cls,
        *,
        company_id: UUID,
        tax_identity: TaxIdentity,
        legal_name: str,
        roles: frozenset[PartnerRole],
        tax_regime: TaxRegime,
        trade_name: str | None = None,
    ) -> BusinessPartner:
        return cls(uuid4(), company_id, tax_identity, legal_name, roles, tax_regime, trade_name)

    def grant_role(self, role: PartnerRole) -> BusinessPartner:
        _role(role)
        if role in self.roles:
            return self
        return replace(self, roles=self.roles | {role}, version=self.version + 1)

    def revoke_role(self, role: PartnerRole) -> BusinessPartner:
        _role(role)
        if role not in self.roles:
            return self
        if len(self.roles) == 1:
            raise InvalidMasterDataStateError("A partner must retain at least one role.")
        return replace(self, roles=self.roles - {role}, version=self.version + 1)

    def add_address(self, address: PartnerAddress) -> BusinessPartner:
        return replace(self, addresses=(*self.addresses, address), version=self.version + 1)

    def update_master(
        self, *, legal_name: str, trade_name: str | None, tax_regime: TaxRegime
    ) -> BusinessPartner:
        candidate = replace(
            self, legal_name=legal_name, trade_name=trade_name, tax_regime=tax_regime
        )
        return self if candidate == self else replace(candidate, version=self.version + 1)

    def transition(self, target: PartnerStatus) -> BusinessPartner:
        if not isinstance(target, PartnerStatus):
            raise InvalidMasterDataStateError("Unknown partner status.")
        if target is self.status:
            return self
        if self.status is PartnerStatus.BLOCKED and target is PartnerStatus.INACTIVE:
            raise InvalidMasterDataStateError("A blocked partner requires explicit reactivation.")
        return replace(self, status=target, version=self.version + 1)


def _role(value: PartnerRole) -> None:
    if not isinstance(value, PartnerRole):
        raise MasterDataError("An official partner role is required.")


def _addresses(partner_id: UUID, company_id: UUID, addresses: tuple[PartnerAddress, ...]) -> None:
    if not isinstance(addresses, tuple) or any(
        not isinstance(item, PartnerAddress) for item in addresses
    ):
        raise MasterDataError("Partner addresses must be an immutable typed tuple.")
    if any(item.partner_id != partner_id or item.company_id != company_id for item in addresses):
        raise MasterDataScopeError("An address belongs to another partner or company.")
    if len({item.id for item in addresses}) != len(addresses) or len(
        {item.code for item in addresses}
    ) != len(addresses):
        raise MasterDataConflictError("Partner address identifiers and codes must be unique.")
    primary_uses = [item.use for item in addresses if item.is_primary]
    if len(set(primary_uses)) != len(primary_uses):
        raise MasterDataConflictError("Only one primary address per use is allowed.")


__all__ = ["BusinessPartner", "PartnerRole", "PartnerStatus", "TaxRegime"]
