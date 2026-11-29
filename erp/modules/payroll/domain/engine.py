"""Pure monthly urban payroll. No I/O, clock, UUID generation or implicit policy lookup."""

from decimal import Decimal, localcontext

from erp.modules.payroll.domain.errors import PayrollError
from erp.modules.payroll.domain.inputs import PayrollInput
from erp.modules.payroll.domain.pay_stub import PayStub, PayStubLine, taxable_base
from erp.modules.payroll.domain.rubrics import RubricKind, standard_rubrics
from erp.modules.payroll.domain.taxes import PayrollTaxRules
from erp.modules.payroll.domain.values import ZERO, calculation_context, rounded


class PayrollEngine:
    def calculate(self, source: PayrollInput, rules: PayrollTaxRules) -> PayStub:
        if not isinstance(source, PayrollInput) or not isinstance(rules, PayrollTaxRules):
            raise PayrollError("Typed calculation input and tax snapshots are required.")
        rules.inss.require(source.attendance.competence)
        rules.irrf.require(source.payment_date)
        with localcontext(calculation_context()):
            amounts = self._earnings(source)
            lines = self._lines(source, amounts)
            inss = rules.inss.contribution(
                taxable_base(lines, "inss"),
                source.attendance.competence,
                previous_base=source.previous_inss_base,
            )
            income_tax = rules.assess_income_tax(
                taxable_base(lines, "irrf"),
                source.payment_date,
                legal_deductions=inss + source.other_legal_irrf_deductions,
                dependants=source.employee.dependants,
                method=source.policy.deduction_method,
                previous_income=source.previous_cash_income,
                previous_legal_deductions=source.previous_cash_legal_deductions,
                previously_withheld=source.previous_irrf_withheld,
            )
            amounts.update(
                INSS=inss,
                IRRF=income_tax.due,
                FGTS=rules.fgts(
                    taxable_base(lines, "fgts"),
                    source.attendance.competence,
                    apprentice=source.employee.apprentice,
                ),
            )
            return PayStub(source, rules, self._lines(source, amounts), income_tax)

    def _earnings(self, source: PayrollInput) -> dict[str, Decimal]:
        employee, attendance, policy = source.employee, source.attendance, source.policy
        hourly = employee.salary / employee.monthly_hours
        night_hourly_seconds = Decimal(policy.night_hour_seconds)
        night_hours = Decimal(attendance.night_seconds) / night_hourly_seconds
        values = {
            "SALARY": rounded(employee.salary * employee.salary_days / 30),
            "NIGHT_PREMIUM": rounded(hourly * night_hours * policy.night_premium_rate),
            "ABSENCE": rounded(employee.salary * attendance.absence_days / 30),
            "LATENESS": rounded(hourly * attendance.lateness_seconds / 3600),
            "DSR_LOSS": rounded(employee.salary * attendance.unpaid_rest_days / 30),
        }
        for code, seconds, night_seconds, surcharge in (
            (
                "OVERTIME_50",
                attendance.overtime_50_seconds,
                attendance.night_overtime_50_seconds,
                Decimal("0.50"),
            ),
            (
                "OVERTIME_100",
                attendance.overtime_100_seconds,
                attendance.night_overtime_100_seconds,
                Decimal("1.00"),
            ),
        ):
            day_hours = Decimal(seconds - night_seconds) / 3600
            extra_night_hours = Decimal(night_seconds) / night_hourly_seconds
            # NIGHT_PREMIUM already contains the night premium on every eligible hour.
            # Add its overtime surcharge here, not the full premium for a second time.
            values[code] = rounded(
                hourly
                * (
                    day_hours * (1 + surcharge)
                    + extra_night_hours * (1 + (1 + policy.night_premium_rate) * surcharge)
                )
            )
        reserved = {rubric.code for rubric in standard_rubrics()}
        for event in source.variables:
            rubric = source.catalog.get(event.rubric_code)
            if rubric.code in reserved or rubric.kind is RubricKind.EMPLOYER_CHARGE:
                raise PayrollError(
                    "Variable events cannot replace reserved or employer-charge formulas."
                )
            values[rubric.code] = values.get(rubric.code, ZERO) + event.value
        dsr_base = sum(
            (value for code, value in values.items() if source.catalog.get(code).dsr), start=ZERO
        )
        values["DSR_VARIABLE"] = rounded(
            dsr_base * attendance.dsr_rest_days / attendance.dsr_workdays
        )
        return values

    @staticmethod
    def _lines(source: PayrollInput, amounts: dict[str, Decimal]) -> tuple[PayStubLine, ...]:
        always = {"SALARY", "INSS", "IRRF", "FGTS"}
        return tuple(
            PayStubLine(rubric, rounded(amounts.get(rubric.code, ZERO)))
            for rubric in source.catalog.rubrics
            if rubric.code in always or amounts.get(rubric.code, ZERO) != ZERO
        )


__all__ = ["PayrollEngine"]
