"""Public pure RH integration contract. No payroll or infrastructure dependency."""

from dataclasses import dataclass
from datetime import date
from typing import Any, Protocol
from uuid import UUID

from erp.modules.hr.domain.payroll_summary import (
    PayrollAllocationError,
    PayrollAttendanceAllocation,
)


@dataclass(frozen=True, slots=True)
class EmploymentReference:
    company_id: UUID
    employee_id: UUID
    person_id: UUID
    version: int
    legal_name: str
    hired_on: date
    terminated_on: date | None


class EmploymentDirectory(Protocol):
    async def get(self, company_id: UUID, employee_id: UUID) -> EmploymentReference | None: ...


@dataclass(frozen=True, slots=True)
class ClosedAttendanceEvidence:
    company_id: UUID
    employee_id: UUID
    competence: date
    version: int
    source_hash: str
    closed_by: UUID
    policy_reference: str
    covered_days: int
    worked_seconds: int
    credited_seconds: int
    night_seconds: int
    overtime_seconds: int
    shortfall_seconds: int
    bank_credit_seconds: int
    bank_debit_seconds: int

    def summary(self, allocation: PayrollAttendanceAllocation, actor_id: UUID) -> dict[str, Any]:
        allocation.validate_totals(
            overtime=self.overtime_seconds,
            shortfall=self.shortfall_seconds,
            night=self.night_seconds,
            bank_credit=self.bank_credit_seconds,
            bank_debit=self.bank_debit_seconds,
            calendar_days=self.covered_days,
        )
        return {
            "schema_version": 1,
            "readiness": "READY",
            "source_hash": self.source_hash,
            "attendance_policy_reference": self.policy_reference,
            "authorized_by": str(actor_id),
            "allocation": allocation.snapshot(),
            "totals": {
                key: getattr(self, key)
                for key in (
                    "covered_days",
                    "worked_seconds",
                    "credited_seconds",
                    "night_seconds",
                    "overtime_seconds",
                    "shortfall_seconds",
                    "bank_credit_seconds",
                    "bank_debit_seconds",
                )
            },
        }


__all__ = [
    "ClosedAttendanceEvidence",
    "EmploymentDirectory",
    "EmploymentReference",
    "PayrollAllocationError",
    "PayrollAttendanceAllocation",
]
