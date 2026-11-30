"""Isolated A1/mTLS transport for future eSocial query homologation; never used by upload."""

import os
import re
import ssl
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import httpx2 as httpx
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12

from erp.modules.payroll.domain.esocial import EsocialError


class EsocialQueryUnavailable(EsocialError):
    code = "ESOCIAL_QUERY_UNAVAILABLE"


@dataclass(frozen=True, slots=True)
class A1TlsIdentity:
    context: ssl.SSLContext = field(repr=False)
    cnpj: str = field(repr=False)
    valid_from: datetime
    valid_until: datetime


def a1_tls_context(
    payload: bytes, password: str, *, expected_cnpj: str, now: datetime | None = None
) -> A1TlsIdentity:
    """Load encrypted PKCS#12, verify holder/validity and remove temporary PEM material."""
    try:
        key, certificate, chain = pkcs12.load_key_and_certificates(payload, password.encode())
    except ValueError, TypeError:
        raise EsocialQueryUnavailable("A1 certificate cannot be opened.") from None
    instant = now or datetime.now(UTC)
    if (
        not isinstance(key, rsa.RSAPrivateKey)
        or certificate is None
        or key.key_size < 2048
        or instant.tzinfo is None
        or not certificate.not_valid_before_utc <= instant <= certificate.not_valid_after_utc
    ):
        raise EsocialQueryUnavailable("A1 key or validity is unsuitable.")
    try:
        names = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        holders = [
            n.value
            for n in names
            if isinstance(n, x509.OtherName) and n.type_id.dotted_string == "2.16.76.1.3.3"
        ]
        # ICP-Brasil OtherName is a DER string, not a subject/CN substring assertion.
        holder = next(
            (
                v[2:].decode("ascii")
                for v in holders
                if len(v) == 16 and v[0] in {12, 19, 22} and v[1] == 14
            ),
            "",
        )
    except x509.ExtensionNotFound, UnicodeError:
        holder = ""
    if (
        not re.fullmatch(r"[A-Z0-9]{14}", expected_cnpj)
        or not re.fullmatch(r"[A-Z0-9]{14}", holder)
        or holder[:8] != expected_cnpj[:8]
    ):
        raise EsocialQueryUnavailable(
            "Certificate holder requires employer validation or a separate proxy-authority flow."
        )
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    protection = os.urandom(32).hex().encode()
    with TemporaryDirectory(prefix="erp-esocial-a1-") as folder:
        certfile, keyfile = Path(folder) / "certificate.pem", Path(folder) / "key.pem"
        certfile.write_bytes(
            certificate.public_bytes(serialization.Encoding.PEM)
            + b"".join(c.public_bytes(serialization.Encoding.PEM) for c in chain or ())
        )
        keyfile.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.BestAvailableEncryption(protection),
            )
        )
        keyfile.chmod(0o600)
        context.load_cert_chain(str(certfile), str(keyfile), protection.decode())
    return A1TlsIdentity(
        context, holder, certificate.not_valid_before_utc, certificate.not_valid_after_utc
    )


class EsocialMtlsQueryAdapter:
    """SOAP transport only; endpoint/action/envelope are server-selected homologation inputs."""

    HOSTS = frozenset(
        {
            "webservices.consulta.esocial.gov.br",
            "webservices.producaorestrita.esocial.gov.br",
            "webservices.download.esocial.gov.br",
        }
    )
    PATHS = frozenset(
        {
            "/servicos/empregador/consultarloteeventos/WsConsultarLoteEventos.svc",
            "/servicos/empregador/dwlcirurgico/WsConsultarIdentificadoresEventos.svc",
            "/servicos/empregador/dwlcirurgico/WsSolicitarDownloadEventos.svc",
        }
    )

    def __init__(
        self,
        endpoint: str,
        identity: A1TlsIdentity,
        *,
        enabled: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not isinstance(identity, A1TlsIdentity):
            raise EsocialQueryUnavailable("A loaded A1 identity is required.")
        context = identity.context
        url = urlsplit(endpoint)
        if (
            url.scheme != "https"
            or url.path not in self.PATHS
            or url.hostname not in self.HOSTS
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
            or url.port not in {None, 443}
            or not context.check_hostname
            or context.verify_mode != ssl.CERT_REQUIRED
        ):
            raise EsocialQueryUnavailable(
                "An allowlisted HTTPS endpoint and verified TLS context are required."
            )
        self.endpoint, self.context, self.enabled, self.transport = (
            endpoint,
            context,
            enabled,
            transport,
        )
        self.identity = identity

    async def query(self, envelope: bytes, *, action: str) -> bytes:
        if not self.enabled:
            raise EsocialQueryUnavailable(
                "Query transport awaits A1 and wire-contract homologation."
            )
        if not self.identity.valid_from <= datetime.now(UTC) <= self.identity.valid_until:
            raise EsocialQueryUnavailable("A1 certificate validity expired.")
        if (
            not envelope
            or len(envelope) > 1024 * 1024
            or not re.fullmatch(r"https?://[A-Za-z0-9./_-]{1,300}", action)
        ):
            raise EsocialQueryUnavailable("Invalid server-built SOAP request.")
        try:
            async with (
                httpx.AsyncClient(
                    verify=self.context,
                    transport=self.transport,
                    timeout=30,
                    follow_redirects=False,
                    trust_env=False,
                ) as client,
                client.stream(
                    "POST",
                    self.endpoint,
                    content=envelope,
                    headers={
                        "Content-Type": 'application/soap+xml; charset=utf-8; action="'
                        + action
                        + '"'
                    },
                ) as response,
            ):
                response.raise_for_status()
                chunks = []
                size = 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > 8 * 1024 * 1024:
                        raise EsocialQueryUnavailable("Query response exceeds the XML bound.")
                    chunks.append(chunk)
                return b"".join(chunks)
        except httpx.HTTPError:
            # Read-only query failures do not log certificates, credentials or SOAP bodies.
            raise EsocialQueryUnavailable("eSocial query transport failed.") from None
