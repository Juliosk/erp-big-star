"""A1 validity/holder isolation and bounded, verified mTLS query transport without real peers."""

import asyncio
import ssl
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx2 as httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID, ObjectIdentifier

from erp.modules.payroll.infrastructure.esocial_query import (
    A1TlsIdentity,
    EsocialMtlsQueryAdapter,
    EsocialQueryUnavailable,
    a1_tls_context,
)

CNPJ = "12345678000195"
ENDPOINT = "https://webservices.consulta.esocial.gov.br/servicos/empregador/consultarloteeventos/WsConsultarLoteEventos.svc"


def pfx(*, expired: bool = False, holder: str = CNPJ, san: bool = True) -> bytes:
    now = datetime.now(UTC)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Synthetic eSocial A1 Test")])
    builder = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=10))
        .not_valid_after(now + timedelta(days=-1 if expired else 10))
    )
    if san:
        builder = builder.add_extension(
            x509.SubjectAlternativeName(
                [x509.OtherName(ObjectIdentifier("2.16.76.1.3.3"), b"\x0c\x0e" + holder.encode())]
            ),
            False,
        )
    certificate = builder.sign(key, hashes.SHA256())
    return pkcs12.serialize_key_and_certificates(
        b"test", key, certificate, None, serialization.BestAvailableEncryption(b"test-password")
    )


def identity() -> A1TlsIdentity:
    return a1_tls_context(pfx(), "test-password", expected_cnpj=CNPJ)


def test_a1_context_is_verified_holder_bound_and_has_no_private_key_in_repr() -> None:
    value = identity()
    assert value.context.verify_mode == ssl.CERT_REQUIRED
    assert value.context.check_hostname
    assert value.cnpj == CNPJ
    assert CNPJ not in repr(value)
    assert "test-password" not in repr(value)


@pytest.mark.parametrize(
    "condition", ["password", "expired", "holder", "missing_san", "naive_time", "broken"]
)
def test_a1_loading_failures_are_sanitized(condition: str) -> None:
    payload = pfx(
        expired=condition == "expired",
        holder="99999999000191" if condition == "holder" else CNPJ,
        san=condition != "missing_san",
    )
    with pytest.raises(EsocialQueryUnavailable):
        a1_tls_context(
            b"broken" if condition == "broken" else payload,
            "wrong" if condition == "password" else "test-password",
            expected_cnpj=CNPJ,
            now=datetime(2026, 1, 1, tzinfo=UTC).replace(tzinfo=None)
            if condition == "naive_time"
            else None,
        )


@pytest.mark.parametrize(
    "url",
    [
        "http://webservices.consulta.esocial.gov.br/x",
        "https://attacker.example/x",
        "https://u:p@webservices.consulta.esocial.gov.br/x",
        "https://webservices.consulta.esocial.gov.br/x?secret=x",
        "https://webservices.consulta.esocial.gov.br:8443/x",
    ],
)
def test_query_rejects_untrusted_endpoints(url: str) -> None:
    with pytest.raises(EsocialQueryUnavailable):
        EsocialMtlsQueryAdapter(url, identity())


def test_query_disabled_by_default_and_transport_is_verified_bounded_and_read_only() -> None:
    async def scenario() -> None:
        value = identity()
        calls = []

        def respond(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            return httpx.Response(200, content=b"<retorno/>")

        transport = httpx.MockTransport(respond)
        adapter = EsocialMtlsQueryAdapter(ENDPOINT, value, transport=transport)
        with pytest.raises(EsocialQueryUnavailable):
            await adapter.query(b"<soap/>", action="https://www.esocial.gov.br/test")
        assert calls == []
        adapter.enabled = True
        assert (
            await adapter.query(b"<soap/>", action="https://www.esocial.gov.br/test")
            == b"<retorno/>"
        )
        assert len(calls) == 1
        assert calls[0].url.host == "webservices.consulta.esocial.gov.br"
        with pytest.raises(EsocialQueryUnavailable):
            await adapter.query(b"<soap/>", action="bad\r\nHeader:secret")
        adapter.identity = replace(value, valid_until=datetime.now(UTC) - timedelta(days=1))
        with pytest.raises(EsocialQueryUnavailable):
            await adapter.query(b"<soap/>", action="https://www.esocial.gov.br/test")
        adapter = EsocialMtlsQueryAdapter(
            ENDPOINT,
            value,
            enabled=True,
            transport=httpx.MockTransport(lambda request: httpx.Response(503)),
        )
        with pytest.raises(EsocialQueryUnavailable):
            await adapter.query(b"<soap/>", action="https://www.esocial.gov.br/test")

    asyncio.run(scenario())
