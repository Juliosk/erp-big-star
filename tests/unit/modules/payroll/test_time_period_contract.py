"""Unclassified, malformed or double-paid RH summaries cannot become payroll input."""

from copy import deepcopy
from typing import Any

import pytest

from erp.modules.payroll.application.time_period import parse_time_period
from erp.modules.payroll.domain import PayrollError
from tests.unit.modules.payroll.event_samples import enriched
from tests.unit.modules.payroll.samples import COMPANY


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("schema_version", True),
        ("authorized_by", None),
        ("authorized_by", "00000000-0000-0000-0000-000000000000"),
        ("readiness", "CLASSIFICATION_REQUIRED"),
    ],
)
def test_extension_authority_and_schema_cannot_be_forged(key: str, value: Any) -> None:
    event = enriched(COMPANY)
    payload = deepcopy(event.payload)
    payload["payroll_summary"][key] = value
    with pytest.raises(PayrollError):
        parse_time_period(COMPANY, event.message_id, payload)


@pytest.mark.parametrize(
    ("key", "value"), [("night_seconds", 40000), ("bank_credit_seconds", 1), ("covered_days", 1)]
)
def test_physical_totals_limit_classified_quantities_and_calendar(key: str, value: int) -> None:
    event = enriched(COMPANY)
    payload = deepcopy(event.payload)
    payload["payroll_summary"]["totals"][key] = value
    with pytest.raises(PayrollError):
        parse_time_period(COMPANY, event.message_id, payload)
