"""Payroll official HTTP contracts, MFA, anti-enumeration, versions and replay protection."""

import asyncio
from dataclasses import replace
from typing import Any
from uuid import UUID, uuid4

import httpx2 as httpx
import pytest

from erp.apps.api.app import create_app
from erp.modules.admin.contracts import SecurityContext
from erp.modules.admin.domain import AuthenticationLevel, Scope, ScopeType
from erp.modules.payroll.application.views import public_data
from erp.modules.payroll.domain import standard_rubrics
from erp.platform.config import get_settings
from tests.integration.test_payroll_operations import ctx, operations_fixture, prepared_batch

pytestmark = pytest.mark.integration
ROOT = "/api/v1/payroll"
TOKEN = "payroll-synthetic-access-token"


class PayrollResolver:
    def __init__(self, value: SecurityContext):
        self.context = value

    async def resolve(self, access_token: str) -> SecurityContext | None:
        return self.context if access_token == TOKEN else None


def headers(version: int | None = None, *, key: str | None = None) -> dict[str, str]:
    value = {"Authorization": f"Bearer {TOKEN}", "Idempotency-Key": key or uuid4().hex}
    if version is not None:
        value["If-Match"] = f'"{version}"'
    return value


def test_payroll_api_full_reads_versions_replays_mfa_and_tenant_guards() -> None:
    async def scenario() -> None:
        async with operations_fixture() as data:
            pending = await prepared_batch(data)
            resolver = PayrollResolver(ctx(data.company, data.checker))
            app = create_app(
                get_settings(), database=data.hr.database, security_context_resolver=resolver
            )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://test", headers=headers()
            ) as client:
                params = {"company_id": str(data.company)}
                for kind in (
                    "tables",
                    "rubrics",
                    "variables",
                    "enrollments",
                    "classifications",
                    "periods",
                    "stubs",
                    "batches",
                    "rh-periods",
                ):
                    response = await client.get(ROOT + "/" + kind, params=params)
                    assert response.status_code == 200, response.text
                    assert response.headers["cache-control"] == "no-store"
                path = ROOT + "/batches/" + pending["id"]
                detail = await client.get(path, params={**params, "sensitive": True})
                assert detail.headers["etag"] == f'"{pending["version"]}"'
                assert detail.json()["net_total"] == "92.50"
                missing = await client.post(path + "/close", params=params)
                assert missing.status_code == 428
                weak = await client.post(
                    path + "/close", params=params, headers={"If-Match": 'W/"3"'}
                )
                assert weak.status_code == 400
                stale = await client.post(path + "/close", params=params, headers=headers(1))
                assert stale.status_code == 409
                assert stale.json()["error"]["code"] == "VERSION_CONFLICT"
                key = uuid4().hex
                closed = await client.post(
                    path + "/close", params=params, headers=headers(pending["version"], key=key)
                )
                assert closed.status_code == 200, closed.text
                assert closed.json()["status"] == "CLOSED"
                assert (
                    await client.post(
                        path + "/close", params=params, headers=headers(pending["version"], key=key)
                    )
                ).json() == closed.json()
                receipt = await client.get(path + "/treasury-requests", params=params)
                assert (
                    receipt.json()["items"] == []
                )  # Async consumer has not ACKed the request yet.
                for kind in (
                    "tables",
                    "rubrics",
                    "enrollments",
                    "classifications",
                    "periods",
                    "variables",
                    "stubs",
                    "batches",
                ):
                    absent = await client.get(f"{ROOT}/{kind}/{uuid4()}", params=params)
                    assert absent.status_code == 404
                # The actor may work in both companies; the resource itself is still invisible.
                resolver.context = replace(
                    resolver.context,
                    scopes=resolver.context.scopes
                    | {Scope(ScopeType.COMPANY, data.hr.other_company)},
                )
                assert (
                    await client.get(path, params={"company_id": str(data.hr.other_company)})
                ).status_code == 404
                resolver.context = replace(resolver.context, permissions=frozenset())
                denied = await client.get(ROOT + "/cockpit", params=params)
                assert denied.status_code == 403
                assert denied.headers["cache-control"] == "no-store"
                resolver.context = replace(
                    ctx(data.company),
                    principal=replace(
                        ctx(data.company).principal,
                        authentication_level=AuthenticationLevel.LEVEL_1,
                    ),
                )
                stepup = await client.get(ROOT + "/stubs", params=params)
                assert stepup.status_code == 403
                assert stepup.json()["error"]["code"] == "STEP_UP_REQUIRED"

    asyncio.run(scenario())


def test_api_creation_configuration_enrollment_classification_and_validation() -> None:
    async def scenario() -> None:
        async with operations_fixture() as data:
            resolver = PayrollResolver(ctx(data.company, data.maker))
            app = create_app(
                get_settings(), database=data.hr.database, security_context_resolver=resolver
            )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://test", headers=headers()
            ) as client:
                params = {"company_id": str(data.company)}

                async def post(
                    path: str, body: dict[str, Any], version: int | None = None
                ) -> httpx.Response:
                    return await client.post(
                        ROOT + path, params=params, json=body, headers=headers(version)
                    )

                reference = await client.get(ROOT + "/reference/2026", params=params)
                table = await post("/tables", reference.json())
                assert table.status_code == 201, table.text
                revised = await post(f"/tables/{table.json()['id']}/versions", reference.json(), 1)
                assert revised.headers["etag"] == '"2"'
                catalog = await post(
                    "/rubrics",
                    {
                        "valid_from": "2026-01-01",
                        "valid_until": "2026-12-31",
                        "reference": "ACT/2026",
                    },
                )
                assert catalog.status_code == 201, catalog.text
                benefits = await post("/beneficiaries/search", {"cpf": "52998224725"})
                assert benefits.status_code == 200
                assert "52998224725" not in benefits.text
                assert benefits.json()["items"][0]["pix_options"][0]["selection"].startswith(
                    "sha256:"
                )
                body = {
                    "employee_id": str(data.hr.employee.employee_id),
                    "salary": "3000",
                    "monthly_hours": "220",
                    "dependants": 0,
                    "apprentice": False,
                    "cpf": "52998224725",
                    "partner_id": str(data.partner.id),
                    "account_id": str(data.bank.id),
                    "policy": {"reference": "ACT/2026"},
                }
                profile = await post("/enrollments", body)
                assert profile.status_code == 201, profile.text
                assert "52998224725" not in profile.text
                denied = await post(f"/enrollments/{data.hr.employee.employee_id}/approve", {}, 1)
                assert denied.status_code == 403
                resolver.context = ctx(data.company, data.checker)
                approved = await post(f"/enrollments/{data.hr.employee.employee_id}/approve", {}, 1)
                assert approved.json()["status"] == "APPROVED", approved.text
                resolver.context = ctx(data.company, data.maker)
                incoming = await post("/periods/ingest", {"event_id": str(data.event.message_id)})
                assert incoming.status_code == 200, incoming.text
                allocation = {
                    "policy_reference": "ACT/2026",
                    "overtime_50_seconds": 0,
                    "overtime_100_seconds": 0,
                    "night_overtime_50_seconds": 0,
                    "night_overtime_100_seconds": 0,
                    "absence_seconds": 0,
                    "absence_days": "0",
                    "lateness_seconds": 0,
                    "unpaid_rest_days": "0",
                    "dsr_workdays": 1,
                    "dsr_rest_days": 0,
                }
                classified = await post(
                    f"/periods/{data.event.message_id}/classify",
                    {"allocation": allocation, "justification": "Conferência DP"},
                    0,
                )
                assert classified.status_code == 200, classified.text
                resolver.context = ctx(data.company, data.checker)
                assert (
                    await post(f"/classifications/{data.event.message_id}/approve", {}, 1)
                ).json()["status"] == "APPROVED"
                body["salary"] = 3000.1
                invalid = await post("/enrollments", body)
                assert invalid.status_code == 422
                assert (
                    "3000.1" not in invalid.text
                )  # Error Contract redacts rejected financial values.
                assert invalid.headers["cache-control"] == "no-store"
                key = uuid4().hex
                first = await client.post(
                    ROOT + "/batches",
                    params=params,
                    json={"competence": "2026-10-01"},
                    headers=headers(key=key),
                )
                replay = await client.post(
                    ROOT + "/batches",
                    params=params,
                    json={"competence": "2026-10-01"},
                    headers=headers(key=key),
                )
                assert first.status_code == 201
                assert first.json() == replay.json()
                conflict = await client.post(
                    ROOT + "/batches",
                    params=params,
                    json={"competence": "2026-11-01"},
                    headers=headers(key=key),
                )
                assert conflict.status_code == 409
                assert UUID(first.json()["id"])

    asyncio.run(scenario())


def test_variable_crud_catalog_revision_author_history_and_missing_mutations() -> None:
    async def scenario() -> None:
        async with operations_fixture() as data:
            resolver = PayrollResolver(ctx(data.company, data.maker))
            app = create_app(
                get_settings(), database=data.hr.database, security_context_resolver=resolver
            )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://test", headers=headers()
            ) as client:
                params = {"company_id": str(data.company)}
                catalog_body = {
                    "valid_from": "2026-01-01",
                    "valid_until": "2026-12-31",
                    "reference": "ACT bonus",
                    "rubrics": [
                        {
                            "code": "BONUS",
                            "name": "Bônus autorizado",
                            "kind": "EARNING",
                            "inss": True,
                            "irrf": True,
                            "fgts": True,
                        }
                    ],
                }
                catalog_body["rubrics"] = [
                    *(public_data(r) for r in standard_rubrics()),
                    *catalog_body["rubrics"],
                ]
                catalog = await client.post(ROOT + "/rubrics", params=params, json=catalog_body)
                assert catalog.status_code == 201, catalog.text
                id = catalog.json()["id"]
                revised = await client.post(
                    f"{ROOT}/rubrics/{id}/versions",
                    params=params,
                    json=catalog_body,
                    headers=headers(1),
                )
                assert revised.headers["etag"] == '"2"'
                assert (await client.get(f"{ROOT}/rubrics/{id}", params=params)).json()[
                    "version"
                ] == 2
                value = {
                    "employee_id": str(data.hr.employee.employee_id),
                    "competence": "2026-10-01",
                    "rubric_code": "BONUS",
                    "value": "100.00",
                    "catalog_id": id,
                    "catalog_version": 2,
                }
                created = await client.post(
                    ROOT + "/variables", params=params, json=value, headers=headers()
                )
                assert created.status_code == 201, created.text
                path = ROOT + "/variables/" + created.json()["id"]
                assert (await client.get(path, params=params)).headers["etag"] == '"1"'
                resolver.context = ctx(data.company, data.checker)
                changed = await client.patch(
                    path, params=params, json={**value, "value": "150.00"}, headers=headers(1)
                )
                assert changed.status_code == 200, changed.text
                assert changed.json()["value"]["authored_by"] == str(data.checker)
                stale = await client.patch(path, params=params, json=value, headers=headers(1))
                assert stale.status_code == 409
                deleted = await client.delete(path, params=params, headers=headers(2))
                assert deleted.status_code == 200, deleted.text
                assert deleted.json()["status"] == "DELETED"
                assert (await client.get(path, params=params)).status_code == 404
                absent = await client.patch(
                    ROOT + f"/variables/{uuid4()}", params=params, json=value, headers=headers(1)
                )
                assert absent.status_code == 404
                assert (
                    await client.delete(
                        ROOT + f"/variables/{uuid4()}", params=params, headers=headers(1)
                    )
                ).status_code == 404
                assert (
                    await client.post(
                        ROOT + f"/rubrics/{uuid4()}/versions",
                        params=params,
                        json=catalog_body,
                        headers=headers(1),
                    )
                ).status_code == 404
                assert (
                    await client.post(
                        ROOT + f"/enrollments/{uuid4()}/approve", params=params, headers=headers(1)
                    )
                ).status_code == 404
                assert (
                    await client.post(
                        ROOT + f"/classifications/{uuid4()}/approve",
                        params=params,
                        headers=headers(1),
                    )
                ).status_code == 404
                missing_period = await client.post(
                    ROOT + "/periods/ingest",
                    params=params,
                    json={"event_id": str(uuid4())},
                    headers=headers(),
                )
                assert missing_period.status_code == 404
                reference = (await client.get(ROOT + "/reference/2026", params=params)).json()
                assert (
                    await client.post(
                        ROOT + f"/tables/{uuid4()}/versions",
                        params=params,
                        json=reference,
                        headers=headers(1),
                    )
                ).status_code == 404
                # No transport or grant bypass: malformed/absent Bearer never resolves a payroll context.
                assert (
                    await client.get(
                        ROOT + "/cockpit", params=params, headers={"Authorization": ""}
                    )
                ).status_code == 401
                assert (
                    await client.get(
                        ROOT + "/cockpit", params=params, headers={"Authorization": "Bearer wrong"}
                    )
                ).status_code == 401

    asyncio.run(scenario())
