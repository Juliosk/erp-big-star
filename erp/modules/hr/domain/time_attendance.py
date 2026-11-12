"""Original REP punches and deterministic urban CLT attendance calculations."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from enum import StrEnum
from fractions import Fraction
from itertools import pairwise
from uuid import UUID

_DAY = timedelta(days=1)
_PUNCH_TOLERANCE = 5 * 60
_DAILY_TOLERANCE = 10 * 60
_NIGHT_HOUR_SECONDS = 52 * 60 + 30

type PunchKey = tuple[str, int]


class AttendanceError(ValueError):
    """The input cannot be used to calculate attendance."""


class PunchConflictError(AttendanceError):
    """An existing REP sequence number identifies a different record."""


class IncompleteAttendanceError(AttendanceError):
    """The marks require treatment before they can be paired."""


class NightExtensionPolicy(StrEnum):
    REVIEW = "REVIEW"
    APPLY = "APPLY"
    EXCLUDE = "EXCLUDE"


def _as_utc(value: datetime) -> datetime:
    if value.utcoffset() is None or value.microsecond:
        raise AttendanceError("Timestamps require an explicit offset and whole-second precision.")
    return value.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class RawClockPunch:
    company_id: UUID
    employee_id: UUID
    rep_serial: str
    nsr: int
    occurred_at: datetime

    def __post_init__(self) -> None:
        serial = self.rep_serial.strip()
        if not serial:
            raise AttendanceError("The registered REP sequence identifier is required.")
        if type(self.nsr) is not int or self.nsr < 1:
            raise AttendanceError("NSR must be a positive integer.")
        object.__setattr__(self, "rep_serial", serial)
        object.__setattr__(self, "occurred_at", _as_utc(self.occurred_at))

    @property
    def idempotency_key(self) -> PunchKey:
        return (self.rep_serial, self.nsr)


@dataclass(frozen=True, slots=True)
class WorkInterval:
    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        start, end = _as_utc(self.start), _as_utc(self.end)
        if end <= start:
            raise AttendanceError("A work interval must end after it starts.")
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "end", end)

    @property
    def seconds(self) -> int:
        return int((self.end - self.start).total_seconds())


@dataclass(frozen=True, slots=True)
class WorkSchedule:
    company_id: UUID
    employee_id: UUID
    work_date: date
    zone: tzinfo
    intervals: tuple[WorkInterval, ...]

    def __post_init__(self) -> None:
        intervals = tuple(self.intervals)
        object.__setattr__(self, "intervals", intervals)
        if not intervals:
            return
        first, last = intervals[0], intervals[-1]
        if first.start.astimezone(self.zone).date() != self.work_date:
            raise AttendanceError("The schedule must start on its local work date.")
        if any(current.end >= following.start for current, following in pairwise(intervals)):
            raise AttendanceError("Scheduled work intervals require an ordered, positive break.")
        if last.end - first.start > _DAY:
            raise AttendanceError("A schedule cannot span more than 24 elapsed hours.")

    @property
    def planned_seconds(self) -> int:
        return sum(interval.seconds for interval in self.intervals)


@dataclass(frozen=True, slots=True)
class DailyAttendance:
    schedule: WorkSchedule
    punches: tuple[RawClockPunch, ...]
    worked_seconds: int
    credited_seconds: int
    night_seconds: int
    pending_night_extension_seconds: int

    @property
    def balance_seconds(self) -> int:
        return self.credited_seconds - self.schedule.planned_seconds

    @property
    def night_equivalent_seconds(self) -> Fraction:
        return Fraction(self.night_seconds * 3600, _NIGHT_HOUR_SECONDS)


class AttendanceCalculator:
    """Apportion elapsed work without altering original punches."""

    def calculate(
        self,
        schedule: WorkSchedule,
        punches: Iterable[RawClockPunch],
        *,
        night_extension: NightExtensionPolicy = NightExtensionPolicy.REVIEW,
    ) -> DailyAttendance:
        if not isinstance(night_extension, NightExtensionPolicy):
            raise AttendanceError("A recognized night extension policy is required.")
        ordered = _ordered_punches(schedule, punches)
        expected = tuple(
            bound for period in schedule.intervals for bound in (period.start, period.end)
        )
        if len(ordered) % 2 or (expected and len(ordered) != len(expected)):
            raise IncompleteAttendanceError("Unpaired or unexpected marks require treatment.")
        stamps = tuple(punch.occurred_at for punch in ordered)
        _validate_work_date(schedule, stamps)
        intervals = tuple(
            WorkInterval(start, end) for start, end in zip(stamps[::2], stamps[1::2], strict=True)
        )
        worked = sum(interval.seconds for interval in intervals)
        credited = schedule.planned_seconds if _within_tolerance(expected, stamps) else worked
        night, extension = _night_work(schedule.zone, intervals)
        return DailyAttendance(
            schedule=schedule,
            punches=ordered,
            worked_seconds=worked,
            credited_seconds=credited,
            night_seconds=night
            + (extension if night_extension is NightExtensionPolicy.APPLY else 0),
            pending_night_extension_seconds=(
                extension if night_extension is NightExtensionPolicy.REVIEW else 0
            ),
        )


def _ordered_punches(
    schedule: WorkSchedule, punches: Iterable[RawClockPunch]
) -> tuple[RawClockPunch, ...]:
    unique: dict[PunchKey, RawClockPunch] = {}
    for punch in punches:
        if (punch.company_id, punch.employee_id) != (schedule.company_id, schedule.employee_id):
            raise AttendanceError("Punches must belong to the scheduled employee and company.")
        previous = unique.setdefault(punch.idempotency_key, punch)
        if previous != punch:
            raise PunchConflictError("Conflicting marks share a REP identifier and NSR.")
    ordered = tuple(sorted(unique.values(), key=lambda punch: punch.occurred_at))
    if any(left.occurred_at == right.occurred_at for left, right in pairwise(ordered)):
        raise IncompleteAttendanceError("Distinct marks at the same instant require treatment.")
    return ordered


def _validate_work_date(schedule: WorkSchedule, stamps: tuple[datetime, ...]) -> None:
    if not stamps:
        return
    start, end = stamps[0], stamps[-1]
    first_day = start.astimezone(schedule.zone).date()
    last_day = end.astimezone(schedule.zone).date()
    if not first_day <= schedule.work_date <= last_day or end - start > _DAY:
        raise AttendanceError("Marks must intersect the work date and span at most 24 hours.")


def _within_tolerance(expected: tuple[datetime, ...], actual: tuple[datetime, ...]) -> bool:
    if not expected:
        return False
    variations = [
        abs((mark - target).total_seconds()) for target, mark in zip(expected, actual, strict=True)
    ]
    return max(variations) <= _PUNCH_TOLERANCE and sum(variations) <= _DAILY_TOLERANCE


def _night_work(zone: tzinfo, intervals: tuple[WorkInterval, ...]) -> tuple[int, int]:
    if not intervals:
        return (0, 0)
    day = intervals[0].start.astimezone(zone).date() - _DAY
    last = intervals[-1].end.astimezone(zone).date()
    night = extension = 0
    while day <= last:
        start = datetime.combine(day, time(22), zone).astimezone(UTC)
        end = datetime.combine(day + _DAY, time(5), zone).astimezone(UTC)
        in_window = _overlap_seconds(intervals, start, end)
        night += in_window
        if in_window:
            next_night = datetime.combine(day + _DAY, time(22), zone).astimezone(UTC)
            extension += _overlap_seconds(intervals, end, next_night)
        day += _DAY
    return (night, extension)


def _overlap_seconds(intervals: tuple[WorkInterval, ...], start: datetime, end: datetime) -> int:
    return sum(
        max(0, int((min(interval.end, end) - max(interval.start, start)).total_seconds()))
        for interval in intervals
    )


__all__ = [
    "AttendanceCalculator",
    "AttendanceError",
    "DailyAttendance",
    "IncompleteAttendanceError",
    "NightExtensionPolicy",
    "PunchConflictError",
    "PunchKey",
    "RawClockPunch",
    "WorkInterval",
    "WorkSchedule",
]
