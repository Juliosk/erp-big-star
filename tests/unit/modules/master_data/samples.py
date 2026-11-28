"""Synthetic, deterministic MDM fixtures; no persistence or external services."""

from uuid import UUID

from erp.modules.master_data.domain import (
    BankCoordinates,
    BusinessPartner,
    PartnerRole,
    PostalAddress,
    TaxIdentity,
    TaxIdentityKind,
    TaxRegime,
)

COMPANY = UUID(int=1)
PARTNER = UUID(int=2)


def partner() -> BusinessPartner:
    return BusinessPartner(
        PARTNER,
        COMPANY,
        TaxIdentity(TaxIdentityKind.CNPJ, "12.ABC.345/01DE-35"),
        " Synthetic Partner ",
        frozenset({PartnerRole.CUSTOMER, PartnerRole.SUPPLIER}),
        TaxRegime.NORMAL,
    )


def coordinates() -> BankCoordinates:
    return BankCoordinates("001", "00000000", "00001", "0000012345", "X", "36")


def address() -> PostalAddress:
    return PostalAddress(
        " Rua Sintética ",
        " S/N ",
        " Centro ",
        " São Paulo ",
        "sp",
        "01001-000",
        complement=" Sala 1 ",
    )
