"""Real PostgreSQL journeys through the official HR HTTP boundary."""

import asyncio
from dataclasses import replace
from typing import Any
from uuid import uuid4

import httpx2 as httpx
import pytest
from fastapi import FastAPI

from erp.apps.api.app import create_app
from erp.modules.admin.contracts import SecurityContext
from erp.modules.hr.infrastructure.rep_gateway import RegisteredRepGateway, RepProfile
from erp.platform.config import get_settings
from tests.integration.test_hr_application import (
    COMPETENCE,
    at,
    closure_counts,
    context,
    marks,
    prepare,
    source,
)
from tests.integration.test_hr_repository import DAY, HrFixture, hr_fixture
from tests.unit.modules.hr.afd_samples import afd

pytestmark = pytest.mark.integration
TOKEN = "hr-api-test-token"
WORKER = "12345678909"


class HrResolver:
    def __init__(self, ctx: SecurityContext) -> None:
        self.context = ctx

    async def resolve(self, access_token: str) -> SecurityContext | None:
        return self.context if access_token == TOKEN else None


def application(data: HrFixture, ctx: SecurityContext) -> tuple[FastAPI, HrResolver]:
    resolver = HrResolver(ctx)
    app = create_app(get_settings(), database=data.database, security_context_resolver=resolver)
    app.state.hr_ingestion.gateway = RegisteredRepGateway(
        (
            RepProfile(
                "galpao", source(data.employee.company_id), push_actor_id=ctx.principal.user_id
            ),
        )
    )
    return app, resolver


def headers(version: int | None = None) -> dict[str, str]:
    result = {"Authorization": f"Bearer {TOKEN}"}
    if version is not None:
        result["If-Match"] = f'"{version}"'
    return result


def policy_body() -> dict[str, Any]:
    return {
        "reference": "URBAN-2026-1",
        "zone": "America/Sao_Paulo",
        "bank": {
            "reference": "ACT-2026",
            "kind": "INDIVIDUAL_WRITTEN",
            "valid_from": DAY.isoformat(),
            "valid_until": "2026-12-31",
            "compensation_months": 6,
        },
    }


def test_hr_api_full_month_ingestion_replay_assessment_sod_and_closure() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            ctx = context(data.employee.company_id)
            app, resolver = application(data, ctx)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://test", headers=headers()
            ) as client:
                company = {"company_id": str(data.employee.company_id)}
                employee = f"/api/v1/hr/employees/{data.employee.employee_id}"
                period = f"{employee}/periods/{COMPETENCE}"
                read = await client.get(employee, params=company)
                assert read.status_code == 200
                assert read.headers["etag"] == '"1"'
                assert read.headers["cache-control"] == "no-store"
                plan = {
                    "work_date": str(DAY),
                    "zone": "America/Sao_Paulo",
                    "intervals": [
                        {"start": at("08:00").isoformat(), "end": at("12:00").isoformat()},
                        {"start": at("13:00").isoformat(), "end": at("17:00").isoformat()},
                    ],
                }
                assert (
                    await client.post(employee + "/schedules", params=company, json=plan)
                ).status_code == 201
                assert (
                    await client.post(
                        employee + "/rep-bindings",
                        params=company,
                        json={"profile_id": "galpao", "worker_id": WORKER, "valid_from": str(DAY)},
                    )
                ).status_code == 200
                original = afd(
                    source(data.employee.company_id), marks("08:00", "12:00", "13:00", "17:06")
                )
                for endpoint, inserted in [("afd", 4), ("control-id/push", 0)]:
                    upload = await client.post(
                        "/api/v1/hr/punches/" + endpoint,
                        params=company,
                        data={"profile_id": "galpao"},
                        files={"file": ("original.afd", original)},
                    )
                    assert upload.status_code == 200, upload.text
                    assert upload.json()["inserted"] == inserted
                    assert upload.json()["signature_verification"] == "NOT_PERFORMED"
                listing = await client.get(
                    "/api/v1/hr/punches",
                    params={
                        **company,
                        "employee_id": str(data.employee.employee_id),
                        "start": at("00:00").isoformat(),
                        "end": at("23:59").isoformat(),
                        "page_size": 2,
                    },
                )
                assert listing.json()["total"] == 4
                assert len(listing.json()["items"]) == 2
                assessed = await client.post(period + "/assess", params=company, json=policy_body())
                assert assessed.status_code == 200, assessed.text
                assert assessed.headers["etag"] == '"1"'
                assert assessed.json()["days"][0]["balance_seconds"] == 360
                stale = await client.post(period + "/assess", params=company, json=policy_body())
                assert stale.status_code == 409
                assert stale.json()["error"]["code"] == "VERSION_CONFLICT"
                sod = await client.post(period + "/close", params=company, headers=headers(1))
                assert sod.status_code == 403
                assert sod.json()["error"]["code"] == "SOD_VIOLATION"
                resolver.context = context(data.employee.company_id)
                closed = await client.post(period + "/close", params=company, headers=headers(1))
                assert closed.status_code == 200
                assert closed.headers["etag"] == '"2"'
                detail = await client.get(period, params=company)
                assert detail.json()["closed_by"] == str(resolver.context.principal.user_id)
                assert "punches" not in str(detail.json())
                bank = await client.get(employee + "/time-bank", params=company)
                assert bank.json()["items"][0]["seconds"] == 360
                metrics = await client.get(
                    "/api/v1/hr/cockpit", params={**company, "competence": str(COMPETENCE)}
                )
                assert metrics.json()["closed"] == 1
                assert (
                    await client.post(
                        period + "/assess", params=company, json=policy_body(), headers=headers(2)
                    )
                ).json()["error"]["code"] == "TIMESHEET_IMMUTABLE"
                assert await closure_counts(data.database, data.employee.company_id) == (1, 1)

    asyncio.run(scenario())


def test_hr_api_employee_schedule_etags_filters_and_standard_errors() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            app, _ = application(data, context(data.employee.company_id))
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://test", headers=headers()
            ) as client:
                params = {"company_id": str(data.employee.company_id)}
                base = "/api/v1/hr/employees"
                body = {
                    "person_id": str(uuid4()),
                    "legal_name": "Employee <script>",
                    "registration_number": "002",
                    "hired_on": str(DAY),
                }
                created = await client.post(base, params=params, json=body)
                assert created.status_code == 201
                assert created.headers["etag"] == '"1"'
                item = base + "/" + created.json()["employee_id"]
                assert (await client.post(base, params=params, json=body)).status_code == 409
                for match, expected in [
                    (None, 428),
                    ('W/"1"', 400),
                    ('"0"', 400),
                    ('"2147483648"', 400),
                ]:
                    response = await client.patch(
                        item,
                        params=params,
                        json={"legal_name": "Changed"},
                        headers={} if match is None else {"If-Match": match},
                    )
                    assert response.status_code == expected
                    assert response.headers["cache-control"] == "no-store"
                    assert response.json()["error"]["correlation_id"]
                changed = await client.patch(
                    item, params=params, json={"legal_name": "Changed"}, headers=headers(1)
                )
                assert changed.status_code == 200
                assert changed.headers["etag"] == '"2"'
                assert (
                    await client.patch(
                        item, params=params, json={"legal_name": "Again"}, headers=headers(1)
                    )
                ).status_code == 409
                assert (
                    await client.patch(
                        item, params=params, json={"legal_name": None}, headers=headers(2)
                    )
                ).status_code == 422
                listed = await client.get(
                    base, params={**params, "search": "Changed", "page_size": 1}
                )
                assert listed.json()["total"] == 1
                assert (await client.get(base, params={**params, "search": "%"})).json()[
                    "total"
                ] == 0
                schedule = {"work_date": str(DAY), "intervals": []}
                assert (
                    await client.post(item + "/schedules", params=params, json=schedule)
                ).status_code == 201
                assert (
                    await client.patch(item + "/schedules", params=params, json=schedule)
                ).status_code == 428
                assert (
                    await client.patch(
                        item + "/schedules", params=params, json=schedule, headers=headers(1)
                    )
                ).headers["etag"] == '"2"'
                assert (
                    await client.get(
                        item + "/schedules", params={**params, "start": str(DAY), "end": str(DAY)}
                    )
                ).json()["items"][0]["version"] == 2
                assert (
                    await client.get(item + "/periods/2026-10-02", params=params)
                ).status_code == 422
                assert (
                    await client.get(base, params={**params, "page_size": 101})
                ).status_code == 422
                assert (
                    await client.get(item + "/periods/2026-10-01", params=params)
                ).status_code == 404

    asyncio.run(scenario())


def test_hr_api_rbac_cross_company_and_registered_rep_protection() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            ctx = context(data.employee.company_id)
            app, resolver = application(data, ctx)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://test", headers=headers()
            ) as client:
                params = {"company_id": str(data.employee.company_id)}
                path = f"/api/v1/hr/employees/{data.employee.employee_id}"
                forbidden = await client.get(path, params={"company_id": str(data.other_company)})
                assert forbidden.status_code == 404
                resolver.context = context(data.other_company)
                assert (
                    await client.get(path, params={"company_id": str(data.other_company)})
                ).status_code == 404
                assert (
                    await client.get(
                        "/api/v1/hr/employees", params={"company_id": str(data.other_company)}
                    )
                ).json()["items"] == []
                resolver.context = replace(ctx, permissions=frozenset())
                for method, route, body in [
                    ("GET", path, None),
                    ("GET", "/api/v1/hr/cockpit?competence=2026-10-01", None),
                    ("POST", "/api/v1/hr/punches/control-id/sync", {"profile_id": "galpao"}),
                ]:
                    response = await client.request(
                        method, route, params={**params, "competence": str(COMPETENCE)}, json=body
                    )
                    assert response.status_code == 403
                    assert response.headers["cache-control"] == "no-store"
                resolver.context = ctx
                profiles = (await client.get("/api/v1/hr/rep-profiles", params=params)).json()
                assert profiles["items"][0]["rep_serial"] == "REP-001"
                assert "password" not in str(profiles)
                missing = await client.post(
                    "/api/v1/hr/punches/control-id/sync",
                    params=params,
                    json={"profile_id": "foreign"},
                )
                assert missing.status_code == 404
                disabled = await client.post(
                    "/api/v1/hr/punches/control-id/sync",
                    params=params,
                    json={"profile_id": "galpao"},
                )
                assert disabled.status_code == 422
                resolver.context = context(data.employee.company_id)
                push = await client.post(
                    "/api/v1/hr/punches/control-id/push",
                    params=params,
                    data={"profile_id": "galpao"},
                    files={"file": ("invalid.afd", b"invalid")},
                )
                assert push.status_code == 404
                invalid = await client.post(
                    "/api/v1/hr/punches/afd",
                    params=params,
                    data={"profile_id": "galpao"},
                    files={"file": ("invalid.afd", b"invalid")},
                )
                assert invalid.status_code == 422
                assert invalid.json()["error"]["code"] == "REP_IMPORT_INVALID"
                resolver.context = None  # type: ignore[assignment]
                unauthenticated = await client.get(path, params=params)
                assert unauthenticated.status_code == 401
                assert unauthenticated.headers["cache-control"] == "no-store"

    asyncio.run(scenario())


def test_hr_api_control_id_sync_upload_limits_and_conflicting_nsr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            ctx = context(data.employee.company_id)
            await prepare(data, ctx)
            app, _ = application(data, ctx)
            original = afd(
                source(data.employee.company_id), marks("08:00", "12:00", "13:00", "17:06")
            )
            calls: list[str] = []

            def reply(request: httpx.Request) -> httpx.Response:
                calls.append(request.url.path)
                return (
                    httpx.Response(200, json={"session": "ephemeral"})
                    if request.url.path == "/login.fcgi"
                    else httpx.Response(200, content=original)
                )

            monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda: httpx.MockTransport(reply))
            app.state.hr_ingestion.gateway = RegisteredRepGateway(
                (
                    RepProfile(
                        "galpao",
                        source(data.employee.company_id),
                        api_url="https://rep.example",
                        login="operator",
                        password="test-secret",
                    ),
                )
            )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://test", headers=headers()
            ) as client:
                params = {"company_id": str(data.employee.company_id)}
                synced = await client.post(
                    "/api/v1/hr/punches/control-id/sync",
                    params=params,
                    json={"profile_id": "galpao", "initial_nsr": 1},
                )
                assert synced.status_code == 200, synced.text
                assert synced.json()["inserted"] == 4
                assert calls == ["/login.fcgi", "/get_afd.fcgi", "/logout.fcgi"]
                conflict = await client.post(
                    "/api/v1/hr/punches/afd",
                    params=params,
                    data={"profile_id": "galpao"},
                    files={
                        "file": (
                            "conflict.afd",
                            afd(
                                source(data.employee.company_id),
                                marks("08:01", "12:00", "13:00", "17:06"),
                            ),
                        )
                    },
                )
                assert conflict.status_code == 409
                assert conflict.json()["error"]["code"] == "PUNCH_CONFLICT"
                oversized = await client.post(
                    "/api/v1/hr/punches/afd",
                    params=params,
                    data={"profile_id": "galpao"},
                    files={"file": ("large.afd", b"x" * (16 * 1024 * 1024 + 1))},
                )
                assert oversized.status_code == 413
                assert oversized.headers["cache-control"] == "no-store"
                employee = f"/api/v1/hr/employees/{data.employee.employee_id}"
                assert (
                    await client.get(
                        employee + "/schedules",
                        params={**params, "start": "2026-12-31", "end": "2026-01-01"},
                    )
                ).status_code == 422
                assert (
                    await client.get(
                        "/api/v1/hr/punches",
                        params={
                            **params,
                            "employee_id": str(data.employee.employee_id),
                            "start": "2026-10-01T00:00:00",
                            "end": "2026-11-01T00:00:00",
                        },
                    )
                ).status_code == 422
                assert (
                    await client.get(
                        employee + "/schedules",
                        params={**params, "start": str(DAY), "end": str(DAY)},
                    )
                ).json()["items"]

    asyncio.run(scenario())


def test_hr_api_missing_identity_or_services_still_uses_error_contract_and_no_store() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            app, resolver = application(data, context(data.employee.company_id))
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://test"
            ) as client:
                params = {"company_id": str(data.employee.company_id)}
                assert (await client.get("/api/v1/hr/employees", params=params)).status_code == 401
                app.state.security_context_resolver = None
                unavailable = await client.get(
                    "/api/v1/hr/employees", params=params, headers=headers()
                )
                assert unavailable.status_code == 503
                assert unavailable.headers["cache-control"] == "no-store"
                app.state.security_context_resolver = resolver
                for state, path in [
                    ("hr_commands", f"employees/{data.employee.employee_id}"),
                    ("hr_queries", "employees"),
                    ("hr_ingestion", "rep-profiles"),
                ]:
                    setattr(app.state, state, None)
                    response = await client.get(
                        "/api/v1/hr/" + path, params=params, headers=headers()
                    )
                    assert response.status_code == 503
                    assert response.json()["error"]["code"] == "HR_UNAVAILABLE"
                    assert response.headers["cache-control"] == "no-store"

    asyncio.run(scenario())
