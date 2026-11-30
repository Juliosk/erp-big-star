"""Real PostgreSQL/AMQP/Redis: station bootstrap, tenant authorization and degraded readiness."""

import asyncio
from dataclasses import replace

import httpx2 as httpx
import pytest

from erp.apps.api.app import create_app
from erp.modules.admin.domain import AuthenticationLevel
from erp.modules.system_settings.application.permissions import BOOTSTRAP, DIAGNOSTICS
from erp.platform.config.deployment import DeploymentProfile
from erp.platform.deployment.probes import CentralDependencyProbes
from tests.integration.test_hr_repository import hr_fixture
from tests.integration.test_system_settings_api import application, headers

pytestmark = pytest.mark.integration


def test_server_compose_profile_preserves_volumes_and_removes_public_binds() -> None:
    from scripts.check_server_compose import main

    main()


def test_station_bootstrap_and_admin_diagnostics_with_real_dependencies() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            prepared, resolver = application(data)
            settings = prepared.state.settings.model_copy(
                update={
                    "deployment_profile": DeploymentProfile.SERVER,
                    "server_public_url": "http://testserver",
                    "api_allowed_hosts": ("testserver",),
                }
            )
            app = create_app(settings, data.database, security_context_resolver=resolver)
            params = {"company_id": str(data.employee.company_id)}
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app),
                    base_url="http://testserver",
                    headers=headers(),
                ) as client,
            ):
                ready = await client.get("/health/ready")
                assert ready.status_code == 200, ready.text
                assert set(ready.json()["checks"].values()) == {"up"}
                diagnostic = await client.get("/api/v1/settings/diagnostics", params=params)
                assert diagnostic.status_code == 200, diagnostic.text
                assert diagnostic.headers["cache-control"] == "no-store"
                assert set(diagnostic.json()["checks"]) == {
                    "keyring",
                    "postgresql",
                    "rabbitmq",
                    "redis",
                    "authentication",
                }
                assert "password" not in diagnostic.text
                assert settings.postgres_host not in diagnostic.text
                bootstrap = await client.get("/api/v1/settings/bootstrap", params=params)
                assert bootstrap.json()["connection"] == {
                    "mode": "server_api",
                    "direct_database_access": False,
                    "infrastructure_secrets": False,
                }
                assert "connectivity" not in bootstrap.json()["groups"]
                assert "integrations" not in bootstrap.json()["groups"]
                assert (
                    await client.get(
                        "/api/v1/settings/diagnostics",
                        params={"company_id": str(data.other_company)},
                    )
                ).status_code == 404
                original = resolver.context
                resolver.context = replace(original, permissions=frozenset({BOOTSTRAP}))
                assert (
                    await client.get("/api/v1/settings/bootstrap", params=params)
                ).status_code == 200
                assert (
                    await client.get("/api/v1/settings/diagnostics", params=params)
                ).status_code == 403
                resolver.context = replace(
                    original,
                    principal=replace(
                        original.principal, authentication_level=AuthenticationLevel.LEVEL_1
                    ),
                    permissions=frozenset({BOOTSTRAP, DIAGNOSTICS}),
                )
                assert (
                    await client.get("/api/v1/settings/diagnostics", params=params)
                ).status_code == 403
                resolver.context = original

                async def failed() -> None:
                    raise ConnectionError("do-not-reflect-server-password")

                app.state.server_readiness.probes["redis"] = failed
                degraded = await client.get("/health/ready")
                assert degraded.status_code == 503
                assert degraded.json()["checks"]["redis"] == "down"
                assert (await client.get("/health/live")).status_code == 200
                assert (
                    "do-not-reflect"
                    not in (await client.get("/api/v1/settings/diagnostics", params=params)).text
                )
                assert (
                    await client.get(
                        "/api/v1/settings/diagnostics",
                        params=params,
                        headers={"Authorization": "Bearer invalid"},
                    )
                ).status_code == 401

    asyncio.run(scenario())


def test_real_cache_probe_rejects_wrong_password_without_writing_business_data() -> None:
    from pydantic import SecretStr

    from erp.platform.config import get_settings

    async def scenario() -> None:
        probes = CentralDependencyProbes(
            get_settings().model_copy(
                update={"redis_password": SecretStr("invalid-readiness-test-password")}
            )
        )
        with pytest.raises(RuntimeError, match="Cache probe failed"):
            await asyncio.wait_for(probes.redis(), 3)

    asyncio.run(scenario())
