"""Transaction-neutral return evidence, closed payroll sources and query transport ports."""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Protocol
from uuid import UUID

from erp.modules.payroll.application.operations import PayrollOperations
from erp.modules.payroll.domain.esocial import PayrollEvidence, Totalizer


@dataclass(frozen=True, slots=True)
class EmployerRegistration:
    kind: str
    number: str = field(repr=False)
    root_unique: bool

    def accepts(self, value: Totalizer) -> bool:
        return value.employer_kind == self.kind and (
            value.employer_registration == self.number
            or (
                self.kind == "1"
                and self.root_unique
                and len(value.employer_registration) == 8
                and self.number.startswith(value.employer_registration)
            )
        )


class EmployerDirectory(Protocol):
    async def get(self, company_id: UUID) -> EmployerRegistration: ...


@dataclass(frozen=True, slots=True)
class ReturnRecord:
    id: UUID
    company_id: UUID
    source_sha256: str
    value: Totalizer = field(repr=False)


class ReturnParser(Protocol):
    def parse(self, content: bytes) -> tuple[Totalizer, ...]: ...


class EsocialRepository(Protocol):
    async def add(
        self, value: Totalizer, source_sha256: str, actor: UUID
    ) -> tuple[ReturnRecord, bool]: ...
    async def get(self, id: UUID) -> ReturnRecord: ...
    async def list(
        self, kind: str, *, period: str | None, limit: int, offset: int
    ) -> tuple[dict[str, Any], ...]: ...
    async def sources(
        self, competence: date, batch_ids: tuple[UUID, ...]
    ) -> tuple[PayrollEvidence, ...]: ...
    async def save_report(
        self, id: UUID, competence: date, payload: dict[str, Any], actor: UUID
    ) -> None: ...
    async def report(self, id: UUID) -> dict[str, Any]: ...


@dataclass(frozen=True, slots=True)
class EsocialTransaction:
    repository: EsocialRepository
    employer: EmployerDirectory
    effects: PayrollOperations


class EsocialUnitOfWork(Protocol):
    def open(self, company_id: UUID) -> AbstractAsyncContextManager[EsocialTransaction]: ...


class EsocialQueryPort(Protocol):
    async def query(self, envelope: bytes, *, action: str) -> bytes: ...
