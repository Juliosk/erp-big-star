"""Authenticated read-only broker/cache probes, with resources closed after every check."""

import asyncio
import ssl
from contextlib import suppress

import aio_pika

from erp.platform.config import Settings


class CentralDependencyProbes:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def rabbitmq(self) -> None:
        s = self.settings
        connection = await aio_pika.connect(
            host=s.rabbitmq_host,
            port=s.rabbitmq_amqp_port,
            login=s.rabbitmq_default_user,
            password=s.rabbitmq_default_pass.get_secret_value(),
            virtualhost=s.rabbitmq_virtual_host,
            timeout=s.server_dependency_timeout_seconds,
            client_properties={"connection_name": "erp-readiness"},
        )
        try:
            channel = await connection.channel()
            await channel.close()
        finally:
            with suppress(TimeoutError):
                await asyncio.wait_for(connection.close(), timeout=0.2)

    async def redis(self) -> None:
        s = self.settings
        reader, writer = await asyncio.open_connection(
            s.redis_host,
            s.redis_port,
            ssl=ssl.create_default_context() if s.redis_tls else None,
            limit=1024,
        )

        async def command(parts: list[str], expected: bytes) -> None:
            encoded = [part.encode() for part in parts]
            writer.write(
                b"*"
                + str(len(encoded)).encode()
                + b"\r\n"
                + b"".join(b"$" + str(len(p)).encode() + b"\r\n" + p + b"\r\n" for p in encoded)
            )
            await writer.drain()
            if await reader.readline() != expected:
                raise RuntimeError("Cache probe failed.")

        try:
            password = s.redis_password.get_secret_value()
            if password:
                credentials = [s.redis_username, password] if s.redis_username else [password]
                await command(["AUTH", *credentials], b"+OK\r\n")
            await command(["PING"], b"+PONG\r\n")
        finally:
            writer.close()
            with suppress(OSError, TimeoutError):
                await asyncio.wait_for(writer.wait_closed(), timeout=0.2)
