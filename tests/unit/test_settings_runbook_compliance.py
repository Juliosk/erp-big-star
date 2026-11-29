"""Documentation contracts checked against real routes and registered grants."""

import re
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute

from erp.modules.system_settings.api.routes import router
from erp.modules.system_settings.application.permissions import settings_permission_registry

RUNBOOK = Path("docs/settings-runbook.md")


@pytest.mark.parametrize(
    "required",
    [
        "0067 → 0066 → 0067",
        "Cache-Control: no-store",
        "If-Match",
        "Idempotency-Key",
        "VERSION_CONFLICT",
        "Local Storage",
        "Session Storage",
        "pagehide",
        "Nível 3",
        "AES-256-GCM",
        "SYSTEM_SETTINGS_KEYRING_JSON",
        "allowlist",
        "PostgreSQL principal",
        "CompanySettingsUpdated",
        "rollback",
        "Audit",
        "Outbox",
        "sem drift",
        "station",
        "24 horas",
    ],
)
def test_settings_runbook_covers_operations_security_recovery(required: str) -> None:
    assert required in " ".join(RUNBOOK.read_text(encoding="utf8").split())


def test_settings_documented_routes_and_grants_are_exact() -> None:
    content = RUNBOOK.read_text(encoding="utf8")
    actual = {
        (method, route.path)
        for route in router.routes
        if isinstance(route, APIRoute)
        for method in (route.methods or ())
    }
    documented = {
        (method, router.prefix + path)
        for method, path in re.findall(r"^\| `([A-Z]+) ([^`]+)`", content, re.M)
    }
    assert actual == documented
    assert set(re.findall(r"^\| `(settings\.[a-z_]+\.[a-z_]+)`", content, re.M)) == {
        str(p.code) for p in settings_permission_registry().all()
    }
    app = FastAPI()
    app.include_router(router)
    for operations in app.openapi()["paths"].values():
        for operation in operations.values():
            assert operation["security"] == [{"HTTPBearer": []}]
            assert any(p["name"] == "company_id" and p["required"] for p in operation["parameters"])
            assert (
                operation["responses"]["403"]["content"]["application/json"]["schema"]["$ref"]
                == "#/components/schemas/ErrorEnvelope"
            )


def test_settings_ui_uses_memory_credentials_and_relative_server_endpoints() -> None:
    source = Path("erp/apps/web/static/settings/cockpit/settings.js").read_text(encoding="utf8")
    assert "localStorage" not in source
    assert "sessionStorage" not in source
    assert 'credentials:"omit"' in source
    assert 'window.addEventListener("pagehide"' in source
    assert 'new URL("/api/v1/"+path,location.origin)' in source
    assert "innerHTML" not in source
