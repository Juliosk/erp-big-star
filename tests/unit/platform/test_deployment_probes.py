"""Readiness transport behavior, authenticated commands and cleanup under faults."""

import asyncio
from typing import Any
from unittest.mock import AsyncMock

import pytest
from pydantic import SecretStr

from erp.platform.config import Settings
from erp.platform.deployment.probes import CentralDependencyProbes


@pytest.mark.parametrize("credentials", [("", ""), ("", "private"), ("probe-user", "private")])
def test_redis_probe_uses_authenticated_resp_and_closes(
    monkeypatch: pytest.MonkeyPatch, credentials: tuple[str, str]
) -> None:
    class Writer:
        content = bytearray()
        closed = False

        def write(self, data: bytes) -> None:
            self.content.extend(data)

        async def drain(self) -> None:
            return None

        def close(self) -> None:
            self.closed = True

        async def wait_closed(self) -> None:
            return None

    writer = Writer()
    arguments: dict[str, Any] = {}

    async def connection(*args: Any, **kwargs: Any) -> tuple[Any, Any]:
        arguments.update(kwargs)
        reader = asyncio.StreamReader()
        reader.feed_data((b"+OK\r\n" if credentials[1] else b"") + b"+PONG\r\n")
        return reader, writer

    monkeypatch.setattr(asyncio, "open_connection", connection)

    async def scenario() -> None:
        probes = CentralDependencyProbes(
            Settings(
                redis_username=credentials[0],
                redis_password=SecretStr(credentials[1]),
                redis_tls=True,
            )
        )
        await probes.redis()

    asyncio.run(scenario())
    assert writer.closed
    assert b"PING" in writer.content
    assert (b"AUTH" in writer.content) == bool(credentials[1])
    assert arguments["ssl"].check_hostname


def test_rabbitmq_channel_failure_still_closes_the_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import aio_pika

    connection = AsyncMock()
    connection.channel.side_effect = OSError("unavailable channel")
    monkeypatch.setattr(aio_pika, "connect", AsyncMock(return_value=connection))

    async def scenario() -> None:
        with pytest.raises(OSError, match="unavailable channel"):
            await CentralDependencyProbes(Settings()).rabbitmq()

    asyncio.run(scenario())
    connection.close.assert_awaited_once()
