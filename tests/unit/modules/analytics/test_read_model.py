"""Read-model semantics, exact codec, explicit gaps and separate database configuration."""

from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from pydantic import SecretStr, ValidationError

from erp.modules.analytics.application.aggregation import aggregate, filter_channel
from erp.modules.analytics.application.read_models import AnalyticalProjection
from erp.modules.analytics.domain.facts import Channel
from erp.modules.analytics.domain.metrics import Issue, MetricCode
from erp.modules.analytics.domain.values import AnalyticsError, FactSet, Period
from erp.modules.analytics.infrastructure.codec import _encode, digest, pack, unpack
from erp.modules.analytics.infrastructure.database import AnalyticsDatabaseSettings
from erp.platform.config import Settings
from tests.unit.modules.analytics.evidence_samples import evidence
from tests.unit.modules.analytics.samples import PERIOD, SCOPE, exposure, key, revenue


def test_all_sixteen_definitions_round_trip_exactly_with_explicit_m13_gap() -> None:
    source = evidence()
    payload, checksum = pack(source)
    assert unpack(payload, checksum, type(source)) == source
    report = aggregate(source, SCOPE, uom="PC")
    assert {m.code for m in report.metrics} == set(MetricCode)
    assert report.get(MetricCode.NET_REVENUE).value == Decimal("700.0000")
    assert report.get(MetricCode.CONTRIBUTION).value == Decimal("280.0000")
    assert report.get(MetricCode.CONTRIBUTION_MARGIN).value == Decimal("40.000000")
    assert report.get(MetricCode.SCRAP_RATE, (("uom", "PC"),)).value == Decimal("10.000000")
    assert report.get(MetricCode.RECEIVABLE_OPEN).issues == (Issue.RECEIVABLES_UNAVAILABLE,)
    assert report.get(MetricCode.PAYROLL_COST).value == Decimal("120.0000")
    assert report.get(MetricCode.OVERTIME_RATE).value == Decimal("10.000000")
    projection = AnalyticalProjection(uuid4(), source.id, 1, "PC", report)
    encoded, hashed = pack(projection)
    assert unpack(encoded, hashed, AnalyticalProjection) == projection
    assert "700.0000" in str(encoded)


def test_channel_filter_does_not_allocate_company_payroll_cash_or_production() -> None:
    source = evidence()
    source = replace(
        source, revenue=FactSet((revenue(gross=Decimal("123.4567"), channel=Channel.SHOPEE),), True)
    )
    report = aggregate(source, SCOPE, uom="KG")
    assert filter_channel(report, None) is report
    subset = filter_channel(report, Channel.SHOPEE)
    assert len(subset.metrics) == 6
    assert all(m.dimensions == (("channel", "SHOPEE"),) for m in subset.metrics)
    assert subset.get(MetricCode.NET_REVENUE, (("channel", "SHOPEE"),)).value == Decimal(
        "-176.5433"
    )
    with pytest.raises(AnalyticsError):
        filter_channel(report, "SHOPEE")  # type: ignore[arg-type]


def test_partial_period_never_reconstructs_stock_or_prorates_monthly_payroll() -> None:
    source = evidence()
    scope = replace(SCOPE, period=Period(date(2026, 10, 10), date(2026, 10, 20)))
    report = aggregate(source, scope, uom="PC")
    assert report.get(MetricCode.NET_REVENUE).value == Decimal("700.0000")
    assert report.get(MetricCode.PAYABLE_OPEN).issues == (Issue.PAYABLES_INCOMPLETE,)
    assert report.get(MetricCode.CASH_POSITION).issues == (Issue.BANK_POSITION_UNAVAILABLE,)
    assert report.get(MetricCode.PAYROLL_COST).issues == (Issue.PAYROLL_INCOMPLETE,)
    assert report.get(MetricCode.OVERTIME_RATE).issues == (Issue.ATTENDANCE_INCOMPLETE,)
    # A payable due before the window remains outstanding at the exact stock date.
    assert aggregate(source, SCOPE, uom="PC").get(MetricCode.PAYABLE_OPEN).value == Decimal(100)


@pytest.mark.parametrize(
    "change",
    [
        {"company_id": uuid4()},
        {"currency": "USD"},
        {"timezone": "UTC"},
        {"as_of": SCOPE.as_of + timedelta(seconds=1)},
        {"period": Period(date(2026, 9, 1), PERIOD.end)},
    ],
)
def test_query_cannot_exceed_coverage_or_mix_cutoffs(change: dict[str, Any]) -> None:
    with pytest.raises(AnalyticsError, match="coverage"):
        aggregate(evidence(), replace(SCOPE, **change), uom="PC")


def test_evidence_rejects_foreign_unobserved_and_outside_window_facts() -> None:
    for fact in (
        revenue(key=key(company_id=uuid4())),
        revenue(key=key(observed_at=SCOPE.as_of + timedelta(seconds=1))),
        revenue(key=key(on=date(2026, 9, 30))),
    ):
        with pytest.raises(AnalyticsError):
            replace(evidence(), revenue=FactSet((fact,), True))
    with pytest.raises(AnalyticsError):
        replace(
            evidence(),
            payables=FactSet((replace(exposure(), key=key(on=date(2026, 10, 1))),), True),
        )


@pytest.mark.parametrize("version", [0, -1, True, 2147483648])
def test_invalid_projection_version(version: int) -> None:
    source = evidence()
    with pytest.raises(AnalyticsError):
        AnalyticalProjection(uuid4(), source.id, version, "PC", aggregate(source, SCOPE, uom="PC"))


def test_codec_rejects_tampering_unknown_types_versions_and_floating_values() -> None:
    source = evidence()
    payload, checksum = pack(source)
    with pytest.raises(AnalyticsError):
        unpack(payload, "0" * 64, type(source))
    for changed in (
        {"schema_version": 2, "data": payload["data"]},
        {"schema_version": 1, "data": {"type": "__import__", "value": "os"}},
        {"schema_version": 1, "data": 1.5},
        {"schema_version": 1, "data": {"type": "Decimal", "value": "broken"}},
        {"schema_version": 1, "data": {"type": "AnalyticalEvidence", "fields": {}}},
    ):
        with pytest.raises(AnalyticsError):
            unpack(changed, digest(changed), type(source))
    with pytest.raises(AnalyticsError):
        unpack(payload, checksum, AnalyticalProjection)
    with pytest.raises(AnalyticsError):
        _encode(1.1)
    with pytest.raises(AnalyticsError):
        digest({"oversize": "x" * (16 * 1024 * 1024)})


def test_analytical_credentials_are_explicit_and_cannot_select_operational_db(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    primary = Settings.model_validate({"environment": "test", "postgres_db": "operator"})
    args = {"db": "erp_analytics", "user": "bi_runtime", "password": SecretStr("synthetic")}
    config = AnalyticsDatabaseSettings(**args)  # type: ignore[arg-type]
    url = config.url(primary)
    assert url.database == "erp_analytics"
    assert url.username == "bi_runtime"
    assert "synthetic" not in repr(config)
    assert "synthetic" not in str(url)
    for name in ("operator", "postgres", "template0", "template1"):
        with pytest.raises(ValueError, match="distinct"):
            config.model_copy(update={"db": name}).url(primary)
    with pytest.raises(ValueError, match="password"):
        config.model_copy(update={"password": SecretStr("")}).url(primary)
    for field in ("DB", "USER", "PASSWORD"):
        monkeypatch.delenv("ANALYTICS_POSTGRES_" + field, raising=False)
    with pytest.raises(ValidationError):
        AnalyticsDatabaseSettings.model_validate({})
    monkeypatch.setenv("ANALYTICS_POSTGRES_DB", "erp_analytics")
    monkeypatch.setenv("ANALYTICS_POSTGRES_USER", "bi_runtime")
    monkeypatch.setenv("ANALYTICS_POSTGRES_PASSWORD", "synthetic")
    assert AnalyticsDatabaseSettings.model_validate({}).db == "erp_analytics"


@pytest.mark.parametrize(
    "field", ["scope", "revenue", "payables", "payroll", "bank", "receivables"]
)
def test_evidence_requires_typed_sources_and_scope(field: str) -> None:
    changes: dict[str, Any] = {field: object()}
    with pytest.raises(AnalyticsError):
        replace(evidence(), **changes)


@pytest.mark.parametrize("uom", ["", "kg", None])
def test_projection_requires_a_normalized_unit(uom: str | None) -> None:
    source = evidence()
    with pytest.raises(AnalyticsError):
        AnalyticalProjection(uuid4(), source.id, 1, uom, aggregate(source, SCOPE, uom="PC"))  # type: ignore[arg-type]
