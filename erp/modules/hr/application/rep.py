"""Vendor-neutral REP ingestion facts and trusted source configuration."""

import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID


class RepKind(StrEnum):
    C = "REP_C"
    A = "REP_A"
    P = "REP_P"


class CrcAlgorithm(StrEnum):
    KERMIT = "KERMIT"
    CCITT_FALSE = "CCITT_FALSE"


class RepImportError(ValueError):
    """Invalid or incompatible original REP evidence."""


@dataclass(frozen=True, slots=True)
class RepSource:
    company_id: UUID
    rep_serial: str
    factory_identifier: str
    employer_tax_id: str
    kind: RepKind
    crc_algorithm: CrcAlgorithm

    def __post_init__(self) -> None:
        if (
            self.company_id.int == 0
            or re.fullmatch(r"(?:[A-Z0-9]{14}|[0-9]{11})", self.employer_tax_id) is None
        ):
            raise RepImportError("An identified employer and company are required.")
        if (
            not self.rep_serial.strip()
            or not self.factory_identifier.isascii()
            or not self.factory_identifier.isdigit()
            or len(self.factory_identifier) != 17
        ):
            raise RepImportError(
                "A registered REP sequence and 17-digit source identifier are required."
            )
        if not isinstance(self.kind, RepKind) or not isinstance(self.crc_algorithm, CrcAlgorithm):
            raise RepImportError("Unknown REP profile.")
        if self.kind is not RepKind.C and self.crc_algorithm is not CrcAlgorithm.KERMIT:
            raise RepImportError("REP-A/P require the KERMIT CRC profile.")


@dataclass(frozen=True, slots=True)
class ExternalPunch:
    nsr: int
    worker_id: str = field(repr=False)
    occurred_at: datetime


@dataclass(frozen=True, slots=True)
class RepBatch:
    source: RepSource
    original: bytes = field(repr=False)
    punches: tuple[ExternalPunch, ...]
    layout: str


class RepAdapter(Protocol):
    def parse(self, original: bytes, source: RepSource) -> RepBatch: ...


__all__ = [
    "CrcAlgorithm",
    "ExternalPunch",
    "RepAdapter",
    "RepBatch",
    "RepImportError",
    "RepKind",
    "RepSource",
]
