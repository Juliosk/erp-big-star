"""Versioned metric semantics and explicit undefined/incomplete results."""

from dataclasses import dataclass
from decimal import Decimal, localcontext
from enum import StrEnum

from erp.modules.analytics.domain.values import ARITHMETIC, AnalyticsError, AnalyticsScope


class Area(StrEnum):
    COMMERCIAL = "COMMERCIAL"
    MANUFACTURING = "MANUFACTURING"
    FINANCE = "FINANCE"
    PEOPLE = "PEOPLE"


class Unit(StrEnum):
    MONEY = "MONEY"
    PERCENT = "PERCENT"
    PERCENTAGE_POINTS = "PERCENTAGE_POINTS"


class MetricCode(StrEnum):
    NET_REVENUE = "net_revenue"
    CONTRIBUTION = "contribution"
    CONTRIBUTION_MARGIN = "contribution_margin"
    AVERAGE_TICKET = "average_ticket"
    CANCELLATION_RATE = "cancellation_rate"
    RETURN_RATE = "return_rate"
    ORDER_FULFILLMENT_RATE = "order_fulfillment_rate"
    SCRAP_RATE = "scrap_rate"
    PAYABLE_OPEN = "payable_open"
    RECEIVABLE_OPEN = "receivable_open"
    OVERDUE_RECEIVABLE = "overdue_receivable"
    DELINQUENCY_RATE = "delinquency_rate"
    CASH_POSITION = "cash_position"
    PAYROLL_COST = "payroll_cost"
    PAYROLL_REVENUE_RATIO = "payroll_revenue_ratio"
    OVERTIME_RATE = "overtime_rate"


SPECS = {
    MetricCode.NET_REVENUE: (Area.COMMERCIAL, Unit.MONEY),
    MetricCode.CONTRIBUTION: (Area.COMMERCIAL, Unit.MONEY),
    MetricCode.CONTRIBUTION_MARGIN: (Area.COMMERCIAL, Unit.PERCENT),
    MetricCode.AVERAGE_TICKET: (Area.COMMERCIAL, Unit.MONEY),
    MetricCode.CANCELLATION_RATE: (Area.COMMERCIAL, Unit.PERCENT),
    MetricCode.RETURN_RATE: (Area.COMMERCIAL, Unit.PERCENT),
    MetricCode.ORDER_FULFILLMENT_RATE: (Area.MANUFACTURING, Unit.PERCENT),
    MetricCode.SCRAP_RATE: (Area.MANUFACTURING, Unit.PERCENT),
    MetricCode.PAYABLE_OPEN: (Area.FINANCE, Unit.MONEY),
    MetricCode.RECEIVABLE_OPEN: (Area.FINANCE, Unit.MONEY),
    MetricCode.OVERDUE_RECEIVABLE: (Area.FINANCE, Unit.MONEY),
    MetricCode.DELINQUENCY_RATE: (Area.FINANCE, Unit.PERCENT),
    MetricCode.CASH_POSITION: (Area.FINANCE, Unit.MONEY),
    MetricCode.PAYROLL_COST: (Area.PEOPLE, Unit.MONEY),
    MetricCode.PAYROLL_REVENUE_RATIO: (Area.PEOPLE, Unit.PERCENT),
    MetricCode.OVERTIME_RATE: (Area.PEOPLE, Unit.PERCENT),
}


class Issue(StrEnum):
    REVENUE_INCOMPLETE = "REVENUE_INCOMPLETE"
    ORDERS_INCOMPLETE = "ORDERS_INCOMPLETE"
    VARIABLE_COST_UNKNOWN = "VARIABLE_COST_UNKNOWN"
    CHANNEL_FEES_UNKNOWN = "CHANNEL_FEES_UNKNOWN"
    FREIGHT_UNKNOWN = "FREIGHT_UNKNOWN"
    PRODUCTION_INCOMPLETE = "PRODUCTION_INCOMPLETE"
    PAYABLES_INCOMPLETE = "PAYABLES_INCOMPLETE"
    RECEIVABLES_UNAVAILABLE = "RECEIVABLES_UNAVAILABLE"
    RECEIVABLES_INCOMPLETE = "RECEIVABLES_INCOMPLETE"
    BANK_POSITION_UNAVAILABLE = "BANK_POSITION_UNAVAILABLE"
    BANK_POSITION_INCOMPLETE = "BANK_POSITION_INCOMPLETE"
    PAYROLL_INCOMPLETE = "PAYROLL_INCOMPLETE"
    EMPLOYER_CHARGES_UNAVAILABLE = "EMPLOYER_CHARGES_UNAVAILABLE"
    ATTENDANCE_INCOMPLETE = "ATTENDANCE_INCOMPLETE"
    ZERO_DENOMINATOR = "ZERO_DENOMINATOR"
    NEGATIVE_DENOMINATOR = "NEGATIVE_DENOMINATOR"
    BASELINE_ZERO = "BASELINE_ZERO"


type Dimensions = tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True, repr=False)
class KPI:
    scope: AnalyticsScope
    code: MetricCode
    value: Decimal | None
    dimensions: Dimensions = ()
    issues: tuple[Issue, ...] = ()
    definition_version: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.scope, AnalyticsScope) or not isinstance(self.code, MetricCode):
            raise AnalyticsError("Typed metric identity and scope are required.")
        if type(self.definition_version) is not int or self.definition_version != 1:
            raise AnalyticsError("Unsupported semantic definition version.")
        if (
            not isinstance(self.issues, tuple)
            or any(not isinstance(i, Issue) for i in self.issues)
            or len(set(self.issues)) != len(self.issues)
            or (self.value is None) != bool(self.issues)
        ):
            raise AnalyticsError("Unavailable values require explicit, unique typed issues.")
        if self.value is not None and (
            not isinstance(self.value, Decimal)
            or not self.value.is_finite()
            or self.value.copy_abs() > Decimal("1E32")
            or int(self.value.as_tuple().exponent) < (-4 if self.unit is Unit.MONEY else -6)
        ):
            raise AnalyticsError("Metric values must be exact finite Decimal.")
        if not isinstance(self.dimensions, tuple) or any(
            not isinstance(d, tuple)
            or len(d) != 2
            or any(not isinstance(v, str) or not v or len(v) > 64 for v in d)
            for d in self.dimensions
        ):
            raise AnalyticsError("Dimensions must be immutable named pairs.")
        if len({name for name, _ in self.dimensions}) != len(self.dimensions):
            raise AnalyticsError("Duplicate analytical dimensions.")
        object.__setattr__(self, "dimensions", tuple(sorted(self.dimensions)))

    @property
    def unit(self) -> Unit:
        return SPECS[self.code][1]

    @property
    def area(self) -> Area:
        return SPECS[self.code][0]

    @property
    def status(self) -> str:
        if self.value is not None:
            return "AVAILABLE"
        if any(i in {Issue.ZERO_DENOMINATOR, Issue.NEGATIVE_DENOMINATOR} for i in self.issues):
            return "UNDEFINED"
        return "INCOMPLETE"


@dataclass(frozen=True, slots=True, repr=False)
class KPIReport:
    scope: AnalyticsScope
    metrics: tuple[KPI, ...]

    def __post_init__(self) -> None:
        if (
            not isinstance(self.scope, AnalyticsScope)
            or not isinstance(self.metrics, tuple)
            or not self.metrics
            or any(not isinstance(m, KPI) or m.scope != self.scope for m in self.metrics)
        ):
            raise AnalyticsError("Immutable metrics must share exactly one scope and cutoff.")
        if len({(m.code, m.dimensions) for m in self.metrics}) != len(self.metrics):
            raise AnalyticsError("Duplicate semantic metric and dimension key.")

    def get(self, code: MetricCode, dimensions: Dimensions = ()) -> KPI:
        for metric in self.metrics:
            if metric.code == code and metric.dimensions == dimensions:
                return metric
        raise AnalyticsError("Requested metric/dimensions are absent from this report.")


def measure(
    scope: AnalyticsScope,
    code: MetricCode,
    value: Decimal,
    issues: tuple[Issue, ...] = (),
    dimensions: Dimensions = (),
) -> KPI:
    unique = tuple(sorted(set(issues), key=lambda i: i.value))
    with localcontext(ARITHMETIC):
        rounded = value.quantize(
            Decimal("0.0001") if SPECS[code][1] is Unit.MONEY else Decimal("0.000001")
        )
    return KPI(scope, code, None if unique else rounded, dimensions, unique)


def ratio(
    scope: AnalyticsScope,
    code: MetricCode,
    numerator: Decimal,
    denominator: Decimal,
    issues: tuple[Issue, ...] = (),
    dimensions: Dimensions = (),
) -> KPI:
    if issues:
        return measure(scope, code, Decimal(0), issues, dimensions)
    if denominator <= 0:
        reason = Issue.ZERO_DENOMINATOR if denominator == 0 else Issue.NEGATIVE_DENOMINATOR
        return measure(scope, code, Decimal(0), (reason,), dimensions)
    with localcontext(ARITHMETIC):
        factor = Decimal(100) if SPECS[code][1] is Unit.PERCENT else Decimal(1)
        return measure(scope, code, numerator / denominator * factor, (), dimensions)


@dataclass(frozen=True, slots=True, repr=False)
class TemporalComparison:
    absolute_change: Decimal | None
    absolute_unit: Unit
    relative_percent: Decimal | None
    issues: tuple[Issue, ...]


def compare(current: KPI, previous: KPI) -> TemporalComparison:
    a, b = current.scope, previous.scope
    if (
        a.company_id != b.company_id
        or a.currency != b.currency
        or a.timezone != b.timezone
        or current.code != previous.code
        or current.dimensions != previous.dimensions
        or current.definition_version != previous.definition_version
    ):
        raise AnalyticsError("Temporal comparison requires matching scope, metric and dimensions.")
    if (
        b.period.end >= a.period.start
        or b.as_of > a.as_of
        or not (
            a.period.days == b.period.days
            or (
                a.period.calendar_months is not None
                and a.period.calendar_months == b.period.calendar_months
            )
        )
    ):
        raise AnalyticsError(
            "Comparison requires ordered, disjoint, like-for-like business periods."
        )
    unit = Unit.PERCENTAGE_POINTS if current.unit is Unit.PERCENT else Unit.MONEY
    if current.value is None or previous.value is None:
        return TemporalComparison(
            None,
            unit,
            None,
            tuple(sorted(set(current.issues + previous.issues), key=lambda i: i.value)),
        )
    with localcontext(ARITHMETIC):
        delta = current.value - previous.value
        if previous.value == 0:
            return TemporalComparison(delta, unit, None, (Issue.BASELINE_ZERO,))
        relative = (delta / previous.value.copy_abs() * 100).quantize(Decimal("0.000001"))
        return TemporalComparison(delta, unit, relative, ())
