"""Lossless JSON conversion of pure attendance snapshots."""

from datetime import date, datetime, timedelta, timezone
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from erp.modules.hr.domain import (
    DailyAttendance,
    Employee,
    MonthlyTimesheet,
    RawClockPunch,
    WorkInterval,
    WorkSchedule,
)


def employee_values(employee: Employee) -> dict[str, Any]:
    return {
        "person_id": employee.person_id,
        "registration_number": employee.registration_number,
        "legal_name": employee.legal_name,
        "hired_on": employee.hired_on,
        "terminated_on": employee.terminated_on,
    }


def schedule_snapshot(schedule: WorkSchedule) -> dict[str, Any]:
    zone: dict[str, Any]
    if isinstance(schedule.zone, ZoneInfo):
        zone = {"key": schedule.zone.key}
    elif isinstance(schedule.zone, timezone):
        offset = schedule.zone.utcoffset(None)
        assert offset is not None
        zone = {"offset_seconds": int(offset.total_seconds()), "name": str(schedule.zone)}
    else:
        raise ValueError("Persistence requires an IANA zone or a fixed UTC offset.")
    return {
        "work_date": schedule.work_date.isoformat(),
        "zone": zone,
        "intervals": [
            {"start": interval.start.isoformat(), "end": interval.end.isoformat()}
            for interval in schedule.intervals
        ],
    }


def schedule_from_snapshot(
    company_id: UUID, employee_id: UUID, snapshot: dict[str, Any]
) -> WorkSchedule:
    zone_data = snapshot["zone"]
    zone = (
        ZoneInfo(zone_data["key"])
        if "key" in zone_data
        else timezone(timedelta(seconds=zone_data["offset_seconds"]), zone_data["name"])
    )
    return WorkSchedule(
        company_id,
        employee_id,
        date.fromisoformat(snapshot["work_date"]),
        zone,
        tuple(
            WorkInterval(datetime.fromisoformat(item["start"]), datetime.fromisoformat(item["end"]))
            for item in snapshot["intervals"]
        ),
    )


def timesheet_snapshot(sheet: MonthlyTimesheet) -> dict[str, Any]:
    employee = sheet.employee
    return {
        "employee": {
            "person_id": str(employee.person_id),
            "registration_number": employee.registration_number,
            "legal_name": employee.legal_name,
            "hired_on": employee.hired_on.isoformat(),
            "terminated_on": employee.terminated_on.isoformat() if employee.terminated_on else None,
        },
        "days": [
            {
                "schedule": schedule_snapshot(day.schedule),
                "punches": [
                    {
                        "rep_serial": punch.rep_serial,
                        "nsr": punch.nsr,
                        "occurred_at": punch.occurred_at.isoformat(),
                    }
                    for punch in day.punches
                ],
                "worked_seconds": day.worked_seconds,
                "credited_seconds": day.credited_seconds,
                "night_seconds": day.night_seconds,
                "pending_night_extension_seconds": day.pending_night_extension_seconds,
            }
            for day in sheet.days
        ],
    }


def timesheet_from_snapshot(
    company_id: UUID,
    employee_id: UUID,
    competence: date,
    prepared_by: UUID,
    adjusted_by: list[str],
    closed_by: UUID | None,
    snapshot: dict[str, Any],
) -> MonthlyTimesheet:
    data = snapshot["employee"]
    employee = Employee(
        company_id,
        employee_id,
        UUID(data["person_id"]),
        data["registration_number"],
        data["legal_name"],
        date.fromisoformat(data["hired_on"]),
        date.fromisoformat(data["terminated_on"]) if data["terminated_on"] else None,
    )
    return MonthlyTimesheet(
        employee,
        competence,
        tuple(
            DailyAttendance(
                schedule_from_snapshot(company_id, employee_id, item["schedule"]),
                tuple(
                    RawClockPunch(
                        company_id,
                        employee_id,
                        punch["rep_serial"],
                        punch["nsr"],
                        datetime.fromisoformat(punch["occurred_at"]),
                    )
                    for punch in item["punches"]
                ),
                item["worked_seconds"],
                item["credited_seconds"],
                item["night_seconds"],
                item["pending_night_extension_seconds"],
            )
            for item in snapshot["days"]
        ),
        prepared_by,
        frozenset(UUID(actor) for actor in adjusted_by),
        closed_by,
    )
