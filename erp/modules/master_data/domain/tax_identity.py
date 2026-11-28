"""Canonical CPF, numeric/alphanumeric CNPJ and explicit foreign identities."""

import re
from dataclasses import dataclass, field
from enum import StrEnum

from erp.modules.master_data.domain.exceptions import InvalidTaxIdentityError
from erp.modules.master_data.domain.validation import country, text


class TaxIdentityKind(StrEnum):
    CPF = "CPF"
    CNPJ = "CNPJ"
    FOREIGN = "FOREIGN"


@dataclass(frozen=True, slots=True)
class TaxIdentity:
    kind: TaxIdentityKind
    value: str = field(repr=False)
    country_code: str = "BR"

    def __post_init__(self) -> None:
        if not isinstance(self.kind, TaxIdentityKind):
            raise InvalidTaxIdentityError("Unknown tax identity kind.")
        nation = country(self.country_code)
        raw = text(self.value, "tax identity", 60)
        if self.kind is TaxIdentityKind.FOREIGN:
            if nation == "BR" or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._/-]{1,59}", raw) is None:
                raise InvalidTaxIdentityError(
                    "A foreign identity requires its origin country and registration."
                )
            canonical = raw.upper()
        else:
            if (
                nation != "BR"
                or not raw.isascii()
                or re.fullmatch(r"[A-Za-z0-9 ./-]+", raw) is None
            ):
                raise InvalidTaxIdentityError(
                    "A Brazilian identity requires an ASCII CPF/CNPJ and country BR."
                )
            canonical = re.sub(r"[ ./-]", "", raw).upper()
            pattern = r"[0-9]{11}" if self.kind is TaxIdentityKind.CPF else r"[A-Z0-9]{12}[0-9]{2}"
            if re.fullmatch(pattern, canonical) is None or len(set(canonical)) == 1:
                raise InvalidTaxIdentityError("Invalid fiscal identity structure.")
            weights = (
                tuple(range(10, 1, -1))
                if self.kind is TaxIdentityKind.CPF
                else (5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
            )
            base = canonical[:-2]
            first = _digit(base, weights)
            second = _digit(
                base + str(first),
                (len(weights) + 2, *weights) if self.kind is TaxIdentityKind.CPF else (6, *weights),
            )
            if canonical[-2:] != f"{first}{second}":
                raise InvalidTaxIdentityError("Invalid fiscal check digits.")
        object.__setattr__(self, "value", canonical)
        object.__setattr__(self, "country_code", nation)

    @property
    def reference(self) -> str:
        return f"{self.kind}:{self.country_code}:***{self.value[-4:]}"


def _digit(base: str, weights: tuple[int, ...]) -> int:
    remainder = (
        sum((ord(character) - 48) * weight for character, weight in zip(base, weights, strict=True))
        % 11
    )
    return 0 if remainder < 2 else 11 - remainder


__all__ = ["TaxIdentity", "TaxIdentityKind"]
