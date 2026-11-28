"""Monthly attendance assessment with explicit operational-day allocation."""

import hashlib
import json
from calendar import monthrange
from datetime import date, datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from erp.modules.hr.application.ports import HrTransaction
from erp.modules.hr.domain import (
    AttendanceCalculator,
    AttendanceError,
    DailyAttendance,
    MonthlyTimesheet,
    RawClockPunch,
)
from erp.modules.hr.domain.attendance_policy import (
    AttendancePolicy,
    TimeBankAgreement,
    TimeBankKind,
)
from erp.modules.hr.domain.time_attendance import NightExtensionPolicy


def policy_snapshot(policy: AttendancePolicy) -> dict[str, Any]:
    bank = policy.bank
    return {
        "reference": policy.reference,
        "zone": policy.zone.key,
        "day_boundary": policy.day_boundary.isoformat(),
        "night_extension": policy.night_extension.value,
        "night_justification": policy.night_justification,
        "bank": None
        if bank is None
        else {
            "reference": bank.reference,
            "kind": bank.kind.value,
            "valid_from": bank.valid_from.isoformat(),
            "valid_until": bank.valid_until.isoformat(),
            "compensation_months": bank.compensation_months,
            "allow_debits": bank.allow_debits,
        },
    }


def restore_policy(snapshot: dict[str, Any]) -> AttendancePolicy:
    data = snapshot["bank"]
    bank = (
        None
        if data is None
        else TimeBankAgreement(
            data["reference"],
            TimeBankKind(data["kind"]),
            date.fromisoformat(data["valid_from"]),
            date.fromisoformat(data["valid_until"]),
            data["compensation_months"],
            data["allow_debits"],
        )
    )
    return AttendancePolicy(
        snapshot["reference"],
        ZoneInfo(snapshot["zone"]),
        time.fromisoformat(snapshot["day_boundary"]),
        NightExtensionPolicy(snapshot["night_extension"]),
        snapshot["night_justification"],
        bank,
    )


async def assess(
    transaction: HrTransaction,
    employee_id: UUID,
    competence: date,
    policy: AttendancePolicy,
    actor_id: UUID,
) -> tuple[MonthlyTimesheet, dict[str, Any]]:
    if competence.day != 1:
        raise ValueError("Competence must start on the first calendar day.")
    employee = await transaction.employees.get(employee_id)
    if employee is None:
        raise AttendanceError("The employment record was not found.")
    month_end = competence.replace(day=monthrange(competence.year, competence.month)[1])
    first = max(competence, employee.value.hired_on)
    last = min(month_end, employee.value.terminated_on or month_end)
    if first > last:
        raise AttendanceError("Employment does not cover the competence.")
    start = datetime.combine(first, policy.day_boundary, policy.zone)
    end = datetime.combine(last + timedelta(days=1), policy.day_boundary, policy.zone)
    punches = await transaction.punches.list(employee_id, start=start, end=end)
    by_day: dict[date, list[RawClockPunch]] = {}
    for punch in punches:
        local = punch.occurred_at.astimezone(policy.zone)
        day = local.date() - timedelta(days=int(local.time() < policy.day_boundary))
        by_day.setdefault(day, []).append(punch)
    schedules = []
    days: list[DailyAttendance] = []
    occurrences: list[dict[str, Any]] = []
    entries: list[dict[str, Any]] = []
    day = first
    while day <= last:
        record = await transaction.schedules.get(employee_id, day)
        schedules.append([day.isoformat(), None if record is None else record.version])
        if record is None:
            occurrences.append(_occurrence("MISSING_SCHEDULE", day, blocking=True))
        else:
            day_start = datetime.combine(day, policy.day_boundary, policy.zone)
            day_end = datetime.combine(day + timedelta(days=1), policy.day_boundary, policy.zone)
            if any(
                period.start < day_start or period.end > day_end
                for period in record.value.intervals
            ):
                occurrences.append(_occurrence("SCHEDULE_CROSSES_DAY_BOUNDARY", day, blocking=True))
            else:
                try:
                    result = AttendanceCalculator().calculate(
                        record.value, by_day.get(day, ()), night_extension=policy.night_extension
                    )
                except AttendanceError:
                    occurrences.append(
                        _occurrence("INCOMPLETE_OR_AMBIGUOUS_MARKS", day, blocking=True)
                    )
                else:
                    days.append(result)
                    _day_results(result, policy, occurrences, entries)
        day += timedelta(days=1)
    source = {
        "employee_version": employee.version,
        "schedules": schedules,
        "punches": [[p.rep_serial, p.nsr, p.occurred_at.isoformat()] for p in punches],
    }
    fingerprint = hashlib.sha256(json.dumps(source, sort_keys=True).encode()).hexdigest()
    existing = await transaction.sheets.get(employee_id, competence)
    prepared = actor_id if existing is None else existing.value.prepared_by
    authors = frozenset() if existing is None else existing.value.adjusted_by | {actor_id}
    sheet = MonthlyTimesheet(employee.value, competence, tuple(days), prepared, authors)
    snapshot = {
        "policy": policy_snapshot(policy),
        "source_hash": fingerprint,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "occurrences": occurrences,
        "bank_entries": entries,
        "days": [
            {
                "work_date": result.schedule.work_date.isoformat(),
                "worked_seconds": result.worked_seconds,
                "credited_seconds": result.credited_seconds,
                "balance_seconds": result.balance_seconds,
                "night_seconds": result.night_seconds,
                "night_equivalent_seconds": str(result.night_equivalent_seconds),
            }
            for result in days
        ],
    }
    return sheet, snapshot


def _day_results(
    result: DailyAttendance,
    policy: AttendancePolicy,
    occurrences: list[dict[str, Any]],
    entries: list[dict[str, Any]],
) -> None:
    day = result.schedule.work_date
    if result.pending_night_extension_seconds:
        occurrences.append(_occurrence("NIGHT_EXTENSION_REVIEW", day, blocking=True))
    if result.worked_seconds != result.credited_seconds:
        occurrences.append(_occurrence("TOLERANCE_APPLIED", day, blocking=False))
    balance = result.balance_seconds
    if not balance:
        return
    occurrences.append(
        _occurrence(
            "OVERTIME_DETECTED" if balance > 0 else "SHORTFALL_DETECTED", day, blocking=False
        )
    )
    agreement = policy.bank
    if agreement is None:
        occurrences.append(_occurrence("BALANCE_WITHOUT_BANK_AGREEMENT", day, blocking=False))
        return
    try:
        expiry = agreement.expiry(day)
    except ValueError:
        occurrences.append(_occurrence("BANK_AGREEMENT_OUT_OF_VALIDITY", day, blocking=True))
        return
    if result.worked_seconds > 10 * 3600 or balance > 2 * 3600:
        occurrences.append(_occurrence("BANK_DAILY_LIMIT_REVIEW", day, blocking=True))
        return
    if balance < 0 and not agreement.allow_debits:
        occurrences.append(_occurrence("BANK_DEBIT_REVIEW", day, blocking=True))
        return
    entries.append(
        {
            "work_date": day.isoformat(),
            "seconds": balance,
            "expires_on": expiry.isoformat(),
            "agreement_reference": agreement.reference,
        }
    )


def _occurrence(code: str, on: date, *, blocking: bool) -> dict[str, Any]:
    return {"code": code, "work_date": on.isoformat(), "blocking": blocking}
