"""Pure public M12 contract for payroll requests; procurement matching is not their origin."""

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import Context, Decimal, localcontext
from typing import Any
from uuid import UUID


class InvalidPayrollPaymentRequest(ValueError):
    code = "INVALID_PAYROLL_PAYMENT_REQUEST"


@dataclass(frozen=True, slots=True)
class PayrollBankSnapshot:
    partner_id: UUID
    account_id: UUID
    account_version: int
    partner_version: int
    holder_cpf: str = field(repr=False)
    bank_code: str | None
    ispb: str | None
    branch_number: str = field(repr=False)
    branch_digit: str = field(repr=False)
    account_number: str = field(repr=False)
    account_digit: str = field(repr=False)
    account_type: str
    pix_kind: str | None = None
    pix_key: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        for id in (self.partner_id, self.account_id):
            if not isinstance(id, UUID) or id.int == 0:
                raise InvalidPayrollPaymentRequest("Nonzero banking references are required.")
        if any(type(v) is not int or v < 1 for v in (self.account_version, self.partner_version)):
            raise InvalidPayrollPaymentRequest(
                "Banking reference versions must be positive integers."
            )
        if re.fullmatch(r"[0-9]{11}", self.holder_cpf) is None or self.account_type not in {
            "CHECKING",
            "SAVINGS",
            "PAYMENT",
        }:
            raise InvalidPayrollPaymentRequest("Invalid payroll beneficiary identity/category.")
        patterns = (
            (self.branch_number, r"[0-9]{1,5}"),
            (self.branch_digit, r"[A-Z0-9]?"),
            (self.account_number, r"[0-9]{1,20}"),
            (self.account_digit, r"[A-Z0-9]{0,2}"),
        )
        if any(
            not isinstance(value, str) or re.fullmatch(pattern, value) is None
            for value, pattern in patterns
        ):
            raise InvalidPayrollPaymentRequest("Invalid banking layout.")
        if self.bank_code is None and self.ispb is None:
            raise InvalidPayrollPaymentRequest("COMPE or ISPB is required.")
        if self.bank_code is not None and re.fullmatch(r"[0-9]{3}", self.bank_code) is None:
            raise InvalidPayrollPaymentRequest("Invalid COMPE.")
        if self.ispb is not None and re.fullmatch(r"[A-Z0-9]{8}", self.ispb) is None:
            raise InvalidPayrollPaymentRequest("Invalid ISPB.")
        if (self.pix_key is None) != (self.pix_kind is None) or self.pix_kind not in {
            None,
            "CPF",
            "PHONE",
            "EMAIL",
            "EVP",
        }:
            raise InvalidPayrollPaymentRequest("Invalid PIX snapshot.")
        if self.pix_kind == "CPF" and self.pix_key != self.holder_cpf:
            raise InvalidPayrollPaymentRequest("PIX holder differs from the employee.")


@dataclass(frozen=True, slots=True)
class PayrollPaymentRequestData:
    request_id: UUID
    company_id: UUID
    batch_id: UUID
    stub_id: UUID
    employee_id: UUID
    competence: date
    payment_date: date
    amount: Decimal = field(repr=False)
    prepared_by: frozenset[UUID]
    closed_by: UUID
    stub_fingerprint: str
    beneficiary: PayrollBankSnapshot = field(repr=False)

    def __post_init__(self) -> None:
        for id in (
            self.request_id,
            self.company_id,
            self.batch_id,
            self.stub_id,
            self.employee_id,
            self.closed_by,
        ):
            if not isinstance(id, UUID) or id.int == 0:
                raise InvalidPayrollPaymentRequest(
                    "Nonzero payroll source references are required."
                )
        if (
            type(self.competence) is not date
            or self.competence.day != 1
            or type(self.payment_date) is not date
            or self.payment_date < self.competence
        ):
            raise InvalidPayrollPaymentRequest("Invalid payroll source dates.")
        if (
            not isinstance(self.amount, Decimal)
            or not self.amount.is_finite()
            or not 0 < self.amount <= Decimal("1000000000000")
        ):
            raise InvalidPayrollPaymentRequest("A positive exact payment amount is required.")
        with localcontext(Context(prec=40)):
            if self.amount.quantize(Decimal(".01")) != self.amount:
                raise InvalidPayrollPaymentRequest("Payment amount must use exact cents.")
        if (
            not isinstance(self.prepared_by, frozenset)
            or not self.prepared_by
            or self.closed_by in self.prepared_by
        ):
            raise InvalidPayrollPaymentRequest("Independent payroll closure is required.")
        if any(not isinstance(id, UUID) or id.int == 0 for id in self.prepared_by):
            raise InvalidPayrollPaymentRequest("Invalid payroll preparation history.")
        if (
            not isinstance(self.beneficiary, PayrollBankSnapshot)
            or re.fullmatch(r"[0-9a-f]{64}", self.stub_fingerprint) is None
        ):
            raise InvalidPayrollPaymentRequest(
                "Immutable beneficiary and payslip proof are required."
            )

    def payload(self) -> dict[str, Any]:
        def encode(value: object) -> object:
            if isinstance(value, frozenset):
                return sorted(str(id) for id in value)
            return str(value)

        result: dict[str, Any] = json.loads(json.dumps(asdict(self), default=encode))
        return result

    @classmethod
    def from_payload(cls, data: dict[str, Any]) -> PayrollPaymentRequestData:
        try:
            bank = dict(data["beneficiary"])
            bank["partner_id"], bank["account_id"] = (
                UUID(bank["partner_id"]),
                UUID(bank["account_id"]),
            )
            if not isinstance(data["amount"], str):
                raise InvalidPayrollPaymentRequest("Amounts must use exact decimal text.")
            return cls(
                UUID(data["request_id"]),
                UUID(data["company_id"]),
                UUID(data["batch_id"]),
                UUID(data["stub_id"]),
                UUID(data["employee_id"]),
                date.fromisoformat(data["competence"]),
                date.fromisoformat(data["payment_date"]),
                Decimal(data["amount"]),
                frozenset(UUID(id) for id in data["prepared_by"]),
                UUID(data["closed_by"]),
                data["stub_fingerprint"],
                PayrollBankSnapshot(**bank),
            )
        except (ValueError, TypeError, KeyError, ArithmeticError) as error:
            raise InvalidPayrollPaymentRequest("Invalid payroll handoff payload.") from error


__all__ = ["InvalidPayrollPaymentRequest", "PayrollBankSnapshot", "PayrollPaymentRequestData"]
