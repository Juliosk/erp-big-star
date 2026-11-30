"""Invalid evidence cannot cross company, currency, cutoff or immutable semantic boundaries."""

from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal as D
from typing import Any
from uuid import UUID, uuid4

import pytest

from erp.modules.analytics.domain.facts import BankPositionFact, RevenueEntry
from erp.modules.analytics.domain.metrics import KPI, Issue, KPIReport
from erp.modules.analytics.domain.metrics import MetricCode as C
from erp.modules.analytics.domain.values import (
    AnalyticsCurrencyError,
    AnalyticsError,
    AnalyticsScopeError,
    DuplicateFactError,
    FactSet,
    Period,
    Source,
    day,
    exact,
    identity,
    instant,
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


@pytest.mark.parametrize(
    "value",
    [
        None,
        1,
        True,
        "1",
        D("NaN"),
        D("sNaN"),
        D("Infinity"),
        D("-Infinity"),
        D("1E30"),
        D("0.00001"),
    ],
)
def test_financial_inputs_reject_float_nonfinite_and_unsupported_precision(value: Any) -> None:
    with pytest.raises(AnalyticsError, match="Decimal"):
        exact(value)


def test_dates_identities_periods_and_local_cutoff_are_explicit() -> None:
    for value in (None, UUID(int=0), "opaque-id"):
        with pytest.raises(AnalyticsError, match="identity"):
            identity(value)  # type: ignore[arg-type]
    with pytest.raises(AnalyticsError, match="business date"):
        day(datetime(2026, 10, 1, tzinfo=UTC))
    for invalid_instant in (
        date(2026, 10, 1),
        datetime(2026, 10, 1, tzinfo=UTC).replace(tzinfo=None),
        "now",
    ):
        with pytest.raises(AnalyticsError, match="aware"):
            instant(invalid_instant)  # type: ignore[arg-type]
    with pytest.raises(AnalyticsError, match="reversed"):
        Period(PERIOD.end, PERIOD.start)
    assert PERIOD.days == 31
    assert PERIOD.calendar_months == 1
    assert Period(date(2026, 10, 2), PERIOD.end).calendar_months is None
    for changes in (
        {"period": None},
        {"timezone": "Unknown/Zone"},
        {"timezone": None},
        {"currency": "brl"},
        {"currency": None},
        {"as_of": datetime(2026, 10, 31, 1, tzinfo=UTC)},
    ):
        with pytest.raises(AnalyticsError):
            replace(SCOPE, **changes)
    # UTC midnight is still the previous business day in Sao Paulo.
    assert replace(SCOPE, as_of=datetime(2026, 11, 1, 1, tzinfo=UTC)).as_of_on == PERIOD.end


@pytest.mark.parametrize("changes", [{"source": "fiscal"}, {"currency": "brl"}, {"currency": None}])
def test_fact_identity_has_canonical_owner_and_currency(changes: dict[str, Any]) -> None:
    with pytest.raises(AnalyticsError):
        key(**changes)


@pytest.mark.parametrize(
    ("factory", "changes"),
    [
        (revenue, {"key": None}),
        (revenue, {"key": key(Source.ORDERS)}),
        (revenue, {"order_id": UUID(int=0)}),
        (revenue, {"channel": "B2B"}),
        (revenue, {"gross": D(-1)}),
        (revenue, {"returns": D(-1)}),
        (revenue, {"variable_cost": D("NaN")}),
        (order, {"channel": "B2B"}),
        (order, {"outcome": "OPEN"}),
        (due, {"state": "COMPLETED"}),
        (due, {"completed_on": None}),
        (due, {"completed_on": "2026-10-01"}),
        (output, {"uom": "kg"}),
        (output, {"uom": None}),
        (output, {"good": D(-1)}),
        (output, {"scrap": D("0.0000001")}),
        (exposure, {"outstanding": D(-1)}),
        (bank, {"balance": 1.2}),
        (payroll, {"key": key(Source.PAYROLL, on=date(2026, 10, 2))}),
        (payroll, {"employer_charges": D(-1)}),
        (attendance, {"key": key(Source.HR, on=date(2026, 10, 2))}),
        (attendance, {"worked_minutes": True}),
        (attendance, {"overtime_minutes": True}),
        (attendance, {"worked_minutes": -1}),
        (attendance, {"overtime_minutes": 1001}),
    ],
)
def test_owner_contracts_reject_inconsistent_semantic_evidence(
    factory: Any, changes: dict[str, Any]
) -> None:
    with pytest.raises(AnalyticsError):
        factory(**changes)


def test_fact_sets_enforce_completeness_uniqueness_and_scope_before_filtering() -> None:
    row = revenue()
    for facts, complete in (
        ([row], True),
        ((row,) * 100001, True),
        ((row,), 1),
        ((object(),), True),
    ):
        with pytest.raises(AnalyticsError, match="immutable"):
            FactSet(facts, complete)  # type: ignore[arg-type,type-var]
    with pytest.raises(DuplicateFactError):
        FactSet((row, row), True)
    values = FactSet((row,), True)
    with pytest.raises(AnalyticsError, match="Typed"):
        values.select(None, RevenueEntry)  # type: ignore[arg-type]
    with pytest.raises(AnalyticsError, match="homogeneous"):
        values.select(SCOPE, BankPositionFact)  # type: ignore[arg-type]
    with pytest.raises(AnalyticsScopeError):
        FactSet((revenue(key=key(company_id=uuid4(), on=date(2026, 9, 1))),), True).select(
            SCOPE, RevenueEntry
        )
    with pytest.raises(AnalyticsCurrencyError):
        FactSet((revenue(key=key(currency="USD")),), True).select(SCOPE, RevenueEntry)
    for position in (
        bank(key=key(Source.FINANCE, on=date(2026, 9, 30))),
        bank(key=key(Source.FINANCE, on=PERIOD.end, observed_at=datetime(2026, 11, 2, tzinfo=UTC))),
    ):
        with pytest.raises(AnalyticsError, match="cutoff"):
            FactSet((position,), True).select(SCOPE, BankPositionFact, position=True)


@pytest.mark.parametrize(
    "changes",
    [
        {"scope": None},
        {"code": "net_revenue"},
        {"definition_version": True},
        {"definition_version": 2},
        {"issues": []},
        {"issues": ("UNKNOWN",)},
        {"issues": (Issue.REVENUE_INCOMPLETE,) * 2},
        {"value": None},
        {"issues": (Issue.REVENUE_INCOMPLETE,)},
        {"value": 1.2},
        {"value": D("NaN")},
        {"value": D("1E33")},
        {"value": D("0.00001")},
        {"dimensions": []},
        {"dimensions": ("invalid",)},
        {"dimensions": (("x",),)},
        {"dimensions": (("x", 1),)},
        {"dimensions": (("", "value"),)},
        {"dimensions": (("x", "a" * 65),)},
        {"dimensions": (("x", "a"), ("x", "b"))},
    ],
)
def test_metric_cannot_suppress_issues_or_mutate_semantic_identity(changes: dict[str, Any]) -> None:
    with pytest.raises(AnalyticsError):
        KPI(**{"scope": SCOPE, "code": C.NET_REVENUE, "value": D(1), **changes})


def test_report_requires_one_scope_and_unique_metric_dimensions() -> None:
    metric = KPI(SCOPE, C.NET_REVENUE, D(1))
    for scope, metrics in (
        (None, (metric,)),
        (SCOPE, []),
        (SCOPE, ()),
        (SCOPE, (None,)),
        (SCOPE, (replace(metric, scope=replace(SCOPE, company_id=uuid4())),)),
        (SCOPE, (metric, metric)),
    ):
        with pytest.raises(AnalyticsError):
            KPIReport(scope, metrics)  # type: ignore[arg-type]
