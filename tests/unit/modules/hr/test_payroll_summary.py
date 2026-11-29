"""Explicit surplus/deficit partitions and backward-compatible closed-period enrichment."""

from dataclasses import replace
from decimal import Decimal as D
from typing import Any

import pytest

from erp.modules.hr.application.payroll_summary import allocation_from_snapshot, payroll_summary
from erp.modules.hr.contracts import PayrollAllocationError, PayrollAttendanceAllocation
from tests.unit.modules.payroll.samples import MAKER, PERIOD


def allocation(**changes: Any) -> PayrollAttendanceAllocation:
    return replace(
        PayrollAttendanceAllocation("CCT/2026", 3600, 0, 0, 0, 0, D("0"), 0, D("0"), 25, 5),
        **changes,
    )


def attendance() -> dict[str, Any]:
    return {
        "source_hash": "a" * 64,
        "policy": {"reference": "RH/2026"},
        "bank_entries": [],
        "days": [
            {
                "worked_seconds": 32400,
                "credited_seconds": 32400,
                "balance_seconds": 3600,
                "night_seconds": 3150,
            }
        ]
        + [
            {"worked_seconds": 0, "credited_seconds": 0, "balance_seconds": 0, "night_seconds": 0}
            for _ in range(29)
        ],
    }


def test_allocation_round_trip_and_readiness_are_explicit() -> None:
    original = allocation(night_overtime_50_seconds=3150)
    assert allocation_from_snapshot(original.snapshot()) == original
    result = payroll_summary(attendance(), PERIOD, allocation=original, authorized_by=MAKER)
    assert result["readiness"] == "READY"
    assert result["authorized_by"] == str(MAKER)
    assert result["totals"]["bank_credit_seconds"] == 0
    assert (
        payroll_summary(attendance(), PERIOD, allocation=None, authorized_by=None)["readiness"]
        == "CLASSIFICATION_REQUIRED"
    )


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("policy_reference", None),
        ("policy_reference", ""),
        ("policy_reference", "x" * 251),
        ("overtime_50_seconds", True),
        ("overtime_50_seconds", -1),
        ("overtime_50_seconds", 31 * 86400 + 1),
        ("absence_days", 1),
        ("absence_days", D("NaN")),
        ("absence_days", D("31")),
        ("absence_days", D("1")),
        ("absence_seconds", 1),
        ("night_overtime_50_seconds", 3601),
        ("night_overtime_100_seconds", 1),
        ("dsr_workdays", 0),
        ("dsr_workdays", True),
        ("dsr_rest_days", -1),
        ("dsr_rest_days", True),
    ],
)
def test_allocation_invariants(field: str, bad: Any) -> None:
    with pytest.raises(PayrollAllocationError):
        allocation(**{field: bad})


def test_no_double_pay_of_banked_time_unclassified_shortfall_or_unknown_calendar() -> None:
    for changes in ({"bank_credit": 1}, {"shortfall": 1}, {"night": 0}, {"calendar_days": 29}):
        options = {
            "overtime": 3600,
            "shortfall": 0,
            "night": 3150,
            "bank_credit": 0,
            "bank_debit": 0,
            "calendar_days": 30,
        }
        options.update(changes)
        with pytest.raises(PayrollAllocationError):
            allocation(night_overtime_50_seconds=3150).validate_totals(**options)
    with pytest.raises(PayrollAllocationError):
        allocation(
            absence_days=D("20"), absence_seconds=1, unpaid_rest_days=D("20")
        ).validate_totals(
            overtime=3600, shortfall=1, night=0, bank_credit=0, bank_debit=0, calendar_days=30
        )
    with pytest.raises(PayrollAllocationError):
        payroll_summary(attendance(), PERIOD, allocation=allocation(), authorized_by=None)
