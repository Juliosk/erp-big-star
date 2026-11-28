"""MDM architectural seams and canonical ownership are executable constraints."""

import ast
from pathlib import Path

from tests.unit.test_architecture_boundaries import imported_modules

ROOT = Path(__file__).resolve().parents[4]
MODULE = ROOT / "erp" / "modules" / "master_data"


def test_mdm_imports_only_its_own_context_or_public_m1_contracts() -> None:
    allowed = ("erp.modules.master_data.", "erp.modules.admin.contracts")
    violations = [
        (str(source.relative_to(ROOT)), imported)
        for source in MODULE.rglob("*.py")
        for imported in imported_modules(source.read_text(encoding="utf-8"))
        if imported.startswith("erp.modules.") and not imported.startswith(allowed)
    ]
    assert violations == []


def test_other_owners_cannot_import_mdm_private_domain_or_adapters() -> None:
    violations = [
        (str(source.relative_to(ROOT)), imported)
        for source in (ROOT / "erp" / "modules").rglob("*.py")
        if MODULE not in source.parents
        for imported in imported_modules(source.read_text(encoding="utf-8"))
        if imported.startswith("erp.modules.master_data")
        and not imported.startswith("erp.modules.master_data.contracts")
    ]
    assert violations == []


def test_mdm_repositories_never_own_transactions_and_ports_never_import_adapters() -> None:
    violations: list[tuple[str, int, str]] = []
    for source in (MODULE / "infrastructure").glob("*repository.py"):
        tree = ast.parse(source.read_text(encoding="utf-8"))
        violations.extend(
            (source.name, node.lineno, node.func.attr)
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"commit", "rollback", "begin", "begin_nested"}
        )
    assert violations == []
    ports = (MODULE / "application" / "repositories.py").read_text(encoding="utf-8")
    assert not any(
        imported.startswith(("sqlalchemy", "fastapi", "pydantic")) or ".infrastructure" in imported
        for imported in imported_modules(ports)
    )


def test_approved_adrs_record_coexistence_structural_limits_and_future_boundaries() -> None:
    partner = (ROOT / "docs" / "adr" / "0201-mdm-business-partners.md").read_text(encoding="utf-8")
    banking = (ROOT / "docs" / "adr" / "0202-mdm-banking-and-pix.md").read_text(encoding="utf-8")
    for requirement in (
        "company_id",
        "M23",
        "dual write",
        "CNPJ",
        "ASCII menos 48",
        "version",
        "Mypy",
        "Ruff",
    ):
        assert requirement in partner
    for requirement in (
        "validação estrutural agora; DVs por banco depois",
        "DICT",
        "77",
        "CNAB",
        "M12",
        "Nível 3",
        "titularidade",
        "repr",
        "Folha/DP",
    ):
        assert requirement in banking
