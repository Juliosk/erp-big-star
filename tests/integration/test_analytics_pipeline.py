"""Owned PostgreSQL + RabbitMQ: transactional source Outbox to independent BI Inbox."""

import asyncio
import re
from datetime import UTC, date, datetime
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, event, text
from sqlalchemy.exc import DBAPIError

from erp.apps.analytics_sources import OperationalAnalyticalSource
from erp.apps.analytics_worker import BINDINGS, receive, run
from erp.modules.analytics.application.ingestion import RefreshSpec
from erp.modules.analytics.domain.metrics import MetricCode
from erp.modules.analytics.domain.values import Period
from erp.modules.analytics.infrastructure.ingestion import AnalyticsIngestion
from erp.modules.finance.infrastructure import BankStatementRepository
from erp.platform.config import get_settings
from erp.platform.database import Database
from erp.platform.messaging import RabbitMQBroker
from erp.platform.outbox import OutboxEventModel, OutboxPublisher
from tests.analytics_database import analytical_database, operational_migration_database
from tests.analytics_helpers import SyntheticSource
from tests.integration.test_analytics_ingestion import message
from tests.integration.test_cash_flow_composition_service import _bank_statement
from tests.integration.test_hr_repository import hr_fixture
from tests.unit.modules.analytics.samples import SCOPE
from tests.unit.modules.payroll.test_permissions import COMPANY

pytestmark = pytest.mark.integration


def test_source_outbox_rabbit_inbox_refresh_history_replay_and_dlq() -> None:
    if re.fullmatch(r"erp_payroll_232_[a-f0-9]{32}", get_settings().rabbitmq_virtual_host) is None:
        pytest.skip("Use scripts.check_analytics_closure for an exclusively owned RabbitMQ vhost.")

    async def scenario() -> None:
        operational = Database(get_settings())
        broker = RabbitMQBroker(get_settings())
        async with analytical_database() as fixture:
            ingest = AnalyticsIngestion(fixture.database)
            spec = RefreshSpec(COMPANY.id, SCOPE.period)
            item = message(2)
            try:
                for binding in BINDINGS:
                    await broker.purge_consumer(binding)
                await ingest.enqueue(spec, at=datetime.now(UTC))
                # A source producer commits its Outbox before the background publisher.
                async with operational.session() as session, session.begin():
                    session.add(
                        OutboxEventModel(
                            event_id=item.message_id,
                            event_type=item.message_type,
                            event_version=1,
                            aggregate_type=item.aggregate_type,
                            aggregate_id=item.aggregate_id,
                            source_module=item.producer_module,
                            occurred_at=item.occurred_at,
                            payload=item.model_dump(mode="json"),
                            headers={},
                            correlation_id=item.correlation_id,
                            causation_id=None,
                            request_id=item.request_id,
                        )
                    )
                async with operational.session() as session, session.begin():
                    result = await OutboxPublisher(broker).publish_event(session, item.message_id)
                    assert result.published == 1
                assert await receive(broker, ingest, companies=frozenset({COMPANY.id})) == 1
                assert (
                    await ingest.run_pending(COMPANY.id, SyntheticSource(), actor_id=uuid4()) == 1
                )
                async with fixture.database.transaction(COMPANY.id) as repo:
                    snapshot = await repo.get_projection(spec.id)
                    assert snapshot is not None
                    assert {m.code for m in snapshot.report.metrics} == set(MetricCode)
                await broker.publish(item, routing_key="finance.payable.approved.v1")
                assert await receive(broker, ingest) == 1
                assert (
                    await ingest.run_pending(COMPANY.id, SyntheticSource(), actor_id=uuid4()) == 0
                )
                bad = item.model_copy(update={"message_id": uuid4(), "company_id": None})
                await broker.publish(bad, routing_key="finance.payable.approved.v1")
                assert await receive(broker, ingest) == 0
                binding = next(b for b in BINDINGS if b.routing_key == "finance.#")
                dead = await broker.get_dead_letter(binding)
                assert dead is not None
                assert dead.envelope.message_id == bad.message_id
                await dead.ack()
                assert (
                    await run(
                        get_settings(),
                        fixture.database,
                        (spec,),
                        actor_id=uuid4(),
                        source=SyntheticSource(),
                        once=True,
                    )
                    == 1
                )
            finally:
                await broker.close()
                await operational.dispose()

    with operational_migration_database():
        command.upgrade(Config("alembic.ini"), "head")
        asyncio.run(scenario())


def test_operational_owner_adapter_is_read_only_tenant_bound_and_preserves_source_gaps() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            account, foreign_account = uuid4(), uuid4()
            async with data.database.session() as session, session.begin():
                for company, bank in (
                    (data.employee.company_id, account),
                    (data.other_company, foreign_account),
                ):
                    await BankStatementRepository(session, company_id=company).add(
                        _bank_statement(company_id=company, account_id=bank),
                        actor_id=uuid4(),
                        original_file_name="bi-test.ofx",
                        file_size_bytes=100,
                    )
            cutoff = datetime(2026, 11, 30, 23, tzinfo=UTC)
            spec = RefreshSpec(
                data.employee.company_id, Period(date(2026, 11, 1), date(2026, 11, 30))
            )
            provider = OperationalAnalyticalSource(data.database, bank_accounts=(account,))
            source = await provider.capture(spec, cutoff)
            assert source.scope == spec.scope(cutoff)
            assert source.bank is not None
            assert source.bank.complete
            assert len(source.bank.facts) == 1
            assert source.bank.facts[0].balance == 1000
            assert source.payables.complete
            assert source.payables.facts == ()
            assert not source.revenue.complete
            assert source.receivables is None
            assert not source.payroll.complete
            assert not source.attendance.complete
            attempted = False

            def probe(
                conn: Connection, cursor: object, sql: str, args: object, ctx: object, many: bool
            ) -> None:
                nonlocal attempted
                if sql.startswith("SELECT") and not attempted:
                    attempted = True
                    conn.execute(text("CREATE TABLE forbidden_m21_source_write(id integer)"))

            event.listen(data.database.engine.sync_engine, "before_cursor_execute", probe)
            try:
                with pytest.raises(DBAPIError, match="read-only"):
                    await provider.capture(spec, cutoff)
            finally:
                event.remove(data.database.engine.sync_engine, "before_cursor_execute", probe)
            assert attempted

    with operational_migration_database():
        command.upgrade(Config("alembic.ini"), "head")
        asyncio.run(scenario())
