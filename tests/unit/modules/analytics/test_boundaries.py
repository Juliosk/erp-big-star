"""M21 cannot become an operational dependency or share transactional metadata."""

import ast
import sys
from pathlib import Path

from erp.modules.analytics.application.permissions import analytics_permission_registry
from erp.modules.analytics.domain.metrics import MetricCode


def imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf8"))
    return [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)] + [
        name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names
    ]


def test_domain_is_stdlib_only_and_application_uses_only_public_m1_contracts() -> None:
    root = Path("erp/modules/analytics")
    for path in (root / "domain").glob("*.py"):
        assert all(
            name.startswith("erp.modules.analytics.domain")
            or name.split(".")[0] in sys.stdlib_module_names
            for name in imports(path)
        )
    for path in (root / "application").glob("*.py"):
        assert not any(
            name.startswith(("sqlalchemy", "fastapi", "pydantic")) or ".infrastructure" in name
            for name in imports(path)
        )
    for path in Path("erp/modules").glob("*/**/*.py"):
        if "analytics" not in path.parts:
            assert not any(name.startswith("erp.modules.analytics") for name in imports(path))


def test_adrs_cover_boundaries_every_metric_and_registered_permission() -> None:
    architecture = Path("docs/adr/0209-m21-read-only-analytics-boundaries.md").read_text(
        encoding="utf8"
    )
    semantics = Path("docs/adr/0210-m21-kpi-semantics-and-access.md").read_text(encoding="utf8")
    for token in (
        "erp_analytics",
        "fisicamente separado",
        "company_id",
        "RLS",
        "0068",
        "Inbox",
        "M21",
        "M20",
    ):
        assert token in architecture
    for code in MetricCode:
        assert code.value in semantics
    for permission in analytics_permission_registry().all():
        assert str(permission.code) in semantics
    assert "0069" in Path("docs/analytics-persistence-runbook.md").read_text(encoding="utf8")


def test_analytical_metadata_transaction_boundaries_and_runbook_are_explicit() -> None:
    from erp.modules.analytics.infrastructure import ingestion_models  # noqa: F401
    from erp.modules.analytics.infrastructure.models import AnalyticsBase
    from erp.platform.database import Base

    assert AnalyticsBase.metadata is not Base.metadata
    assert set(AnalyticsBase.metadata.tables) == {
        "fact.evidence_snapshot",
        "semantic.projection",
        "semantic.kpi_snapshot",
        "analytics_admin.audit_log",
        "analytics_admin.inbox_event",
        "analytics_admin.source_cursor",
        "analytics_admin.refresh_job",
    }
    assert set(AnalyticsBase.metadata.tables).isdisjoint(Base.metadata.tables)
    tree = ast.parse(
        Path("erp/modules/analytics/infrastructure/repository.py").read_text(encoding="utf8")
    )
    assert not any(
        isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr in {"commit", "rollback"}
        for n in ast.walk(tree)
    )
    runbook = Path("docs/analytics-persistence-runbook.md").read_text(encoding="utf8")
    for token in (
        "0069 → 0068 → 0069",
        "alembic -n analytics",
        "NOSUPERUSER NOBYPASSRLS",
        "Decimal",
        "SHA-256",
        "RLS",
        "MFA 3",
        "INCOMPLETE",
        "company_id",
    ):
        assert token in runbook
