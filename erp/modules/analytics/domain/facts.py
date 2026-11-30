"""Owner-normalized evidence contracts; no operational entities, schemas or frameworks."""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from erp.modules.analytics.domain.values import (
    AnalyticsError,
    FactKey,
    Source,
    day,
    exact,
    identity,
    owned,
)


class Channel(StrEnum):
    B2B = "B2B"
    MERCADO_LIVRE = "MERCADO_LIVRE"
    SHOPEE = "SHOPEE"
    NUVEMSHOP = "NUVEMSHOP"
    OTHER = "OTHER"


@dataclass(frozen=True, slots=True, repr=False)
class RevenueEntry:
    """Authorized fiscal economic deltas; refunds of tax/cost/fees are explicitly signed."""

    key: FactKey
    order_id: UUID
    channel: Channel
    gross: Decimal
    discounts: Decimal
    returns: Decimal
    sales_taxes: Decimal
    variable_cost: Decimal | None
    channel_fees: Decimal | None
    outbound_freight: Decimal | None

    def __post_init__(self) -> None:
        owned(self.key, Source.FISCAL)
        identity(self.order_id)
        if not isinstance(self.channel, Channel):
            raise AnalyticsError("An explicit commercial channel is required.")
        for value in (self.gross, self.returns):
            exact(value, nonnegative=True)
        for value in (self.discounts, self.sales_taxes):
            exact(value)
        for optional_value in (self.variable_cost, self.channel_fees, self.outbound_freight):
            if optional_value is not None:
                exact(optional_value)


class OrderOutcome(StrEnum):
    OPEN = "OPEN"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    PARTIALLY_RETURNED = "PARTIALLY_RETURNED"
    RETURNED = "RETURNED"


@dataclass(frozen=True, slots=True, repr=False)
class OrderCohortFact:
    """One order per creation-date cohort, with outcome frozen at the evidence cutoff."""

    key: FactKey
    channel: Channel
    outcome: OrderOutcome

    def __post_init__(self) -> None:
        owned(self.key, Source.ORDERS)
        if not isinstance(self.channel, Channel) or not isinstance(self.outcome, OrderOutcome):
            raise AnalyticsError("Typed order outcome and channel are required.")


class ProductionState(StrEnum):
    OPEN = "OPEN"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True, slots=True, repr=False)
class ProductionDueFact:
    """One OP per planned due-date cohort; cancelled OPs are excluded from fulfillment."""

    key: FactKey
    state: ProductionState
    completed_on: date | None

    def __post_init__(self) -> None:
        owned(self.key, Source.PRODUCTION)
        if not isinstance(self.state, ProductionState):
            raise AnalyticsError("Typed production state required.")
        if (self.state is ProductionState.COMPLETED) != (self.completed_on is not None):
            raise AnalyticsError("Completion evidence and state must agree.")
        if self.completed_on is not None:
            day(self.completed_on)


@dataclass(frozen=True, slots=True, repr=False)
class ProductionYieldFact:
    """Final-good and scrap deltas in the same declared UOM, never repeated intermediate output."""

    key: FactKey
    uom: str
    good: Decimal
    scrap: Decimal

    def __post_init__(self) -> None:
        owned(self.key, Source.PRODUCTION)
        if not isinstance(self.uom, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,15}", self.uom):
            raise AnalyticsError("An explicit normalized UOM is required; no implicit conversion.")
        exact(self.good, scale=6, nonnegative=True)
        exact(self.scrap, scale=6, nonnegative=True)


@dataclass(frozen=True, slots=True, repr=False)
class OpenItemFact:
    """Outstanding amount at cutoff, already net of owner-confirmed settlements/voids."""

    key: FactKey
    due_on: date
    outstanding: Decimal

    def __post_init__(self) -> None:
        owned(self.key, Source.FINANCE)
        day(self.due_on)
        exact(self.outstanding, nonnegative=True)


@dataclass(frozen=True, slots=True, repr=False)
class BankPositionFact:
    key: FactKey
    balance: Decimal

    def __post_init__(self) -> None:
        owned(self.key, Source.FINANCE)
        exact(self.balance)


@dataclass(frozen=True, slots=True, repr=False)
class PayrollExpenseFact:
    """Closed monthly accrual, keyed on the first day of its competence, not payday."""

    key: FactKey
    gross_payroll: Decimal
    employer_charges: Decimal | None

    def __post_init__(self) -> None:
        owned(self.key, Source.PAYROLL)
        if self.key.on.day != 1:
            raise AnalyticsError("Payroll expense requires a monthly competence.")
        exact(self.gross_payroll, nonnegative=True)
        if self.employer_charges is not None:
            exact(self.employer_charges, nonnegative=True)


@dataclass(frozen=True, slots=True, repr=False)
class AttendanceFact:
    """Authorized monthly physical minutes, including overtime assigned to a time bank."""

    key: FactKey
    worked_minutes: int
    overtime_minutes: int

    def __post_init__(self) -> None:
        owned(self.key, Source.HR)
        if (
            self.key.on.day != 1
            or type(self.worked_minutes) is not int
            or type(self.overtime_minutes) is not int
            or not 0 <= self.overtime_minutes <= self.worked_minutes <= 1000000000
        ):
            raise AnalyticsError(
                "Consistent authorized monthly worked/overtime minutes are required."
            )
