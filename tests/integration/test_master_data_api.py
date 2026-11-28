"""Protected MDM HTTP journeys against PostgreSQL, including field-level banking access."""

import asyncio
from dataclasses import replace
from typing import Any
from uuid import uuid4

import httpx2 as httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr

from erp.apps.api.app import create_app
from erp.modules.admin.contracts import PermissionCode, SecurityContext
from erp.modules.admin.domain import AuthenticationLevel, Scope, ScopeType
from erp.platform.config import get_settings
from erp.platform.config.settings import Environment
from tests.integration.test_master_data_application import context, counts
from tests.integration.test_master_data_repository import MdmFixture, mdm_fixture

pytestmark = pytest.mark.integration
TOKEN = "mdm-api-synthetic-token"
ROOT = "/api/v1/master-data"


class MdmResolver:
    def __init__(self, value: SecurityContext) -> None:
        self.context: SecurityContext | None = value

    async def resolve(self, access_token: str) -> SecurityContext | None:
        return self.context if access_token == TOKEN else None


def application(data: MdmFixture, ctx: SecurityContext) -> tuple[FastAPI, MdmResolver]:
    resolver = MdmResolver(ctx)
    return create_app(
        get_settings(), database=data.database, security_context_resolver=resolver
    ), resolver


def headers(version: int | None = None) -> dict[str, str]:
    result = {"Authorization": f"Bearer {TOKEN}"}
    if version is not None:
        result["If-Match"] = f'"{version}"'
    return result


def partner_body() -> dict[str, Any]:
    return {
        "tax_identity": {"kind": "CNPJ", "value": "12.abc.345/01de-35", "country_code": "BR"},
        "legal_name": "Parceiro de Integração",
        "trade_name": "Fixture MDM",
        "roles": ["SUPPLIER", "CUSTOMER"],
        "tax_regime": "3",
    }


def bank_body(partner_id: str) -> dict[str, Any]:
    return {
        "partner_id": partner_id,
        "coordinates": {
            "bank_code": "001",
            "ispb": "00000000",
            "branch_number": "0001",
            "branch_digit": "X",
            "account_number": "000123456789",
            "account_digit": "09",
        },
        "account_type": "CHECKING",
        "pix_keys": [{"kind": "EMAIL", "value": "private@example.com"}],
    }


def test_partner_api_lifecycle_document_role_pagination_etags_and_validation() -> None:
    async def scenario() -> None:
        async with mdm_fixture() as data:
            app, _ = application(data, context(data.company_id))
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://test", headers=headers()
            ) as client:
                params = {"company_id": str(data.company_id)}
                created = await client.post(ROOT + "/partners", params=params, json=partner_body())
                assert created.status_code == 201, created.text
                assert created.headers["etag"] == '"1"'
                assert created.headers["cache-control"] == "no-store"
                identifier = created.json()["id"]
                path = ROOT + f"/partners/{identifier}"
                assert created.json()["tax_identity"]["value"] == "12ABC34501DE35"
                assert created.headers["location"].startswith(path)
                listing = await client.get(
                    ROOT + "/partners",
                    params={
                        **params,
                        "document": "12.abc.345/01de-35",
                        "identity_kind": "CNPJ",
                        "role": "SUPPLIER",
                        "page_size": 1,
                    },
                )
                assert listing.json()["items"][0]["id"] == identifier
                assert (
                    await client.get(
                        ROOT + "/partners", params={**params, "page": 2, "page_size": 1}
                    )
                ).json()["items"] == []
                assert (await client.get(ROOT + "/cockpit", params=params)).status_code == 200
                detail = await client.get(path, params=params)
                assert detail.headers["etag"] == '"1"'
                missing_header = await client.patch(
                    path, params=params, json={"legal_name": "Novo"}
                )
                assert missing_header.status_code == 428
                invalid_header = await client.patch(
                    path, params=params, json={}, headers={"If-Match": 'W/"1"'}
                )
                assert invalid_header.status_code == 400
                updated = await client.patch(
                    path,
                    params=params,
                    json={"legal_name": "Novo nome", "trade_name": None},
                    headers=headers(1),
                )
                assert updated.status_code == 200
                assert updated.json()["trade_name"] is None
                assert updated.headers["etag"] == '"2"'
                stale = await client.patch(
                    path, params=params, json={"legal_name": "Obsoleto"}, headers=headers(1)
                )
                assert stale.status_code == 409
                assert stale.json()["error"]["code"] == "VERSION_CONFLICT"
                assert stale.headers["cache-control"] == "no-store"
                roles = await client.put(
                    path + "/roles", params=params, json={"roles": ["CARRIER"]}, headers=headers(2)
                )
                assert roles.status_code == 200
                assert roles.json()["roles"] == ["CARRIER"]
                address = {
                    "code": "matriz",
                    "use": "SHIPPING",
                    "is_primary": True,
                    "address": {
                        "street": "Rua A",
                        "number": "10",
                        "district": "Centro",
                        "city": "São Paulo",
                        "region": "SP",
                        "postal_code": "01001-000",
                    },
                }
                addresses = await client.put(
                    path + "/addresses",
                    params=params,
                    json={"addresses": [address]},
                    headers=headers(3),
                )
                assert addresses.status_code == 200
                assert addresses.json()["addresses"][0]["address"]["postal_code"] == "01001000"
                blocked = await client.post(
                    path + "/status", params=params, json={"status": "BLOCKED"}, headers=headers(4)
                )
                assert blocked.status_code == 200
                invalid = await client.post(
                    path + "/status", params=params, json={"status": "INACTIVE"}, headers=headers(5)
                )
                assert invalid.status_code == 422
                assert invalid.json()["error"]["code"] == "MDM_INVALID_STATE"
                assert (
                    await client.patch(
                        path, params=params, json={"legal_name": None}, headers=headers(5)
                    )
                ).status_code == 422
                duplicate = await client.post(
                    ROOT + "/partners", params=params, json=partner_body()
                )
                assert duplicate.status_code == 409
                for query in (
                    {"document": "52998224725"},
                    {"identity_kind": "CPF"},
                    {"page_size": 101},
                    {"document": "123", "identity_kind": "CPF"},
                ):
                    invalid_query = await client.get(ROOT + "/partners", params={**params, **query})
                    assert invalid_query.status_code == 422
                    assert invalid_query.headers["cache-control"] == "no-store"
                assert await counts(data.database, data.company_id) == (5, 5)

    asyncio.run(scenario())


def test_bank_pix_api_masking_sensitive_access_updates_and_deactivation() -> None:
    async def scenario() -> None:
        async with mdm_fixture() as data:
            ctx = context(data.company_id)
            app, resolver = application(data, ctx)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://test", headers=headers()
            ) as client:
                params = {"company_id": str(data.company_id)}
                partner = (
                    await client.post(ROOT + "/partners", params=params, json=partner_body())
                ).json()
                body = bank_body(partner["id"])
                created = await client.post(ROOT + "/bank-accounts", params=params, json=body)
                assert created.status_code == 201, created.text
                path = ROOT + "/bank-accounts/" + created.json()["id"]
                assert created.json()["coordinates"]["account_number"] == "***6789"
                assert "private@example.com" not in created.text
                assert created.json()["sensitive"] is False
                listing = await client.get(
                    ROOT + "/bank-accounts",
                    params={**params, "partner_id": partner["id"], "status": "ACTIVE"},
                )
                assert len(listing.json()["items"]) == 1
                resolver.context = replace(
                    ctx,
                    permissions=ctx.permissions - {PermissionCode("mdm.banking.read_sensitive")},
                )
                forbidden = await client.get(path, params={**params, "sensitive": "true"})
                assert forbidden.status_code == 403
                resolver.context = replace(
                    ctx,
                    principal=replace(
                        ctx.principal, authentication_level=AuthenticationLevel.LEVEL_2
                    ),
                )
                step_up = await client.get(path, params={**params, "sensitive": "true"})
                assert step_up.status_code == 403
                assert step_up.json()["error"]["code"] == "STEP_UP_REQUIRED"
                resolver.context = ctx
                sensitive = await client.get(path, params={**params, "sensitive": "true"})
                assert sensitive.json()["coordinates"]["account_number"] == "000123456789"
                assert sensitive.json()["pix_keys"][0]["value"] == "private@example.com"
                assert sensitive.headers["cache-control"] == "no-store"
                pix = await client.post(
                    path + "/pix-keys",
                    params=params,
                    json={"kind": "PHONE", "value": "+5511988887777"},
                    headers=headers(1),
                )
                assert pix.status_code == 200
                assert pix.headers["etag"] == '"2"'
                assert "+5511988887777" not in pix.text
                coordinate_update = {
                    "coordinates": {**body["coordinates"], "account_digit": "X"},
                    "account_type": "CHECKING",
                }
                changed = await client.patch(
                    path, params=params, json=coordinate_update, headers=headers(2)
                )
                assert changed.status_code == 200
                cleared = await client.put(
                    path + "/pix-keys", params=params, json={"pix_keys": []}, headers=headers(3)
                )
                assert cleared.status_code == 200
                assert cleared.json()["pix_keys"] == []
                inactive = await client.post(
                    path + "/deactivate", params=params, headers=headers(4)
                )
                assert inactive.status_code == 200
                assert inactive.json()["status"] == "INACTIVE"
                assert (
                    await client.patch(
                        path, params=params, json=coordinate_update, headers=headers(5)
                    )
                ).status_code == 422
                assert (
                    await client.put(
                        path + "/pix-keys", params=params, json={"pix_keys": []}, headers=headers(5)
                    )
                ).status_code == 422
                assert (
                    await client.post(path + "/deactivate", params=params, headers=headers(1))
                ).status_code == 409
                foreign = await client.post(
                    ROOT + "/bank-accounts",
                    params=params,
                    json={**body, "partner_id": str(uuid4())},
                )
                assert foreign.status_code == 404

    asyncio.run(scenario())


def test_api_company_scope_mfa_and_rbac_cannot_be_bypassed_by_generic_patch() -> None:
    async def scenario() -> None:
        async with mdm_fixture() as data:
            ctx = context(data.company_id)
            app, resolver = application(data, ctx)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://test", headers=headers()
            ) as client:
                params = {"company_id": str(data.company_id)}
                own = (
                    await client.post(ROOT + "/partners", params=params, json=partner_body())
                ).json()
                path = ROOT + "/partners/" + own["id"]
                for permissions in (frozenset(), frozenset({PermissionCode("mdm.partner.create")})):
                    resolver.context = replace(ctx, permissions=permissions)
                    denied = await client.post(
                        ROOT + "/partners", params=params, json=partner_body()
                    )
                    assert denied.status_code == 403
                    assert denied.headers["cache-control"] == "no-store"
                resolver.context = replace(
                    ctx, permissions=frozenset({PermissionCode("mdm.partner.update")})
                )
                forged = await client.patch(
                    path,
                    params=params,
                    json={"roles": ["CARRIER"], "status": "BLOCKED"},
                    headers=headers(1),
                )
                assert forged.status_code == 422
                for suffix, method, body in (
                    ("/roles", "PUT", {"roles": ["CARRIER"]}),
                    ("/status", "POST", {"status": "BLOCKED"}),
                ):
                    assert (
                        await client.request(
                            method, path + suffix, params=params, json=body, headers=headers(1)
                        )
                    ).status_code == 403
                resolver.context = replace(
                    ctx,
                    principal=replace(
                        ctx.principal, authentication_level=AuthenticationLevel.LEVEL_1
                    ),
                )
                assert (
                    await client.put(
                        path + "/roles",
                        params=params,
                        json={"roles": ["CARRIER"]},
                        headers=headers(1),
                    )
                ).json()["error"]["code"] == "STEP_UP_REQUIRED"
                resolver.context = replace(
                    ctx, scopes=frozenset({Scope(ScopeType.COMPANY, data.other_company_id)})
                )
                inaccessible = await client.get(path, params=params)
                assert inaccessible.status_code == 404
                # The same existing ID and a random ID are indistinguishable in an accessible other tenant.
                other_params = {"company_id": str(data.other_company_id)}
                foreign = await client.get(path, params=other_params)
                absent = await client.get(ROOT + "/partners/" + str(uuid4()), params=other_params)
                assert foreign.status_code == absent.status_code == 404
                assert foreign.json()["error"]["code"] == absent.json()["error"]["code"]
                mutation = await client.patch(
                    path,
                    params=other_params,
                    json={"legal_name": "Foreign write"},
                    headers=headers(1),
                )
                assert mutation.status_code == 404
                missing_account = await client.post(
                    ROOT + "/bank-accounts/" + str(uuid4()) + "/deactivate",
                    params=other_params,
                    headers=headers(1),
                )
                assert missing_account.status_code == 404
                assert await counts(data.database, data.company_id) == (1, 1)

    asyncio.run(scenario())


def test_authentication_validation_service_failures_and_sensitive_errors_are_no_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        async with mdm_fixture() as data:
            app, resolver = application(data, context(data.company_id))
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app, raise_app_exceptions=False),
                base_url="http://test",
            ) as client:
                params = {"company_id": str(data.company_id)}
                for auth in ({}, {"Authorization": "Bearer invalid"}):
                    response = await client.get(ROOT + "/partners", params=params, headers=auth)
                    assert response.status_code == 401
                    assert response.headers["cache-control"] == "no-store"
                app.state.security_context_resolver = None
                assert (
                    await client.get(ROOT + "/partners", params=params, headers=headers())
                ).status_code == 503
                app.state.security_context_resolver = resolver
                for key, path in (("mdm_partners", "/partners"), ("mdm_banking", "/bank-accounts")):
                    service = getattr(app.state, key)
                    setattr(app.state, key, None)
                    response = await client.get(ROOT + path, params=params, headers=headers())
                    assert response.status_code == 503
                    assert response.headers["cache-control"] == "no-store"
                    setattr(app.state, key, service)
                invalid = await client.post(
                    ROOT + "/partners",
                    params=params,
                    headers=headers(),
                    json={**partner_body(), "secret": "should-not-echo"},
                )
                assert invalid.status_code == 422
                assert "should-not-echo" not in invalid.text
                assert invalid.headers["cache-control"] == "no-store"

                async def broken_read(*args: object, **kwargs: object) -> None:
                    raise RuntimeError("Synthetic MDM service failure")

                monkeypatch.setattr(app.state.mdm_partners, "get", broken_read)
                failed = await client.get(
                    ROOT + "/partners/" + str(uuid4()), params=params, headers=headers()
                )
                assert failed.status_code == 500
                assert failed.json()["error"]["code"] == "INTERNAL_ERROR"
                assert failed.headers["cache-control"] == "no-store"
                resolver.context = None
                assert (
                    await client.get(ROOT + "/partners", params=params, headers=headers())
                ).status_code == 401

    asyncio.run(scenario())


def test_local_dev_auth_explicit_level_three_enables_mdm_without_bypassing_step_up() -> None:
    async def scenario() -> None:
        async with mdm_fixture() as data:
            token = "mdm-local-simulation-" + uuid4().hex
            for level in ("LEVEL_1", "LEVEL_3"):
                settings = get_settings().model_copy(
                    update={
                        "environment": Environment.TEST,
                        "dev_auth_enabled": True,
                        "dev_auth_authentication_level": level,
                        "dev_auth_token": SecretStr(token),
                        "dev_auth_actor_id": data.actor_id,
                        "dev_auth_company_ids": (data.company_id,),
                    }
                )
                app = create_app(settings, database=data.database)
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app), base_url="http://test"
                ) as client:
                    response = await client.post(
                        ROOT + "/partners",
                        params={"company_id": str(data.company_id)},
                        headers={"Authorization": f"Bearer {token}"},
                        json=partner_body(),
                    )
                    if level == "LEVEL_1":
                        assert response.status_code == 403
                        assert response.json()["error"]["code"] == "STEP_UP_REQUIRED"
                    else:
                        assert response.status_code == 201, response.text

    asyncio.run(scenario())
