"""M12 salary handoff is exact, immutable and independent of procurement matching."""

from dataclasses import FrozenInstanceError, replace
from datetime import date
from decimal import Decimal
from typing import Any, cast
from uuid import UUID, uuid4

import pytest

from erp.modules.finance.payroll_contracts import (
    InvalidPayrollPaymentRequest,
    PayrollBankSnapshot,
    PayrollPaymentRequestData,
)


def bank() -> PayrollBankSnapshot:
    return PayrollBankSnapshot(
        uuid4(),
        uuid4(),
        1,
        1,
        "52998224725",
        "001",
        "00000000",
        "0001",
        "X",
        "123456",
        "09",
        "CHECKING",
        "CPF",
        "52998224725",
    )


def request() -> PayrollPaymentRequestData:
    return PayrollPaymentRequestData(
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        date(2026, 10, 1),
        date(2026, 11, 5),
        Decimal("92.50"),
        frozenset({uuid4()}),
        uuid4(),
        "a" * 64,
        bank(),
    )


def test_immutable_salary_request_round_trips_and_hides_sensitive_repr() -> None:
    value = request()
    assert PayrollPaymentRequestData.from_payload(value.payload()) == value
    assert value.payload()["amount"] == "92.50"
    assert "52998224725" not in repr(value)
    assert "52998224725" not in repr(value.beneficiary)
    with pytest.raises(FrozenInstanceError):
        cast(Any, value).amount = Decimal("100")


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("company_id", UUID(int=0)),
        ("request_id", "bad"),
        ("competence", date(2026, 10, 2)),
        ("payment_date", date(2026, 9, 1)),
        ("amount", Decimal("NaN")),
        ("amount", Decimal("0")),
        ("amount", Decimal(".001")),
        ("amount", 92.5),
        ("prepared_by", frozenset()),
        ("prepared_by", frozenset({UUID(int=0)})),
        ("stub_fingerprint", "bad"),
        ("beneficiary", None),
    ],
)
def test_invalid_request_facts_never_cross_the_payment_boundary(key: str, value: Any) -> None:
    with pytest.raises(InvalidPayrollPaymentRequest):
        replace(request(), **{key: value})


def test_closer_cannot_be_any_historical_preparer() -> None:
    value = request()
    with pytest.raises(InvalidPayrollPaymentRequest):
        replace(value, closed_by=next(iter(value.prepared_by)))


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("partner_id", UUID(int=0)),
        ("account_version", True),
        ("holder_cpf", "123"),
        ("account_type", "OTHER"),
        ("branch_number", "A"),
        ("account_number", ""),
        ("bank_code", "1"),
        ("ispb", "short"),
        ("pix_kind", "CNPJ"),
        ("pix_key", "different"),
    ],
)
def test_invalid_banking_references_are_rejected(key: str, value: Any) -> None:
    with pytest.raises(InvalidPayrollPaymentRequest):
        replace(bank(), **{key: value})


def test_missing_bank_identifiers_and_partial_pix_are_invalid() -> None:
    invalid: tuple[dict[str, Any], ...] = (
        {"bank_code": None, "ispb": None},
        {"pix_kind": None},
        {"pix_key": None},
    )
    for changes in invalid:
        with pytest.raises(InvalidPayrollPaymentRequest):
            replace(bank(), **changes)


@pytest.mark.parametrize("payload", [{}, {"amount": 1}, {"beneficiary": {}}, {"beneficiary": None}])
def test_malformed_wire_data_is_a_contract_error(payload: dict[str, Any]) -> None:
    with pytest.raises(InvalidPayrollPaymentRequest):
        PayrollPaymentRequestData.from_payload(payload)


def test_wire_amount_must_be_text_and_bad_decimal_does_not_leak() -> None:
    for amount in (0.1, "invalid", "Infinity"):
        payload = request().payload()
        payload["amount"] = amount
        with pytest.raises(InvalidPayrollPaymentRequest):
            PayrollPaymentRequestData.from_payload(payload)
