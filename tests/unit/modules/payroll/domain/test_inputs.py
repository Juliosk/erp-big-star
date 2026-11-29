"""Type, scope, exactness and evidence invariants at every pure input boundary."""

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal as D
from typing import Any
from uuid import UUID

import pytest

from erp.modules.payroll.domain import PayrollError, Rubric, RubricKind
from erp.modules.payroll.domain.values import (
    amount,
    decimal_range,
    identity,
    integer,
    period,
    reference,
)
from tests.unit.modules.payroll.samples import source


@pytest.mark.parametrize(
    "bad", [1, 1.0, D("NaN"), D("Infinity"), D("-.01"), D("1000000000001"), D(".001")]
)
def test_exact_money(bad: Any) -> None:
    with pytest.raises(PayrollError):
        amount(bad)


def test_basic_value_guards() -> None:
    assert amount(D("1.000")) == D("1.00")
    bad: Any
    for bad in (None, D("NaN"), D("-1"), D("1000001")):
        with pytest.raises(PayrollError):
            decimal_range(bad)
    for bad in (True, -1, 2_147_483_648):
        with pytest.raises(PayrollError):
            integer(bad)
    for bad in (None, UUID(int=0)):
        with pytest.raises(PayrollError):
            identity(bad)
    for bad in (None, "", " leading", "trailing ", "a" * 251, "x\ny"):
        with pytest.raises(PayrollError):
            reference(bad)
    for bad in (None, date(2026, 11, 2), datetime(2026, 11, 1)):  # noqa: DTZ001
        with pytest.raises(PayrollError):
            period(bad)


@pytest.mark.parametrize(
    ("target", "field", "bad"),
    [
        ("employee", "apprentice", 1),
        ("employee", "monthly_hours", D("0")),
        ("employee", "salary_days", D("31")),
        ("employee", "dependants", True),
        ("attendance", "source_hash", None),
        ("attendance", "source_hash", "x" * 64),
        ("attendance", "night_overtime_50_seconds", 1),
        ("attendance", "night_overtime_100_seconds", 1),
        ("attendance", "dsr_rest_days", 31),
        ("attendance", "lateness_seconds", -1),
        ("policy", "night_premium_rate", D(".19")),
        ("policy", "night_hour_seconds", 3600),
        ("policy", "night_hour_seconds", 3150.0),
        ("policy", "deduction_method", "LEGAL"),
        ("catalog", "valid_from", None),
        ("catalog", "valid_until", date(2025, 1, 1)),
        ("catalog", "rubrics", []),
        ("catalog", "rubrics", (None,)),
    ],
)
def test_snapshot_validation(target: str, field: str, bad: Any) -> None:
    with pytest.raises(PayrollError):
        replace(getattr(source(), target), **{field: bad})


def test_night_overlap_and_catalog_duplicate_or_redefined_reserved_rubric() -> None:
    original = source()
    with pytest.raises(PayrollError):
        replace(
            original.attendance,
            overtime_50_seconds=1,
            overtime_100_seconds=1,
            night_overtime_50_seconds=1,
            night_overtime_100_seconds=1,
            night_seconds=1,
        )
    for rubrics in (
        (),
        original.catalog.rubrics * 2,
        (replace(original.catalog.rubrics[0], inss=False), *original.catalog.rubrics[1:]),
    ):
        with pytest.raises(PayrollError):
            replace(original.catalog, rubrics=rubrics)
    with pytest.raises(PayrollError):
        original.catalog.get("UNKNOWN")
    with pytest.raises(PayrollError):
        original.catalog.require(UUID(int=99), original.attendance.competence)
    for on in (None, date(2027, 1, 1)):
        with pytest.raises(PayrollError):
            original.catalog.require(original.employee.company_id, on)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("code", None),
        ("code", "bad"),
        ("kind", "EARNING"),
        ("inss", 1),
        ("dsr", True),
        ("fgts", True),
    ],
)
def test_rubric_validation(field: str, bad: Any) -> None:
    kind = RubricKind.DEDUCTION if field == "dsr" else RubricKind.EMPLOYER_CHARGE
    with pytest.raises(PayrollError):
        replace(Rubric("TEST", "Teste", kind), **{field: bad})


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("employee", None),
        ("attendance", None),
        ("policy", None),
        ("catalog", None),
        ("payment_date", None),
        ("payment_date", date(2026, 10, 31)),
        ("variables", []),
        ("variables", (None,)),
    ],
)
def test_calculation_input_validation(field: str, bad: Any) -> None:
    with pytest.raises(PayrollError):
        source(**{field: bad})


def test_scopes_unpaid_days_and_replayed_variable_inputs_fail_closed() -> None:
    from tests.unit.modules.payroll.samples import event

    original = source()
    for field in ("company_id", "employee_id"):
        changes: dict[str, Any] = {field: UUID(int=99)}
        with pytest.raises(PayrollError):
            source(attendance=replace(original.attendance, **changes))
    with pytest.raises(PayrollError):
        source(
            employee=replace(original.employee, salary_days=D("0")),
            attendance=replace(original.attendance, absence_days=D("1")),
        )
    with pytest.raises(PayrollError):
        source(variables=(event(), event()))
    for changes in (
        {"company_id": UUID(int=99)},
        {"employee_id": UUID(int=99)},
        {"competence": date(2026, 10, 1)},
    ):
        with pytest.raises(PayrollError):
            source(variables=(event(**changes),))
