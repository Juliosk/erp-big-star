"""Auditable business examples, missing sources, tenant/currency isolation and exactness."""

from dataclasses import FrozenInstanceError, replace
from datetime import UTC, date, datetime
from decimal import ROUND_DOWN, Inexact, localcontext
from decimal import Decimal as D
from uuid import uuid4

import pytest

from erp.modules.analytics.domain.engines import (
    CommercialKPIEngine,
    FinanceKPIEngine,
    ManufacturingKPIEngine,
    PeopleKPIEngine,
)
from erp.modules.analytics.domain.facts import Channel, OrderOutcome, ProductionState
from erp.modules.analytics.domain.metrics import KPI, Issue, Unit, compare
from erp.modules.analytics.domain.metrics import MetricCode as C
from erp.modules.analytics.domain.values import (
    AnalyticsError,
    FactSet,
    Period,
)
from tests.unit.modules.analytics.samples import (
    PERIOD,
    SCOPE,
    attendance,
    bank,
    due,
    exposure,
    key,
    order,
    output,
    payroll,
    revenue,
)


def test_commercial_contribution_is_weighted_and_orders_are_not_invoice_lines() -> None:
    a = revenue()
    b = revenue(key=key(), order_id=a.order_id)
    c = revenue(
        channel=Channel.SHOPEE,
        gross=D(200),
        discounts=D(0),
        returns=D(0),
        sales_taxes=D(0),
        variable_cost=D(50),
        channel_fees=D(10),
        outbound_freight=D(0),
    )
    report = CommercialKPIEngine().calculate(
        SCOPE,
        FactSet((a, b, c), True),
        FactSet(
            (
                order(outcome=OrderOutcome.CANCELLED),
                order(outcome=OrderOutcome.RETURNED),
                order(outcome=OrderOutcome.PARTIALLY_RETURNED),
                order(channel=Channel.SHOPEE),
            ),
            True,
        ),
    )
    assert report.get(C.NET_REVENUE).value == D("1600.0000")
    assert report.get(C.CONTRIBUTION).value == D("700.0000")
    assert report.get(C.CONTRIBUTION_MARGIN).value == D("43.750000")
    assert report.get(C.AVERAGE_TICKET).value == D("800.0000")
    assert report.get(C.CANCELLATION_RATE).value == D(25)
    assert report.get(C.RETURN_RATE).value == D(50)
    assert report.get(C.NET_REVENUE, (("channel", "B2B"),)).value == D(1400)
    assert report.get(C.AVERAGE_TICKET, (("channel", "B2B"),)).value == D(1400)
    assert len(report.metrics) == 36
    assert report.get(C.NET_REVENUE).status == "AVAILABLE"
    assert report.get(C.NET_REVENUE).area.value == "COMMERCIAL"
    assert report.get(C.NET_REVENUE).unit is Unit.MONEY
    assert report.get(C.CONTRIBUTION_MARGIN).unit is Unit.PERCENT
    with pytest.raises(AnalyticsError, match="absent"):
        report.get(C.CASH_POSITION)


def test_returns_are_period_deltas_and_refunds_are_explicit_signed_components() -> None:
    credit = revenue(
        gross=D(0),
        returns=D(100),
        discounts=D(0),
        sales_taxes=D(-10),
        variable_cost=D(-50),
        channel_fees=D(-5),
        outbound_freight=D(10),
    )
    result = CommercialKPIEngine().calculate(SCOPE, FactSet((credit,), True), FactSet((), True))
    assert result.get(C.NET_REVENUE).value == D(-90)
    assert result.get(C.CONTRIBUTION).value == D(-45)
    assert result.get(C.CONTRIBUTION_MARGIN).issues == (Issue.NEGATIVE_DENOMINATOR,)
    assert result.get(C.CONTRIBUTION_MARGIN).status == "UNDEFINED"
    assert result.get(C.AVERAGE_TICKET).value is None


@pytest.mark.parametrize(
    ("field", "issue"),
    [
        ("variable_cost", Issue.VARIABLE_COST_UNKNOWN),
        ("channel_fees", Issue.CHANNEL_FEES_UNKNOWN),
        ("outbound_freight", Issue.FREIGHT_UNKNOWN),
    ],
)
def test_unknown_cost_does_not_fabricate_profitable_margin(field: str, issue: Issue) -> None:
    result = CommercialKPIEngine().calculate(
        SCOPE, FactSet((revenue(**{field: None}),), True), FactSet((), True)
    )
    assert result.get(C.NET_REVENUE).value == D(700)
    assert result.get(C.CONTRIBUTION).value is None
    assert issue in result.get(C.CONTRIBUTION).issues


def test_incomplete_sources_are_not_zero_and_empty_complete_rates_are_undefined() -> None:
    incomplete = CommercialKPIEngine().calculate(SCOPE, FactSet((), False), FactSet((), False))
    complete = CommercialKPIEngine().calculate(SCOPE, FactSet((), True), FactSet((), True))
    assert incomplete.get(C.NET_REVENUE).status == "INCOMPLETE"
    assert incomplete.get(C.NET_REVENUE).value is None
    assert incomplete.get(C.CANCELLATION_RATE).issues == (Issue.ORDERS_INCOMPLETE,)
    assert complete.get(C.NET_REVENUE).value == 0
    assert complete.get(C.CONTRIBUTION_MARGIN).issues == (Issue.ZERO_DENOMINATOR,)
    assert complete.get(C.CANCELLATION_RATE).value is None


def test_manufacturing_uses_due_cohort_on_time_completion_and_one_uom() -> None:
    orders = (
        due(),
        due(completed_on=date(2026, 10, 11)),
        due(state=ProductionState.OPEN, completed_on=None),
        due(state=ProductionState.CANCELLED, completed_on=None),
    )
    report = ManufacturingKPIEngine().calculate(
        SCOPE,
        FactSet(orders, True),
        FactSet((output(), output(uom="KG", good=D(0), scrap=D(100))), True),
        uom="PC",
    )
    assert report.get(C.ORDER_FULFILLMENT_RATE).value == D("33.333333")
    assert report.get(C.SCRAP_RATE, (("uom", "PC"),)).value == D(10)
    empty = ManufacturingKPIEngine().calculate(
        SCOPE, FactSet((), True), FactSet((), True), uom="PC"
    )
    assert all(m.value is None for m in empty.metrics)
    partial = ManufacturingKPIEngine().calculate(
        SCOPE, FactSet(orders, False), FactSet((output(),), False), uom="PC"
    )
    assert all(m.issues == (Issue.PRODUCTION_INCOMPLETE,) for m in partial.metrics)
    with pytest.raises(AnalyticsError, match="UOM"):
        ManufacturingKPIEngine().calculate(SCOPE, FactSet((), True), FactSet((), True), uom="kg")
    with pytest.raises(AnalyticsError, match="cutoff"):
        ManufacturingKPIEngine().calculate(
            SCOPE,
            FactSet((due(completed_on=date(2026, 11, 2)),), True),
            FactSet((), True),
            uom="PC",
        )


def test_finance_positions_include_prior_overdue_and_do_not_double_subtract_payables() -> None:
    report = FinanceKPIEngine().calculate(
        SCOPE,
        FactSet((exposure(outstanding=D(75)),), True),
        FactSet((exposure(), exposure(due_on=PERIOD.end, outstanding=D(300))), True),
        FactSet((bank(), bank(balance=D(-50))), True),
    )
    assert report.get(C.PAYABLE_OPEN).value == 75
    assert report.get(C.RECEIVABLE_OPEN).value == 400
    assert report.get(C.OVERDUE_RECEIVABLE).value == 100
    assert report.get(C.DELINQUENCY_RATE).value == 25
    assert report.get(C.CASH_POSITION).value == 150
    assert report.get(C.DELINQUENCY_RATE).unit is Unit.PERCENT
    missing = FinanceKPIEngine().calculate(SCOPE, FactSet((), False), None, None)
    assert missing.get(C.RECEIVABLE_OPEN).issues == (Issue.RECEIVABLES_UNAVAILABLE,)
    assert missing.get(C.CASH_POSITION).issues == (Issue.BANK_POSITION_UNAVAILABLE,)
    assert missing.get(C.PAYABLE_OPEN).value is None
    partial = FinanceKPIEngine().calculate(
        SCOPE, FactSet((), True), FactSet((), False), FactSet((), False)
    )
    assert partial.get(C.DELINQUENCY_RATE).issues == (Issue.RECEIVABLES_INCOMPLETE,)
    assert partial.get(C.CASH_POSITION).issues == (Issue.BANK_POSITION_INCOMPLETE,)
    assert partial.get(C.PAYABLE_OPEN).value == 0
    empty = FinanceKPIEngine().calculate(
        SCOPE, FactSet((), True), FactSet((), True), FactSet((), True)
    )
    assert empty.get(C.DELINQUENCY_RATE).value is None
    assert empty.get(C.CASH_POSITION).value == 0


def test_payroll_burden_requires_actual_employer_charges_and_closed_whole_competences() -> None:
    net = KPI(SCOPE, C.NET_REVENUE, D(1000))
    engine = PeopleKPIEngine()
    report = engine.calculate(
        SCOPE, FactSet((payroll(),), True), FactSet((attendance(),), True), net_revenue=net
    )
    assert report.get(C.PAYROLL_COST).value == 120
    assert report.get(C.PAYROLL_REVENUE_RATIO).value == 12
    assert report.get(C.OVERTIME_RATE).value == 10
    missing = engine.calculate(
        SCOPE, FactSet((payroll(employer_charges=None),), True), FactSet((), False), net_revenue=net
    )
    assert missing.get(C.PAYROLL_COST).issues == (Issue.EMPLOYER_CHARGES_UNAVAILABLE,)
    assert missing.get(C.OVERTIME_RATE).issues == (Issue.ATTENDANCE_INCOMPLETE,)
    unknown = engine.calculate(
        SCOPE,
        FactSet((), False),
        FactSet((), True),
        net_revenue=KPI(SCOPE, C.NET_REVENUE, None, issues=(Issue.REVENUE_INCOMPLETE,)),
    )
    assert Issue.PAYROLL_INCOMPLETE in unknown.get(C.PAYROLL_REVENUE_RATIO).issues
    assert unknown.get(C.OVERTIME_RATE).value is None
    for metric in (
        KPI(SCOPE, C.PAYABLE_OPEN, D(1)),
        KPI(SCOPE, C.NET_REVENUE, D(1), (("channel", "B2B"),)),
        KPI(replace(SCOPE, company_id=uuid4()), C.NET_REVENUE, D(1)),
    ):
        with pytest.raises(AnalyticsError, match="overall"):
            engine.calculate(SCOPE, FactSet((), True), FactSet((), True), net_revenue=metric)
    with pytest.raises(AnalyticsError, match="calendar"):
        engine.calculate(
            replace(SCOPE, period=Period(date(2026, 10, 2), PERIOD.end)),
            FactSet((), True),
            FactSet((), True),
            net_revenue=net,
        )


def test_cutoffs_and_input_order_do_not_change_business_results_or_decimal_context() -> None:
    rows = (revenue(gross=D("100.0001")), revenue(gross=D("200.0002")))
    engine = CommercialKPIEngine()
    expected = engine.calculate(SCOPE, FactSet(rows, True), FactSet((), True))
    with localcontext() as caller:
        caller.prec = 2
        caller.rounding = ROUND_DOWN
        caller.traps[Inexact] = True
        result = engine.calculate(SCOPE, FactSet(tuple(reversed(rows)), True), FactSet((), True))
        assert result == expected
        assert caller.prec == 2
        assert caller.traps[Inexact]
    future = revenue(key=key(observed_at=datetime(2026, 11, 2, tzinfo=UTC)))
    outside = revenue(key=key(on=date(2026, 9, 1)))
    filtered = engine.calculate(SCOPE, FactSet((future, outside), True), FactSet((), True))
    assert filtered.get(C.NET_REVENUE).value == 0
    with pytest.raises(FrozenInstanceError):
        expected.metrics = ()  # type: ignore[misc]
    assert "100.0001" not in repr(rows[0])


def test_temporal_comparisons_distinguish_percentage_points_and_relative_change() -> None:
    before = replace(SCOPE, period=Period(date(2026, 9, 1), date(2026, 9, 30)))
    current = KPI(SCOPE, C.CONTRIBUTION_MARGIN, D(50))
    prior = KPI(before, C.CONTRIBUTION_MARGIN, D(25))
    comparison = compare(current, prior)
    assert comparison.absolute_change == 25
    assert comparison.absolute_unit is Unit.PERCENTAGE_POINTS
    assert comparison.relative_percent == 100
    negative = compare(KPI(SCOPE, C.NET_REVENUE, D(-50)), KPI(before, C.NET_REVENUE, D(-100)))
    assert negative.absolute_change == 50
    assert negative.relative_percent == 50
    assert negative.absolute_unit is Unit.MONEY
    zero = compare(current, replace(prior, value=D(0)))
    assert zero.absolute_change == 50
    assert zero.relative_percent is None
    assert zero.issues == (Issue.BASELINE_ZERO,)
    missing = replace(prior, value=None, issues=(Issue.VARIABLE_COST_UNKNOWN,))
    assert compare(current, missing).absolute_change is None
    assert (
        compare(
            replace(current, value=None, issues=(Issue.REVENUE_INCOMPLETE,)), prior
        ).relative_percent
        is None
    )
    day_current = replace(SCOPE, period=Period(date(2026, 10, 2), date(2026, 10, 10)))
    day_prior = replace(SCOPE, period=Period(date(2026, 9, 2), date(2026, 9, 10)))
    assert (
        compare(
            KPI(day_current, C.NET_REVENUE, D(2)), KPI(day_prior, C.NET_REVENUE, D(1))
        ).relative_percent
        == 100
    )
    for other in (
        replace(prior, scope=replace(before, company_id=uuid4())),
        replace(prior, code=C.NET_REVENUE),
        replace(prior, dimensions=(("channel", "B2B"),)),
        replace(prior, scope=replace(before, currency="USD")),
        replace(prior, scope=replace(before, timezone="UTC")),
        replace(prior, scope=SCOPE),
        replace(prior, scope=replace(before, as_of=datetime(2026, 12, 1, tzinfo=UTC))),
        replace(prior, scope=replace(before, period=Period(date(2026, 9, 2), date(2026, 9, 30)))),
    ):
        with pytest.raises(AnalyticsError):
            compare(current, other)
