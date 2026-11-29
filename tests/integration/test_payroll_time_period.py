"""RH closure Outbox to payroll Inbox: enrichment, replay conflicts and atomic rollback."""

import asyncio
from copy import deepcopy
from decimal import Decimal as D
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from erp.modules.hr.application.payroll_summary import payroll_summary
from erp.modules.hr.contracts import PayrollAttendanceAllocation
from erp.modules.payroll.application.persistence import PayrollInboxRepositoryPort
from erp.modules.payroll.application.time_period import parse_time_period
from erp.modules.payroll.domain import PayrollError
from erp.modules.payroll.domain.errors import PayrollConflictError, PayrollScopeError
from erp.modules.payroll.infrastructure import PayrollInboxRepository
from erp.modules.payroll.infrastructure.models import TimePeriodInboxModel
from erp.platform.messaging import MessageEnvelope, MessageKind
from erp.platform.outbox import OutboxEventModel
from tests.integration.test_hr_application import COMPETENCE, context, metadata, policy, prepare
from tests.integration.test_payroll_repository import payroll_fixture
from tests.unit.modules.hr.test_payroll_summary import attendance
from tests.unit.modules.payroll.event_samples import enriched
from tests.unit.modules.payroll.samples import CHECKER, PERIOD

pytestmark = pytest.mark.integration


def test_actual_closed_rh_event_preserves_v1_fields_and_carries_authorized_payroll_allocation() -> (
    None
):
    async def scenario() -> None:
        async with payroll_fixture() as data:
            company = data.employee.company_id
            preparer = context(company)
            app, marks = await prepare(data, preparer)
            await app.ingest(preparer, company, marks, metadata())
            # The 6-minute surplus is banked, never also paid as overtime.
            classified = PayrollAttendanceAllocation(
                "ACT/2026", 0, 0, 0, 0, 0, D("0"), 0, D("0"), 1, 0
            )
            await app.assess_month(
                preparer,
                company,
                data.employee.employee_id,
                COMPETENCE,
                policy(),
                metadata(),
                payroll_allocation=classified,
            )
            await app.close_month(
                context(company), company, data.employee.employee_id, COMPETENCE, 1, metadata()
            )
            async with data.database.session() as session, session.begin():
                outbox = await session.scalar(
                    select(OutboxEventModel).where(
                        OutboxEventModel.event_type == "TimePeriodClosed",
                        OutboxEventModel.payload["company_id"].astext == str(company),
                    )
                )
                assert outbox is not None
                envelope = MessageEnvelope.model_validate(outbox.payload)
                assert envelope.event_version == 1
                assert {
                    "period_id",
                    "company_id",
                    "employee_id",
                    "competence",
                    "closed_by",
                    "version",
                    "source_hash",
                    "bank_seconds",
                } <= envelope.payload.keys()
                inserted, delivery = await PayrollInboxRepository(
                    session, company_id=company
                ).receive(envelope)
                assert inserted
                assert delivery.readiness == "READY"
                assert delivery.summary is not None
                assert delivery.summary.overtime_50_seconds == 0
                assert envelope.payload["bank_seconds"] == 360
                assert envelope.payload["payroll_summary"]["totals"]["bank_credit_seconds"] == 360

    asyncio.run(scenario())


def test_exact_replay_logical_duplicate_conflicting_nsr_style_payload_and_legacy_quarantine() -> (
    None
):
    async def scenario() -> None:
        async with payroll_fixture() as data:
            company = data.employee.company_id
            event = enriched(company)
            async with data.database.session() as session, session.begin():
                inbox: PayrollInboxRepositoryPort = PayrollInboxRepository(
                    session, company_id=company
                )
                assert (await inbox.receive(event))[0]
                assert (await inbox.get(event.message_id)).readiness == "READY"  # type: ignore[union-attr]
                assert not (await inbox.receive(event))[0]
                alias = event.model_copy(update={"message_id": uuid4()})
                inserted, replay = await inbox.receive(alias)
                assert not inserted
                assert replay.event_id == event.message_id
                different = deepcopy(event.payload)
                different["employee_id"] = str(uuid4())
                with pytest.raises(PayrollConflictError):
                    await inbox.receive(event.model_copy(update={"payload": different}))
                assert (
                    await PayrollInboxRepository(session, company_id=data.other_company).get(
                        event.message_id
                    )
                    is None
                )
                with pytest.raises(PayrollScopeError):
                    await PayrollInboxRepository(session, company_id=data.other_company).receive(
                        event
                    )
                assert await inbox.get(uuid4()) is None
                for attack in (
                    update(TimePeriodInboxModel)
                    .where(TimePeriodInboxModel.company_id == company)
                    .values(readiness="LEGACY"),
                    delete(TimePeriodInboxModel).where(TimePeriodInboxModel.company_id == company),
                ):
                    async with session.begin_nested() as savepoint:
                        with pytest.raises(IntegrityError):
                            await session.execute(attack)
                        await savepoint.rollback()
                legacy = enriched(company)
                legacy_payload = dict(legacy.payload)
                del legacy_payload["payroll_summary"]
                _, historical = await inbox.receive(
                    legacy.model_copy(update={"payload": legacy_payload})
                )
                assert historical.readiness == "LEGACY"
                assert historical.summary is None
                pending = enriched(company)
                pending_payload = deepcopy(pending.payload)
                pending_payload["payroll_summary"] = payroll_summary(
                    attendance(), PERIOD, allocation=None, authorized_by=None
                )
                _, unclassified = await inbox.receive(
                    pending.model_copy(update={"payload": pending_payload})
                )
                assert unclassified.readiness == "CLASSIFICATION_REQUIRED"
                assert unclassified.summary is None

    asyncio.run(scenario())


def test_inbox_is_atomic_and_concurrent_at_least_once_delivery_has_one_winner() -> None:
    async def scenario() -> None:
        async with payroll_fixture() as data:
            company = data.employee.company_id
            event = enriched(company)
            async with data.database.session() as session, session.begin() as transaction:
                await PayrollInboxRepository(session, company_id=company).receive(event)
                async with data.database.session() as observer:
                    assert (
                        await PayrollInboxRepository(observer, company_id=company).get(
                            event.message_id
                        )
                        is None
                    )
                await transaction.rollback()
            async with data.database.session() as session:
                assert (
                    await PayrollInboxRepository(session, company_id=company).get(event.message_id)
                    is None
                )
            barrier = asyncio.Barrier(4)

            async def deliver() -> bool:
                async with data.database.session() as session, session.begin():
                    await asyncio.wait_for(barrier.wait(), 10)
                    return (
                        await PayrollInboxRepository(session, company_id=company).receive(event)
                    )[0]

            results = await asyncio.wait_for(asyncio.gather(*(deliver() for _ in range(4))), 20)
            assert results.count(True) == 1
            assert results.count(False) == 3

    asyncio.run(scenario())


def test_event_source_identity_schema_and_authority_are_validated_before_persistence() -> None:
    async def scenario() -> None:
        async with payroll_fixture() as data, data.database.session() as session:
            company = data.employee.company_id
            original = enriched(company)
            changes: dict[str, Any]
            for changes in (
                {"company_id": None},
                {"message_type": "OtherEvent"},
                {"producer_module": "finance"},
                {"event_version": 2},
                {"aggregate_id": uuid4()},
                {"aggregate_version": 3},
                {"message_kind": MessageKind.ASYNC_REQUEST},
            ):
                with pytest.raises(PayrollError):
                    await PayrollInboxRepository(session, company_id=company).receive(
                        original.model_copy(update=changes)
                    )
            for changes in (
                {"company_id": str(data.other_company)},
                {"source_hash": "bad"},
                {"version": True},
                {"payroll_summary": {}},
            ):
                with pytest.raises(PayrollError):
                    parse_time_period(company, original.message_id, {**original.payload, **changes})
            for key, value in (
                ("schema_version", 2),
                ("readiness", "UNKNOWN"),
                ("source_hash", "b" * 64),
                ("authorized_by", str(CHECKER)),
            ):
                payload = deepcopy(original.payload)
                payload["payroll_summary"][key] = value
                with pytest.raises(PayrollError):
                    parse_time_period(company, original.message_id, payload)

    asyncio.run(scenario())
