"""M21 HTTP/composition failure isolation and pure query guards."""

import asyncio
from dataclasses import replace
from typing import NoReturn
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from erp.apps.api.analytics_composition import compose_analytics
from erp.apps.api.app import create_app
from erp.modules.admin.contracts import SecurityContext
from erp.modules.analytics.application.aggregation import aggregate
from erp.modules.analytics.application.ingestion import RefreshSpec
from erp.modules.analytics.application.queries import AnalyticsQueryService, select_metrics
from erp.modules.analytics.domain.facts import Channel
from erp.modules.analytics.domain.metrics import KPIReport, MetricCode
from erp.modules.analytics.domain.values import AnalyticsError, AnalyticsScope
from erp.platform.config import Settings, get_settings
from erp.platform.database import Database
from tests.analytics_helpers import InertOperationalDatabase, Resolver, normalized
from tests.unit.modules.analytics.samples import SCOPE


def test_disabled_or_invalid_bi_configuration_does_not_block_operational_app(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    operational = Database(get_settings())
    try:
        monkeypatch.setenv("ANALYTICS_ENABLED", "false")
        assert compose_analytics(operational) == (None, None)
        monkeypatch.setenv("ANALYTICS_ENABLED", "true")
        for name in ("DB", "USER", "PASSWORD"):
            monkeypatch.delenv("ANALYTICS_POSTGRES_" + name, raising=False)
        assert compose_analytics(operational) == (None, None)
        app = create_app(
            Settings.model_validate({"environment": "test"}),
            database=InertOperationalDatabase(),
            security_context_resolver=Resolver(),
        )
        with TestClient(app) as client:
            assert client.get("/health/live").status_code == 200
            response = client.get(
                "/api/v1/analytics/metrics?company_id="
                + str(uuid4())
                + "&start=2026-10-01&end=2026-10-31",
                headers={"Authorization": "Bearer bi-admin"},
            )
            assert response.status_code == 503
            assert response.headers["cache-control"] == "no-store"
        assert not Settings.model_validate({"environment": "test"}).dev_auth_enabled
    finally:
        asyncio.run(operational.dispose())


def test_query_guards_and_refresh_configuration_require_typed_metadata() -> None:
    for unit in ("", "kg", "<script>"):
        with pytest.raises(AnalyticsError):
            RefreshSpec(SCOPE.company_id, SCOPE.period, uom=unit)
    assert (
        RefreshSpec(SCOPE.company_id, SCOPE.period).id
        == RefreshSpec(SCOPE.company_id, SCOPE.period).id
    )
    from erp.modules.admin.contracts import CompanyAccessService
    from erp.modules.analytics.application.permissions import AnalyticsAuthorization
    from tests.unit.modules.analytics.test_permissions import context
    from tests.unit.modules.payroll.test_permissions import COMPANY, Directory

    def never(company_id: UUID) -> NoReturn:
        raise AssertionError("Invalid requests must not access persistence.")

    service = AnalyticsQueryService(
        never, AnalyticsAuthorization(CompanyAccessService(Directory()))
    )
    scope = replace(SCOPE, company_id=COMPANY.id)
    for codes in ((), (MetricCode.NET_REVENUE, MetricCode.NET_REVENUE)):
        with pytest.raises(AnalyticsError):
            asyncio.run(service.require(context(), scope, codes))
    with pytest.raises(AnalyticsError):
        asyncio.run(service.require(context(), scope, (MetricCode.CASH_POSITION,), Channel.SHOPEE))
    with pytest.raises(AnalyticsError):
        asyncio.run(service.snapshots(context(), scope, codes=(MetricCode.NET_REVENUE,), limit=0))
    with pytest.raises(AnalyticsError):
        select_metrics(
            aggregate(normalized(), scope, uom="PC"), (MetricCode.CASH_POSITION,), Channel.SHOPEE
        )


@pytest.mark.parametrize(
    ("failure", "status"),
    [
        (OSError("private-value"), 503),
        (SQLAlchemyError("private-value"), 503),
        (RuntimeError("private-value"), 500),
    ],
)
def test_api_masks_failures_and_preserves_error_contract_no_store(
    failure: Exception, status: int
) -> None:
    class FailedQuery(AnalyticsQueryService):
        async def metrics(
            self,
            context: SecurityContext,
            scope: AnalyticsScope,
            *,
            codes: tuple[MetricCode, ...],
            channel: Channel | None = None,
            uom: str = "PC",
        ) -> tuple[UUID, KPIReport]:
            raise failure

    app = create_app(
        Settings.model_validate({"environment": "test"}),
        database=InertOperationalDatabase(),
        security_context_resolver=Resolver(),
        analytics_queries=object.__new__(FailedQuery),
    )
    with TestClient(app) as client:
        result = client.get(
            "/api/v1/analytics/metrics?company_id="
            + str(SCOPE.company_id)
            + "&start=2026-10-01&end=2026-10-31",
            headers={"Authorization": "Bearer bi-admin"},
        )
        assert result.status_code == status
        assert result.headers["cache-control"] == "no-store"
        assert "private-value" not in result.text
        assert "error" in result.json()
