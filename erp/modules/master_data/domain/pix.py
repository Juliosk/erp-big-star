"""DICT-compatible key syntax; no ownership or existence claim is made."""

import re
from dataclasses import dataclass, field
from enum import StrEnum

from erp.modules.master_data.domain.exceptions import InvalidPixKeyError
from erp.modules.master_data.domain.tax_identity import TaxIdentity, TaxIdentityKind

_EMAIL = re.compile(
    r"[a-z0-9.!#$'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*"
)
_EVP = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


class PixKeyKind(StrEnum):
    CPF = "CPF"
    CNPJ = "CNPJ"
    PHONE = "PHONE"
    EMAIL = "EMAIL"
    EVP = "EVP"


@dataclass(frozen=True, slots=True)
class PixKey:
    kind: PixKeyKind
    value: str = field(repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.kind, PixKeyKind) or not isinstance(self.value, str):
            raise InvalidPixKeyError("A typed PIX key and textual value are required.")
        value = self.value.strip()
        if self.kind in {PixKeyKind.CPF, PixKeyKind.CNPJ}:
            value = TaxIdentity(TaxIdentityKind(self.kind.value), value).value
        elif self.kind is PixKeyKind.PHONE:
            if re.fullmatch(r"\+[1-9][0-9]{1,14}", value) is None:
                raise InvalidPixKeyError("PIX phone requires canonical E.164 syntax.")
        elif self.kind is PixKeyKind.EMAIL:
            value = value.lower()
            if len(value) > 77 or _EMAIL.fullmatch(value) is None:
                raise InvalidPixKeyError(
                    "PIX email requires DICT syntax and at most 77 characters."
                )
        else:
            value = value.lower()
            if _EVP.fullmatch(value) is None:
                raise InvalidPixKeyError(
                    "PIX EVP requires a canonical UUID-shaped key issued by DICT."
                )
        object.__setattr__(self, "value", value)


__all__ = ["PixKey", "PixKeyKind"]
