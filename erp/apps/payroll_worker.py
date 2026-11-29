"""Durable payroll consumers. ACK follows commit; retries/DLQ never log bank or salary data."""

import argparse
import asyncio

from erp.apps.api.payroll_composition import compose_payroll
from erp.modules.finance.infrastructure.payroll_request import PayrollTreasuryConsumer
from erp.modules.finance.payroll_contracts import InvalidPayrollPaymentRequest
from erp.modules.payroll.domain import PayrollError
from erp.platform.config import Settings, get_settings
from erp.platform.database import Database
from erp.platform.messaging import ConsumerBinding, RabbitMQBroker
from erp.platform.messaging.routing import action_from_message_type, build_routing_key

PAYROLL_BINDING = ConsumerBinding(
    "payroll.time-periods.v1",
    "erp.payroll.time-periods.v1",
    build_routing_key(
        domain="hr",
        aggregate="attendance",
        action=action_from_message_type("TimePeriodClosed"),
        version=1,
    ),
)
TREASURY_BINDING = ConsumerBinding(
    "finance.payroll-payment-requests.v1",
    "erp.finance.payroll-payment-requests.v1",
    build_routing_key(
        domain="payroll",
        aggregate="payroll",
        action=action_from_message_type("PayrollPayableRequested"),
        version=1,
    ),
)


async def drain(
    settings: Settings,
    *,
    once: bool = True,
    bindings: tuple[ConsumerBinding, ConsumerBinding] = (PAYROLL_BINDING, TREASURY_BINDING),
) -> int:
    database, broker = Database(settings), RabbitMQBroker(settings)
    count = 0
    try:
        await broker.connect()
        for binding in bindings:
            await broker.declare_consumer(binding)
        payroll = compose_payroll(database)
        treasury = PayrollTreasuryConsumer(database)
        while True:
            for index, binding in enumerate(bindings):
                delivery = await broker.get(binding, timeout_seconds=0.2)
                if delivery is None:
                    continue
                try:
                    if index == 0:
                        await payroll.periods.consume(delivery.envelope)
                    else:
                        await treasury.consume(delivery.envelope)
                except Exception as error:
                    if isinstance(error, (PayrollError, InvalidPayrollPaymentRequest)):
                        delivery.headers["retry_attempt"] = len(settings.rabbitmq_retry_delays_ms)
                    await broker.retry_or_dead_letter(
                        delivery,
                        binding,
                        error_code=type(error).__name__,
                        error_summary="Payroll consumer failed; inspect the correlation ID.",
                    )
                else:
                    await delivery.ack()
                    count += 1
            if once:
                return count
            await asyncio.sleep(0.2)
    finally:
        await broker.close()
        await database.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Consume RH/payroll and M12 handoff events.")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    asyncio.run(drain(get_settings(), once=args.once))


if __name__ == "__main__":
    main()
