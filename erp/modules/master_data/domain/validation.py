"""Internal normalization shared only inside this bounded context."""

import re
from uuid import UUID

from erp.modules.master_data.domain.exceptions import MasterDataError


def text(value: str, label: str, maximum: int) -> str:
    if not isinstance(value, str):
        raise MasterDataError(f"{label} must be text.")
    normalized = value.strip()
    if not 1 <= len(normalized) <= maximum or not normalized.isprintable():
        raise MasterDataError(f"{label} must be bounded, printable, non-empty text.")
    return normalized


def country(value: str) -> str:
    normalized = text(value, "country_code", 2).upper()
    if re.fullmatch(r"[A-Z]{2}", normalized) is None:
        raise MasterDataError("country_code requires two ASCII letters.")
    return normalized


def identity(value: UUID) -> None:
    if not isinstance(value, UUID) or value.int == 0:
        raise MasterDataError("A non-nil UUID is required.")


def version(value: int) -> None:
    if type(value) is not int or value < 1:
        raise MasterDataError("A positive integer version is required.")


__all__: list[str] = []
