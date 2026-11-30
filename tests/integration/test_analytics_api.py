"""M21 REST contract on real analytical PostgreSQL: MFA, scope, ETag and no-store."""

import asyncio
from urllib.parse import urlencode
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from erp.modules.analytics.domain.metrics import MetricCode
from erp.modules.analytics.infrastructure.database import AnalyticsDatabaseSettings
from tests.analytics_database import analytical_database
from tests.analytics_helpers import application, seed
from tests.unit.modules.analytics.samples import SCOPE
from tests.unit.modules.payroll.test_permissions import COMPANY

pytestmark = pytest.mark.integration


def params(**extra: object) -> str:
    return urlencode(
        {
            "company_id": str(COMPANY.id),
            "start": str(SCOPE.period.start),
            "end": str(SCOPE.period.end),
            **extra,
        }
    )


def test_analytics_api_exact_kpis_catalog_history_etag_and_channel_filter() -> None:
    with asyncio.Runner() as runner:
        cm = analytical_database()
        fixture = runner.run(cm.__aenter__())
        try:
            source, saved = runner.run(seed(fixture.database))
            settings = fixture.configuration.attributes["analytics_settings"]
            assert isinstance(settings, AnalyticsDatabaseSettings)
            with TestClient(application(settings)) as client:
                headers = {"Authorization": "Bearer bi-admin"}
                response = client.get("/api/v1/analytics/metrics?" + params(), headers=headers)
                assert response.status_code == 200, response.text
                assert response.headers["cache-control"] == "no-store"
                body = response.json()
                assert body["company_id"] == str(COMPANY.id)
                assert body["evidence_id"] == str(source.id)
                assert {m["code"] for m in body["metrics"]} == {c.value for c in MetricCode}
                net = next(m for m in body["metrics"] if m["code"] == "net_revenue")
                assert net["value"] == "700.0000"
                receivable = next(m for m in body["metrics"] if m["code"] == "receivable_open")
                assert receivable["value"] is None
                assert receivable["issues"] == ["RECEIVABLES_UNAVAILABLE"]
                etag = response.headers["etag"]
                unchanged = client.get(
                    "/api/v1/analytics/metrics?" + params(),
                    headers={**headers, "If-None-Match": etag},
                )
                assert unchanged.status_code == 304
                assert unchanged.content == b""
                denied = client.get(
                    "/api/v1/analytics/metrics?" + params(),
                    headers={"Authorization": "Bearer bi-denied", "If-None-Match": etag},
                )
                assert denied.status_code == 403
                assert denied.headers["cache-control"] == "no-store"
                channel = client.get(
                    "/api/v1/analytics/cockpit?" + params(metric="net_revenue", channel="SHOPEE"),
                    headers=headers,
                )
                assert channel.status_code == 200
                assert channel.json()["metrics"][0]["value"] == "0.0000"
                assert channel.headers["etag"] != etag
                catalog = client.get("/api/v1/analytics/catalog?" + params(), headers=headers)
                assert len(catalog.json()["items"]) == 16
                listed = client.get("/api/v1/analytics/snapshots?" + params(), headers=headers)
                assert listed.json()["items"][0]["id"] == str(saved.id)
                assert (
                    client.get(
                        "/api/v1/analytics/snapshots?" + params(page=2, page_size=1),
                        headers=headers,
                    ).json()["items"]
                    == []
                )
                detail = client.get(
                    f"/api/v1/analytics/snapshots/{saved.id}?" + params(version=1), headers=headers
                )
                assert detail.status_code == 200
                assert detail.json()["version"] == 1
                assert (
                    client.get(
                        f"/api/v1/analytics/snapshots/{saved.id}?" + params(version=2),
                        headers=headers,
                    ).status_code
                    == 404
                )
                assert (
                    client.get(
                        f"/api/v1/analytics/snapshots/{uuid4()}?" + params(), headers=headers
                    ).status_code
                    == 404
                )
                assert (
                    client.get(
                        "/api/v1/analytics/metrics?" + params(start="2026-09-01"), headers=headers
                    ).status_code
                    == 404
                )
        finally:
            runner.run(cm.__aexit__(None, None, None))


def test_analytics_api_security_invalid_queries_anti_enumeration_and_public_static_shell() -> None:
    with asyncio.Runner() as runner:
        cm = analytical_database()
        fixture = runner.run(cm.__aenter__())
        try:
            runner.run(seed(fixture.database))
            with TestClient(
                application(fixture.configuration.attributes["analytics_settings"])
            ) as client:
                root = "/api/v1/analytics/metrics?"
                assert client.get(root + params()).status_code == 401
                for token, status in (("invalid", 401), ("bi-denied", 403), ("bi-level-one", 403)):
                    result = client.get(
                        root + params(), headers={"Authorization": "Bearer " + token}
                    )
                    assert result.status_code == status
                    assert result.headers["cache-control"] == "no-store"
                    assert "error" in result.json()
                headers = {"Authorization": "Bearer bi-commercial"}
                assert (
                    client.get(root + params(metric="net_revenue"), headers=headers).status_code
                    == 200
                )
                for metric in ("contribution", "payroll_cost", "cash_position"):
                    assert (
                        client.get(root + params(metric=metric), headers=headers).status_code == 403
                    )
                headers = {"Authorization": "Bearer bi-admin"}
                assert (
                    client.get(root + params(company_id=str(uuid4())), headers=headers).status_code
                    == 404
                )
                for query in (
                    {"start": "broken"},
                    {"end": "2026-09-30"},
                    {"as_of": "2026-11-01T12:00:00"},
                    {"metric": "made_up"},
                    {"timezone": "invented"},
                    {"currency": "brl"},
                    {"channel": "SHOPEE", "metric": "cash_position"},
                ):
                    result = client.get(root + params(**query), headers=headers)
                    assert result.status_code == 422, result.text
                    assert result.headers["cache-control"] == "no-store"
                response = client.get("/ui/analytics/cockpit/")
                assert response.status_code == 200
                assert "Token de acesso" in response.text
                assert response.headers["cache-control"] == "no-store"
        finally:
            runner.run(cm.__aexit__(None, None, None))
