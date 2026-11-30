"""Conformance links documentation to actual routes, grants, privacy and explicit scope gaps."""

import re
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute

from erp.modules.payroll.api.esocial_routes import router
from erp.modules.payroll.application.permissions import payroll_permission_registry

RUNBOOK = Path("docs/esocial-reconciliation-runbook.md")


@pytest.mark.parametrize(
    "required",
    [
        "0068 → 0067 → 0068",
        "Cache-Control: no-store",
        "MFA nível 3",
        "company_id",
        "If-Match",
        "Idempotency-Key",
        "Local Storage",
        "Session Storage",
        "pagehide",
        "SHA-256",
        "Decimal",
        "S-5001",
        "S-5002",
        "S-5003",
        "S-5011",
        "S-5013",
        "NOT_PERFORMED",
        "STRUCTURAL_S1_3",
        "INCOMPLETE",
        "RUBRIC_DETAIL_REQUIRES_SOURCE_S1200_S1210",
        "vrCpSeg",
        "vrDescCP",
        "rollback",
        "append-only",
        "A1",
        "procuração",
        "at-least-once",
    ],
)
def test_esocial_runbook_covers_operation_privacy_recovery_and_actual_limitations(
    required: str,
) -> None:
    assert required in " ".join(RUNBOOK.read_text(encoding="utf8").split())


def test_esocial_documented_routes_and_grants_match_code() -> None:
    content = RUNBOOK.read_text(encoding="utf8")
    documented = {
        (method, router.prefix + path)
        for method, path in re.findall(r"^\| `([A-Z]+) ([^`]+)`", content, re.M)
    }
    actual = {
        (method, r.path)
        for r in router.routes
        if isinstance(r, APIRoute)
        for method in r.methods or ()
    }
    assert actual == documented
    codes = {
        str(p.code)
        for p in payroll_permission_registry().all()
        if str(p.code).startswith("payroll.esocial.")
    }
    assert codes == set(re.findall(r"^\| `(payroll\.esocial\.[a-z]+)`", content, re.M))
    app = FastAPI()
    app.include_router(router)
    for operations in app.openapi()["paths"].values():
        for op in operations.values():
            assert op["security"] == [{"HTTPBearer": []}]
            assert any(p["name"] == "company_id" and p["required"] for p in op["parameters"])
            assert (
                op["responses"]["403"]["content"]["application/json"]["schema"]["$ref"]
                == "#/components/schemas/ErrorEnvelope"
            )


def test_esocial_ui_keeps_credentials_in_memory_and_uses_text_nodes() -> None:
    source = Path("erp/apps/web/static/payroll/esocial/cockpit/esocial.js").read_text(
        encoding="utf8"
    )
    for forbidden in ("localStorage", "sessionStorage", "innerHTML"):
        assert forbidden not in source
    assert 'credentials:"omit"' in source
    assert 'window.addEventListener("pagehide"' in source
