"""Synthetic official-width AFD fixtures using an independent CRC implementation."""

import binascii
import hashlib
from collections import Counter
from datetime import datetime

from erp.modules.hr.application.rep import CrcAlgorithm, RepKind, RepSource

WORKER = "12345678909"


def checksum(raw: bytes, algorithm: CrcAlgorithm) -> bytes:
    if algorithm is CrcAlgorithm.KERMIT:
        reflected = bytes(int(f"{byte:08b}"[::-1], 2) for byte in raw)
        value = int(f"{binascii.crc_hqx(reflected, 0):016b}"[::-1], 2)
    else:
        value = binascii.crc_hqx(raw, 0xFFFF)
    return f"{value:04X}".encode()


def stamp(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%S%z")


def afd(
    source: RepSource,
    marks: tuple[tuple[int, datetime], ...],
    *,
    worker: str = WORKER,
    extra: tuple[bytes, ...] = (),
    previous_hash: str = "",
) -> bytes:
    header = (
        "00000000011"
        + source.employer_tax_id.ljust(14)
        + "0" * 14
        + "Empresa de Teste".ljust(150)
        + source.factory_identifier
        + "2026-10-31"
        + "2026-11-01"
        + "2026-11-02T12:00:00-0300"
        + "004"
        + "1"
        + "12345678000190"
        + "REP TESTE".ljust(30)
    ).encode("latin-1")
    header += checksum(header, source.crc_algorithm)
    body = list(extra)
    for nsr, occurred in marks:
        record = f"{nsr:09d}{'7' if source.kind is RepKind.P else '3'}{stamp(occurred)}0{worker}".encode()
        if source.kind is RepKind.P:
            record += (stamp(occurred) + "04" + "0").encode()
            digest = hashlib.sha256(record + previous_hash.encode()).hexdigest()
            record += digest.encode()
            previous_hash = digest
        else:
            record += checksum(record, source.crc_algorithm)
        body.append(record)
    body.sort(key=lambda line: int(line[:9]))
    counts = Counter(chr(line[9]) for line in body)
    trailer = ("999999999" + "".join(f"{counts[kind]:09d}" for kind in "234567") + "9").encode()
    signature = (
        b"TEST_SIGNATURE" if source.kind is RepKind.C else b"ASSINATURA_DIGITAL_EM_ARQUIVO_P7S"
    ).ljust(100)
    return b"\r\n".join([header, *body, trailer, signature]) + b"\r\n"
