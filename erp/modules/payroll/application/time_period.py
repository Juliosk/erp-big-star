"""Consume the public RH allocation contract; legacy delivery never implies zero payroll."""

from calendar import monthrange
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from erp.modules.hr.contracts import PayrollAttendanceAllocation
from erp.modules.payroll.domain import ClosedTimePeriodSnapshot, PayrollError
from erp.modules.payroll.domain.values import identity, integer, period, reference


@dataclass(frozen=True, slots=True)
class TimePeriodDelivery:
    company_id: UUID
    event_id: UUID
    period_id: UUID
    employee_id: UUID
    competence: date
    version: int
    readiness: str
    summary: ClosedTimePeriodSnapshot | None


def parse_time_period(
    company_id: UUID, event_id: UUID, payload: dict[str, Any]
) -> TimePeriodDelivery:
    try:
        identity(company_id)
        identity(event_id)
        if UUID(payload["company_id"]) != company_id:
            raise PayrollError("TimePeriodClosed payload company differs from its envelope.")
        period_id, employee_id, closer = (
            UUID(payload[key]) for key in ("period_id", "employee_id", "closed_by")
        )
        for id in (period_id, employee_id, closer):
            identity(id)
        competence = date.fromisoformat(payload["competence"])
        period(competence)
        integer(payload["version"], minimum=1)
        integer(payload["bank_seconds"], minimum=-31 * 86400, maximum=31 * 86400)
        extension = payload.get("payroll_summary")
        readiness, summary = "LEGACY", None
        if extension is not None:
            if type(extension["schema_version"]) is not int or extension["schema_version"] != 1:
                raise PayrollError("Unsupported attendance summary schema version.")
            readiness = extension["readiness"]
            if (
                readiness not in {"READY", "CLASSIFICATION_REQUIRED"}
                or extension["source_hash"] != payload["source_hash"]
            ):
                raise PayrollError("Attendance summary readiness or evidence hash is inconsistent.")
            reference(extension["attendance_policy_reference"])
            totals = extension["totals"]
            integer(
                totals["covered_days"],
                minimum=1,
                maximum=monthrange(competence.year, competence.month)[1],
            )
            for key in (
                "worked_seconds",
                "credited_seconds",
                "night_seconds",
                "overtime_seconds",
                "shortfall_seconds",
                "bank_credit_seconds",
                "bank_debit_seconds",
            ):
                integer(totals[key], maximum=31 * 86400)
            if (
                totals["night_seconds"] > totals["worked_seconds"]
                or totals["bank_credit_seconds"] - totals["bank_debit_seconds"]
                != payload["bank_seconds"]
            ):
                raise PayrollError("Attendance summary totals disagree with their evidence.")
            if readiness == "READY":
                author = UUID(extension["authorized_by"])
                identity(author)
                if author == closer:
                    raise PayrollError("Classified attendance requires independent closure.")
                values = dict(extension["allocation"])
                values["absence_days"] = Decimal(values["absence_days"])
                values["unpaid_rest_days"] = Decimal(values["unpaid_rest_days"])
                allocation = PayrollAttendanceAllocation(**values)
                allocation.validate_totals(
                    overtime=totals["overtime_seconds"],
                    shortfall=totals["shortfall_seconds"],
                    night=totals["night_seconds"],
                    bank_credit=totals["bank_credit_seconds"],
                    bank_debit=totals["bank_debit_seconds"],
                    calendar_days=totals["covered_days"],
                )
                summary = ClosedTimePeriodSnapshot(
                    company_id,
                    employee_id,
                    competence,
                    event_id,
                    period_id,
                    payload["version"],
                    payload["source_hash"],
                    closer,
                    overtime_50_seconds=allocation.overtime_50_seconds,
                    overtime_100_seconds=allocation.overtime_100_seconds,
                    night_seconds=totals["night_seconds"],
                    night_overtime_50_seconds=allocation.night_overtime_50_seconds,
                    night_overtime_100_seconds=allocation.night_overtime_100_seconds,
                    absence_days=allocation.absence_days,
                    lateness_seconds=allocation.lateness_seconds,
                    unpaid_rest_days=allocation.unpaid_rest_days,
                    dsr_workdays=allocation.dsr_workdays,
                    dsr_rest_days=allocation.dsr_rest_days,
                )
            elif extension["allocation"] is not None or extension["authorized_by"] is not None:
                raise PayrollError(
                    "Unclassified attendance cannot contain authorized payroll allocations."
                )
        # Validate source hash even for legacy/unclassified events without inventing quantities.
        ClosedTimePeriodSnapshot(
            company_id,
            employee_id,
            competence,
            event_id,
            period_id,
            payload["version"],
            payload["source_hash"],
            closer,
            dsr_workdays=1,
            dsr_rest_days=0,
        )
        return TimePeriodDelivery(
            company_id,
            event_id,
            period_id,
            employee_id,
            competence,
            payload["version"],
            readiness,
            summary,
        )
    except (KeyError, TypeError, ValueError, ArithmeticError) as error:
        raise PayrollError("Invalid or incompatible TimePeriodClosed payload.") from error


__all__ = ["TimePeriodDelivery", "parse_time_period"]
