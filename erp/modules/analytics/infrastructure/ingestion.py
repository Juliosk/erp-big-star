"""Durable tenant-local event invalidation and atomic analytical refresh processing."""

import asyncio
import hashlib
import json
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from erp.modules.analytics.application.aggregation import aggregate
from erp.modules.analytics.application.ingestion import AnalyticalSourcePort, RefreshSpec
from erp.modules.analytics.application.read_models import (
    AnalyticalProjection,
    AnalyticsConflictError,
)
from erp.modules.analytics.domain.values import AnalyticsError, Period, identity, instant
from erp.modules.analytics.infrastructure.database import AnalyticsDatabase, bind_tenant
from erp.modules.analytics.infrastructure.ingestion_models import AnalyticsCursorModel as Cursor
from erp.modules.analytics.infrastructure.ingestion_models import AnalyticsInboxModel as Inbox
from erp.modules.analytics.infrastructure.ingestion_models import AnalyticsRefreshModel as Job
from erp.modules.analytics.infrastructure.repository import AnalyticsRepository
from erp.platform.messaging import MessageEnvelope, MessageKind

SOURCE_DOMAINS = {
    "sales": {"sales", "sales_b2b"},
    "fiscal": {"fiscal"},
    "finance": {"finance", "treasury", "bank_reconciliation", "receivables"},
    "production": {"production"},
    "hr": {"hr"},
    "payroll": {"payroll"},
}


class AnalyticsIngestion:
    def __init__(self, database: AnalyticsDatabase) -> None:
        self.database = database

    async def enqueue(self, spec: RefreshSpec, *, at: datetime) -> None:
        spec.scope(at)
        async with self.database.sessions() as session, session.begin():
            await bind_tenant(session, spec.company_id)
            await session.execute(
                insert(Job)
                .values(
                    company_id=spec.company_id,
                    id=spec.id,
                    period_start=spec.period.start,
                    period_end=spec.period.end,
                    currency=spec.currency,
                    timezone=spec.timezone,
                    uom=spec.uom,
                    requested_version=1,
                    completed_version=0,
                    requested_at=instant(at),
                    completed_at=None,
                )
                .on_conflict_do_update(
                    index_elements=[Job.company_id, Job.id],
                    set_={
                        "requested_version": Job.requested_version + 1,
                        "requested_at": instant(at),
                    },
                )
            )

    async def consume(self, message: MessageEnvelope) -> str:
        domains = SOURCE_DOMAINS.get(message.producer_module)
        if domains is None or message.producer_domain not in domains:
            return "IGNORED"
        if (
            message.message_kind is not MessageKind.DOMAIN_EVENT
            or message.event_version != 1
            or message.company_id is None
            or message.aggregate_version is None
            or message.aggregate_version > 9223372036854775807
            or message.payload.get("company_id", str(message.company_id))
            not in (str(message.company_id), message.company_id)
        ):
            raise AnalyticsError("Invalid analytical source event.")
        occurred = instant(message.occurred_at)
        if occurred > datetime.now(UTC) + timedelta(minutes=5):
            raise AnalyticsError("Source event clock is outside the accepted window.")
        checksum = hashlib.sha256(
            json.dumps(
                message.model_dump(mode="json"),
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode()
        ).hexdigest()
        async with self.database.sessions() as session, session.begin():
            await bind_tenant(session, message.company_id)
            previous = await session.scalar(
                select(Inbox.payload_hash).where(
                    Inbox.company_id == message.company_id, Inbox.message_id == message.message_id
                )
            )
            if previous is not None:
                if previous != checksum:
                    raise AnalyticsConflictError("Inbox message identity has conflicting content.")
                return "DUPLICATE"
            changed = await session.scalar(
                insert(Cursor)
                .values(
                    company_id=message.company_id,
                    source=message.producer_domain + ":" + message.aggregate_type,
                    aggregate_id=message.aggregate_id,
                    version=message.aggregate_version,
                    occurred_at=occurred,
                )
                .on_conflict_do_update(
                    index_elements=[Cursor.company_id, Cursor.source, Cursor.aggregate_id],
                    set_={"version": message.aggregate_version, "occurred_at": occurred},
                    where=(Cursor.version < message.aggregate_version)
                    & (Cursor.occurred_at <= occurred),
                )
                .returning(Cursor.aggregate_id)
            )
            inserted = await session.scalar(
                insert(Inbox)
                .values(
                    company_id=message.company_id,
                    message_id=message.message_id,
                    payload_hash=checksum,
                    message_type=message.message_type,
                    correlation_id=message.correlation_id,
                    outcome="STALE" if changed is None else "ACCEPTED",
                )
                .on_conflict_do_nothing()
                .returning(Inbox.message_id)
            )
            if inserted is None:
                checksum_before = await session.scalar(
                    select(Inbox.payload_hash).where(
                        Inbox.company_id == message.company_id,
                        Inbox.message_id == message.message_id,
                    )
                )
                if checksum_before != checksum:
                    raise AnalyticsConflictError("Inbox message identity has conflicting content.")
                return "DUPLICATE"
            if changed is None:
                return "STALE"
            await session.execute(
                update(Job)
                .where(Job.company_id == message.company_id)
                .values(
                    requested_version=Job.requested_version + 1,
                    requested_at=datetime.now(UTC),
                )
            )
            return "ACCEPTED"

    async def run_pending(
        self, company_id: UUID, source: AnalyticalSourcePort, *, actor_id: UUID, limit: int = 10
    ) -> int:
        identity(actor_id)
        if not 1 <= limit <= 100:
            raise AnalyticsError("Bounded refresh batch is required.")
        count = 0
        for _ in range(limit):
            async with self.database.sessions() as session, session.begin():
                await bind_tenant(session, company_id)
                job = await session.scalar(
                    select(Job)
                    .where(
                        Job.company_id == company_id, Job.requested_version > Job.completed_version
                    )
                    .order_by(Job.requested_at, Job.id)
                    .with_for_update(skip_locked=True)
                    .limit(1)
                )
                if job is None:
                    break
                spec = RefreshSpec(
                    company_id,
                    Period(job.period_start, job.period_end),
                    job.currency,
                    job.timezone,
                    job.uom,
                )
                cutoff = datetime.now(UTC)
                async with asyncio.timeout(30):
                    evidence = await source.capture(spec, cutoff)
                if evidence.scope != spec.scope(cutoff):
                    raise AnalyticsError(
                        "Source capture returned a different company/cutoff/window."
                    )
                repository = AnalyticsRepository(session, company_id=company_id)
                await repository.add_evidence(evidence, actor_id=actor_id)
                current = await repository.get_projection(spec.id)
                expected = 0 if current is None else current.version
                await repository.save_projection(
                    AnalyticalProjection(
                        spec.id,
                        evidence.id,
                        expected + 1,
                        spec.uom,
                        aggregate(evidence, evidence.scope, uom=spec.uom),
                    ),
                    expected_version=expected,
                    actor_id=actor_id,
                )
                job.completed_version = job.requested_version
                job.completed_at = cutoff
                await session.flush()
                count += 1
        return count
