"""Runbook completeness is tied to the actual MDM API, permissions and event contract."""

import ast
import re
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute

from erp.modules.master_data.api.routes import router
from erp.modules.master_data.application.permissions import mdm_permission_registry

ROOT = Path(__file__).resolve().parents[2]
RUNBOOK = ROOT / "docs" / "master-data-runbook.md"
MODULE = ROOT / "erp" / "modules" / "master_data"


@pytest.mark.parametrize(
    "required",
    [
        "Cache-Control: no-store",
        "Local Storage",
        "Session Storage",
        "pagehide",
        "Nível 3",
        "DEV_AUTH_AUTHENTICATION_LEVEL=LEVEL_1",
        "mdm.partner.create` + `mdm.partner.role_manage",
        "company_id",
        "If-Match",
        "ETag",
        "428",
        "CNPJ alfanumérico",
        "DVs por banco depois",
        "DICT",
        "M23",
        "dual write",
        "Folha",
        "FORA DO SLICE",
        "rollback",
        "state_fingerprint",
        "request/correlation IDs",
        "0064 → 0063 → 0064",
        "Idempotency-Key",
        "at-least-once",
        "Inbox",
    ],
)
def test_runbook_covers_security_operations_recovery_and_explicit_gaps(required: str) -> None:
    assert required in " ".join(RUNBOOK.read_text(encoding="utf-8").split())


def test_documented_routes_and_permissions_match_the_actual_contract() -> None:
    content = RUNBOOK.read_text(encoding="utf-8")
    documented = {
        (method, router.prefix + path)
        for method, path in re.findall(r"^\| `([A-Z]+) ([^`]+)`", content, re.MULTILINE)
    }
    actual = {
        (method, route.path)
        for route in router.routes
        if isinstance(route, APIRoute)
        for method in (route.methods or ())
    }
    assert documented == actual
    permissions = set(re.findall(r"^\| `(mdm\.[a-z_]+\.[a-z_]+)`", content, re.MULTILINE))
    assert permissions == {str(permission.code) for permission in mdm_permission_registry().all()}


def test_all_published_mdm_event_types_are_documented() -> None:
    events = {
        node.value
        for path in (MODULE / "application").glob("*.py")
        for call in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(call, ast.Call)
        for node in [*call.args, *(item.value for item in call.keywords if item.arg == "event")]
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and re.fullmatch(r"(?:BusinessPartner|BankAccount)[A-Z][A-Za-z]+", node.value)
    }
    assert len(events) == 9
    content = RUNBOOK.read_text(encoding="utf-8")
    assert all(f"`{event}`" in content for event in events)


def test_openapi_uses_official_error_envelope_and_bearer_company_contracts() -> None:
    application = FastAPI()
    application.include_router(router)
    specification = application.openapi()
    for path, operations in specification["paths"].items():
        for operation in operations.values():
            assert operation["security"] == [{"HTTPBearer": []}]
            assert any(
                parameter["name"] == "company_id" and parameter["required"]
                for parameter in operation["parameters"]
            )
            for status in ("400", "401", "403", "404", "409", "422", "428", "500", "503"):
                schema = operation["responses"][status]["content"]["application/json"]["schema"]
                assert schema["$ref"] == "#/components/schemas/ErrorEnvelope", (path, status)


def test_closure_scope_and_relative_document_links_are_consistent() -> None:
    report = ROOT / "docs" / "master-data-closure.md"
    content = report.read_text(encoding="utf-8")
    for required in (
        "227\u2013229",
        "0064 (head)",
        "Folha/DP",
        "FORA DO SLICE",
        "sem drift",
        "M23",
    ):
        assert required in content
    for document in (RUNBOOK, report):
        for target in re.findall(r"\]\(([^)]+)\)", document.read_text(encoding="utf-8")):
            destination = (document.parent / target.split("#", maxsplit=1)[0]).resolve()
            assert destination.is_relative_to(ROOT)
            assert destination.exists()
