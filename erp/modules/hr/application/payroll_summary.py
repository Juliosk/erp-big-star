"""Additive v1 extension of the TimePeriodClosed payload with explicit readiness."""

from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from erp.modules.hr.domain.payroll_summary import (
    PayrollAllocationError,
    PayrollAttendanceAllocation,
)


def allocation_from_snapshot(value: dict[str, Any]) -> PayrollAttendanceAllocation:
    return PayrollAttendanceAllocation(
        policy_reference=value["policy_reference"],
        overtime_50_seconds=value["overtime_50_seconds"],
        overtime_100_seconds=value["overtime_100_seconds"],
        night_overtime_50_seconds=value["night_overtime_50_seconds"],
        night_overtime_100_seconds=value["night_overtime_100_seconds"],
        absence_seconds=value["absence_seconds"],
        absence_days=Decimal(value["absence_days"]),
        lateness_seconds=value["lateness_seconds"],
        unpaid_rest_days=Decimal(value["unpaid_rest_days"]),
        dsr_workdays=value["dsr_workdays"],
        dsr_rest_days=value["dsr_rest_days"],
    )


def payroll_summary(
    snapshot: dict[str, Any],
    competence: date,
    *,
    allocation: PayrollAttendanceAllocation | None,
    authorized_by: UUID | None,
) -> dict[str, Any]:
    totals = {
        "covered_days": len(snapshot["days"]),
        "worked_seconds": sum(day["worked_seconds"] for day in snapshot["days"]),
        "credited_seconds": sum(day["credited_seconds"] for day in snapshot["days"]),
        "night_seconds": sum(day["night_seconds"] for day in snapshot["days"]),
        "overtime_seconds": sum(max(0, day["balance_seconds"]) for day in snapshot["days"]),
        "shortfall_seconds": sum(max(0, -day["balance_seconds"]) for day in snapshot["days"]),
        "bank_credit_seconds": sum(max(0, entry["seconds"]) for entry in snapshot["bank_entries"]),
        "bank_debit_seconds": sum(max(0, -entry["seconds"]) for entry in snapshot["bank_entries"]),
    }
    if allocation is not None:
        if authorized_by is None or authorized_by.int == 0:
            raise PayrollAllocationError(
                "A payroll allocation requires its authorized preparation actor."
            )
        allocation.validate_totals(
            overtime=totals["overtime_seconds"],
            shortfall=totals["shortfall_seconds"],
            night=totals["night_seconds"],
            bank_credit=totals["bank_credit_seconds"],
            bank_debit=totals["bank_debit_seconds"],
            calendar_days=totals["covered_days"],
        )
    return {
        "schema_version": 1,
        "readiness": "READY" if allocation is not None else "CLASSIFICATION_REQUIRED",
        "source_hash": snapshot["source_hash"],
        "attendance_policy_reference": snapshot["policy"]["reference"],
        "authorized_by": str(authorized_by) if allocation is not None else None,
        "totals": totals,
        "allocation": None if allocation is None else allocation.snapshot(),
    }


__all__ = ["allocation_from_snapshot", "payroll_summary"]
