"""Immutable payslip, frozen inputs/rules and deterministic content fingerprint."""

import hashlib
import json
from dataclasses import asdict, dataclass, field
from decimal import Decimal, localcontext

from erp.modules.payroll.domain.errors import PayrollError
from erp.modules.payroll.domain.inputs import PayrollInput
from erp.modules.payroll.domain.rubrics import Rubric, RubricKind
from erp.modules.payroll.domain.taxes import IncomeTaxResult, PayrollTaxRules
from erp.modules.payroll.domain.values import ZERO, amount, calculation_context


@dataclass(frozen=True, slots=True)
class PayStubLine:
    rubric: Rubric
    amount: Decimal = field(repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.rubric, Rubric):
            raise PayrollError("A typed rubric is required.")
        amount(self.amount)


def taxable_base(lines: tuple[PayStubLine, ...], incidence: str) -> Decimal:
    if incidence not in {"inss", "irrf", "fgts"}:
        raise PayrollError("Unknown tax incidence.")
    with localcontext(calculation_context()):
        return max(
            ZERO,
            sum(
                (
                    line.amount * (-1 if line.rubric.kind is RubricKind.DEDUCTION else 1)
                    for line in lines
                    if getattr(line.rubric, incidence)
                ),
                start=ZERO,
            ),
        )


@dataclass(frozen=True, slots=True)
class PayStub:
    source: PayrollInput = field(repr=False)
    rules: PayrollTaxRules = field(repr=False)
    lines: tuple[PayStubLine, ...] = field(repr=False)
    income_tax: IncomeTaxResult = field(repr=False)

    def __post_init__(self) -> None:
        if (
            not isinstance(self.source, PayrollInput)
            or not isinstance(self.rules, PayrollTaxRules)
            or not isinstance(self.income_tax, IncomeTaxResult)
        ):
            raise PayrollError("Payslip requires frozen payroll and tax snapshots.")
        self.rules.inss.require(self.source.attendance.competence)
        self.rules.irrf.require(self.source.payment_date)
        if not isinstance(self.lines, tuple) or any(
            not isinstance(line, PayStubLine) for line in self.lines
        ):
            raise PayrollError("Payslip lines must be an immutable typed tuple.")
        codes = {line.rubric.code for line in self.lines}
        if len(codes) != len(self.lines) or not {"SALARY", "INSS", "IRRF", "FGTS"} <= codes:
            raise PayrollError("Payslip must contain unique lines and all statutory assessments.")
        if any(self.source.catalog.get(line.rubric.code) != line.rubric for line in self.lines):
            raise PayrollError("Line incidences differ from the frozen catalog.")
        inss = self.rules.inss.contribution(
            self.inss_base,
            self.source.attendance.competence,
            previous_base=self.source.previous_inss_base,
        )
        fgts = self.rules.fgts(
            self.fgts_base,
            self.source.attendance.competence,
            apprentice=self.source.employee.apprentice,
        )
        if (
            self.value("INSS") != inss
            or self.value("IRRF") != self.income_tax.due
            or self.value("FGTS") != fgts
        ):
            raise PayrollError("Payslip statutory lines disagree with their assessments.")
        with localcontext(calculation_context()):
            expected_income_tax = self.rules.assess_income_tax(
                self.irrf_wages,
                self.source.payment_date,
                legal_deductions=inss + self.source.other_legal_irrf_deductions,
                dependants=self.source.employee.dependants,
                method=self.source.policy.deduction_method,
                previous_income=self.source.previous_cash_income,
                previous_legal_deductions=self.source.previous_cash_legal_deductions,
                previously_withheld=self.source.previous_irrf_withheld,
            )
            if self.income_tax != expected_income_tax:
                raise PayrollError("Income tax does not match the frozen source and rules.")
            if self.net < ZERO:
                raise PayrollError("Payslip net payable is negative.")

    def value(self, code: str) -> Decimal:
        return next((line.amount for line in self.lines if line.rubric.code == code), ZERO)

    def _total(self, kind: RubricKind) -> Decimal:
        with localcontext(calculation_context()):
            return sum((line.amount for line in self.lines if line.rubric.kind is kind), start=ZERO)

    @property
    def gross(self) -> Decimal:
        return self._total(RubricKind.EARNING)

    @property
    def deductions(self) -> Decimal:
        return self._total(RubricKind.DEDUCTION)

    @property
    def employer_charges(self) -> Decimal:
        return self._total(RubricKind.EMPLOYER_CHARGE)

    @property
    def net(self) -> Decimal:
        with localcontext(calculation_context()):
            return self.gross - self.deductions

    @property
    def inss_base(self) -> Decimal:
        return taxable_base(self.lines, "inss")

    @property
    def irrf_wages(self) -> Decimal:
        return taxable_base(self.lines, "irrf")

    @property
    def fgts_base(self) -> Decimal:
        return taxable_base(self.lines, "fgts")

    @property
    def fingerprint(self) -> str:
        def encode(value: object) -> str:
            if isinstance(value, Decimal):
                raw = format(value, "f")
                return raw.rstrip("0").rstrip(".") if "." in raw else raw
            return str(value)

        return hashlib.sha256(
            json.dumps(asdict(self), default=encode, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()


__all__ = ["PayStub", "PayStubLine", "taxable_base"]
