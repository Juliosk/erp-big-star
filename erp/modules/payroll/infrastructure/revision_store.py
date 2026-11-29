"""Append-only operational revisions with an atomic tenant/entity revision lock."""

from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.payroll.application.operations import OperationalRevision
from erp.modules.payroll.domain import PayrollError, PayrollSodError, PayrollStateError
from erp.modules.payroll.domain.errors import PayrollVersionConflictError
from erp.modules.payroll.domain.values import identity, integer
from erp.modules.payroll.infrastructure.common import constraints
from erp.modules.payroll.infrastructure.operation_models import RevisionModel as Model


def revision(row: Model) -> OperationalRevision:
    return OperationalRevision(
        row.id,
        row.company_id,
        row.kind,
        row.version,
        row.status,
        row.prepared_by,
        row.approved_by,
        frozenset(UUID(actor) for actor in row.contributors),
        row.payload,
    )


class PostgresRevisionStore:
    def __init__(self, session: AsyncSession, company_id: UUID) -> None:
        self.session, self.company_id = session, company_id

    async def get(
        self, kind: str, id: UUID, *, version: int | None = None
    ) -> OperationalRevision | None:
        identity(id)
        if kind not in {"ENROLLMENT", "CLASSIFICATION", "VARIABLE"}:
            raise PayrollError("Unknown operational revision kind.")
        query = select(Model).where(
            Model.company_id == self.company_id, Model.kind == kind, Model.id == id
        )
        if version is not None:
            integer(version, minimum=1)
            query = query.where(Model.version == version)
        row = await self.session.scalar(query.order_by(Model.version.desc()).limit(1))
        return None if row is None else revision(row)

    async def append(
        self,
        kind: str,
        id: UUID,
        *,
        payload: dict[str, object],
        actor: UUID,
        expected_version: int | None,
        approve: bool = False,
    ) -> OperationalRevision:
        identity(actor)
        await self.session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"payroll:{self.company_id}:{kind}:{id}"},
        )
        current = await self.get(kind, id)
        if (None if current is None else current.version) != expected_version:
            raise PayrollVersionConflictError("Operational revision changed.")
        authors = frozenset({actor}) if current is None else current.contributors | {actor}
        if approve:
            if current is None or current.status != "DRAFT" or payload != current.payload:
                raise PayrollStateError("Only an unchanged draft revision may be approved.")
            if actor in current.contributors:
                raise PayrollSodError("Preparation and approval must be independent.")
            authors = current.contributors
        row = Model(
            company_id=self.company_id,
            kind=kind,
            id=id,
            version=1 if current is None else current.version + 1,
            status="APPROVED" if approve else "DRAFT",
            prepared_by=actor if current is None else current.prepared_by,
            approved_by=actor if approve else None,
            contributors=sorted(str(a) for a in authors),
            payload=payload,
        )
        async with constraints(versioned=True):
            self.session.add(row)
            await self.session.flush()
        return revision(row)


__all__ = ["PostgresRevisionStore", "revision"]
