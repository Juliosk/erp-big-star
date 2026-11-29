"""Executable completeness requirements for governed payroll operations."""

from pathlib import Path

import pytest


@pytest.mark.parametrize(
    "contract",
    [
        "TimePeriodClosed",
        "CLASSIFICATION_REQUIRED",
        "LEGACY",
        "SOD_VIOLATION",
        "STEP_UP_REQUIRED",
        "company_id",
        "If-Match",
        "Idempotency-Key",
        "no-store",
        "EMPLOYEE",
        "CPF",
        "PENDING_APPROVAL",
        "CLOSED não significa PAID",
        "0066 → 0065 → 0066",
        "M21 continua Analytics",
        "DLQ",
        "ACK ocorre após commit",
        "histórico tributário",
        "2027",
        "eSocial",
        "PIX",
        "banco de horas",
        "payroll.batch.read",
        "payroll.stub.read",
        "payroll.table.manage",
        "payroll.rubric.manage",
        "payroll.batch.prepare",
        "payroll.batch.adjust",
        "payroll.batch.approve",
        "payroll.batch.close",
        "Web Storage",
    ],
)
def test_payroll_runbook_preserves_operational_contracts(contract: str) -> None:
    content = Path("docs/payroll-runbook.md").read_text(encoding="utf-8")
    assert contract in " ".join(content.split())
