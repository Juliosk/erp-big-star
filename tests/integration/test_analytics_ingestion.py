"""Real M21 Inbox, monotonic cursors, SKIP LOCKED refresh and rollback atomicity."""

import asyncio
import hashlib
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import Connection, event, func, select

from erp.modules.analytics.application.ingestion import RefreshSpec
from erp.modules.analytics.application.read_models import AnalyticalEvidence, AnalyticsConflictError
from erp.modules.analytics.domain.values import AnalyticsError
from erp.modules.analytics.infrastructure.database import bind_tenant
from erp.modules.analytics.infrastructure.ingestion import AnalyticsIngestion
from erp.modules.analytics.infrastructure.ingestion_models import AnalyticsCursorModel as Cursor
from erp.modules.analytics.infrastructure.ingestion_models import AnalyticsInboxModel as Inbox
from erp.modules.analytics.infrastructure.ingestion_models import AnalyticsRefreshModel as Job
from erp.modules.analytics.infrastructure.models import (
    AnalyticsAuditModel,
    EvidenceModel,
    SnapshotModel,
)
from erp.platform.messaging import MessageEnvelope, MessageKind
from tests.analytics_database import analytical_database
from tests.analytics_helpers import SyntheticSource, normalized
from tests.unit.modules.analytics.samples import SCOPE
from tests.unit.modules.payroll.test_permissions import COMPANY

pytestmark = pytest.mark.integration


def message(version: int = 1) -> MessageEnvelope:
    return MessageEnvelope.new(
        message_kind=MessageKind.DOMAIN_EVENT,
        message_type="PayableApproved",
        event_version=1,
        producer_module="finance",
        producer_domain="finance",
        aggregate_type="payable",
        aggregate_id=uuid4(),
        aggregate_version=version,
        company_id=COMPANY.id,
        branch_id=None,
        correlation_id=uuid4(),
        causation_id=None,
        request_id=uuid4(),
        payload={"company_id": str(COMPANY.id)},
    )


def test_inbox_replay_stale_versions_timestamp_order_and_conflicting_identity() -> None:
    async def scenario() -> None:
        async with analytical_database() as fixture:
            db = fixture.database
            consumer = AnalyticsIngestion(db)
            spec = RefreshSpec(COMPANY.id, SCOPE.period)
            await consumer.enqueue(spec, at=datetime.now(UTC))
            latest = message(3)
            assert await consumer.consume(latest) == "ACCEPTED"
            assert await consumer.consume(latest) == "DUPLICATE"
            with pytest.raises(AnalyticsConflictError):
                await consumer.consume(
                    latest.model_copy(update={"payload": {"tampered": "private"}})
                )
            older = latest.model_copy(
                update={
                    "message_id": uuid4(),
                    "aggregate_version": 2,
                    "occurred_at": latest.occurred_at - timedelta(seconds=1),
                }
            )
            assert await consumer.consume(older) == "STALE"
            reverse_clock = latest.model_copy(
                update={
                    "message_id": uuid4(),
                    "aggregate_version": 4,
                    "occurred_at": latest.occurred_at - timedelta(seconds=1),
                }
            )
            assert await consumer.consume(reverse_clock) == "STALE"
            forward = latest.model_copy(
                update={
                    "message_id": uuid4(),
                    "aggregate_version": 4,
                    "occurred_at": latest.occurred_at + timedelta(seconds=1),
                }
            )
            assert await consumer.consume(forward) == "ACCEPTED"
            assert (
                await consumer.consume(latest.model_copy(update={"producer_module": "other"}))
                == "IGNORED"
            )
            for changed in (
                {"company_id": None},
                {"aggregate_version": None},
                {"aggregate_version": 2**63},
                {"event_version": 2},
                {"message_kind": MessageKind.ASYNC_REQUEST},
                {"occurred_at": datetime.now(UTC) + timedelta(days=1)},
                {"payload": {"company_id": str(uuid4())}},
            ):
                with pytest.raises(AnalyticsError):
                    await consumer.consume(message().model_copy(update=changed))
            async with db.sessions() as session, session.begin():
                await bind_tenant(session, COMPANY.id)
                assert await session.scalar(select(Cursor.version)) == 4
                assert await session.scalar(select(func.count()).select_from(Inbox)) == 4
                assert (
                    await session.scalar(
                        select(func.count()).select_from(Inbox).where(Inbox.outcome == "STALE")
                    )
                    == 2
                )
                assert await session.scalar(select(Job.requested_version)) == 3

    asyncio.run(scenario())


def test_concurrent_inbox_duplicates_create_one_receipt_and_one_job_invalidation() -> None:
    async def scenario() -> None:
        async with analytical_database() as fixture:
            consumer = AnalyticsIngestion(fixture.database)
            await consumer.enqueue(RefreshSpec(COMPANY.id, SCOPE.period), at=datetime.now(UTC))
            item = message()
            results = await asyncio.wait_for(
                asyncio.gather(*(consumer.consume(item) for _ in range(4))), 20
            )
            assert results.count("ACCEPTED") == 1
            assert results.count("DUPLICATE") == 3
            async with fixture.database.sessions() as session, session.begin():
                await bind_tenant(session, COMPANY.id)
                assert await session.scalar(select(func.count()).select_from(Inbox)) == 1
                assert await session.scalar(select(Job.requested_version)) == 2

    asyncio.run(scenario())


def test_skip_locked_refresh_preserves_snapshots_and_does_not_cross_tenants() -> None:
    async def scenario() -> None:
        async with analytical_database() as fixture:
            consumer = AnalyticsIngestion(fixture.database)
            spec = RefreshSpec(COMPANY.id, SCOPE.period)
            await consumer.enqueue(spec, at=datetime.now(UTC))
            assert await consumer.run_pending(uuid4(), SyntheticSource(), actor_id=uuid4()) == 0
            entered, release = asyncio.Event(), asyncio.Event()

            class PausedSource(SyntheticSource):
                async def capture(self, spec: RefreshSpec, cutoff: datetime) -> AnalyticalEvidence:
                    entered.set()
                    await asyncio.wait_for(release.wait(), 10)
                    return await super().capture(spec, cutoff)

            first = asyncio.create_task(
                consumer.run_pending(COMPANY.id, PausedSource(), actor_id=uuid4())
            )
            await asyncio.wait_for(entered.wait(), 10)
            second = await consumer.run_pending(COMPANY.id, SyntheticSource(), actor_id=uuid4())
            assert second == 0
            release.set()
            assert await first == 1
            async with fixture.database.transaction(COMPANY.id) as repo:
                old = await repo.get_projection(spec.id)
                assert old is not None
                assert old.version == 1
            await consumer.consume(message(5))
            assert await consumer.run_pending(COMPANY.id, SyntheticSource(), actor_id=uuid4()) == 1
            async with fixture.database.transaction(COMPANY.id) as repo:
                latest = await repo.get_projection(spec.id)
                assert latest is not None
                assert latest.version == 2
                assert await repo.get_projection(spec.id, version=1) == old

    asyncio.run(scenario())


def test_refresh_audit_failure_rolls_back_queue_evidence_and_projection_then_recovers() -> None:
    async def scenario() -> None:
        async with analytical_database() as fixture:
            db = fixture.database
            consumer = AnalyticsIngestion(db)
            spec = RefreshSpec(COMPANY.id, SCOPE.period)
            await consumer.enqueue(spec, at=datetime.now(UTC))

            def fail(
                conn: Connection,
                cursor: object,
                sql: str,
                args: object,
                context: object,
                many: bool,
            ) -> None:
                if sql.startswith("INSERT INTO analytics_admin.audit_log"):
                    raise RuntimeError("injected failure")

            event.listen(db.engine.sync_engine, "before_cursor_execute", fail)
            try:
                with pytest.raises(RuntimeError, match="injected"):
                    await consumer.run_pending(COMPANY.id, SyntheticSource(), actor_id=uuid4())
            finally:
                event.remove(db.engine.sync_engine, "before_cursor_execute", fail)
            async with db.sessions() as session, session.begin():
                await bind_tenant(session, COMPANY.id)
                assert await session.scalar(select(Job.completed_version)) == 0
                assert await session.scalar(select(func.count()).select_from(EvidenceModel)) == 0
                assert (
                    await session.scalar(select(func.count()).select_from(AnalyticsAuditModel)) == 0
                )
            assert await consumer.run_pending(COMPANY.id, SyntheticSource(), actor_id=uuid4()) == 1
            for limit in (0, 101):
                with pytest.raises(AnalyticsError):
                    await consumer.run_pending(
                        COMPANY.id, SyntheticSource(), actor_id=uuid4(), limit=limit
                    )

    asyncio.run(scenario())


def test_source_scope_mismatch_remains_pending_and_bounded_refresh_can_finish() -> None:
    async def scenario() -> None:
        async with analytical_database() as fixture:
            consumer = AnalyticsIngestion(fixture.database)
            spec = RefreshSpec(COMPANY.id, SCOPE.period)
            await consumer.enqueue(spec, at=datetime.now(UTC))

            class WrongSource(SyntheticSource):
                async def capture(self, spec: RefreshSpec, cutoff: datetime) -> AnalyticalEvidence:
                    return normalized(company_id=uuid4(), cutoff=cutoff)

            with pytest.raises(AnalyticsError, match="different"):
                await consumer.run_pending(COMPANY.id, WrongSource(), actor_id=uuid4())
            assert (
                await consumer.run_pending(COMPANY.id, SyntheticSource(), actor_id=uuid4(), limit=1)
                == 1
            )
            async with fixture.database.sessions() as session, session.begin():
                await bind_tenant(session, COMPANY.id)
                assert await session.scalar(select(func.count()).select_from(SnapshotModel)) == 1

    asyncio.run(scenario())


def test_concurrent_conflicting_message_id_rolls_back_cursor_advance() -> None:
    async def scenario() -> None:
        async with analytical_database() as fixture:
            db = fixture.database
            consumer = AnalyticsIngestion(db)
            original = message()
            changed = original.model_copy(
                update={
                    "aggregate_version": 2,
                    "occurred_at": original.occurred_at + timedelta(seconds=1),
                }
            )
            checksum = hashlib.sha256(
                json.dumps(
                    original.model_dump(mode="json"),
                    sort_keys=True,
                    separators=(",", ":"),
                    allow_nan=False,
                ).encode()
            ).hexdigest()
            observed = asyncio.Event()

            def read_observed(
                conn: Connection, cursor: object, sql: str, args: object, ctx: object, many: bool
            ) -> None:
                if sql.startswith("SELECT analytics_admin.inbox_event.payload_hash"):
                    observed.set()

            async with db.sessions() as first:
                transaction = await first.begin()
                await bind_tenant(first, COMPANY.id)
                first.add(
                    Inbox(
                        company_id=COMPANY.id,
                        message_id=original.message_id,
                        payload_hash=checksum,
                        message_type=original.message_type,
                        correlation_id=original.correlation_id,
                        outcome="ACCEPTED",
                    )
                )
                first.add(
                    Cursor(
                        company_id=COMPANY.id,
                        source="finance:payable",
                        aggregate_id=original.aggregate_id,
                        version=1,
                        occurred_at=original.occurred_at,
                    )
                )
                await first.flush()
                event.listen(db.engine.sync_engine, "after_cursor_execute", read_observed)
                try:
                    contender = asyncio.create_task(consumer.consume(changed))
                    await asyncio.wait_for(observed.wait(), 10)
                    await transaction.commit()
                    with pytest.raises(AnalyticsConflictError):
                        await asyncio.wait_for(contender, 10)
                finally:
                    event.remove(db.engine.sync_engine, "after_cursor_execute", read_observed)
            async with db.sessions() as session, session.begin():
                await bind_tenant(session, COMPANY.id)
                assert await session.scalar(select(Cursor.version)) == 1
                assert await session.scalar(select(func.count()).select_from(Inbox)) == 1

    asyncio.run(scenario())
