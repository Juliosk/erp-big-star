"""Independent continuous BI ingestion; source events ACK after analytical Inbox commit."""

import argparse
import asyncio
import logging
import time
from datetime import UTC, date, datetime
from uuid import UUID

from erp.apps.analytics_sources import OperationalAnalyticalSource
from erp.modules.analytics.application.ingestion import AnalyticalSourcePort, RefreshSpec
from erp.modules.analytics.domain.values import AnalyticsError, Period, identity
from erp.modules.analytics.infrastructure.database import (
    AnalyticsDatabase,
    AnalyticsDatabaseSettings,
)
from erp.modules.analytics.infrastructure.ingestion import AnalyticsIngestion
from erp.platform.config import Settings, get_settings
from erp.platform.database import Database
from erp.platform.messaging import ConsumerBinding, RabbitMQBroker
from erp.platform.observability import configure_logging

logger = logging.getLogger(__name__)
BINDINGS = tuple(
    ConsumerBinding("analytics." + domain + ".v1", "erp.analytics." + domain + ".v1", domain + ".#")
    for domain in (
        "sales",
        "sales_b2b",
        "fiscal",
        "finance",
        "treasury",
        "bank_reconciliation",
        "production",
        "hr",
        "payroll",
    )
)


async def receive(
    broker: RabbitMQBroker,
    ingestion: AnalyticsIngestion,
    *,
    companies: frozenset[UUID] | None = None,
) -> int:
    count = 0
    for binding in BINDINGS:
        delivery = await broker.get(binding, timeout_seconds=0.2)
        if delivery is None:
            continue
        try:
            if companies is None or delivery.envelope.company_id in companies:
                await ingestion.consume(delivery.envelope)
        except Exception as error:
            if isinstance(error, AnalyticsError):
                delivery.headers["retry_attempt"] = 4
            await broker.retry_or_dead_letter(
                delivery,
                binding,
                error_code=type(error).__name__,
                error_summary="Analytical ingestion failed; inspect correlation ID.",
            )
        else:
            await delivery.ack()
            count += 1
    return count


async def run(
    settings: Settings,
    analytical: AnalyticsDatabase,
    specs: tuple[RefreshSpec, ...],
    *,
    actor_id: UUID,
    source: AnalyticalSourcePort,
    once: bool = False,
    interval: int = 60,
) -> int:
    if not specs or not 5 <= interval <= 86400:
        raise ValueError(
            "At least one governed scope and an interval from 5 to 86400 s are required."
        )
    identity(actor_id)
    broker = RabbitMQBroker(settings)
    ingestion = AnalyticsIngestion(analytical)
    count = 0
    next_full_refresh = 0.0
    try:
        for binding in BINDINGS:
            await broker.declare_consumer(binding)
        while True:
            # Periodic full refresh is also the bootstrap/recovery path for events that
            # precede enrollment, missed notifications or source owner updates without events.
            if time.monotonic() >= next_full_refresh:
                for spec in specs:
                    await ingestion.enqueue(spec, at=datetime.now(UTC))
                next_full_refresh = time.monotonic() + interval
            try:
                await receive(broker, ingestion, companies=frozenset(s.company_id for s in specs))
            except Exception:
                logger.error("analytics.transport_unavailable")
            for company in dict.fromkeys(s.company_id for s in specs):
                try:
                    count += await ingestion.run_pending(company, source, actor_id=actor_id)
                except Exception:
                    # Never log source payload, payroll values or credential-bearing errors.
                    logger.error(
                        "analytics.refresh_failed",
                        extra={"module": "analytics", "company_id": str(company)},
                    )
                    if once:
                        raise
            if once:
                return count
            await asyncio.sleep(0.2)
    finally:
        await broker.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Independent M21 Inbox and read-model refresh.")
    parser.add_argument("--company", type=UUID, action="append", required=True)
    parser.add_argument("--actor", type=UUID, required=True)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--end", type=date.fromisoformat, required=True)
    parser.add_argument("--currency", default="BRL")
    parser.add_argument("--timezone", default="America/Sao_Paulo")
    parser.add_argument("--uom", default="EA")
    parser.add_argument("--bank-account", type=UUID, action="append", default=[])
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=int, default=60)
    args = parser.parse_args()
    configure_logging(get_settings())

    async def execute() -> None:
        operational = Database(get_settings())
        analytical = AnalyticsDatabase(AnalyticsDatabaseSettings.model_validate({}))
        try:
            specs = tuple(
                RefreshSpec(c, Period(args.start, args.end), args.currency, args.timezone, args.uom)
                for c in args.company
            )
            await run(
                get_settings(),
                analytical,
                specs,
                actor_id=args.actor,
                source=OperationalAnalyticalSource(
                    operational, bank_accounts=tuple(args.bank_account)
                ),
                once=args.once,
                interval=args.interval,
            )
        finally:
            await analytical.dispose()
            await operational.dispose()

    try:
        asyncio.run(execute())
    except Exception:
        logger.error("analytics.worker_failed")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
