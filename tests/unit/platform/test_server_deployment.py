"""Ingress, active key, bounded startup and thin-station contracts."""

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from erp.apps.api.app import create_app
from erp.apps.api.server_composition import compose_server_readiness
from erp.modules.system_settings.domain.catalog import SettingsSecretUnavailable
from erp.modules.system_settings.infrastructure.cipher import SettingsCipher
from erp.platform.config import Settings
from erp.platform.config.deployment import origin, server_profile
from erp.platform.deployment.readiness import ServerReadiness
from scripts.open_erp_station import station_url
from tests.unit.apps.api.test_health import AvailableDatabase

KEYRING = '{"primary":"a2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2s="}'


def central(**overrides: Any) -> Settings:
    return Settings(
        **{
            "_env_file": None,
            "deployment_profile": "server",
            "environment": "test",
            "server_public_url": "http://erp.test",
            "api_allowed_hosts": ("erp.test",),
            "redis_password": SecretStr("private-cache-password"),
            "postgres_password": SecretStr("private-database-password"),
            "rabbitmq_default_pass": SecretStr("private-broker-password"),
            "system_settings_keyring_json": SecretStr(KEYRING),
            **overrides,
        },
    )


async def up() -> None:
    return None


async def down() -> None:
    raise OSError("secret-infrastructure-value")


def checks(**overrides: Any) -> ServerReadiness:
    return ServerReadiness(
        {
            name: overrides.get(name, up)
            for name in ("keyring", "postgresql", "rabbitmq", "redis", "authentication")
        },
        timeout=0.1,
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"api_allowed_hosts": ()},
        {"api_allowed_hosts": ("*",)},
        {"api_allowed_hosts": ("*.test",)},
        {"api_allowed_hosts": ("bad..host",)},
        {"api_allowed_hosts": ("https://erp.test",)},
        {"api_cors_origins": ("*",)},
        {"api_cors_origins": ("https://client.test/",)},
        {"api_cors_origins": ("https://client.test/path",)},
        {"api_cors_origins": ("https://u:password@client.test",)},
        {"api_cors_origins": ("https://client.test?token=x",)},
        {"api_cors_origins": ("https://client.test#x",)},
        {"server_public_url": "http://erp.test:0"},
        {"server_public_url": "http://erp.test:invalid"},
        {"server_public_url": "http://evil.test"},
        {"server_public_url": "http://erp.\ntest"},
        {"server_trusted_proxy_ips": ("*",)},
        {"server_trusted_proxy_ips": ("0.0.0.0/0",)},
        {"server_trusted_proxy_ips": ("::/0",)},
        {"redis_password": SecretStr("")},
        {"debug": True},
        {"deployment_profile": "station"},
        {"environment": "production"},
    ],
)
def test_central_ingress_rejects_unsafe_configuration(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        central(**overrides)


def test_profiles_origin_and_production_cannot_silently_disable_checks() -> None:
    assert not server_profile(Settings(_env_file=None))  # type: ignore[call-arg]
    assert server_profile(central())
    assert origin("https://erp.test/", tls_required=True) == "https://erp.test"
    assert server_profile(
        central(
            environment="production",
            server_public_url="https://erp.test",
            deployment_profile="development",
        )
    )
    assert central(server_trusted_proxy_ips=("10.0.0.4/32",)).server_trusted_proxy_ips


def test_active_key_self_check_requires_active_material() -> None:
    SettingsCipher(KEYRING).validate_active()
    with pytest.raises(SettingsSecretUnavailable):
        SettingsCipher().validate_active()
    with pytest.raises(SettingsSecretUnavailable):
        SettingsCipher(KEYRING, "missing").validate_active()


def test_factory_revalidates_model_copy_and_errors_do_not_reflect_secrets() -> None:
    with pytest.raises(ValidationError):
        create_app(central().model_copy(update={"api_allowed_hosts": ("*",)}), AvailableDatabase())
    with pytest.raises(ValidationError) as caught:
        central(server_public_url="invalid", redis_password="must-never-be-reflected")
    assert "must-never-be-reflected" not in str(caught.value)


def test_readiness_collects_failures_sanitizes_and_bounds_hanging_probes() -> None:
    async def hanging() -> None:
        await asyncio.Event().wait()

    async def run() -> None:
        service = checks(rabbitmq=down, redis=hanging)
        result = await asyncio.wait_for(service.snapshot(), 1)
        assert dict(result.checks)["rabbitmq"] == "down"
        assert dict(result.checks)["redis"] == "down"
        assert "secret" not in json.dumps(result.public())
        with pytest.raises(RuntimeError, match="rabbitmq,redis"):
            await service.require_ready()
        await checks().require_ready()
        task = asyncio.create_task(checks(redis=hanging).snapshot())
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    with pytest.raises(ValueError, match="bounded"):
        ServerReadiness({}, timeout=1)
    with pytest.raises(ValueError, match="bounded"):
        ServerReadiness(checks().probes, timeout=16)


def test_server_lifespan_blocks_failure_and_disposes_database() -> None:
    class TrackedDatabase(AvailableDatabase):
        closed = False

        async def dispose(self) -> None:
            self.closed = True

    database = TrackedDatabase()
    app = create_app(central(), database, server_readiness=checks(keyring=down))
    with (
        pytest.raises(RuntimeError, match="SERVER_STARTUP_CHECK_FAILED: keyring"),
        TestClient(app, base_url="http://erp.test"),
    ):
        pytest.fail("Unready server must never start.")
    assert database.closed


def test_server_liveness_survives_dependency_loss_readiness_and_ingress_are_enforced() -> None:
    service = checks()
    app = create_app(
        central(api_cors_origins=("https://station.test",)),
        AvailableDatabase(),
        server_readiness=service,
    )

    @app.get("/unexpected-failure")
    async def unexpected() -> None:
        raise RuntimeError("internal exception")

    with TestClient(app, base_url="http://erp.test", raise_server_exceptions=False) as client:
        assert client.get("/health/ready").json()["status"] == "ready"
        service.probes["rabbitmq"] = down
        response = client.get("/health/ready")
        assert response.status_code == 503
        assert response.headers["cache-control"] == "no-store"
        assert response.json()["checks"]["rabbitmq"] == "down"
        assert client.get("/health/live").json() == {"status": "alive"}
        assert client.get("/health/live", headers={"Host": "evil.test"}).status_code == 400
        preflight = client.options(
            "/api/v1/settings/bootstrap",
            headers={
                "Origin": "https://station.test",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "Authorization,If-Match",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-origin"] == "https://station.test"
        assert "access-control-allow-credentials" not in preflight.headers
        assert (
            client.options(
                "/health/live",
                headers={"Origin": "https://evil.test", "Access-Control-Request-Method": "GET"},
            ).status_code
            == 400
        )
        error = client.get("/unexpected-failure", headers={"Origin": "https://station.test"})
        assert error.status_code == 500
        assert error.headers["access-control-allow-origin"] == "https://station.test"


def test_identity_and_keyring_composition_are_checked_without_reflecting_configuration() -> None:
    service = compose_server_readiness(
        central(system_settings_keyring_json=SecretStr("{}")), AvailableDatabase(), None
    )

    async def run() -> None:
        service.probes["rabbitmq"] = up
        service.probes["redis"] = up
        snapshot = await service.snapshot()
        assert dict(snapshot.checks)["keyring"] == "down"
        assert dict(snapshot.checks)["authentication"] == "down"

    asyncio.run(run())


@pytest.mark.parametrize(
    "value",
    [
        {},
        {"server_url": "https://erp.test", "postgres_password": "private"},
        {"server_url": "http://erp.test"},
        {"server_url": "https://u:p@erp.test"},
        {"server_url": "https://erp.test/path"},
        {"server_url": "https://erp.test?token=x"},
        {"server_url": "https://erp.test#x"},
        {"server_url": None},
        [],
        {"server_url": "https://erp.test:invalid"},
        {"server_url": "https://erp.\ntest"},
    ],
)
def test_station_accepts_only_server_origin_and_no_infrastructure_fields(value: Any) -> None:
    with pytest.raises(ValueError, match="trusted ERP"):
        station_url(json.dumps(value))


def test_station_launcher_is_stdlib_only_and_bootstrap_page_is_ephemeral() -> None:
    assert station_url('{"server_url":"https://erp.test/"}') == "https://erp.test/ui/station/"
    assert station_url('{"server_url":"http://127.0.0.1:8000"}', local_http=True).endswith(
        "/ui/station/"
    )
    source = Path("scripts/open_erp_station.py").read_text(encoding="utf8")
    assert "import sqlalchemy" not in source
    assert "erp.platform" not in source
    client = Path("erp/apps/web/static/station/station.js").read_text(encoding="utf8")
    for forbidden in ("localStorage", "sessionStorage", "innerHTML", "document.cookie"):
        assert forbidden not in client
    assert 'credentials:"omit"' in client
    assert 'redirect:"error"' in client
