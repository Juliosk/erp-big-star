"""Transaction-neutral repository and encryption ports."""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from erp.modules.system_settings.domain.catalog import Group, Scalar
from erp.modules.system_settings.domain.configuration import Configuration, SecretChange


@dataclass(frozen=True, slots=True)
class Metadata:
    request_id: UUID
    correlation_id: UUID
    source_ip: str | None = None


@dataclass(frozen=True, slots=True)
class Revision:
    id: UUID
    company_id: UUID
    group: Group
    version: int
    actor_id: UUID
    reason: str
    snapshot: dict[str, Any]
    changed_keys: tuple[str, ...]
    created_at: datetime


class SettingsRepository(Protocol):
    async def get(self, group: Group) -> Configuration: ...
    async def all(self) -> tuple[Configuration, ...]: ...
    async def save(
        self,
        candidate: Configuration,
        *,
        expected: int,
        actor_id: UUID,
        secrets: tuple[SecretChange, ...],
    ) -> None: ...
    async def history(self, group: Group, *, limit: int, offset: int) -> tuple[Revision, ...]: ...


class SettingsEffects(Protocol):
    async def claim(
        self,
        *,
        actor_id: UUID,
        group: Group,
        key: str,
        expected: int,
        values: dict[str, Scalar],
        secrets: tuple[SecretChange, ...],
        reason: str,
    ) -> tuple[UUID, dict[str, Any] | None]: ...
    async def record(
        self,
        *,
        before: Configuration,
        after: Configuration,
        actor_id: UUID,
        changed: tuple[str, ...],
        reason: str,
        metadata: Metadata,
    ) -> None: ...
    async def complete(self, id: UUID, body: dict[str, Any]) -> None: ...


@dataclass(frozen=True, slots=True)
class Transaction:
    repository: SettingsRepository
    effects: SettingsEffects


class SettingsUnitOfWork(Protocol):
    def open(self, company_id: UUID) -> AbstractAsyncContextManager[Transaction]: ...
