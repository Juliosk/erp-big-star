"""Public pure-domain vocabulary for M20."""

from erp.modules.hr.domain.employee import Employee
from erp.modules.hr.domain.time_attendance import (
    AttendanceCalculator,
    AttendanceError,
    DailyAttendance,
    IncompleteAttendanceError,
    NightExtensionPolicy,
    PunchConflictError,
    PunchKey,
    RawClockPunch,
    WorkInterval,
    WorkSchedule,
)
from erp.modules.hr.domain.timesheet_closure import (
    MonthlyTimesheet,
    TimesheetClosureError,
    TimesheetSegregationError,
)

__all__ = [
    "AttendanceCalculator",
    "AttendanceError",
    "DailyAttendance",
    "Employee",
    "IncompleteAttendanceError",
    "MonthlyTimesheet",
    "NightExtensionPolicy",
    "PunchConflictError",
    "PunchKey",
    "RawClockPunch",
    "TimesheetClosureError",
    "TimesheetSegregationError",
    "WorkInterval",
    "WorkSchedule",
]
