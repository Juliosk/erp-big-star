"""Versioned rubric catalog: nature and incidences are explicit, never inferred from labels."""

import re
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from uuid import UUID

from erp.modules.payroll.domain.errors import PayrollError, PayrollScopeError
from erp.modules.payroll.domain.values import identity, integer, reference


class RubricKind(StrEnum):
    EARNING = "EARNING"
    DEDUCTION = "DEDUCTION"
    EMPLOYER_CHARGE = "EMPLOYER_CHARGE"


@dataclass(frozen=True, slots=True)
class Rubric:
    code: str
    name: str
    kind: RubricKind
    inss: bool = False
    irrf: bool = False
    fgts: bool = False
    dsr: bool = False

    def __post_init__(self) -> None:
        if (
            not isinstance(self.code, str)
            or re.fullmatch(r"[A-Z][A-Z0-9_]{0,49}", self.code) is None
        ):
            raise PayrollError("Rubric code is not canonical.")
        reference(self.name)
        if not isinstance(self.kind, RubricKind) or any(
            type(flag) is not bool for flag in (self.inss, self.irrf, self.fgts, self.dsr)
        ):
            raise PayrollError("Rubric nature and incidences must be typed.")
        if self.dsr and self.kind is not RubricKind.EARNING:
            raise PayrollError("Only earnings may generate additional DSR.")
        if self.kind is RubricKind.EMPLOYER_CHARGE and any((self.inss, self.irrf, self.fgts)):
            raise PayrollError("Employer charges cannot recursively create wage bases.")


def standard_rubrics() -> tuple[Rubric, ...]:
    return (
        Rubric("SALARY", "Salário mensal", RubricKind.EARNING, True, True, True),
        Rubric("OVERTIME_50", "Horas extras 50%", RubricKind.EARNING, True, True, True, True),
        Rubric("OVERTIME_100", "Horas extras 100%", RubricKind.EARNING, True, True, True, True),
        Rubric("NIGHT_PREMIUM", "Adicional noturno", RubricKind.EARNING, True, True, True, True),
        Rubric("DSR_VARIABLE", "DSR sobre verbas variáveis", RubricKind.EARNING, True, True, True),
        Rubric("ABSENCE", "Faltas não remuneradas", RubricKind.DEDUCTION, True, True, True),
        Rubric("LATENESS", "Atrasos não remunerados", RubricKind.DEDUCTION, True, True, True),
        Rubric(
            "DSR_LOSS", "DSR não devido validado pelo RH", RubricKind.DEDUCTION, True, True, True
        ),
        Rubric("INSS", "Contribuição previdenciária do segurado", RubricKind.DEDUCTION),
        Rubric("IRRF", "Imposto de renda retido na fonte", RubricKind.DEDUCTION),
        Rubric("FGTS", "Depósito FGTS do empregador", RubricKind.EMPLOYER_CHARGE),
    )


@dataclass(frozen=True, slots=True)
class RubricCatalog:
    company_id: UUID
    version: int
    valid_from: date
    valid_until: date
    reference: str
    rubrics: tuple[Rubric, ...]

    def __post_init__(self) -> None:
        identity(self.company_id)
        integer(self.version, minimum=1)
        reference(self.reference)
        if (
            type(self.valid_from) is not date
            or type(self.valid_until) is not date
            or self.valid_from > self.valid_until
        ):
            raise PayrollError("Rubric validity is invalid.")
        if not isinstance(self.rubrics, tuple) or any(
            not isinstance(item, Rubric) for item in self.rubrics
        ):
            raise PayrollError("Rubrics must be an immutable typed tuple.")
        if len({item.code for item in self.rubrics}) != len(self.rubrics):
            raise PayrollError("Rubric codes must be unique.")
        for required in standard_rubrics():
            if self.get(required.code) != required:
                raise PayrollError("Reserved rubric incidences cannot be redefined.")

    def get(self, code: str) -> Rubric:
        for item in self.rubrics:
            if item.code == code:
                return item
        raise PayrollError("Rubric is absent from the approved catalog.")

    def require(self, company_id: UUID, on: date) -> None:
        if company_id != self.company_id:
            raise PayrollScopeError("Rubric catalog belongs to another company.")
        if type(on) is not date or not self.valid_from <= on <= self.valid_until:
            raise PayrollError("Rubric catalog is not valid for this competence.")


__all__ = ["Rubric", "RubricCatalog", "RubricKind", "standard_rubrics"]
