"""Strict payroll HTTP inputs; monetary JSON values use exact decimal strings."""

from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from erp.modules.hr.contracts import PayrollAttendanceAllocation
from erp.modules.payroll.application.batches import PeriodCalculation
from erp.modules.payroll.domain import (
    DeductionMethod,
    PayrollPolicy,
    PayrollTaxRules,
    ProgressiveTable,
    Rubric,
    RubricCatalog,
    RubricKind,
    TaxBand,
    standard_rubrics,
)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_validator("*", mode="before")
    @classmethod
    def exact(cls, value: Any) -> Any:
        if isinstance(value, float):
            raise ValueError("Use exact decimal strings instead of JSON floating-point numbers.")
        return value


class PolicyInput(Input):
    reference: str = Field(min_length=1, max_length=250)
    night_premium_rate: Decimal = Decimal(".20")
    night_hour_seconds: int = 3150
    deduction_method: DeductionMethod = DeductionMethod.MOST_BENEFICIAL

    def domain(self) -> PayrollPolicy:
        return PayrollPolicy(**self.model_dump())


class EnrollmentInput(Input):
    employee_id: UUID
    salary: Decimal
    monthly_hours: Decimal
    dependants: int = Field(ge=0, le=100)
    apprentice: bool
    cpf: str = Field(min_length=11, max_length=14)
    partner_id: UUID
    account_id: UUID
    pix_key: str | None = Field(default=None, max_length=250)
    policy: PolicyInput


class BeneficiarySearch(Input):
    cpf: str = Field(min_length=11, max_length=14)


class BandInput(Input):
    upper: Decimal | None
    rate: Decimal
    deduction: Decimal = Decimal("0")


class TableInput(Input):
    code: str
    valid_from: date
    valid_until: date
    source: str
    bands: list[BandInput] = Field(min_length=1, max_length=100)

    def domain(self) -> ProgressiveTable:
        return ProgressiveTable(
            self.code,
            self.valid_from,
            self.valid_until,
            tuple(TaxBand(**band.model_dump()) for band in self.bands),
            self.source,
        )


class RulesInput(Input):
    inss: TableInput
    irrf: TableInput
    dependent_deduction: Decimal
    simplified_deduction: Decimal
    exempt_income_limit: Decimal
    reduction_income_limit: Decimal
    reduction_constant: Decimal
    reduction_factor: Decimal
    fgts_rate: Decimal
    apprentice_fgts_rate: Decimal
    fgts_source: str

    def domain(self) -> PayrollTaxRules:
        values = self.model_dump(exclude={"inss", "irrf"})
        return PayrollTaxRules(self.inss.domain(), self.irrf.domain(), **values)


class RubricInput(Input):
    code: str
    name: str
    kind: RubricKind
    inss: bool = False
    irrf: bool = False
    fgts: bool = False
    dsr: bool = False


class CatalogInput(Input):
    valid_from: date
    valid_until: date
    reference: str
    rubrics: list[RubricInput] = Field(default_factory=list, max_length=200)

    def domain(self, company: UUID, version: int) -> RubricCatalog:
        return RubricCatalog(
            company,
            version,
            self.valid_from,
            self.valid_until,
            self.reference,
            tuple(Rubric(**row.model_dump()) for row in self.rubrics)
            if self.rubrics
            else standard_rubrics(),
        )


class VariableInput(Input):
    employee_id: UUID
    competence: date
    rubric_code: str
    value: Decimal
    catalog_id: UUID
    catalog_version: int = Field(ge=1)


class AllocationInput(Input):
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

    def domain(self) -> PayrollAttendanceAllocation:
        return PayrollAttendanceAllocation(**self.model_dump())


class ClassificationInput(Input):
    allocation: AllocationInput
    justification: str = Field(min_length=1, max_length=250)


class IngestInput(Input):
    event_id: UUID


class BatchInput(Input):
    competence: date


class PeriodInput(Input):
    event_id: UUID
    salary_days: Decimal
    history_reference: str = Field(min_length=1, max_length=250)
    previous_inss_base: Decimal
    previous_cash_income: Decimal
    previous_cash_legal_deductions: Decimal
    previous_irrf_withheld: Decimal
    other_legal_irrf_deductions: Decimal

    def domain(self) -> PeriodCalculation:
        return PeriodCalculation(**self.model_dump())


class CalculationInput(Input):
    periods: list[PeriodInput] = Field(min_length=1, max_length=100)
    rules_id: UUID
    rules_version: int = Field(ge=1)
    catalog_id: UUID
    catalog_version: int = Field(ge=1)
    payment_date: date


class ReviewInput(Input):
    reason: str = Field(min_length=1, max_length=250)
