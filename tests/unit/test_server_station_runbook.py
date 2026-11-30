"""Deployment documentation must describe the delivered security and operational gates."""

from pathlib import Path

import pytest


@pytest.mark.parametrize(
    "required",
    [
        "DEPLOYMENT_PROFILE=server",
        "SYSTEM_SETTINGS_KEYRING_JSON",
        "SYSTEM_SETTINGS_ACTIVE_KEY_ID",
        "API_ALLOWED_HOSTS",
        "API_CORS_ORIGINS",
        "SERVER_TRUSTED_PROXY_IPS",
        "SecurityContextResolver",
        "settings.bootstrap.read",
        "settings.diagnostics.read",
        "MFA nível 3",
        "company_id",
        "0068",
        "--factory",
        "!override",
        "127.0.0.1",
        "sem Local Storage",
        "Session Storage",
        "pagehide",
        "Cache-Control",
        "backup",
        "restore",
        "SERVER_STARTUP_CHECK_FAILED",
        "direct_database_access=false",
        "infrastructure_secrets=false",
        "503",
        "certificado",
        "firewall",
        "duas máquinas físicas",
        "não modifica",
    ],
)
def test_deployment_runbook_covers_actual_contracts_and_limits(required: str) -> None:
    source = " ".join(
        Path("docs/server-station-deployment-runbook.md").read_text(encoding="utf8").split()
    )
    assert required in source


def test_server_station_templates_separate_server_secrets_from_clients() -> None:
    import json

    station = json.loads(Path("deploy/station.example.json").read_text(encoding="utf8"))
    assert set(station) == {"server_url"}
    server = Path("deploy/server.env.example").read_text(encoding="utf8")
    assert "DEV_AUTH_ENABLED=false" in server
    assert "SYSTEM_SETTINGS_KEYRING_JSON={}" in server
    assert "SERVER_BIND_HOST=127.0.0.1" in server
