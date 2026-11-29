"""Actual PostgreSQL Outbox -> RabbitMQ -> M12 Inbox with duplicate and DLQ delivery."""

import asyncio
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from erp.apps.payroll_worker import PAYROLL_BINDING, TREASURY_BINDING, drain
from erp.platform.config import get_settings
from erp.platform.messaging import ConsumerBinding, MessageEnvelope, RabbitMQBroker
from erp.platform.outbox import OutboxEventModel, OutboxPublisher
from tests.integration.test_payroll_operations import ctx, meta, operations_fixture, prepared_batch

pytestmark = pytest.mark.integration


def test_payroll_real_broker_outbox_inbox_replay_and_invalid_handoff_dlq() -> None:
    async def scenario() -> None:
        settings = get_settings()
        if not settings.rabbitmq_virtual_host.startswith("erp_payroll_232_"):
            pytest.skip("Use the isolated payroll operations runner.")
        async with operations_fixture() as data:
            pending = await prepared_batch(data)
            await data.runtime.batches.close(
                ctx(data.company, data.checker),
                data.company,
                UUID(pending["id"]),
                pending["version"],
                uuid4().hex,
                meta(),
            )
            binding_id = uuid4().hex
            bindings = tuple(
                ConsumerBinding(
                    b.consumer_name + "." + binding_id,
                    b.queue_name + "." + binding_id,
                    b.routing_key,
                )
                for b in (PAYROLL_BINDING, TREASURY_BINDING)
            )
            assert len(bindings) == 2
            broker = RabbitMQBroker(settings)
            try:
                await broker.connect()
                for binding in bindings:
                    await broker.declare_consumer(binding)
                async with data.hr.database.session() as session, session.begin():
                    row = await session.scalar(
                        select(OutboxEventModel).where(
                            OutboxEventModel.event_type == "PayrollPayableRequested",
                            OutboxEventModel.payload["company_id"].astext == str(data.company),
                        )
                    )
                    assert row is not None
                    envelope = MessageEnvelope.model_validate(row.payload)
                    assert (
                        await OutboxPublisher(broker).publish_event(session, row.event_id)
                    ).published == 1
                # Duplicate transport deliveries do not create another M12 request.
                await broker.publish(envelope, routing_key=bindings[1].routing_key)
                pair = (bindings[0], bindings[1])
                assert await drain(settings, bindings=pair) == 1
                assert await drain(settings, bindings=pair) == 1
                receipts = await data.runtime.queries.receipts(
                    ctx(data.company), data.company, UUID(pending["id"])
                )
                assert len(receipts) == 1
                assert receipts[0]["status"] == "PENDING_APPROVAL"
                bad = envelope.model_copy(
                    update={
                        "message_id": uuid4(),
                        "payload": {**envelope.payload, "amount": "999.999"},
                    }
                )
                await broker.publish(bad, routing_key=bindings[1].routing_key)
                assert await drain(settings, bindings=pair) == 0
                rejected = await broker.get_dead_letter(bindings[1], timeout_seconds=2)
                assert rejected is not None
                assert rejected.envelope.message_id == bad.message_id
                await rejected.ack()
            finally:
                await broker.close()

    asyncio.run(scenario())
