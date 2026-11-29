"""Executable compatibility scope and ownership contracts."""

import ast
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    "contract",
    [
        "PostgreSQL",
        "company_id",
        "Decimal",
        "Firebird 2.5",
        "allowlist",
        "READ ONLY",
        "ApplicationIntent=ReadOnly",
        "não aplica retry automático",
        "timezone",
        "ODS",
        "factory reset",
        "migrations",
        "TrustServerCertificate=no",
    ],
)
def test_runbook_declares_controls_and_external_engine_homologation_gates(contract: str) -> None:
    content = Path("docs/database-compatibility-runbook.md").read_text(encoding="utf-8")
    assert contract in " ".join(content.split())


def test_vendor_error_classification_is_centralized_instead_of_spread_across_owners() -> None:
    for path in Path("erp/modules").rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        assert 'getattr(error.orig, "sqlstate", None)' not in source
        if "erp.platform.database.errors" in source:
            assert path.parent.name == "infrastructure"


def test_compatibility_has_no_external_writes_or_domain_dependencies() -> None:
    source = Path("erp/platform/database/compatibility.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    assert not any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"commit", "insert", "update", "delete", "create_all", "drop_all"}
        for node in ast.walk(tree)
    )
    assert "erp.modules" not in source
