"""Purpose-bound, immutable banking export for approved internal payment orchestration."""

import json
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class PaymentBeneficiarySnapshot:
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

    def payload(self) -> dict[str, Any]:
        result: dict[str, Any] = json.loads(json.dumps(asdict(self), default=str))
        return result


class PaymentBeneficiaryDirectory(Protocol):
    async def resolve(
        self, company_id: UUID, partner_id: UUID, account_id: UUID, cpf: str, pix_key: str | None
    ) -> PaymentBeneficiarySnapshot: ...


__all__ = ["PaymentBeneficiaryDirectory", "PaymentBeneficiarySnapshot"]
