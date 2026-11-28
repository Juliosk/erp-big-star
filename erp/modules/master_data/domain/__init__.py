"""Public pure-domain vocabulary of the MDM context."""

from erp.modules.master_data.domain.address import AddressUse, PartnerAddress, PostalAddress
from erp.modules.master_data.domain.banking import (
    BankAccount,
    BankAccountStatus,
    BankAccountType,
    BankCoordinates,
)
from erp.modules.master_data.domain.business_partner import (
    BusinessPartner,
    PartnerRole,
    PartnerStatus,
    TaxRegime,
)
from erp.modules.master_data.domain.exceptions import (
    InvalidBankAccountError,
    InvalidMasterDataStateError,
    InvalidPixKeyError,
    InvalidTaxIdentityError,
    MasterDataConflictError,
    MasterDataError,
    MasterDataNotFoundError,
    MasterDataScopeError,
    MasterDataVersionConflictError,
)
from erp.modules.master_data.domain.pix import PixKey, PixKeyKind
from erp.modules.master_data.domain.tax_identity import TaxIdentity, TaxIdentityKind

__all__ = [
    "AddressUse",
    "BankAccount",
    "BankAccountStatus",
    "BankAccountType",
    "BankCoordinates",
    "BusinessPartner",
    "InvalidBankAccountError",
    "InvalidMasterDataStateError",
    "InvalidPixKeyError",
    "InvalidTaxIdentityError",
    "MasterDataConflictError",
    "MasterDataError",
    "MasterDataNotFoundError",
    "MasterDataScopeError",
    "MasterDataVersionConflictError",
    "PartnerAddress",
    "PartnerRole",
    "PartnerStatus",
    "PixKey",
    "PixKeyKind",
    "PostalAddress",
    "TaxIdentity",
    "TaxIdentityKind",
    "TaxRegime",
]
