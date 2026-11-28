"""AFD integrity and documented Control iD requests."""

import asyncio
from dataclasses import replace
from datetime import datetime
from uuid import uuid4

import httpx2 as httpx
import pytest

from erp.modules.hr.application.rep import CrcAlgorithm, RepImportError, RepKind, RepSource
from erp.modules.hr.infrastructure.afd import AfdParser, crc16
from erp.modules.hr.infrastructure.control_id import ControlIdApiAdapter, ControlIdPushAdapter
from tests.unit.modules.hr.afd_samples import WORKER, afd, checksum

SOURCE = RepSource(
    uuid4(), "REP-001", "00000000000000001", "12345678000190", RepKind.C, CrcAlgorithm.CCITT_FALSE
)
MARKS = (
    (1, datetime.fromisoformat("2026-10-31T08:00:00-03:00")),
    (3, datetime.fromisoformat("2026-10-31T17:06:00-03:00")),
)


@pytest.mark.parametrize(
    ("algorithm", "value"), [(CrcAlgorithm.KERMIT, "2189"), (CrcAlgorithm.CCITT_FALSE, "29B1")]
)
def test_crc_matches_the_published_check_vectors(algorithm: CrcAlgorithm, value: str) -> None:
    assert crc16(b"123456789", algorithm) == value


@pytest.mark.parametrize("kind", list(RepKind))
def test_afd_is_vendor_neutral_and_preserves_original_evidence(kind: RepKind) -> None:
    source = replace(
        SOURCE,
        kind=kind,
        crc_algorithm=CrcAlgorithm.KERMIT if kind is not RepKind.C else CrcAlgorithm.CCITT_FALSE,
    )
    original = afd(source, MARKS)
    parsed = AfdParser().parse(original, source)
    assert parsed.original == original
    assert [(p.nsr, p.worker_id, p.occurred_at) for p in parsed.punches] == [
        (n, WORKER, t) for n, t in MARKS
    ]
    assert parsed.layout == "004"
    assert (
        ControlIdPushAdapter().parse(original, source, authenticated_rep_serial=source.rep_serial)
        == parsed
    )


def test_recorded_clock_adjustment_does_not_rewrite_original_punches() -> None:
    raw = b"00000000242026-10-31T12:00:00-03002026-10-31T12:01:00-030012345678909"
    original = afd(SOURCE, MARKS, extra=(raw + checksum(raw, SOURCE.crc_algorithm),))
    assert [p.occurred_at for p in AfdParser().parse(original, SOURCE).punches] == [
        t for _, t in MARKS
    ]


@pytest.mark.parametrize(
    "mutation",
    [
        "crc",
        "blank",
        "lf",
        "width",
        "counts",
        "sequence",
        "signature",
        "timestamp",
        "worker",
        "unknown",
    ],
)
def test_malformed_afd_is_rejected_without_partial_marks(mutation: str) -> None:
    lines = afd(SOURCE, MARKS).split(b"\r\n")[:-1]
    if mutation == "crc":
        lines[1] = lines[1][:-4] + b"FFFF"
    elif mutation == "blank":
        lines.insert(1, b"")
    elif mutation == "lf":
        with pytest.raises(RepImportError):
            AfdParser().parse(b"\n".join(lines) + b"\n", SOURCE)
        return
    elif mutation == "width":
        lines[0] += b"X"
    elif mutation == "counts":
        lines[-2] = lines[-2][:18] + b"000000999" + lines[-2][27:]
    elif mutation == "sequence":
        lines[1], lines[2] = lines[2], lines[1]
    elif mutation == "signature":
        lines[-1] = b"SHORT"
    elif mutation == "timestamp":
        line = lines[1][:10] + b"2026-10-31T28:00:00-0300" + lines[1][34:-4]
        lines[1] = line + checksum(line, SOURCE.crc_algorithm)
    elif mutation == "worker":
        line = lines[1][:34] + b"X12345678909"
        lines[1] = line + checksum(line, SOURCE.crc_algorithm)
    else:
        lines[1] = lines[1][:9] + b"8" + lines[1][10:]
    with pytest.raises(RepImportError):
        AfdParser().parse(b"\r\n".join(lines) + b"\r\n", SOURCE)


def test_source_identity_hash_chain_and_gateway_identity_are_checked() -> None:
    original = afd(SOURCE, MARKS)
    for field, value in (
        ("employer_tax_id", "98765432000190"),
        ("factory_identifier", "00000000000000002"),
    ):
        foreign = (
            replace(SOURCE, employer_tax_id=value)
            if field == "employer_tax_id"
            else replace(SOURCE, factory_identifier=value)
        )
        with pytest.raises(RepImportError):
            AfdParser().parse(original, foreign)
    with pytest.raises(RepImportError):
        ControlIdPushAdapter().parse(original, SOURCE, authenticated_rep_serial="OTHER")
    source = replace(SOURCE, kind=RepKind.P, crc_algorithm=CrcAlgorithm.KERMIT)
    fragment = afd(source, MARKS, previous_hash="1" * 64)
    with pytest.raises(RepImportError, match="chain"):
        AfdParser().parse(fragment, source)
    assert len(AfdParser(previous_hash="1" * 64).parse(fragment, source).punches) == 2
    with pytest.raises(RepImportError):
        AfdParser(previous_hash="invalid")
    with pytest.raises(RepImportError):
        replace(source, crc_algorithm=CrcAlgorithm.CCITT_FALSE)
    with pytest.raises(RepImportError):
        replace(SOURCE, factory_identifier="short")


def test_control_id_api_uses_671_header_top_and_closes_its_session(
    caplog: pytest.LogCaptureFixture,
) -> None:
    requests: list[httpx.Request] = []
    original = afd(SOURCE, MARKS)

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return (
            httpx.Response(200, json={"session": "secret-session"})
            if request.url.path == "/login.fcgi"
            else httpx.Response(200, content=original)
        )

    async def scenario() -> None:
        async with httpx.MockTransport(handle) as transport:
            batch = await ControlIdApiAdapter("https://rep.example", transport).download(
                login="operator", password="secret-password", source=SOURCE, initial_nsr=1
            )
            assert batch.original == original

    asyncio.run(scenario())
    assert [request.url.path for request in requests] == [
        "/login.fcgi",
        "/get_afd.fcgi",
        "/logout.fcgi",
    ]
    assert requests[1].url.params["mode"] == "671"
    assert b'"headerTop":true' in requests[1].content
    assert "secret-session" not in caplog.text
    assert "secret-password" not in caplog.text


@pytest.mark.parametrize("outcome", ["http", "timeout", "session", "parser"])
def test_control_id_failures_are_sanitized_and_logout_is_attempted(outcome: str) -> None:
    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if outcome == "timeout":
            raise httpx.ReadTimeout("secret-session")
        if outcome == "http":
            return httpx.Response(503)
        if request.url.path == "/login.fcgi":
            return httpx.Response(
                200, json={} if outcome == "session" else {"session": "secret-session"}
            )
        return httpx.Response(200, content=b"invalid")

    async def scenario() -> None:
        async with httpx.MockTransport(handle) as transport:
            with pytest.raises(RepImportError) as captured:
                await ControlIdApiAdapter("https://rep.example", transport).download(
                    login="x", password="secret", source=SOURCE
                )
            assert "secret" not in str(captured.value)

    asyncio.run(scenario())
    if outcome == "parser":
        assert calls[-1] == "/logout.fcgi"


def test_control_id_requires_a_configured_https_origin() -> None:
    with pytest.raises(ValueError, match="HTTPS"):
        ControlIdApiAdapter(
            "http://user:password@rep.example",
            httpx.MockTransport(lambda request: httpx.Response(200)),
        )
