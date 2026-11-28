"""Company/partner-bound domestic banking data and structural layout checks."""

import re
from dataclasses import dataclass, field, replace
from enum import StrEnum
from uuid import UUID, uuid4

from erp.modules.master_data.domain.business_partner import BusinessPartner, PartnerStatus
from erp.modules.master_data.domain.exceptions import (
    InvalidBankAccountError,
    InvalidMasterDataStateError,
    MasterDataConflictError,
    MasterDataScopeError,
)
from erp.modules.master_data.domain.pix import PixKey, PixKeyKind
from erp.modules.master_data.domain.tax_identity import TaxIdentity, TaxIdentityKind
from erp.modules.master_data.domain.validation import identity, version


class BankAccountType(StrEnum):
    CHECKING = "CHECKING"
    SAVINGS = "SAVINGS"
    PAYMENT = "PAYMENT"


class BankAccountStatus(StrEnum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"


@dataclass(frozen=True, slots=True)
class BankCoordinates:
    bank_code: str | None
    ispb: str | None
    branch_number: str = field(repr=False)
    account_number: str = field(repr=False)
    branch_digit: str = field(default="", repr=False)
    account_digit: str = field(default="", repr=False)

    def __post_init__(self) -> None:
        if self.bank_code is None and self.ispb is None:
            raise InvalidBankAccountError("A COMPE code or ISPB is required.")
        if self.bank_code is not None and not _matches(self.bank_code, r"[0-9]{3}"):
            raise InvalidBankAccountError("COMPE requires exactly three ASCII digits.")
        if self.ispb is not None and not _matches(self.ispb, r"[A-Z0-9]{8}"):
            raise InvalidBankAccountError(
                "ISPB requires eight canonical ASCII alphanumeric characters."
            )
        if not _matches(self.branch_number, r"[0-9]{1,5}") or not _matches(
            self.account_number, r"[0-9]{1,20}"
        ):
            raise InvalidBankAccountError(
                "Branch/account must preserve digits within their structural limits."
            )
        if not _matches(self.branch_digit, r"[A-Z0-9]?") or not _matches(
            self.account_digit, r"[A-Z0-9]{0,2}"
        ):
            raise InvalidBankAccountError("Invalid branch/account digit structure.")

    def require_cnab240_compatible(self) -> None:
        if self.bank_code is None or len(self.account_number) > 12:
            raise InvalidBankAccountError(
                "CNAB 240 requires COMPE and an account of at most 12 digits; truncation is forbidden."
            )


@dataclass(frozen=True, slots=True)
class BankAccount:
    id: UUID
    company_id: UUID
    partner_id: UUID
    holder_identity: TaxIdentity = field(repr=False)
    coordinates: BankCoordinates = field(repr=False)
    account_type: BankAccountType
    pix_keys: tuple[PixKey, ...] = field(default=(), repr=False)
    status: BankAccountStatus = BankAccountStatus.ACTIVE
    version: int = 1

    def __post_init__(self) -> None:
        for value in (self.id, self.company_id, self.partner_id):
            identity(value)
        version(self.version)
        if (
            not isinstance(self.holder_identity, TaxIdentity)
            or self.holder_identity.kind is TaxIdentityKind.FOREIGN
        ):
            raise InvalidBankAccountError("Domestic accounts require a Brazilian holder identity.")
        if (
            not isinstance(self.coordinates, BankCoordinates)
            or not isinstance(self.account_type, BankAccountType)
            or not isinstance(self.status, BankAccountStatus)
        ):
            raise InvalidBankAccountError(
                "Typed bank coordinates, account type and status are required."
            )
        if not isinstance(self.pix_keys, tuple) or any(
            not isinstance(key, PixKey) for key in self.pix_keys
        ):
            raise InvalidBankAccountError("PIX bindings must be an immutable typed tuple.")
        if len({key.value for key in self.pix_keys}) != len(self.pix_keys):
            raise MasterDataConflictError("The account already contains this PIX key.")
        for key in self.pix_keys:
            _holder_key(self.holder_identity, key)

    @classmethod
    def create(
        cls,
        *,
        partner: BusinessPartner,
        coordinates: BankCoordinates,
        account_type: BankAccountType,
    ) -> BankAccount:
        account = cls(
            uuid4(), partner.company_id, partner.id, partner.tax_identity, coordinates, account_type
        )
        account.validate_partner(partner)
        return account

    def validate_partner(self, partner: BusinessPartner) -> None:
        if (self.company_id, self.partner_id) != (partner.company_id, partner.id):
            raise MasterDataScopeError("Bank account and partner must share company and identity.")
        if self.holder_identity != partner.tax_identity:
            raise InvalidBankAccountError(
                "Third-party beneficiary accounts require a separate governed process."
            )
        if partner.status is not PartnerStatus.ACTIVE:
            raise InvalidMasterDataStateError("An active partner is required for banking use.")

    def add_pix_key(self, key: PixKey) -> BankAccount:
        if self.status is not BankAccountStatus.ACTIVE:
            raise InvalidMasterDataStateError("Inactive accounts cannot receive new PIX bindings.")
        return replace(self, pix_keys=(*self.pix_keys, key), version=self.version + 1)

    def deactivate(self) -> BankAccount:
        if self.status is BankAccountStatus.INACTIVE:
            return self
        return replace(self, status=BankAccountStatus.INACTIVE, version=self.version + 1)


def _matches(value: object, pattern: str) -> bool:
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def _holder_key(holder: TaxIdentity, key: PixKey) -> None:
    if key.kind in {PixKeyKind.CPF, PixKeyKind.CNPJ} and (
        key.kind.value != holder.kind.value or key.value != holder.value
    ):
        raise InvalidBankAccountError("A CPF/CNPJ PIX key must match the account holder.")


__all__ = ["BankAccount", "BankAccountStatus", "BankAccountType", "BankCoordinates"]
