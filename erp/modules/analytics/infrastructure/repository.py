"""Tenant-bound repository; flush only, with application-owned transaction boundaries."""

from uuid import UUID, uuid4

from sqlalchemy import and_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.analytics.application.read_models import (
    AnalyticalEvidence,
    AnalyticalProjection,
    AnalyticsConflictError,
    AnalyticsVersionConflictError,
)
from erp.modules.analytics.domain.values import (
    AnalyticsError,
    AnalyticsScope,
    AnalyticsScopeError,
    identity,
)
from erp.modules.analytics.infrastructure.codec import pack, unpack
from erp.modules.analytics.infrastructure.models import (
    AnalyticsAuditModel,
    EvidenceModel,
    ProjectionModel,
    SnapshotModel,
)


class AnalyticsRepository:
    def __init__(self, session: AsyncSession, *, company_id: UUID) -> None:
        identity(company_id)
        self.session, self.company_id = session, company_id

    async def _ready(self) -> None:
        # Local import avoids coupling the connection lifecycle to ORM initialization.
        from erp.modules.analytics.infrastructure.database import bind_tenant

        await bind_tenant(self.session, self.company_id)

    def _scope(self, scope: AnalyticsScope) -> None:
        if scope.company_id != self.company_id:
            raise AnalyticsScopeError("Analytical evidence belongs to another company.")

    async def add_evidence(self, evidence: AnalyticalEvidence, *, actor_id: UUID) -> None:
        self._scope(evidence.scope)
        identity(actor_id)
        await self._ready()
        payload, checksum = pack(evidence)
        scope = evidence.scope
        inserted = await self.session.scalar(
            insert(EvidenceModel)
            .values(
                company_id=self.company_id,
                id=evidence.id,
                period_start=scope.period.start,
                period_end=scope.period.end,
                as_of=scope.as_of,
                currency=scope.currency,
                timezone=scope.timezone,
                payload=payload,
                payload_hash=checksum,
                created_by=actor_id,
            )
            .on_conflict_do_nothing()
            .returning(EvidenceModel.id)
        )
        if inserted is None:
            existing = await self.session.scalar(
                select(EvidenceModel.payload_hash).where(
                    EvidenceModel.company_id == self.company_id,
                    EvidenceModel.id == evidence.id,
                )
            )
            if existing != checksum:
                raise AnalyticsConflictError("Evidence identity already has a different snapshot.")
            return
        self.session.add(
            AnalyticsAuditModel(
                company_id=self.company_id,
                id=uuid4(),
                evidence_id=evidence.id,
                projection_id=None,
                projection_version=None,
                action="EVIDENCE_IMPORTED",
                actor_id=actor_id,
                payload_hash=checksum,
            )
        )
        await self.session.flush()

    async def get_evidence(self, evidence_id: UUID) -> AnalyticalEvidence | None:
        identity(evidence_id)
        await self._ready()
        row = await self.session.scalar(
            select(EvidenceModel).where(
                EvidenceModel.company_id == self.company_id,
                EvidenceModel.id == evidence_id,
            )
        )
        if row is None:
            return None
        evidence = unpack(row.payload, row.payload_hash, AnalyticalEvidence)
        self._scope(evidence.scope)
        if (
            evidence.id,
            evidence.scope.period.start,
            evidence.scope.period.end,
            evidence.scope.as_of,
            evidence.scope.currency,
            evidence.scope.timezone,
        ) != (row.id, row.period_start, row.period_end, row.as_of, row.currency, row.timezone):
            raise AnalyticsError("Evidence index and payload disagree.")
        return evidence

    async def save_projection(
        self, projection: AnalyticalProjection, *, expected_version: int, actor_id: UUID
    ) -> None:
        self._scope(projection.report.scope)
        identity(actor_id)
        if (
            type(expected_version) is not int
            or expected_version < 0
            or projection.version != expected_version + 1
        ):
            raise AnalyticsError("Projection must advance exactly one version.")
        await self._ready()
        if await self.get_evidence(projection.evidence_id) is None:
            raise AnalyticsConflictError("Referenced evidence is unavailable in this company.")
        if expected_version == 0:
            changed = await self.session.scalar(
                insert(ProjectionModel)
                .values(
                    company_id=self.company_id,
                    id=projection.id,
                    version=1,
                )
                .on_conflict_do_nothing()
                .returning(ProjectionModel.id)
            )
        else:
            changed = await self.session.scalar(
                update(ProjectionModel)
                .where(
                    ProjectionModel.company_id == self.company_id,
                    ProjectionModel.id == projection.id,
                    ProjectionModel.version == expected_version,
                )
                .values(version=projection.version)
                .returning(ProjectionModel.id)
            )
        if changed is None:
            raise AnalyticsVersionConflictError("The analytical projection version changed.")
        payload, checksum = pack(projection)
        scope = projection.report.scope
        self.session.add(
            SnapshotModel(
                company_id=self.company_id,
                projection_id=projection.id,
                version=projection.version,
                evidence_id=projection.evidence_id,
                period_start=scope.period.start,
                period_end=scope.period.end,
                as_of=scope.as_of,
                currency=scope.currency,
                timezone=scope.timezone,
                payload=payload,
                payload_hash=checksum,
                created_by=actor_id,
            )
        )
        await self.session.flush()
        self.session.add(
            AnalyticsAuditModel(
                company_id=self.company_id,
                id=uuid4(),
                evidence_id=projection.evidence_id,
                projection_id=projection.id,
                projection_version=projection.version,
                action="PROJECTION_CALCULATED",
                actor_id=actor_id,
                payload_hash=checksum,
            )
        )
        await self.session.flush()

    def _projection(self, row: SnapshotModel) -> AnalyticalProjection:
        result = unpack(row.payload, row.payload_hash, AnalyticalProjection)
        self._scope(result.report.scope)
        scope = result.report.scope
        if (
            result.id,
            result.version,
            result.evidence_id,
            scope.period.start,
            scope.period.end,
            scope.as_of,
            scope.currency,
            scope.timezone,
        ) != (
            row.projection_id,
            row.version,
            row.evidence_id,
            row.period_start,
            row.period_end,
            row.as_of,
            row.currency,
            row.timezone,
        ):
            raise AnalyticsError("Projection index and snapshot disagree.")
        return result

    async def latest_evidence(self, scope: AnalyticsScope) -> AnalyticalEvidence | None:
        self._scope(scope)
        await self._ready()
        id_ = await self.session.scalar(
            select(EvidenceModel.id).where(
                EvidenceModel.company_id == self.company_id,
                EvidenceModel.period_start <= scope.period.start,
                EvidenceModel.period_end >= scope.period.end,
                EvidenceModel.as_of <= scope.as_of,
                EvidenceModel.currency == scope.currency,
                EvidenceModel.timezone == scope.timezone,
            ).order_by(EvidenceModel.as_of.desc(), EvidenceModel.id).limit(1)
        )
        return None if id_ is None else await self.get_evidence(id_)

    async def get_projection(
        self, projection_id: UUID, *, version: int | None = None
    ) -> AnalyticalProjection | None:
        identity(projection_id)
        if version is not None and (type(version) is not int or version < 1):
            raise AnalyticsError("A positive snapshot version is required.")
        await self._ready()
        row = await self.session.scalar(
            select(SnapshotModel)
            .where(
                SnapshotModel.company_id == self.company_id,
                SnapshotModel.projection_id == projection_id,
                *(() if version is None else (SnapshotModel.version == version,)),
            )
            .order_by(SnapshotModel.version.desc())
            .limit(1)
        )
        return None if row is None else self._projection(row)

    async def list_projections(
        self, scope: AnalyticsScope, *, offset: int, limit: int
    ) -> tuple[AnalyticalProjection, ...]:
        self._scope(scope)
        if type(offset) is not int or type(limit) is not int or offset < 0 or not 1 <= limit <= 100:
            raise AnalyticsError("Bounded pagination is required.")
        await self._ready()
        rows = await self.session.scalars(
            select(SnapshotModel)
            .join(
                ProjectionModel,
                and_(
                    ProjectionModel.company_id == SnapshotModel.company_id,
                    ProjectionModel.id == SnapshotModel.projection_id,
                    ProjectionModel.version == SnapshotModel.version,
                ),
            )
            .where(
                SnapshotModel.company_id == self.company_id,
                SnapshotModel.period_start >= scope.period.start,
                SnapshotModel.period_end <= scope.period.end,
                SnapshotModel.as_of <= scope.as_of,
                SnapshotModel.currency == scope.currency,
                SnapshotModel.timezone == scope.timezone,
            )
            .order_by(SnapshotModel.period_start, SnapshotModel.projection_id)
            .offset(offset)
            .limit(limit)
        )
        return tuple(self._projection(row) for row in rows)
