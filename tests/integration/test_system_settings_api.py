"""Real PostgreSQL settings journeys, tenant isolation, evidence and secret privacy."""

import asyncio
from dataclasses import replace
from typing import Any
from uuid import UUID, uuid4

import httpx2 as httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from erp.apps.api.app import create_app
from erp.modules.admin.contracts import CompanyAccessService, SecurityContext
from erp.modules.admin.domain import AuthenticatedPrincipal, AuthenticationLevel, Scope, ScopeType
from erp.modules.admin.infrastructure import PostgresCorporateDirectory
from erp.modules.system_settings.application.permissions import (
    CONNECTIVITY,
    MANAGE,
    SECRETS,
    SettingsAuthorization,
    settings_permission_registry,
)
from erp.modules.system_settings.application.ports import Metadata
from erp.modules.system_settings.application.service import SettingsService
from erp.modules.system_settings.domain.catalog import Group, SettingsError, SettingsVersionConflict
from erp.modules.system_settings.domain.configuration import Configuration
from erp.modules.system_settings.infrastructure.models import (
    CompanySettingsModel,
    SettingsRevisionModel,
    SettingsSecretModel,
)
from erp.modules.system_settings.infrastructure.repository import SettingsRepository
from erp.modules.system_settings.infrastructure.unit_of_work import PostgresSettingsUnitOfWork
from erp.platform.audit import AuditEventModel
from erp.platform.config import get_settings
from erp.platform.outbox import OutboxEventModel
from tests.integration.test_hr_api import HrResolver
from tests.integration.test_hr_repository import HrFixture, hr_fixture
from tests.unit.modules.system_settings.test_cipher import cipher

pytestmark = pytest.mark.integration
BASE = "/api/v1/settings"


def context(company: UUID) -> SecurityContext:
    return SecurityContext(
        AuthenticatedPrincipal(uuid4(), uuid4(), AuthenticationLevel.LEVEL_3),
        frozenset(p.code for p in settings_permission_registry().all()),
        frozenset({Scope(ScopeType.COMPANY, company)}),
    )


def application(data: HrFixture) -> tuple[FastAPI, HrResolver]:
    resolver = HrResolver(context(data.employee.company_id))
    settings = get_settings().model_copy(
        update={
            "system_settings_keyring_json": SecretStr(
                '{"primary":"a2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2s="}'
            )
        }
    )
    return create_app(
        settings, database=data.database, security_context_resolver=resolver
    ), resolver


def headers(version: int | None = None, key: str | None = None) -> dict[str, str]:
    result = {"Authorization": "Bearer hr-api-test-token"}
    if version is not None:
        result["If-Match"] = f'"{version}"'
    result["Idempotency-Key"] = key or str(uuid4())
    return result


def body(values: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "values": values or {"display_name": "Big Star Central"},
        "reason": "Configuração conferida pelo administrador",
    }


def test_settings_api_revisions_bootstrap_masking_replays_and_history() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            app, _ = application(data)
            params = {"company_id": str(data.employee.company_id)}
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://test", headers=headers()
            ) as client:
                path = BASE + "/groups/general"
                initial = await client.get(path, params=params)
                assert initial.status_code == 200, initial.text
                assert initial.headers["etag"] == '"0"'
                key = str(uuid4())
                first = await client.patch(
                    path, params=params, json=body(), headers=headers(0, key)
                )
                assert first.status_code == 200, first.text
                assert first.headers["etag"] == '"1"'
                replay = await client.patch(
                    path, params=params, json=body(), headers=headers(0, key)
                )
                assert replay.json() == first.json()
                assert (
                    await client.patch(
                        path,
                        params=params,
                        json=body({"display_name": "other"}),
                        headers=headers(0, key),
                    )
                ).status_code == 409
                secret = "unique-settings-private-token"
                secret_body = {
                    "values": {"provider": "custom", "base_url": "https://example.com/api"},
                    "secrets": [{"key": "access_token", "action": "replace", "value": secret}],
                    "reason": "Credencial substituída pelo administrador",
                }
                result = await client.patch(
                    BASE + "/groups/integrations",
                    params=params,
                    json=secret_body,
                    headers=headers(0),
                )
                assert result.status_code == 200, result.text
                assert secret not in result.text
                assert result.json()["secrets"]["access_token"] == {
                    "configured": True,
                    "value": "***MASKED***",
                }
                retained = await client.patch(
                    BASE + "/groups/integrations",
                    params=params,
                    json=body({"timeout_seconds": 20}),
                    headers=headers(1),
                )
                assert retained.json()["secrets"]["access_token"]["configured"]
                async with data.database.session() as session:
                    repo = SettingsRepository(session, data.employee.company_id, cipher())
                    assert (
                        await repo.decrypt_for_server(Group.INTEGRATIONS, "access_token") == secret
                    )
                    assert (
                        await SettingsRepository(
                            session, data.other_company, cipher()
                        ).decrypt_for_server(Group.INTEGRATIONS, "access_token")
                        is None
                    )
                    audits = (
                        await session.scalars(
                            select(AuditEventModel).where(
                                AuditEventModel.company_id == data.employee.company_id,
                                AuditEventModel.module == "system_settings",
                            )
                        )
                    ).all()
                    events = (
                        await session.scalars(
                            select(OutboxEventModel).where(
                                OutboxEventModel.event_type == "CompanySettingsUpdated",
                                OutboxEventModel.payload["company_id"].astext
                                == str(data.employee.company_id),
                            )
                        )
                    ).all()
                    assert len(audits) == len(events) == 3
                    assert secret not in repr(
                        [(a.before_snapshot, a.after_snapshot) for a in audits]
                    )
                    assert secret not in repr([e.payload for e in events])
                    assert secret not in repr(
                        (
                            await session.execute(
                                text(
                                    "SELECT request_hash,response_body FROM platform.idempotency_record WHERE scope LIKE :scope"
                                ),
                                {"scope": f"settings:{data.employee.company_id}:%"},
                            )
                        ).all()
                    )
                safe = await client.get(BASE + "/bootstrap", params=params)
                assert safe.headers["etag"].startswith('"boot-')
                assert (
                    safe.json()["groups"]["general"]["values"]["display_name"] == "Big Star Central"
                )
                assert "integrations" not in safe.json()["groups"]
                assert "connectivity" not in safe.json()["groups"]
                for resource in ("catalog", "groups", "cockpit", "groups/integrations/history"):
                    read = await client.get(BASE + "/" + resource, params=params)
                    assert read.status_code == 200, read.text
                    assert read.headers["cache-control"] == "no-store"
                    assert secret not in read.text
                history = await client.get(
                    BASE + "/groups/integrations/history", params={**params, "page_size": 1}
                )
                assert history.json()["has_more"]
                cleared = await client.patch(
                    BASE + "/groups/integrations",
                    params=params,
                    json={
                        "secrets": [{"key": "access_token", "action": "clear"}],
                        "reason": "Credencial removida em segurança",
                    },
                    headers=headers(2),
                )
                assert not cleared.json()["secrets"]["access_token"]["configured"]
                async with data.database.session() as session:
                    assert (
                        await SettingsRepository(
                            session, data.employee.company_id, cipher()
                        ).decrypt_for_server(Group.INTEGRATIONS, "access_token")
                        is None
                    )

    asyncio.run(scenario())


def test_settings_api_preconditions_validation_rbac_mfa_and_cross_tenant() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            app, resolver = application(data)
            ctx = resolver.context
            params = {"company_id": str(data.employee.company_id)}
            path = BASE + "/groups/general"
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://test", headers=headers()
            ) as client:
                for value, status in [
                    (None, 428),
                    ('W/"0"', 400),
                    ('"00"', 400),
                    ('"2147483647"', 400),
                    ("*", 400),
                ]:
                    response = await client.patch(
                        path,
                        params=params,
                        json=body(),
                        headers={} if value is None else {"If-Match": value},
                    )
                    assert response.status_code == status, response.text
                    assert response.headers["cache-control"] == "no-store"
                assert (
                    await client.patch(path, params=params, json=body(), headers=headers(1))
                ).status_code == 409
                for payload in (
                    body({"page_size": True}),
                    body({"postgres_password": "do-not-reflect"}),
                    {"values": {}, "reason": "abc"},
                    body({"display_name": "bad\x00"}),
                ):
                    invalid = await client.patch(
                        path, params=params, json=payload, headers=headers(0)
                    )
                    assert invalid.status_code == 422, invalid.text
                    assert "do-not-reflect" not in invalid.text
                assert (
                    await client.get(
                        BASE + "/groups/general/history", params={**params, "page_size": 101}
                    )
                ).status_code == 422
                assert (
                    await client.get(path, params={"company_id": str(data.other_company)})
                ).status_code == 404
                assert (
                    await client.get(path, params={"company_id": str(uuid4())})
                ).status_code == 404
                resolver.context = replace(
                    ctx,
                    principal=replace(
                        ctx.principal, authentication_level=AuthenticationLevel.LEVEL_1
                    ),
                )
                assert (await client.get(path, params=params)).status_code == 403
                assert (await client.get(BASE + "/bootstrap", params=params)).status_code == 200
                for removed, route, payload in [
                    (MANAGE, path, body()),
                    (CONNECTIVITY, BASE + "/groups/connectivity", body({"host": "legacy.example"})),
                    (
                        SECRETS,
                        BASE + "/groups/integrations",
                        {
                            "secrets": [
                                {"key": "access_token", "action": "replace", "value": "secret"}
                            ],
                            "reason": "Alteração de teste",
                        },
                    ),
                ]:
                    resolver.context = replace(ctx, permissions=ctx.permissions - {removed})
                    assert (
                        await client.patch(route, params=params, json=payload, headers=headers(0))
                    ).status_code == 403
                resolver.context = replace(ctx, permissions=frozenset())
                assert (await client.get(path, params=params)).status_code == 403
                resolver.context = context(data.other_company)
                foreign = await client.get(path, params={"company_id": str(data.other_company)})
                assert foreign.json()["version"] == 0
                resolver.context = ctx
                app.state.system_settings.unit_of_work.cipher = type(cipher())()
                missing = await client.patch(
                    BASE + "/groups/integrations",
                    params=params,
                    json={
                        "secrets": [
                            {"key": "client_secret", "action": "replace", "value": "dont-reflect"}
                        ],
                        "reason": "Tentativa sem chave do servidor",
                    },
                    headers=headers(0),
                )
                assert missing.status_code == 503
                assert "dont-reflect" not in missing.text
                assert (await client.get(BASE + "/groups/integrations", params=params)).json()[
                    "version"
                ] == 0
                app.state.system_settings = None
                assert (await client.get(path, params=params)).status_code == 503
                del client.headers["Authorization"]
                assert (await client.get(path, params=params)).status_code == 401

    asyncio.run(scenario())


def test_settings_concurrent_first_write_has_one_winner_and_atomic_effects() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            app, _ = application(data)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://test", headers=headers()
            ) as client:
                barrier = asyncio.Barrier(2)

                async def update(name: str) -> int:
                    await barrier.wait()
                    return (
                        await client.patch(
                            BASE + "/groups/general",
                            params={"company_id": str(data.employee.company_id)},
                            json=body({"display_name": name}),
                            headers=headers(0),
                        )
                    ).status_code

                statuses = await asyncio.wait_for(
                    asyncio.gather(update("first"), update("second")), 20
                )
                assert sorted(statuses) == [200, 409]
            async with data.database.session() as session:
                assert (
                    await session.scalar(
                        select(func.count())
                        .select_from(SettingsRevisionModel)
                        .where(SettingsRevisionModel.company_id == data.employee.company_id)
                    )
                    == 1
                )
                with pytest.raises(SettingsError):
                    await SettingsRepository(session, data.other_company, cipher()).save(
                        Configuration(data.employee.company_id, Group.GENERAL).change(
                            {"display_name": "bad"}, (), 0
                        ),
                        expected=0,
                        actor_id=uuid4(),
                        secrets=(),
                    )
                with pytest.raises(SettingsVersionConflict):
                    await SettingsRepository(session, data.employee.company_id, cipher()).save(
                        Configuration(data.employee.company_id, Group.GENERAL),
                        expected=0,
                        actor_id=uuid4(),
                        secrets=(),
                    )

    asyncio.run(scenario())


@pytest.mark.parametrize("failure", ["audit", "outbox"])
def test_settings_effect_failure_rolls_back_root_secret_revision_and_retry_receipt(
    failure: str,
) -> None:
    from tests.integration.test_hr_application import FailingAudit, FailingOutbox

    async def scenario() -> None:
        async with hr_fixture() as data:
            uow = PostgresSettingsUnitOfWork(
                data.database,
                cipher(),
                audit=FailingAudit() if failure == "audit" else None,
                outbox=FailingOutbox() if failure == "outbox" else None,
            )
            service = SettingsService(
                SettingsAuthorization(
                    CompanyAccessService(PostgresCorporateDirectory(data.database))
                ),
                uow,
            )
            from erp.modules.system_settings.domain.configuration import SecretChange

            with pytest.raises(RuntimeError):
                await service.update(
                    context(data.employee.company_id),
                    data.employee.company_id,
                    Group.INTEGRATIONS,
                    values={},
                    secrets=(SecretChange("access_token", "replace", "sensitive"),),
                    expected=0,
                    reason="Falha de efeito transacional",
                    key=str(uuid4()),
                    metadata=Metadata(uuid4(), uuid4()),
                )
            async with data.database.session() as session:
                for model in (
                    CompanySettingsModel,
                    SettingsRevisionModel,
                    SettingsSecretModel,
                    AuditEventModel,
                ):
                    assert (
                        await session.scalar(
                            select(func.count())
                            .select_from(model)
                            .where(model.company_id == data.employee.company_id)
                        )
                        == 0
                    )
                assert (
                    await session.scalar(
                        text(
                            "SELECT count(*) FROM platform.idempotency_record WHERE scope LIKE :scope"
                        ),
                        {"scope": f"settings:{data.employee.company_id}:%"},
                    )
                    == 0
                )

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE configuration.settings_revision SET reason='Changed evidence' WHERE company_id=:company",
        "DELETE FROM configuration.settings_revision WHERE company_id=:company",
        "TRUNCATE configuration.settings_revision",
        "UPDATE configuration.company_settings SET version=version+2 WHERE company_id=:company",
        "DELETE FROM configuration.company_settings WHERE company_id=:company",
    ],
)
def test_settings_database_guards_revision_history(sql: str) -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            app, _ = application(data)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://test", headers=headers()
            ) as client:
                assert (
                    await client.patch(
                        BASE + "/groups/general",
                        params={"company_id": str(data.employee.company_id)},
                        json=body(),
                        headers=headers(0),
                    )
                ).status_code == 200
            async with data.database.session() as session, session.begin():
                with pytest.raises(IntegrityError):
                    await session.execute(text(sql), {"company": data.employee.company_id})

    asyncio.run(scenario())
