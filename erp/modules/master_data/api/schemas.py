"""Strict transport DTOs; semantic validation belongs to the pure MDM domain."""

from dataclasses import asdict, replace
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from erp.modules.master_data.application.partners import PartnerMasterChanges
from erp.modules.master_data.domain import (
    AddressUse,
    BankAccount,
    BankAccountStatus,
    BankAccountType,
    BankCoordinates,
    BusinessPartner,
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


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TaxIdentityInput(StrictInput):
    kind: TaxIdentityKind
    value: str = Field(min_length=1, max_length=60)
    country_code: str = Field(default="BR", min_length=2, max_length=2)

    def domain(self) -> TaxIdentity:
        return TaxIdentity(self.kind, self.value, self.country_code)


class PostalAddressInput(StrictInput):
    street: str = Field(min_length=1, max_length=200)
    number: str = Field(min_length=1, max_length=200)
    district: str = Field(min_length=1, max_length=200)
    city: str = Field(min_length=1, max_length=200)
    region: str = Field(min_length=1, max_length=200)
    postal_code: str = Field(max_length=20)
    country_code: str = Field(default="BR", min_length=2, max_length=2)
    complement: str = Field(default="", max_length=200)


class AddressInput(StrictInput):
    id: UUID | None = None
    code: str = Field(min_length=1, max_length=50)
    use: AddressUse
    address: PostalAddressInput
    is_primary: bool = False

    def domain(self, company_id: UUID, partner_id: UUID) -> PartnerAddress:
        return PartnerAddress(
            self.id or uuid4(),
            company_id,
            partner_id,
            self.code,
            self.use,
            PostalAddress(**self.address.model_dump()),
            self.is_primary,
        )


class PartnerInput(StrictInput):
    tax_identity: TaxIdentityInput
    legal_name: str = Field(min_length=1, max_length=250)
    trade_name: str | None = Field(default=None, min_length=1, max_length=250)
    roles: list[PartnerRole] = Field(min_length=1, max_length=4)
    tax_regime: TaxRegime
    addresses: list[AddressInput] = Field(default_factory=list, max_length=100)

    def domain(self, company_id: UUID) -> BusinessPartner:
        value = BusinessPartner.create(
            company_id=company_id,
            tax_identity=self.tax_identity.domain(),
            legal_name=self.legal_name,
            trade_name=self.trade_name,
            roles=frozenset(self.roles),
            tax_regime=self.tax_regime,
        )
        return replace(
            value, addresses=tuple(item.domain(company_id, value.id) for item in self.addresses)
        )


class PartnerPatch(StrictInput):
    legal_name: str | None = Field(default=None, min_length=1, max_length=250)
    trade_name: str | None = Field(default=None, min_length=1, max_length=250)
    tax_regime: TaxRegime | None = None

    def changes(self) -> PartnerMasterChanges:
        if ("legal_name" in self.model_fields_set and self.legal_name is None) or (
            "tax_regime" in self.model_fields_set and self.tax_regime is None
        ):
            from erp.modules.master_data.domain import MasterDataError

            raise MasterDataError("Name and tax regime cannot be null.")
        return PartnerMasterChanges(
            self.legal_name,
            self.trade_name,
            "trade_name" in self.model_fields_set and self.trade_name is None,
            self.tax_regime,
        )


class RolesInput(StrictInput):
    roles: list[PartnerRole] = Field(min_length=1, max_length=4)


class AddressesInput(StrictInput):
    addresses: list[AddressInput] = Field(max_length=100)


class StatusInput(StrictInput):
    status: PartnerStatus


class BankCoordinatesInput(StrictInput):
    bank_code: str | None = Field(default=None, max_length=3)
    ispb: str | None = Field(default=None, max_length=8)
    branch_number: str = Field(min_length=1, max_length=5)
    account_number: str = Field(min_length=1, max_length=20)
    branch_digit: str = Field(default="", max_length=1)
    account_digit: str = Field(default="", max_length=2)

    def domain(self) -> BankCoordinates:
        return BankCoordinates(**self.model_dump())


class PixInput(StrictInput):
    kind: PixKeyKind
    value: str = Field(min_length=1, max_length=77)

    def domain(self) -> PixKey:
        return PixKey(self.kind, self.value)


class BankInput(StrictInput):
    partner_id: UUID
    coordinates: BankCoordinatesInput
    account_type: BankAccountType
    pix_keys: list[PixInput] = Field(default_factory=list, max_length=100)


class BankPatch(StrictInput):
    coordinates: BankCoordinatesInput
    account_type: BankAccountType


class PixKeysInput(StrictInput):
    pix_keys: list[PixInput] = Field(max_length=100)


class AddressOutput(AddressInput):
    id: UUID
    company_id: UUID
    partner_id: UUID


class PartnerOutput(StrictInput):
    id: UUID
    company_id: UUID
    tax_identity: TaxIdentityInput
    legal_name: str
    trade_name: str | None
    roles: list[PartnerRole]
    tax_regime: TaxRegime
    status: PartnerStatus
    addresses: list[AddressOutput]
    version: int

    @classmethod
    def of(cls, value: BusinessPartner) -> PartnerOutput:
        return cls.model_validate({**asdict(value), "roles": sorted(value.roles)})


class BankCoordinatesOutput(StrictInput):
    bank_code: str | None
    ispb: str | None
    branch_number: str
    account_number: str
    branch_digit: str
    account_digit: str


class BankOutput(StrictInput):
    id: UUID
    company_id: UUID
    partner_id: UUID
    holder_identity: TaxIdentityInput
    coordinates: BankCoordinatesOutput
    account_type: BankAccountType
    status: BankAccountStatus
    pix_keys: list[PixInput]
    version: int
    sensitive: bool

    @classmethod
    def of(cls, value: BankAccount, *, sensitive: bool = False) -> BankOutput:
        payload = asdict(value)
        if not sensitive:
            payload["holder_identity"]["value"] = "***" + value.holder_identity.value[-4:]
            payload["coordinates"].update(
                branch_number="***",
                branch_digit="*",
                account_number="***"
                + (
                    value.coordinates.account_number[-4:]
                    if len(value.coordinates.account_number) > 4
                    else ""
                ),
                account_digit="*",
            )
            payload["pix_keys"] = [{"kind": key.kind, "value": "***"} for key in value.pix_keys]
        return cls.model_validate({**payload, "sensitive": sensitive})


class PartnerPage(StrictInput):
    items: list[PartnerOutput]
    page: int
    page_size: int
    has_more: bool


class BankPage(StrictInput):
    items: list[BankOutput]
    page: int
    page_size: int
    has_more: bool
