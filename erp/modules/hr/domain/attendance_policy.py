"""Explicit attendance-day boundaries and agreed time-bank rules."""

from calendar import monthrange
from dataclasses import dataclass
from datetime import date, time
from enum import StrEnum
from zoneinfo import ZoneInfo

from erp.modules.hr.domain.time_attendance import NightExtensionPolicy


class TimeBankKind(StrEnum):
    SAME_MONTH = "SAME_MONTH"
    INDIVIDUAL_WRITTEN = "INDIVIDUAL_WRITTEN"
    COLLECTIVE = "COLLECTIVE"


@dataclass(frozen=True, slots=True)
class TimeBankAgreement:
    reference: str
    kind: TimeBankKind
    valid_from: date
    valid_until: date
    compensation_months: int
    allow_debits: bool = False

    def __post_init__(self) -> None:
        if not self.reference.strip() or self.valid_until < self.valid_from:
            raise ValueError("An identified agreement with an ordered validity period is required.")
        if not isinstance(self.kind, TimeBankKind):
            raise ValueError("Unknown time-bank agreement kind.")
        maximum = {
            TimeBankKind.SAME_MONTH: 0,
            TimeBankKind.INDIVIDUAL_WRITTEN: 6,
            TimeBankKind.COLLECTIVE: 12,
        }[self.kind]
        if (
            type(self.compensation_months) is not int
            or not 0 <= self.compensation_months <= maximum
        ):
            raise ValueError("Compensation exceeds the agreement horizon.")
        if self.kind is not TimeBankKind.SAME_MONTH and self.compensation_months == 0:
            raise ValueError("A positive compensation horizon is required.")

    def expiry(self, worked_on: date) -> date:
        if not self.valid_from <= worked_on <= self.valid_until:
            raise ValueError("The agreement does not cover the work date.")
        if self.kind is TimeBankKind.SAME_MONTH:
            return worked_on.replace(day=monthrange(worked_on.year, worked_on.month)[1])
        index = worked_on.year * 12 + worked_on.month - 1 + self.compensation_months
        year, month_index = divmod(index, 12)
        month = month_index + 1
        return date(year, month, min(worked_on.day, monthrange(year, month)[1]))


@dataclass(frozen=True, slots=True)
class AttendancePolicy:
    reference: str
    zone: ZoneInfo
    day_boundary: time = time(0)
    night_extension: NightExtensionPolicy = NightExtensionPolicy.REVIEW
    night_justification: str = ""
    bank: TimeBankAgreement | None = None

    def __post_init__(self) -> None:
        if not self.reference.strip() or not isinstance(self.zone, ZoneInfo):
            raise ValueError("A versioned attendance policy and IANA zone are required.")
        if (
            self.day_boundary.tzinfo is not None
            or self.day_boundary.second
            or self.day_boundary.microsecond
        ):
            raise ValueError("The operational boundary must be a local whole minute.")
        if not isinstance(self.night_extension, NightExtensionPolicy):
            raise ValueError("An explicit night-extension decision is required.")
        if (
            self.night_extension is not NightExtensionPolicy.REVIEW
            and not self.night_justification.strip()
        ):
            raise ValueError("A night-extension decision requires justification.")


__all__ = ["AttendancePolicy", "TimeBankAgreement", "TimeBankKind"]
