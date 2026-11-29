"""Frozen consumer-side contracts; payroll never imports private RH/MDM/Treasury entities."""

import re
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, localcontext
from uuid import UUID

from erp.modules.payroll.domain.errors import PayrollError, PayrollScopeError
from erp.modules.payroll.domain.rubrics import RubricCatalog
from erp.modules.payroll.domain.taxes import DeductionMethod
from erp.modules.payroll.domain.values import (
    ZERO,
    amount,
    calculation_context,
    decimal_range,
    identity,
    integer,
    period,
    reference,
)


@dataclass(frozen=True, slots=True)
class EmployeePayrollSnapshot:
    company_id: UUID
    employee_id: UUID
    contract_version: int
    salary: Decimal = field(repr=False)
    monthly_hours: Decimal
    salary_days: Decimal = Decimal("30")
    dependants: int = 0
    apprentice: bool = False

    def __post_init__(self) -> None:
        identity(self.company_id)
        identity(self.employee_id)
        integer(self.contract_version, minimum=1)
        amount(self.salary)
        decimal_range(self.monthly_hours, minimum="0.01", maximum="744")
        decimal_range(self.salary_days, maximum="30")
        integer(self.dependants, maximum=100)
        if type(self.apprentice) is not bool:
            raise PayrollError("Apprentice category must be explicit.")


@dataclass(frozen=True, slots=True)
class ClosedTimePeriodSnapshot:
    company_id: UUID
    employee_id: UUID
    competence: date
    event_id: UUID
    period_id: UUID
    version: int
    source_hash: str
    closed_by: UUID
    overtime_50_seconds: int = 0
    overtime_100_seconds: int = 0
    night_seconds: int = 0
    night_overtime_50_seconds: int = 0
    night_overtime_100_seconds: int = 0
    absence_days: Decimal = ZERO
    lateness_seconds: int = 0
    unpaid_rest_days: Decimal = ZERO
    dsr_workdays: int = 26
    dsr_rest_days: int = 4

    def __post_init__(self) -> None:
        for value in (
            self.company_id,
            self.employee_id,
            self.event_id,
            self.period_id,
            self.closed_by,
        ):
            identity(value)
        period(self.competence)
        integer(self.version, minimum=1)
        if (
            not isinstance(self.source_hash, str)
            or re.fullmatch(r"[0-9a-f]{64}", self.source_hash) is None
        ):
            raise PayrollError("Closed attendance requires its canonical evidence hash.")
        for seconds in (
            self.overtime_50_seconds,
            self.overtime_100_seconds,
            self.night_seconds,
            self.night_overtime_50_seconds,
            self.night_overtime_100_seconds,
            self.lateness_seconds,
        ):
            integer(seconds, maximum=31 * 86400)
        if (
            self.night_overtime_50_seconds > self.overtime_50_seconds
            or self.night_overtime_100_seconds > self.overtime_100_seconds
            or self.night_overtime_50_seconds + self.night_overtime_100_seconds > self.night_seconds
        ):
            raise PayrollError(
                "Night overtime must be a classified subset of overtime/night totals."
            )
        decimal_range(self.absence_days, maximum="30")
        decimal_range(self.unpaid_rest_days, maximum="30")
        integer(self.dsr_workdays, minimum=1, maximum=31)
        integer(self.dsr_rest_days, maximum=31)
        if (
            self.dsr_workdays + self.dsr_rest_days
            > monthrange(self.competence.year, self.competence.month)[1]
        ):
            raise PayrollError("DSR calendar exceeds the competence.")


@dataclass(frozen=True, slots=True)
class VariablePayrollEvent:
    id: UUID
    company_id: UUID
    employee_id: UUID
    competence: date
    rubric_code: str
    value: Decimal = field(repr=False)
    authored_by: UUID

    def __post_init__(self) -> None:
        for identifier in (self.id, self.company_id, self.employee_id, self.authored_by):
            identity(identifier)
        period(self.competence)
        reference(self.rubric_code)
        amount(self.value)


@dataclass(frozen=True, slots=True)
class PayrollPolicy:
    reference: str
    night_premium_rate: Decimal = Decimal("0.20")
    night_hour_seconds: int = 3150
    deduction_method: DeductionMethod = DeductionMethod.MOST_BENEFICIAL

    def __post_init__(self) -> None:
        reference(self.reference)
        decimal_range(self.night_premium_rate, minimum="0.20", maximum="1")
        # This first slice covers the urban reduced night hour; other regimes need another policy.
        if (
            self.night_hour_seconds != 3150
            or type(self.night_hour_seconds) is not int
            or not isinstance(self.deduction_method, DeductionMethod)
        ):
            raise PayrollError("Unsupported night-hour or deduction policy.")


@dataclass(frozen=True, slots=True)
class PayrollInput:
    id: UUID
    prepared_by: UUID
    employee: EmployeePayrollSnapshot
    attendance: ClosedTimePeriodSnapshot
    payment_date: date
    policy: PayrollPolicy
    catalog: RubricCatalog
    variables: tuple[VariablePayrollEvent, ...] = field(default=(), repr=False)
    other_legal_irrf_deductions: Decimal = field(default=ZERO, repr=False)
    previous_inss_base: Decimal = field(default=ZERO, repr=False)
    previous_cash_income: Decimal = field(default=ZERO, repr=False)
    previous_cash_legal_deductions: Decimal = field(default=ZERO, repr=False)
    previous_irrf_withheld: Decimal = field(default=ZERO, repr=False)

    def __post_init__(self) -> None:
        identity(self.id)
        identity(self.prepared_by)
        if (
            not isinstance(self.employee, EmployeePayrollSnapshot)
            or not isinstance(self.attendance, ClosedTimePeriodSnapshot)
            or not isinstance(self.policy, PayrollPolicy)
            or not isinstance(self.catalog, RubricCatalog)
        ):
            raise PayrollError("Typed immutable payroll snapshots are required.")
        employee, attendance = self.employee, self.attendance
        if (employee.company_id, employee.employee_id) != (
            attendance.company_id,
            attendance.employee_id,
        ):
            raise PayrollScopeError("Attendance belongs to another employee/company.")
        if type(self.payment_date) is not date or self.payment_date < attendance.competence:
            raise PayrollError("Payment must not precede the competence.")
        self.catalog.require(employee.company_id, attendance.competence)
        with localcontext(calculation_context()):
            if attendance.absence_days + attendance.unpaid_rest_days > employee.salary_days:
                raise PayrollError("Unpaid days exceed contractual salary days.")
        if not isinstance(self.variables, tuple) or any(
            not isinstance(event, VariablePayrollEvent) for event in self.variables
        ):
            raise PayrollError("Variable events must be an immutable typed tuple.")
        if len({event.id for event in self.variables}) != len(self.variables):
            raise PayrollError("Variable event IDs cannot be consumed twice.")
        for event in self.variables:
            if (event.company_id, event.employee_id, event.competence) != (
                employee.company_id,
                employee.employee_id,
                attendance.competence,
            ):
                raise PayrollScopeError("A variable event belongs to another payroll scope.")
        for value in (
            self.other_legal_irrf_deductions,
            self.previous_inss_base,
            self.previous_cash_income,
            self.previous_cash_legal_deductions,
            self.previous_irrf_withheld,
        ):
            amount(value)


__all__ = [
    "ClosedTimePeriodSnapshot",
    "EmployeePayrollSnapshot",
    "PayrollInput",
    "PayrollPolicy",
    "VariablePayrollEvent",
]
