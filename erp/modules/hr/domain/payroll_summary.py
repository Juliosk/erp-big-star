"""Explicit payroll allocation of closed attendance; never infer paid overtime from a bank."""

from dataclasses import asdict, dataclass
from decimal import Context, Decimal, localcontext

from erp.modules.hr.domain.time_attendance import AttendanceError


class PayrollAllocationError(AttendanceError):
    code = "HR_PAYROLL_ALLOCATION_INVALID"


@dataclass(frozen=True, slots=True)
class PayrollAttendanceAllocation:
    policy_reference: str
    overtime_50_seconds: int
    overtime_100_seconds: int
    night_overtime_50_seconds: int
    night_overtime_100_seconds: int
    absence_seconds: int
    absence_days: Decimal
    lateness_seconds: int
    unpaid_rest_days: Decimal
    dsr_workdays: int
    dsr_rest_days: int

    def __post_init__(self) -> None:
        if (
            not isinstance(self.policy_reference, str)
            or not self.policy_reference.strip()
            or len(self.policy_reference) > 250
        ):
            raise PayrollAllocationError("An approved payroll allocation policy is required.")
        for seconds in (
            self.overtime_50_seconds,
            self.overtime_100_seconds,
            self.night_overtime_50_seconds,
            self.night_overtime_100_seconds,
            self.absence_seconds,
            self.lateness_seconds,
        ):
            if type(seconds) is not int or not 0 <= seconds <= 31 * 86400:
                raise PayrollAllocationError("Invalid classified attendance seconds.")
        for days in (self.absence_days, self.unpaid_rest_days):
            if not isinstance(days, Decimal) or not days.is_finite() or not 0 <= days <= 30:
                raise PayrollAllocationError("Invalid unpaid day allocation.")
        if (self.absence_days > 0) != (self.absence_seconds > 0):
            raise PayrollAllocationError(
                "Unpaid absence days require their classified physical seconds."
            )
        if (
            self.night_overtime_50_seconds > self.overtime_50_seconds
            or self.night_overtime_100_seconds > self.overtime_100_seconds
        ):
            raise PayrollAllocationError("Night overtime must be a subset of the paid overtime.")
        if (
            type(self.dsr_workdays) is not int
            or not 1 <= self.dsr_workdays <= 31
            or type(self.dsr_rest_days) is not int
            or not 0 <= self.dsr_rest_days <= 31
        ):
            raise PayrollAllocationError("An explicit working/rest calendar is required.")

    def validate_totals(
        self,
        *,
        overtime: int,
        shortfall: int,
        night: int,
        bank_credit: int,
        bank_debit: int,
        calendar_days: int,
    ) -> None:
        if self.overtime_50_seconds + self.overtime_100_seconds + bank_credit != overtime:
            raise PayrollAllocationError(
                "Paid and banked overtime must exactly partition the assessed surplus."
            )
        if self.absence_seconds + self.lateness_seconds + bank_debit != shortfall:
            raise PayrollAllocationError(
                "Unpaid and banked shortfall must exactly partition the assessed deficit."
            )
        if self.night_overtime_50_seconds + self.night_overtime_100_seconds > night:
            raise PayrollAllocationError("Classified night overtime exceeds assessed night work.")
        if self.dsr_workdays + self.dsr_rest_days > calendar_days:
            raise PayrollAllocationError("Payroll calendar exceeds the assessed competence.")
        with localcontext(Context(prec=40)):
            if self.absence_days + self.unpaid_rest_days > 30:
                raise PayrollAllocationError("Unpaid days exceed a monthly salary period.")

    def snapshot(self) -> dict[str, object]:
        return {
            key: str(value) if isinstance(value, Decimal) else value
            for key, value in asdict(self).items()
        }


__all__ = ["PayrollAllocationError", "PayrollAttendanceAllocation"]
