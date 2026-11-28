"""Immutable addresses with tenant/partner ownership on each address entity."""

import re
from dataclasses import dataclass, field
from enum import StrEnum
from uuid import UUID

from erp.modules.master_data.domain.exceptions import MasterDataError
from erp.modules.master_data.domain.validation import country, identity, text

_BRAZILIAN_STATES = frozenset(
    [
        "AC",
        "AL",
        "AP",
        "AM",
        "BA",
        "CE",
        "DF",
        "ES",
        "GO",
        "MA",
        "MT",
        "MS",
        "MG",
        "PA",
        "PB",
        "PR",
        "PE",
        "PI",
        "RJ",
        "RN",
        "RS",
        "RO",
        "RR",
        "SC",
        "SP",
        "SE",
        "TO",
    ]
)


@dataclass(frozen=True, slots=True)
class PostalAddress:
    street: str = field(repr=False)
    number: str = field(repr=False)
    district: str = field(repr=False)
    city: str
    region: str
    postal_code: str = field(repr=False)
    country_code: str = "BR"
    complement: str = field(default="", repr=False)

    def __post_init__(self) -> None:
        nation = country(self.country_code)
        for name in ("street", "number", "district", "city", "region"):
            object.__setattr__(self, name, text(getattr(self, name), name, 200))
        if not isinstance(self.postal_code, str):
            raise MasterDataError("Postal code must be text.")
        postal = self.postal_code.strip()
        region = self.region
        if nation == "BR":
            region = region.upper()
            if (
                region not in _BRAZILIAN_STATES
                or re.fullmatch(r"[0-9]{5}-?[0-9]{3}", postal) is None
            ):
                raise MasterDataError("Brazilian addresses require a UF and eight-digit CEP.")
            postal = postal.replace("-", "")
        elif postal and re.fullmatch(r"[A-Za-z0-9 -]{1,20}", postal) is None:
            raise MasterDataError("Invalid foreign postal code.")
        if self.complement:
            object.__setattr__(self, "complement", text(self.complement, "complement", 200))
        object.__setattr__(self, "postal_code", postal)
        object.__setattr__(self, "region", region)
        object.__setattr__(self, "country_code", nation)


class AddressUse(StrEnum):
    REGISTERED = "REGISTERED"
    BILLING = "BILLING"
    SHIPPING = "SHIPPING"


@dataclass(frozen=True, slots=True)
class PartnerAddress:
    id: UUID
    company_id: UUID
    partner_id: UUID
    code: str
    use: AddressUse
    address: PostalAddress = field(repr=False)
    is_primary: bool = False

    def __post_init__(self) -> None:
        for value in (self.id, self.company_id, self.partner_id):
            identity(value)
        object.__setattr__(self, "code", text(self.code, "address code", 50).upper())
        if (
            not isinstance(self.use, AddressUse)
            or not isinstance(self.address, PostalAddress)
            or type(self.is_primary) is not bool
        ):
            raise MasterDataError(
                "A typed address use, postal address and primary flag are required."
            )


__all__ = ["AddressUse", "PartnerAddress", "PostalAddress"]
