"""Immutable monthly attendance and maker-checker closure."""

from calendar import monthrange
from dataclasses import dataclass, replace
from datetime import date
from uuid import UUID

from erp.modules.hr.domain.employee import Employee
from erp.modules.hr.domain.time_attendance import DailyAttendance, PunchKey


class TimesheetClosureError(ValueError):
    """The monthly attendance cannot be closed."""

    code = "TIMESHEET_CLOSURE_BLOCKED"


class TimesheetSegregationError(TimesheetClosureError):
    """A preparer or adjustment author cannot close the same timesheet."""

    code = "SOD_VIOLATION"


@dataclass(frozen=True, slots=True)
class MonthlyTimesheet:
    employee: Employee
    competence: date
    days: tuple[DailyAttendance, ...]
    prepared_by: UUID
    adjusted_by: frozenset[UUID] = frozenset()
    closed_by: UUID | None = None

    def __post_init__(self) -> None:
        if self.competence.day != 1:
            raise TimesheetClosureError("Competence must be the first day of the month.")
        month_end = self.competence.replace(
            day=monthrange(self.competence.year, self.competence.month)[1]
        )
        first = max(self.competence, self.employee.hired_on)
        last = min(month_end, self.employee.terminated_on or month_end)
        if first > last:
            raise TimesheetClosureError("Employment does not cover the competence.")

        days = tuple(sorted(self.days, key=lambda day: day.schedule.work_date))
        object.__setattr__(self, "days", days)
        object.__setattr__(self, "adjusted_by", frozenset(self.adjusted_by))
        self._validate_days(first, last)
        if self.closed_by is not None:
            if self.closed_by == self.prepared_by or self.closed_by in self.adjusted_by:
                raise TimesheetSegregationError("The closer must be independent of preparation.")
            if len(days) != (last - first).days + 1:
                raise TimesheetClosureError("Every covered calendar day must be resolved.")
            if any(day.pending_night_extension_seconds for day in days):
                raise TimesheetClosureError("Night extension decisions are pending.")

    def _validate_days(self, first: date, last: date) -> None:
        subject = (self.employee.company_id, self.employee.employee_id)
        dates: set[date] = set()
        keys: set[PunchKey] = set()
        for day in self.days:
            schedule = day.schedule
            if (schedule.company_id, schedule.employee_id) != subject:
                raise TimesheetClosureError("Attendance belongs to another employee or company.")
            if not first <= schedule.work_date <= last or schedule.work_date in dates:
                raise TimesheetClosureError("Attendance dates must be unique and in scope.")
            dates.add(schedule.work_date)
            for punch in day.punches:
                if (punch.company_id, punch.employee_id) != subject:
                    raise TimesheetClosureError("A punch belongs to another employee or company.")
                if punch.idempotency_key in keys:
                    raise TimesheetClosureError("A punch cannot count twice in one timesheet.")
                keys.add(punch.idempotency_key)

    def close(self, actor_id: UUID) -> MonthlyTimesheet:
        if self.closed_by is not None:
            raise TimesheetClosureError("The timesheet is already closed.")
        return replace(self, closed_by=actor_id)


__all__ = ["MonthlyTimesheet", "TimesheetClosureError", "TimesheetSegregationError"]
