"""Independent salary vectors, immutable snapshots and deterministic Decimal execution."""

from dataclasses import FrozenInstanceError, replace
from datetime import date
from decimal import Decimal as D
from decimal import Inexact, localcontext
from typing import Any

import pytest

from erp.modules.payroll.domain import (
    PayrollEngine,
    PayrollError,
    PayrollTableGapError,
    PayStubLine,
    RubricKind,
    brazil_2026,
)
from erp.modules.payroll.domain.pay_stub import taxable_base
from tests.unit.modules.payroll.samples import event, source


def test_monthly_salary_net_and_employer_fgts_have_independent_totals() -> None:
    stub = PayrollEngine().calculate(source(), brazil_2026())
    assert stub.gross == D("2200")
    assert stub.value("INSS") == D("173.68")
    assert stub.value("IRRF") == 0
    assert stub.net == D("2026.32")
    assert stub.deductions == D("173.68")
    assert stub.employer_charges == D("176")
    assert stub.fgts_base == stub.inss_base == stub.irrf_wages == D("2200")
    assert stub.value("UNKNOWN") == 0
    assert "2200" not in repr(stub)


@pytest.mark.parametrize(("seconds", "expected"), [(3600, "15"), (7200, "30")])
def test_overtime_50_100_night_and_dsr_are_exact(seconds: int, expected: str) -> None:
    data = source()
    attendance = replace(
        data.attendance,
        overtime_50_seconds=seconds,
        overtime_100_seconds=3600,
        night_seconds=3150,
        dsr_workdays=25,
        dsr_rest_days=5,
    )
    stub = PayrollEngine().calculate(replace(data, attendance=attendance), brazil_2026())
    assert stub.value("OVERTIME_50") == D(expected)
    assert stub.value("OVERTIME_100") == D("20")
    assert stub.value("NIGHT_PREMIUM") == D("2")
    assert stub.value("DSR_VARIABLE") == (D(expected) + D("22")) / 5


@pytest.mark.parametrize(
    ("field", "line", "overtime", "combined"),
    [
        ("50", "OVERTIME_50", "16", "18"),
        ("100", "OVERTIME_100", "22", "24"),
    ],
)
def test_night_overtime_does_not_pay_the_base_night_premium_twice(
    field: str, line: str, overtime: str, combined: str
) -> None:
    data = source()
    changes: dict[str, Any] = {
        f"overtime_{field}_seconds": 3150,
        f"night_overtime_{field}_seconds": 3150,
    }
    attendance = replace(data.attendance, night_seconds=3150, dsr_rest_days=0, **changes)
    stub = PayrollEngine().calculate(replace(data, attendance=attendance), brazil_2026())
    assert stub.value(line) == D(overtime)
    assert stub.value(line) + stub.value("NIGHT_PREMIUM") == D(combined)
    assert stub.value("DSR_VARIABLE") == 0


def test_absences_lateness_dsr_loss_and_custom_incidences_reduce_correct_bases() -> None:
    data = source()
    attendance = replace(
        data.attendance,
        absence_days=D("1"),
        unpaid_rest_days=D("1"),
        lateness_seconds=1800,
        dsr_workdays=25,
        dsr_rest_days=5,
    )
    data = replace(
        data,
        attendance=attendance,
        variables=(
            event(),
            event(id=data.id, value="50"),
            event("REIMBURSEMENT", "100", id=data.attendance.event_id),
            event("ADVANCE", "50", id=data.attendance.period_id),
        ),
    )
    stub = PayrollEngine().calculate(data, brazil_2026())
    assert stub.value("ABSENCE") == stub.value("DSR_LOSS") == D("73.33")
    assert stub.value("LATENESS") == D("5")
    assert stub.value("BONUS") == D("150")
    assert stub.value("DSR_VARIABLE") == D("30")
    assert stub.inss_base == stub.fgts_base == stub.irrf_wages == D("2228.34")
    assert stub.gross == D("2480")
    assert stub.value("ADVANCE") == D("50")


def test_determinism_survives_hostile_ambient_precision_and_nested_snapshots_are_frozen() -> None:
    data = source()
    reference = PayrollEngine().calculate(data, brazil_2026())
    with localcontext() as hostile:
        hostile.prec = 2
        hostile.traps[Inexact] = True
        actual = PayrollEngine().calculate(source(), brazil_2026())
        assert actual == reference
        assert actual.fingerprint == reference.fingerprint
        assert hostile.prec == 2
        assert hostile.traps[Inexact]
    assert len(actual.fingerprint) == 64
    with pytest.raises(FrozenInstanceError):
        actual.source.employee.salary = D("1")  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        actual.lines[0].amount = D("1")  # type: ignore[misc]
    # Canonical Decimal serialization is independent of representational trailing zeros.
    equivalent = PayrollEngine().calculate(
        replace(data, employee=replace(data.employee, salary=D("2200.00"))), brazil_2026()
    )
    assert equivalent.fingerprint == reference.fingerprint


@pytest.mark.parametrize("code", ["SALARY", "INSS", "FGTS", "OTHER_CHARGE", "UNKNOWN"])
def test_variables_cannot_override_statutory_formulas_or_unknown_rubrics(code: str) -> None:
    with pytest.raises(PayrollError):
        PayrollEngine().calculate(source(variables=(event(code),)), brazil_2026())


def test_typed_inputs_missing_future_tables_and_negative_net_fail_closed() -> None:
    engine = PayrollEngine()
    with pytest.raises(PayrollError):
        engine.calculate(None, brazil_2026())  # type: ignore[arg-type]
    with pytest.raises(PayrollError):
        engine.calculate(source(), None)  # type: ignore[arg-type]
    with pytest.raises(PayrollTableGapError):
        engine.calculate(source(payment_date=date(2027, 1, 1)), brazil_2026())
    with pytest.raises(PayrollError):
        engine.calculate(source(variables=(event("ADVANCE", "3000"),)), brazil_2026())


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("source", None),
        ("rules", None),
        ("income_tax", None),
        ("lines", []),
        ("lines", (None,)),
        ("lines", ()),
    ],
)
def test_payslip_types_and_required_lines(field: str, bad: Any) -> None:
    with pytest.raises(PayrollError):
        replace(PayrollEngine().calculate(source(), brazil_2026()), **{field: bad})


def test_payslip_invariants_and_low_level_tax_bases() -> None:
    stub = PayrollEngine().calculate(source(), brazil_2026())
    with pytest.raises(PayrollError):
        PayStubLine(None, D("1"))  # type: ignore[arg-type]
    with pytest.raises(PayrollError):
        taxable_base((), "other")
    assert taxable_base((), "fgts") == 0
    for lines in (
        (*stub.lines, stub.lines[0]),
        tuple(
            replace(line, rubric=replace(line.rubric, inss=False))
            if line.rubric.code == "SALARY"
            else line
            for line in stub.lines
        ),
        *(
            tuple(
                replace(line, amount=line.amount + 1) if line.rubric.code == code else line
                for line in stub.lines
            )
            for code in ("INSS", "IRRF", "FGTS")
        ),
    ):
        with pytest.raises(PayrollError):
            replace(stub, lines=lines)
    different_tax = brazil_2026().assess_income_tax(
        D("2000"), source().payment_date, legal_deductions=D("0")
    )
    with pytest.raises(PayrollError):
        replace(stub, income_tax=different_tax)
    # An internally consistent assessment cannot invent source deductions.
    forged_tax = brazil_2026().assess_income_tax(
        D("2200"), source().payment_date, legal_deductions=D("1000")
    )
    with pytest.raises(PayrollError):
        replace(stub, income_tax=forged_tax)
    assert stub.lines[0].rubric.kind is RubricKind.EARNING
