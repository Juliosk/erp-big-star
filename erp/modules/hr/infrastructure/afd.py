"""Portaria 671 fixed-width AFD reader with original-byte integrity checks."""

import hashlib
import re
from collections import Counter
from datetime import date, datetime

from erp.modules.hr.application.rep import (
    CrcAlgorithm,
    ExternalPunch,
    RepBatch,
    RepImportError,
    RepKind,
    RepSource,
)

_STAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:00[+-]\d{4}", re.ASCII)
_LENGTHS = {"2": 331, "3": 50, "4": 73, "5": 118, "6": 36, "7": 137}
_DIGITS = re.compile(r"[0-9]+")


def crc16(data: bytes, algorithm: CrcAlgorithm) -> str:
    value = 0 if algorithm is CrcAlgorithm.KERMIT else 0xFFFF
    for byte in data:
        if algorithm is CrcAlgorithm.KERMIT:
            value ^= byte
            for _ in range(8):
                value = (value >> 1) ^ (0x8408 if value & 1 else 0)
        else:
            value ^= byte << 8
            for _ in range(8):
                value = ((value << 1) ^ (0x1021 if value & 0x8000 else 0)) & 0xFFFF
    return f"{value:04X}"


def _stamp(text: str) -> datetime:
    if _STAMP.fullmatch(text) is None:
        raise RepImportError("AFD timestamps must contain minute precision and an explicit offset.")
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%S%z")
    except ValueError:
        raise RepImportError("Invalid AFD timestamp.") from None


def _number(text: str) -> int:
    if _DIGITS.fullmatch(text) is None:
        raise RepImportError("Invalid AFD numeric field.")
    return int(text)


def _crc(line: bytes, source: RepSource) -> None:
    if line[-4:].decode("ascii", errors="replace").upper() != crc16(
        line[:-4], source.crc_algorithm
    ):
        raise RepImportError("AFD CRC mismatch.")


class AfdParser:
    """Read complete layout 003/004 files, including non-punch records."""

    def __init__(self, *, previous_hash: str = "") -> None:
        if previous_hash and re.fullmatch(r"[0-9a-fA-F]{64}", previous_hash) is None:
            raise RepImportError("A previous REP-P hash must contain 64 hexadecimal digits.")
        self._previous_hash = previous_hash

    def parse(self, original: bytes, source: RepSource) -> RepBatch:
        if not original or len(original) > 16 * 1024 * 1024 or not original.endswith(b"\r\n"):
            raise RepImportError("AFD requires a bounded file with CRLF line endings.")
        lines = original[:-2].split(b"\r\n")
        if len(lines) < 3 or any(not line or b"\n" in line or b"\r" in line for line in lines):
            raise RepImportError("AFD requires header, trailer, signature and nonempty records.")
        header, trailer, signature = lines[0], lines[-2], lines[-1]
        if len(header) != 302 or header[:10] != b"0000000001":
            raise RepImportError("Invalid AFD header.")
        _crc(header, source)
        text = header.decode("latin-1")
        employer = text[11:25].strip()
        if text[10] not in {"1", "2"} or employer != source.employer_tax_id:
            raise RepImportError("AFD employer differs from the registered source.")
        if text[189:206] != source.factory_identifier or text[250:253] not in {"003", "004"}:
            raise RepImportError("AFD source or layout differs from the registered source.")
        try:
            start, end = date.fromisoformat(text[206:216]), date.fromisoformat(text[216:226])
        except ValueError:
            raise RepImportError("Invalid AFD period.") from None
        if end < start:
            raise RepImportError("Reversed AFD period.")
        _stamp(text[226:250])
        if (
            len(trailer) != 64
            or trailer[:9] != b"999999999"
            or trailer[-1:] != b"9"
            or len(signature) != 100
        ):
            raise RepImportError("Invalid AFD trailer or signature record.")
        if source.kind is not RepKind.C and signature != b"ASSINATURA_DIGITAL_EM_ARQUIVO_P7S".ljust(
            100
        ):
            raise RepImportError("REP-A/P requires the detached signature marker.")
        counts: Counter[str] = Counter()
        marks: list[ExternalPunch] = []
        last_nsr, previous_hash = 0, self._previous_hash
        for raw in lines[1:-2]:
            record = raw.decode("latin-1")
            kind = record[9:10]
            if kind not in _LENGTHS or len(raw) != _LENGTHS[kind]:
                raise RepImportError("Unknown AFD record type or width.")
            nsr = _number(record[:9])
            if nsr <= last_nsr:
                raise RepImportError("AFD NSRs must be strictly increasing.")
            last_nsr = nsr
            counts[kind] += 1
            stamp = _stamp(record[10:34])
            if kind in {"2", "3", "4", "5"}:
                _crc(raw, source)
            if kind == "4":
                _stamp(record[34:58])
            if kind == "7":
                if (
                    source.kind is not RepKind.P
                    or record[70:72] not in {"01", "02", "03", "04", "05"}
                    or record[72] not in {"0", "1"}
                ):
                    raise RepImportError("Invalid REP-P collector or connectivity flag.")
                _stamp(record[46:70])
                expected = hashlib.sha256(raw[:73] + previous_hash.encode("ascii")).hexdigest()
                if expected.upper() != record[73:137].upper():
                    raise RepImportError("REP-P SHA-256 chain mismatch.")
                previous_hash = record[73:137]
            if kind in {"3", "7"}:
                if kind == "3" and source.kind is RepKind.P:
                    raise RepImportError("REP-P punches require record type 7.")
                worker = record[34:46]
                if len(worker) != 12 or worker[0] != "0":
                    raise RepImportError("AFD employee CPF must be zero-padded to 12 digits.")
                _number(worker)
                if not start <= stamp.date() <= end:
                    raise RepImportError("A punch is outside the declared AFD period.")
                marks.append(ExternalPunch(nsr, worker[1:], stamp))
        for index, kind in enumerate(("2", "3", "4", "5", "6", "7")):
            if _number(trailer[9 + index * 9 : 18 + index * 9].decode("ascii")) != counts[kind]:
                raise RepImportError("AFD trailer counts differ from its body.")
        return RepBatch(source, original, tuple(marks), text[250:253])


__all__ = ["AfdParser", "crc16"]
