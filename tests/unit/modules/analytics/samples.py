"""Synthetic immutable owner evidence, without external sources or operational state."""

from datetime import UTC, date, datetime
from decimal import Decimal as D
from typing import Any
from uuid import uuid4

from erp.modules.analytics.domain.facts import (
    AttendanceFact,
    BankPositionFact,
    Channel,
    OpenItemFact,
    OrderCohortFact,
    OrderOutcome,
    PayrollExpenseFact,
    ProductionDueFact,
    ProductionState,
    ProductionYieldFact,
    RevenueEntry,
)
from erp.modules.analytics.domain.values import AnalyticsScope, FactKey, Period, Source

COMPANY = uuid4()
PERIOD = Period(date(2026, 10, 1), date(2026, 10, 31))
OBSERVED = datetime(2026, 11, 1, 12, tzinfo=UTC)
SCOPE = AnalyticsScope(COMPANY, PERIOD, OBSERVED)


def key(source: Source = Source.FISCAL, **kwargs: Any) -> FactKey:
    return FactKey(
        **{
            "company_id": COMPANY,
            "source": source,
            "id": uuid4(),
            "on": date(2026, 10, 10),
            "observed_at": OBSERVED,
            **kwargs,
        }
    )


def revenue(**kwargs: Any) -> RevenueEntry:
    return RevenueEntry(
        **{
            "key": key(),
            "order_id": uuid4(),
            "channel": Channel.B2B,
            "gross": D(1000),
            "discounts": D(100),
            "returns": D(50),
            "sales_taxes": D(150),
            "variable_cost": D(300),
            "channel_fees": D(50),
            "outbound_freight": D(70),
            **kwargs,
        }
    )


def order(**kwargs: Any) -> OrderCohortFact:
    return OrderCohortFact(
        **{
            "key": key(Source.ORDERS),
            "channel": Channel.B2B,
            "outcome": OrderOutcome.OPEN,
            **kwargs,
        }
    )


def due(**kwargs: Any) -> ProductionDueFact:
    return ProductionDueFact(
        **{
            "key": key(Source.PRODUCTION),
            "state": ProductionState.COMPLETED,
            "completed_on": date(2026, 10, 9),
            **kwargs,
        }
    )


def output(**kwargs: Any) -> ProductionYieldFact:
    return ProductionYieldFact(
        **{"key": key(Source.PRODUCTION), "uom": "PC", "good": D(90), "scrap": D(10), **kwargs}
    )


def exposure(**kwargs: Any) -> OpenItemFact:
    return OpenItemFact(
        **{
            "key": key(Source.FINANCE, on=PERIOD.end),
            "due_on": date(2026, 9, 30),
            "outstanding": D(100),
            **kwargs,
        }
    )


def bank(**kwargs: Any) -> BankPositionFact:
    return BankPositionFact(
        **{"key": key(Source.FINANCE, on=PERIOD.end), "balance": D(200), **kwargs}
    )


def payroll(**kwargs: Any) -> PayrollExpenseFact:
    return PayrollExpenseFact(
        **{
            "key": key(Source.PAYROLL, on=PERIOD.start),
            "gross_payroll": D(100),
            "employer_charges": D(20),
            **kwargs,
        }
    )


def attendance(**kwargs: Any) -> AttendanceFact:
    return AttendanceFact(
        **{
            "key": key(Source.HR, on=PERIOD.start),
            "worked_minutes": 1000,
            "overtime_minutes": 100,
            **kwargs,
        }
    )
