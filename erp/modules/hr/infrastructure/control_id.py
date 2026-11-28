"""Control iD iDClass API and authenticated AFD push delivery."""

from contextlib import suppress
from urllib.parse import urlsplit

import httpx2 as httpx

from erp.modules.hr.application.rep import RepBatch, RepImportError, RepSource
from erp.modules.hr.infrastructure.afd import AfdParser


class ControlIdApiAdapter:
    """Download the official AFD through a caller-owned TLS transport."""

    def __init__(self, base_url: str, transport: httpx.AsyncBaseTransport) -> None:
        parsed = urlsplit(base_url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
        ):
            raise ValueError("Control iD requires a configured HTTPS origin.")
        self._base_url = base_url.rstrip("/")
        self._transport = transport

    async def download(
        self,
        *,
        login: str,
        password: str,
        source: RepSource,
        initial_nsr: int = 1,
        parser: AfdParser | None = None,
    ) -> RepBatch:
        if type(initial_nsr) is not int or initial_nsr < 1:
            raise ValueError("A positive starting NSR is required.")
        response = await self._post("login", {}, {"login": login, "password": password})
        try:
            token = response.json()["session"]
            if not isinstance(token, str) or not token:
                raise ValueError
        except ValueError, KeyError, TypeError:
            raise RepImportError("Control iD did not return a valid session.") from None
        try:
            afd = await self._post(
                "get_afd",
                {"session": token, "mode": "671"},
                {"initial_nsr": initial_nsr, "headerTop": True},
            )
            return (parser or AfdParser()).parse(afd.content, source)
        finally:
            with suppress(RepImportError):
                await self._post("logout", {"session": token}, {})

    async def _post(
        self, operation: str, parameters: dict[str, str], payload: dict[str, object]
    ) -> httpx.Response:
        request = httpx.Request(
            "POST",
            f"{self._base_url}/{operation}.fcgi",
            params=parameters,
            json=payload,
            extensions={"timeout": {"connect": 10.0, "read": 30.0, "write": 10.0, "pool": 10.0}},
        )
        try:
            # Calling the transport directly avoids HTTP client URL/session logging.
            response = await self._transport.handle_async_request(request)
            try:
                if response.status_code != 200:
                    raise RepImportError(
                        "Control iD returned an unsuccessful or oversized response."
                    )
                content = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=65536):
                    content.extend(chunk)
                    if len(content) > 16 * 1024 * 1024:
                        raise RepImportError("Control iD returned an oversized response.")
                return httpx.Response(200, content=bytes(content))
            finally:
                await response.aclose()
        except httpx.HTTPError, OSError:
            raise RepImportError("Control iD transport failed.") from None


class ControlIdPushAdapter:
    """Accept original AFD bytes relayed by an authenticated REP gateway."""

    def parse(
        self,
        original: bytes,
        source: RepSource,
        *,
        authenticated_rep_serial: str,
        parser: AfdParser | None = None,
    ) -> RepBatch:
        if authenticated_rep_serial != source.rep_serial:
            raise RepImportError("The authenticated gateway belongs to another REP sequence.")
        return (parser or AfdParser()).parse(original, source)


__all__ = ["ControlIdApiAdapter", "ControlIdPushAdapter"]
