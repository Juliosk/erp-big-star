"""Monthly boundaries, audit actors and closure invariants."""

from dataclasses import FrozenInstanceError, replace
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from erp.modules.hr.domain import (
    AttendanceCalculator,
    DailyAttendance,
    Employee,
    MonthlyTimesheet,
    NightExtensionPolicy,
    RawClockPunch,
    TimesheetClosureError,
    TimesheetSegregationError,
    WorkSchedule,
)

FEBRUARY = date(2028, 2, 1)
LAST_DAY = date(2028, 2, 29)
EMPLOYEE = Employee(uuid4(), uuid4(), uuid4(), "001", "Pessoa Teste", date(2028, 2, 28))
PREPARER, ADJUSTER, CLOSER = uuid4(), uuid4(), uuid4()
CALCULATOR = AttendanceCalculator()


def rest(day: date) -> DailyAttendance:
    plan = WorkSchedule(EMPLOYEE.company_id, EMPLOYEE.employee_id, day, UTC, ())
    return CALCULATOR.calculate(plan, ())


def draft(*days: DailyAttendance) -> MonthlyTimesheet:
    return MonthlyTimesheet(EMPLOYEE, FEBRUARY, days, PREPARER, frozenset({ADJUSTER}))


def test_closes_a_complete_leap_month_for_the_hired_portion_only() -> None:
    first, last = rest(EMPLOYEE.hired_on), rest(LAST_DAY)
    sheet = draft(last, first)
    closed = sheet.close(CLOSER)
    assert closed.closed_by == CLOSER
    assert closed.days == (first, last)
    assert sheet.closed_by is None

    with pytest.raises(FrozenInstanceError):
        closed.__setattr__("closed_by", PREPARER)
    with pytest.raises(TimesheetClosureError, match="already closed"):
        closed.close(CLOSER)


def test_termination_day_remains_in_scope() -> None:
    terminated = EMPLOYEE.terminate(EMPLOYEE.hired_on)
    sheet = replace(draft(rest(terminated.hired_on)), employee=terminated)
    assert sheet.close(CLOSER).closed_by == CLOSER


def test_rejects_noncanonical_and_out_of_employment_competences() -> None:
    with pytest.raises(TimesheetClosureError, match="first day"):
        replace(draft(), competence=LAST_DAY)
    with pytest.raises(TimesheetClosureError, match="does not cover"):
        replace(draft(), competence=date(2028, 1, 1))
    terminated = EMPLOYEE.terminate(LAST_DAY)
    with pytest.raises(TimesheetClosureError, match="does not cover"):
        replace(draft(), employee=terminated, competence=date(2028, 3, 1))


@pytest.mark.parametrize("actor", [PREPARER, ADJUSTER])
def test_segregation_applies_to_preparer_and_adjustment_authors(actor: UUID) -> None:
    sheet = draft(rest(EMPLOYEE.hired_on), rest(LAST_DAY))
    with pytest.raises(TimesheetSegregationError, match="independent"):
        sheet.close(actor)


def test_close_requires_an_explicit_result_for_each_day_in_scope() -> None:
    with pytest.raises(TimesheetClosureError, match="calendar day"):
        draft(rest(LAST_DAY)).close(CLOSER)


def test_duplicate_or_out_of_period_dates_are_rejected() -> None:
    day = rest(LAST_DAY)
    with pytest.raises(TimesheetClosureError, match="unique"):
        draft(day, day)
    with pytest.raises(TimesheetClosureError, match="in scope"):
        draft(rest(LAST_DAY + timedelta(days=1)))


def test_rejects_attendance_and_punches_from_other_subjects() -> None:
    day = rest(LAST_DAY)
    with pytest.raises(TimesheetClosureError, match="Attendance belongs"):
        draft(replace(day, schedule=replace(day.schedule, company_id=uuid4())))
    mark = RawClockPunch(
        uuid4(), EMPLOYEE.employee_id, "REP-01", 1, datetime(2028, 2, 29, tzinfo=UTC)
    )
    with pytest.raises(TimesheetClosureError, match="punch belongs"):
        draft(replace(day, punches=(mark,)))


def test_cannot_count_a_cross_midnight_punch_in_two_days() -> None:
    start = RawClockPunch(
        EMPLOYEE.company_id,
        EMPLOYEE.employee_id,
        "REP-01",
        1,
        datetime(2028, 2, 28, 23, tzinfo=UTC),
    )
    end = replace(start, nsr=2, occurred_at=datetime(2028, 2, 29, 2, tzinfo=UTC))
    first = CALCULATOR.calculate(rest(EMPLOYEE.hired_on).schedule, (start, end))
    second = CALCULATOR.calculate(rest(LAST_DAY).schedule, (start, end))
    with pytest.raises(TimesheetClosureError, match="count twice"):
        draft(first, second)


def test_unresolved_night_extension_prevents_closure_for_an_overnight_shift() -> None:
    plan = rest(LAST_DAY).schedule
    start = RawClockPunch(
        EMPLOYEE.company_id,
        EMPLOYEE.employee_id,
        "REP-01",
        1,
        datetime(2028, 2, 29, 22, tzinfo=UTC),
    )
    end = replace(start, nsr=2, occurred_at=datetime(2028, 3, 1, 6, tzinfo=UTC))
    first = rest(EMPLOYEE.hired_on)
    pending = CALCULATOR.calculate(plan, (start, end))
    with pytest.raises(TimesheetClosureError, match="extension decisions"):
        draft(first, pending).close(CLOSER)
    resolved = CALCULATOR.calculate(plan, (start, end), night_extension=NightExtensionPolicy.APPLY)
    assert draft(first, resolved).close(CLOSER).days[-1].schedule.work_date == LAST_DAY
