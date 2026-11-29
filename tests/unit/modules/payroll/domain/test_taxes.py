"""Official independent tax vectors and boundary/validity invariants."""

from dataclasses import replace
from datetime import date
from decimal import Decimal as D
from typing import Any

import pytest

from erp.modules.payroll.domain import (
    DeductionMethod,
    PayrollError,
    PayrollTableGapError,
    ProgressiveTable,
    TaxBand,
    brazil_2026,
)
from tests.unit.modules.payroll.samples import PERIOD


@pytest.mark.parametrize(
    ("base", "expected"),
    [
        ("0", "0"),
        ("1621", "121.57"),
        ("2902.84", "236.93"),
        ("4354.27", "411.10"),
        ("6000", "641.50"),
        ("8475.55", "988.07"),
        ("10000", "988.07"),
    ],
)
def test_inss_truncates_each_band_as_mos_requires(base: str, expected: str) -> None:
    assert brazil_2026().inss.contribution(D(base), PERIOD) == D(expected)


def test_mos_2020_independent_vector_and_multiple_employment_band_consumption() -> None:
    table = ProgressiveTable(
        "MOS-2020",
        date(2020, 1, 1),
        date(2020, 12, 31),
        (
            TaxBand(D("1045"), D(".075")),
            TaxBand(D("2089.60"), D(".09")),
            TaxBand(D("3134.40"), D(".12")),
            TaxBand(D("6101.06"), D(".14")),
        ),
        "MOS S-5001",
    )
    assert table.contribution(D("2000"), date(2020, 1, 1)) == D("164.32")
    current = brazil_2026().inss
    assert current.contribution(D("1000"), PERIOD, previous_base=D("1621")) == D("90")
    assert current.contribution(D("1000"), PERIOD, previous_base=D("9000")) == 0


def test_receita_2026_income_reduction_example_and_monthly_cumulative_cash_basis() -> None:
    rules = brazil_2026()
    result = rules.assess_income_tax(D("6000"), PERIOD, legal_deductions=D("649.60"))
    assert (result.base, result.before_reduction, result.reduction, result.due) == (
        D("5350.40"),
        D("562.63"),
        D("179.75"),
        D("382.88"),
    )
    split = rules.assess_income_tax(
        D("3000"),
        PERIOD,
        legal_deductions=D("349.60"),
        previous_income=D("3000"),
        previous_legal_deductions=D("300"),
        previously_withheld=D("100"),
    )
    assert split.due == D("282.88")
    assert split.taxable_income == D("6000")
    assert (
        rules.assess_income_tax(
            D("6000"), PERIOD, legal_deductions=D("649.60"), previously_withheld=D("1000")
        ).due
        == 0
    )


@pytest.mark.parametrize(
    ("income", "reduction"),
    [("5000", "312.89"), ("5000.01", "312.89"), ("7350", "0"), ("7350.01", "0")],
)
def test_reduction_uses_gross_taxable_income_not_deducted_base(income: str, reduction: str) -> None:
    result = brazil_2026().assess_income_tax(D(income), PERIOD, legal_deductions=D("0"))
    assert result.reduction == D(reduction)


def test_deductions_are_alternatives_dependants_once_and_fgts_is_employer_cost() -> None:
    rules = brazil_2026()
    auto = rules.assess_income_tax(D("8000"), PERIOD, legal_deductions=D("0"))
    assert auto.method is DeductionMethod.SIMPLIFIED
    assert auto.deduction == D("607.20")
    legal = rules.assess_income_tax(D("8000"), PERIOD, legal_deductions=D("500"), dependants=1)
    assert legal.method is DeductionMethod.LEGAL
    assert legal.deduction == D("689.59")
    assert (
        rules.assess_income_tax(
            D("100"), PERIOD, legal_deductions=D("1000"), method=DeductionMethod.LEGAL
        ).base
        == 0
    )
    assert rules.assess_income_tax(
        D("8000"), PERIOD, legal_deductions=D("900"), method=DeductionMethod.SIMPLIFIED
    ).deduction == D("607.20")
    assert rules.fgts(D("100.08"), PERIOD) == D("8.00")
    assert rules.fgts(D("100.08"), PERIOD, apprentice=True) == D("2.00")


@pytest.mark.parametrize(
    ("field", "bad"),
    [("upper", D("0")), ("upper", D("-.01")), ("rate", D("1.01")), ("deduction", D(".001"))],
)
def test_band_validation(field: str, bad: Any) -> None:
    with pytest.raises(PayrollError):
        replace(TaxBand(D("100"), D(".1")), **{field: bad})


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("valid_from", "2026"),
        ("valid_until", date(2025, 1, 1)),
        ("bands", []),
        ("bands", ()),
        ("bands", (None,)),
        ("bands", (TaxBand(None, D("0")), TaxBand(D("100"), D(".1")))),
        ("bands", (TaxBand(D("100"), D("0")), TaxBand(D("100"), D(".1")))),
    ],
)
def test_table_validation(field: str, bad: Any) -> None:
    with pytest.raises(PayrollError):
        replace(brazil_2026().irrf, **{field: bad})


def test_tax_algorithm_shapes_and_missing_2027_table_fail_closed() -> None:
    rules = brazil_2026()
    with pytest.raises(PayrollError):
        rules.irrf.contribution(D("10"), PERIOD)
    with pytest.raises(PayrollError):
        replace(rules.inss, bands=(TaxBand(D("100"), D(".1"), D("1")),)).contribution(
            D("10"), PERIOD
        )
    with pytest.raises(PayrollError):
        rules.inss.income_tax(D("10"), PERIOD)
    for invalid in (date(2027, 1, 1), date(2025, 12, 31), None):
        with pytest.raises(PayrollTableGapError):
            rules.irrf.require(invalid)  # type: ignore[arg-type]
    with pytest.raises(PayrollError):
        rules.fgts(D("1"), PERIOD, apprentice=1)  # type: ignore[arg-type]
    with pytest.raises(PayrollError):
        rules.assess_income_tax(D("1"), PERIOD, legal_deductions=D("0"), method="LEGAL")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("field", "bad"),
    [("inss", None), ("irrf", None), ("exempt_income_limit", D("8000")), ("fgts_rate", D("2"))],
)
def test_rules_invariants(field: str, bad: Any) -> None:
    with pytest.raises(PayrollError):
        replace(brazil_2026(), **{field: bad})


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("method", "LEGAL"),
        ("method", DeductionMethod.MOST_BENEFICIAL),
        ("base", D("1")),
        ("reduction", D("1000")),
        ("due", D("1")),
    ],
)
def test_assessment_cannot_be_inconsistent(field: str, bad: Any) -> None:
    result = brazil_2026().assess_income_tax(D("6000"), PERIOD, legal_deductions=D("649.60"))
    with pytest.raises(PayrollError):
        replace(result, **{field: bad})
