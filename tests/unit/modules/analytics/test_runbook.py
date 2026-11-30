"""Operational M21 closure must describe the real topology, coverage and recovery paths."""

from pathlib import Path


def test_analytics_runbook_covers_security_sources_recovery_and_read_contracts() -> None:
    document = Path("docs/analytics-runbook.md").read_text(encoding="utf-8")
    for heading in (
        "## Escopo operacional",
        "## Implantação no servidor",
        "## Operação diária e filtros",
        "## Contratos REST",
        "## RBAC e MFA",
        "## Ingestão, idempotência e recuperação",
        "## Cobertura e lacunas de fontes",
        "## Validação e evidências",
    ):
        assert heading in document
    for token in (
        "0070",
        "0069",
        "alembic -n analytics",
        "NOSUPERUSER NOBYPASSRLS",
        "Cache-Control: no-store",
        "If-None-Match",
        "If-Match",
        "MFA nível 3",
        "FOR UPDATE SKIP",
        "READ ONLY",
        "REPEATABLE READ",
        "Inbox",
        "correlation_id",
        "DLQ",
        "RECEIVABLES_UNAVAILABLE",
        "REVENUE_INCOMPLETE",
        "EMPLOYER_CHARGES_UNAVAILABLE",
        "VOIDED",
        "EA",
        "analytics.dashboard.read",
        "analytics.margin.read",
        "/api/v1/analytics/metrics",
        "/api/v1/analytics/snapshots",
        "/ui/analytics/cockpit",
        "exclusivamente em memória",
    ):
        assert token in document
    adr = Path("docs/adr/0211-m21-api-ingestion-and-source-coverage.md").read_text(encoding="utf-8")
    for token in ("company_id", "READ MODEL", "REPEATABLE READ", "0070", "Outbox", "ACK", "M20"):
        assert token in adr
    closure = Path("docs/analytics-closure.md").read_text(encoding="utf-8")
    assert "Limites de prontidão" in closure
    assert "INCOMPLETE" in closure
