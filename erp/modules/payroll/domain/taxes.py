"""Versioned monthly tax rules with explicit validity and eSocial cent truncation."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from enum import StrEnum
from typing import cast

from erp.modules.payroll.domain.errors import PayrollError, PayrollTableGapError
from erp.modules.payroll.domain.values import (
    ZERO,
    amount,
    calculation_context,
    decimal_range,
    integer,
    reference,
    truncated,
)


@dataclass(frozen=True, slots=True)
class TaxBand:
    upper: Decimal | None
    rate: Decimal
    deduction: Decimal = ZERO

    def __post_init__(self) -> None:
        if self.upper is not None:
            amount(self.upper)
            if self.upper == 0:
                raise PayrollError("A band ceiling must be positive.")
        decimal_range(self.rate, maximum="1")
        amount(self.deduction)


@dataclass(frozen=True, slots=True)
class ProgressiveTable:
    code: str
    valid_from: date
    valid_until: date
    bands: tuple[TaxBand, ...]
    source: str

    def __post_init__(self) -> None:
        reference(self.code)
        reference(self.source)
        if (
            type(self.valid_from) is not date
            or type(self.valid_until) is not date
            or self.valid_from > self.valid_until
        ):
            raise PayrollError("Tax table validity is invalid.")
        if (
            not isinstance(self.bands, tuple)
            or not self.bands
            or any(not isinstance(band, TaxBand) for band in self.bands)
        ):
            raise PayrollError("An immutable nonempty band tuple is required.")
        previous = ZERO
        for index, band in enumerate(self.bands):
            if band.upper is None:
                if index != len(self.bands) - 1:
                    raise PayrollError("Only the final band may be unbounded.")
            elif band.upper <= previous:
                raise PayrollError("Band ceilings must strictly increase.")
            else:
                previous = band.upper

    def require(self, on: date) -> None:
        if type(on) is not date or not self.valid_from <= on <= self.valid_until:
            raise PayrollTableGapError("No approved tax table covers the requested date.")

    def contribution(self, base: Decimal, on: date, *, previous_base: Decimal = ZERO) -> Decimal:
        self.require(on)
        amount(base)
        amount(previous_base)
        if any(band.deduction != ZERO for band in self.bands) or self.bands[-1].upper is None:
            raise PayrollError("Contributions require capped marginal bands without deductions.")
        with localcontext(calculation_context()):
            total, lower = ZERO, ZERO
            for band in self.bands:
                upper = cast(Decimal, band.upper)
                taxable = max(ZERO, min(base + previous_base, upper) - max(lower, previous_base))
                # MOS S-1.3 S-5001: truncate each marginal band, including multiple RGPS links.
                total += truncated(taxable * band.rate)
                lower = upper
            return total

    def income_tax(self, base: Decimal, on: date) -> Decimal:
        self.require(on)
        amount(base)
        if self.bands[-1].upper is not None:
            raise PayrollError("Income tax requires an unbounded final bracket.")
        with localcontext(calculation_context()):
            band = next(band for band in self.bands if band.upper is None or base <= band.upper)
            return truncated(max(ZERO, base * band.rate - band.deduction))


class DeductionMethod(StrEnum):
    LEGAL = "LEGAL"
    SIMPLIFIED = "SIMPLIFIED"
    MOST_BENEFICIAL = "MOST_BENEFICIAL"


@dataclass(frozen=True, slots=True)
class IncomeTaxResult:
    taxable_income: Decimal
    deduction: Decimal
    method: DeductionMethod
    base: Decimal
    before_reduction: Decimal
    reduction: Decimal
    previously_withheld: Decimal
    due: Decimal

    def __post_init__(self) -> None:
        for value in (
            self.taxable_income,
            self.deduction,
            self.base,
            self.before_reduction,
            self.reduction,
            self.previously_withheld,
            self.due,
        ):
            amount(value)
        with localcontext(calculation_context()):
            if (
                not isinstance(self.method, DeductionMethod)
                or self.method is DeductionMethod.MOST_BENEFICIAL
                or (
                    self.base != max(ZERO, self.taxable_income - self.deduction)
                    or self.reduction > self.before_reduction
                    or self.due
                    != max(ZERO, self.before_reduction - self.reduction - self.previously_withheld)
                )
            ):
                raise PayrollError("Inconsistent income tax assessment.")


@dataclass(frozen=True, slots=True)
class PayrollTaxRules:
    inss: ProgressiveTable
    irrf: ProgressiveTable
    dependent_deduction: Decimal
    simplified_deduction: Decimal
    exempt_income_limit: Decimal
    reduction_income_limit: Decimal
    reduction_constant: Decimal
    reduction_factor: Decimal
    fgts_rate: Decimal
    apprentice_fgts_rate: Decimal
    fgts_source: str

    def __post_init__(self) -> None:
        if not isinstance(self.inss, ProgressiveTable) or not isinstance(
            self.irrf, ProgressiveTable
        ):
            raise PayrollError("Typed, immutable tax tables are required.")
        for value in (
            self.dependent_deduction,
            self.simplified_deduction,
            self.exempt_income_limit,
            self.reduction_income_limit,
            self.reduction_constant,
        ):
            amount(value)
        if self.exempt_income_limit >= self.reduction_income_limit:
            raise PayrollError("Income reduction thresholds must increase.")
        for rate in (self.reduction_factor, self.fgts_rate, self.apprentice_fgts_rate):
            decimal_range(rate, maximum="1")
        reference(self.fgts_source)

    def assess_income_tax(
        self,
        taxable_income: Decimal,
        payment_date: date,
        *,
        legal_deductions: Decimal,
        dependants: int = 0,
        method: DeductionMethod = DeductionMethod.MOST_BENEFICIAL,
        previous_income: Decimal = ZERO,
        previous_legal_deductions: Decimal = ZERO,
        previously_withheld: Decimal = ZERO,
    ) -> IncomeTaxResult:
        for value in (
            taxable_income,
            legal_deductions,
            previous_income,
            previous_legal_deductions,
            previously_withheld,
        ):
            amount(value)
        integer(dependants, maximum=100)
        if not isinstance(method, DeductionMethod):
            raise PayrollError("A typed deduction method is required.")
        with localcontext(calculation_context()):
            income = taxable_income + previous_income
            legal = (
                legal_deductions + previous_legal_deductions + self.dependent_deduction * dependants
            )
            selected = method
            if method is DeductionMethod.MOST_BENEFICIAL:
                selected = (
                    DeductionMethod.LEGAL
                    if legal >= self.simplified_deduction
                    else DeductionMethod.SIMPLIFIED
                )
            deduction = legal if selected is DeductionMethod.LEGAL else self.simplified_deduction
            base = max(ZERO, income - deduction)
            before = self.irrf.income_tax(base, payment_date)
            if income <= self.exempt_income_limit:
                reduction = before
            elif income <= self.reduction_income_limit:
                reduction = min(
                    before,
                    truncated(max(ZERO, self.reduction_constant - self.reduction_factor * income)),
                )
            else:
                reduction = ZERO
            return IncomeTaxResult(
                income,
                deduction,
                selected,
                base,
                before,
                reduction,
                previously_withheld,
                max(ZERO, before - reduction - previously_withheld),
            )

    def fgts(self, base: Decimal, competence: date, *, apprentice: bool = False) -> Decimal:
        self.inss.require(competence)
        amount(base)
        if type(apprentice) is not bool:
            raise PayrollError("An explicit apprentice flag is required.")
        with localcontext(calculation_context()):
            return truncated(base * (self.apprentice_fgts_rate if apprentice else self.fgts_rate))


__all__ = ["DeductionMethod", "IncomeTaxResult", "PayrollTaxRules", "ProgressiveTable", "TaxBand"]
