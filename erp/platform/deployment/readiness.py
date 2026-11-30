"""Bounded injectable probes; public results never contain URLs, secrets or exceptions."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

type Probe = Callable[[], Awaitable[None]]
type CheckState = Literal["up", "down"]


@dataclass(frozen=True, slots=True)
class ReadinessSnapshot:
    checks: tuple[tuple[str, CheckState], ...]
    checked_at: str

    @property
    def ready(self) -> bool:
        return all(state == "up" for _, state in self.checks)

    def public(self) -> dict[str, object]:
        return {
            "status": "ready" if self.ready else "not_ready",
            "checks": dict(self.checks),
            "checked_at": self.checked_at,
        }


class ServerReadiness:
    def __init__(self, probes: dict[str, Probe], *, timeout: float) -> None:
        expected = {"keyring", "postgresql", "rabbitmq", "redis", "authentication"}
        if set(probes) != expected or not 0 < timeout <= 15:
            raise ValueError("Explicit bounded central dependency probes are required.")
        self.probes, self.timeout = dict(probes), timeout

    async def snapshot(self) -> ReadinessSnapshot:
        async def run(name: str, probe: Probe) -> tuple[str, CheckState]:
            try:
                async with asyncio.timeout(self.timeout):
                    await probe()
            except Exception:
                # Cancellation is a BaseException and is never swallowed.
                return name, "down"
            return name, "up"

        checks = await asyncio.gather(*(run(n, p) for n, p in sorted(self.probes.items())))
        return ReadinessSnapshot(tuple(checks), datetime.now(UTC).isoformat())

    async def require_ready(self) -> None:
        result = await self.snapshot()
        if not result.ready:
            failed = ",".join(name for name, state in result.checks if state == "down")
            raise RuntimeError("SERVER_STARTUP_CHECK_FAILED: " + failed)
