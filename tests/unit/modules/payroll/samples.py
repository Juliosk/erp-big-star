"""Deterministic fixtures, independent of HR/MDM persistence."""

from dataclasses import replace
from datetime import date
from decimal import Decimal as D
from typing import Any
from uuid import UUID

from erp.modules.payroll.domain import (
    ClosedTimePeriodSnapshot,
    EmployeePayrollSnapshot,
    PayrollInput,
    PayrollPolicy,
    Rubric,
    RubricCatalog,
    RubricKind,
    VariablePayrollEvent,
    standard_rubrics,
)

COMPANY, EMPLOYEE, MAKER, CHECKER, ADJUSTER = (UUID(int=i) for i in range(1, 6))
PERIOD = date(2026, 11, 1)


def source(**changes: Any) -> PayrollInput:
    catalog = RubricCatalog(
        COMPANY,
        1,
        date(2026, 1, 1),
        date(2026, 12, 31),
        "CCT/2026/v1",
        (
            *standard_rubrics(),
            Rubric("BONUS", "Bonus salarial", RubricKind.EARNING, True, True, True, True),
            Rubric("REIMBURSEMENT", "Reembolso comprovado", RubricKind.EARNING),
            Rubric("ADVANCE", "Adiantamento", RubricKind.DEDUCTION),
            Rubric("OTHER_CHARGE", "Encargo", RubricKind.EMPLOYER_CHARGE),
        ),
    )
    default = PayrollInput(
        UUID(int=10),
        MAKER,
        EmployeePayrollSnapshot(COMPANY, EMPLOYEE, 1, D("2200"), D("220")),
        ClosedTimePeriodSnapshot(
            COMPANY, EMPLOYEE, PERIOD, UUID(int=11), UUID(int=12), 1, "a" * 64, CHECKER
        ),
        date(2026, 11, 30),
        PayrollPolicy("CCT/2026/urban-monthly"),
        catalog,
    )
    return replace(default, **changes)


def event(code: str = "BONUS", value: str = "100", **changes: Any) -> VariablePayrollEvent:
    return replace(
        VariablePayrollEvent(UUID(int=20), COMPANY, EMPLOYEE, PERIOD, code, D(value), ADJUSTER),
        **changes,
    )
