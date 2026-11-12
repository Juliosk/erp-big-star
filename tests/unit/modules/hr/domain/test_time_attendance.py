"""REP identity, CLT tolerances and exact urban night hours."""

from dataclasses import FrozenInstanceError, replace
from datetime import UTC, date, datetime, time, timedelta, timezone
from fractions import Fraction
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from erp.modules.hr.domain import (
    AttendanceCalculator,
    AttendanceError,
    IncompleteAttendanceError,
    NightExtensionPolicy,
    PunchConflictError,
    RawClockPunch,
    WorkInterval,
    WorkSchedule,
)

COMPANY = uuid4()
EMPLOYEE = uuid4()
DAY = date(2026, 10, 31)
ZONE = timezone(timedelta(hours=-3))
CALCULATOR = AttendanceCalculator()


def instant(clock: str, day_offset: int = 0) -> datetime:
    return datetime.combine(DAY + timedelta(days=day_offset), time.fromisoformat(clock), ZONE)


def punch(nsr: int, clock: str, day_offset: int = 0) -> RawClockPunch:
    return RawClockPunch(COMPANY, EMPLOYEE, " REP-001 ", nsr, instant(clock, day_offset))


def schedule(*periods: WorkInterval) -> WorkSchedule:
    return WorkSchedule(COMPANY, EMPLOYEE, DAY, ZONE, periods)


def test_punch_preserves_identity_and_normalizes_the_instant() -> None:
    mark = punch(1, "08:00")
    assert mark.idempotency_key == ("REP-001", 1)
    assert mark.occurred_at == datetime(2026, 10, 31, 11, tzinfo=UTC)
    assert mark.occurred_at.tzinfo is UTC
    with pytest.raises(FrozenInstanceError):
        mark.__setattr__("nsr", 2)


@pytest.mark.parametrize("nsr", [0, -1, True])
def test_punch_rejects_invalid_nsr(nsr: int) -> None:
    with pytest.raises(AttendanceError, match="positive integer"):
        punch(nsr, "08:00")


def test_raw_evidence_requires_sequence_identity_offset_and_whole_seconds() -> None:
    mark = punch(1, "08:00")
    with pytest.raises(AttendanceError, match="identifier"):
        replace(mark, rep_serial="  ")
    with pytest.raises(AttendanceError, match="explicit offset"):
        replace(mark, occurred_at=instant("08:00").replace(tzinfo=None))
    with pytest.raises(AttendanceError, match="whole-second"):
        replace(mark, occurred_at=instant("08:00").replace(microsecond=1))


def test_work_intervals_must_be_positive_and_schedules_ordered_and_date_bound() -> None:
    with pytest.raises(AttendanceError, match="end after"):
        WorkInterval(instant("08:00"), instant("08:00"))
    with pytest.raises(AttendanceError, match="local work date"):
        schedule(WorkInterval(instant("08:00", 1), instant("17:00", 1)))
    with pytest.raises(AttendanceError, match="positive break"):
        schedule(
            WorkInterval(instant("08:00"), instant("12:00")),
            WorkInterval(instant("11:59"), instant("17:00")),
        )
    with pytest.raises(AttendanceError, match="24 elapsed"):
        schedule(WorkInterval(instant("08:00"), instant("08:00:01", 1)))


@pytest.mark.parametrize(
    ("clocks", "worked_minutes", "balance_minutes"),
    [
        (("07:55", "12:00", "13:00", "17:05"), 490, 0),
        (("08:05", "12:00", "13:00", "16:55"), 470, 0),
        (("07:54", "12:00", "13:00", "17:00"), 486, 6),
        (("07:55", "12:01", "13:00", "17:05"), 491, 11),
        (("08:05", "11:59", "13:00", "16:55"), 469, -11),
        (("07:55", "11:59", "13:00", "17:05"), 489, 9),
    ],
)
def test_tolerance_uses_both_inclusive_limits_and_preserves_the_elapsed_time(
    clocks: tuple[str, ...], worked_minutes: int, balance_minutes: int
) -> None:
    plan = schedule(
        WorkInterval(instant("08:00"), instant("12:00")),
        WorkInterval(instant("13:00"), instant("17:00")),
    )
    marks = tuple(punch(nsr, clock) for nsr, clock in enumerate(clocks, start=1))
    result = CALCULATOR.calculate(plan, (*reversed(marks), marks[0]))
    assert result.punches == marks
    assert result.worked_seconds == worked_minutes * 60
    assert result.balance_seconds == balance_minutes * 60
    assert result.night_seconds == result.pending_night_extension_seconds == 0


def test_a_rest_day_has_zero_balance_until_actual_work_is_provided() -> None:
    rest = CALCULATOR.calculate(schedule(), ())
    assert (rest.worked_seconds, rest.balance_seconds, rest.night_equivalent_seconds) == (
        0,
        0,
        Fraction(0),
    )
    work = CALCULATOR.calculate(schedule(), (punch(1, "09:00"), punch(2, "10:00")))
    assert work.balance_seconds == work.worked_seconds == 3600


def test_same_nsr_is_distinct_between_registered_sequences() -> None:
    start = punch(1, "08:00")
    end = replace(punch(1, "09:00"), rep_serial="REP-002")
    assert CALCULATOR.calculate(schedule(), (start, end)).worked_seconds == 3600


@pytest.mark.parametrize("field", ["company_id", "employee_id"])
def test_other_employment_or_company_is_rejected(field: str) -> None:
    mark = punch(1, "08:00")
    foreign = (
        replace(mark, company_id=uuid4())
        if field == "company_id"
        else replace(mark, employee_id=uuid4())
    )
    with pytest.raises(AttendanceError, match="scheduled employee and company"):
        CALCULATOR.calculate(schedule(), (foreign,))


def test_conflicting_replay_and_distinct_simultaneous_marks_require_review() -> None:
    start = punch(1, "08:00")
    with pytest.raises(PunchConflictError, match="share a REP"):
        CALCULATOR.calculate(schedule(), (start, punch(1, "09:00")))
    with pytest.raises(IncompleteAttendanceError, match="same instant"):
        CALCULATOR.calculate(schedule(), (start, punch(2, "08:00")))


def test_missing_and_unexpected_marks_are_not_inferred_from_the_schedule() -> None:
    with pytest.raises(IncompleteAttendanceError, match="Unpaired"):
        CALCULATOR.calculate(schedule(), (punch(1, "08:00"),))
    plan = schedule(WorkInterval(instant("08:00"), instant("17:00")))
    with pytest.raises(IncompleteAttendanceError, match="unexpected"):
        CALCULATOR.calculate(plan, ())


def test_work_date_and_elapsed_span_reject_unrelated_marks() -> None:
    with pytest.raises(AttendanceError, match="intersect"):
        CALCULATOR.calculate(schedule(), (punch(1, "08:00", 1), punch(2, "09:00", 1)))
    with pytest.raises(AttendanceError, match="24 hours"):
        CALCULATOR.calculate(schedule(), (punch(1, "08:00"), punch(2, "08:01", 1)))


@pytest.mark.parametrize(
    ("policy", "night_seconds", "pending_seconds"),
    [
        (NightExtensionPolicy.REVIEW, 6 * 3600, 3600),
        (NightExtensionPolicy.APPLY, 7 * 3600, 0),
        (NightExtensionPolicy.EXCLUDE, 6 * 3600, 0),
    ],
)
def test_night_hours_cross_midnight_and_exclude_breaks(
    policy: NightExtensionPolicy, night_seconds: int, pending_seconds: int
) -> None:
    marks = (punch(1, "21:00"), punch(2, "01:00", 1), punch(3, "02:00", 1), punch(4, "06:00", 1))
    result = CALCULATOR.calculate(schedule(), marks, night_extension=policy)
    assert result.worked_seconds == 8 * 3600
    assert result.night_seconds == night_seconds
    assert result.night_equivalent_seconds == Fraction(night_seconds * 8, 7)
    assert result.pending_night_extension_seconds == pending_seconds


def test_night_equivalent_preserves_fractions_and_the_exact_reduced_hour() -> None:
    marks = (punch(1, "04:07:30"), punch(2, "05:00"))
    result = CALCULATOR.calculate(schedule(), marks)
    assert result.night_seconds == 3150
    assert result.night_equivalent_seconds == 3600
    fractional = CALCULATOR.calculate(schedule(), (punch(1, "22:00"), punch(2, "22:00:01")))
    assert fractional.night_equivalent_seconds == Fraction(8, 7)


def test_night_uses_elapsed_time_across_an_offset_change() -> None:
    zone = ZoneInfo("America/Sao_Paulo")
    work_date = date(2018, 11, 3)
    start = datetime(2018, 11, 3, 22, tzinfo=zone)
    end = datetime(2018, 11, 4, 5, tzinfo=zone)
    plan = WorkSchedule(COMPANY, EMPLOYEE, work_date, zone, (WorkInterval(start, end),))
    result = CALCULATOR.calculate(
        plan,
        (
            RawClockPunch(COMPANY, EMPLOYEE, "REP-001", 1, start),
            RawClockPunch(COMPANY, EMPLOYEE, "REP-001", 2, end),
        ),
    )
    assert result.night_seconds == result.worked_seconds == 6 * 3600
    assert result.balance_seconds == result.pending_night_extension_seconds == 0


def test_invalid_night_extension_policy_fails_closed() -> None:
    with pytest.raises(AttendanceError, match="recognized"):
        CALCULATOR.calculate(schedule(), (), night_extension="APPLY")  # type: ignore[arg-type]
