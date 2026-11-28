"""Stable MDM failures, independent of HTTP and persistence."""


class MasterDataError(ValueError):
    code = "MDM_VALIDATION_ERROR"


class InvalidTaxIdentityError(MasterDataError):
    code = "MDM_INVALID_TAX_IDENTITY"


class InvalidPixKeyError(MasterDataError):
    code = "MDM_INVALID_PIX_KEY"


class InvalidBankAccountError(MasterDataError):
    code = "MDM_INVALID_BANK_ACCOUNT"


class MasterDataScopeError(MasterDataError):
    code = "MDM_SCOPE_VIOLATION"


class MasterDataConflictError(MasterDataError):
    code = "MDM_CONFLICT"


class MasterDataVersionConflictError(MasterDataConflictError):
    code = "VERSION_CONFLICT"


class InvalidMasterDataStateError(MasterDataError):
    code = "MDM_INVALID_STATE"


class MasterDataNotFoundError(MasterDataError):
    code = "MDM_RESOURCE_NOT_FOUND"


__all__ = [
    "InvalidBankAccountError",
    "InvalidMasterDataStateError",
    "InvalidPixKeyError",
    "InvalidTaxIdentityError",
    "MasterDataConflictError",
    "MasterDataError",
    "MasterDataNotFoundError",
    "MasterDataScopeError",
    "MasterDataVersionConflictError",
]
