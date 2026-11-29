"""Executable payroll seams and documented source/ownership gaps."""

import ast
import sys
from pathlib import Path
from typing import Any, cast

from erp.modules.payroll.contracts import (
    ClosedTimePeriodSnapshot,
    EmployeePayrollSnapshot,
    PayrollPaymentInstruction,
)
from tests.unit.test_architecture_boundaries import imported_modules

ROOT = Path(__file__).resolve().parents[4]
MODULE = ROOT / "erp/modules/payroll"


def test_pure_domain_uses_only_stdlib_and_its_own_domain() -> None:
    for source in (MODULE / "domain").glob("*.py"):
        imports = imported_modules(source.read_text(encoding="utf-8"))
        assert all(
            name.startswith("erp.modules.payroll.domain")
            or name.split(".")[0] in sys.stdlib_module_names
            for name in imports
        )
        tree = ast.parse(source.read_text(encoding="utf-8"))
        assert not any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"now", "today", "uuid4", "commit", "rollback"}
            for node in ast.walk(tree)
        )


def test_context_imports_are_public_and_no_other_owner_imports_payroll_privates() -> None:
    for source in MODULE.rglob("*.py"):
        assert all(
            not name.startswith("erp.modules.")
            or name.startswith(
                (
                    "erp.modules.payroll.",
                    "erp.modules.admin.contracts",
                    "erp.modules.hr.contracts",
                    "erp.modules.finance.payroll_contracts",
                )
            )
            for name in imported_modules(source.read_text(encoding="utf-8"))
        )
    for source in (ROOT / "erp/modules").rglob("*.py"):
        if MODULE not in source.parents:
            assert all(
                not name.startswith("erp.modules.payroll")
                or name.startswith("erp.modules.payroll.contracts")
                for name in imported_modules(source.read_text(encoding="utf-8"))
            )
    for contract in (ClosedTimePeriodSnapshot, EmployeePayrollSnapshot, PayrollPaymentInstruction):
        assert cast(Any, contract).__dataclass_params__.frozen


def test_repositories_and_serializers_never_own_transactions_or_private_hr_models() -> None:
    for source in (MODULE / "infrastructure").glob("*.py"):
        if source.name == "unit_of_work.py":
            continue
        tree = ast.parse(source.read_text(encoding="utf-8"))
        assert not any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and (
                node.func.attr in {"commit", "rollback", "begin_nested"}
                or (node.func.attr == "begin"
                and isinstance(node.func.value, ast.Attribute)
                and node.func.value.attr == "session")
            )
            for node in ast.walk(tree)
        )
    ports = (MODULE / "application/persistence.py").read_text(encoding="utf-8")
    assert not any(
        name.startswith(("sqlalchemy", "fastapi", "pydantic")) or ".infrastructure" in name
        for name in imported_modules(ports)
    )


def test_adrs_preserve_numbering_actual_source_gaps_and_no_fake_payment_or_esocial() -> None:
    calculation = (ROOT / "docs/adr/0203-payroll-domain-and-statutory-tables.md").read_text(
        encoding="utf-8"
    )
    closure = (ROOT / "docs/adr/0204-payroll-closure-sod-and-treasury-contracts.md").read_text(
        encoding="utf-8"
    )
    for requirement in (
        "M20/RH",
        "M21",
        "TimePeriodClosed atual não contém",
        "bank_seconds",
        "2027",
        "988,07",
        "company_id",
        "607,20",
        "Mypy/Ruff",
        "0064",
    ):
        assert requirement in calculation
    for requirement in (
        "SOD_VIOLATION",
        "M12",
        "PAID",
        "Nível 3",
        "Outbox",
        "Inbox",
        "versões substituídas",
        "payroll.batch.close",
        "MDM",
    ):
        assert requirement in closure
