"""Immutable payroll batch; all preparation/adjustment authors remain disqualified from closing."""

import re
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal, localcontext
from enum import StrEnum
from uuid import UUID

from erp.modules.payroll.domain.errors import (
    PayrollError,
    PayrollScopeError,
    PayrollSodError,
    PayrollStateError,
)
from erp.modules.payroll.domain.pay_stub import PayStub
from erp.modules.payroll.domain.values import (
    ZERO,
    amount,
    calculation_context,
    identity,
    integer,
    period,
    reference,
)


class PayrollBatchStatus(StrEnum):
    DRAFT = "DRAFT"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    CLOSED = "CLOSED"


@dataclass(frozen=True, slots=True)
class PayrollPaymentInstruction:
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

    def __post_init__(self) -> None:
        for value in (
            self.company_id,
            self.batch_id,
            self.stub_id,
            self.employee_id,
            self.closed_by,
        ):
            identity(value)
        period(self.competence)
        amount(self.amount)
        if type(self.payment_date) is not date or self.payment_date < self.competence:
            raise PayrollError("Invalid payment instruction date.")
        if not isinstance(self.prepared_by, frozenset) or not self.prepared_by:
            raise PayrollError("Immutable preparation history is required.")
        for actor in self.prepared_by:
            identity(actor)
        if self.closed_by in self.prepared_by:
            raise PayrollSodError("Payment instruction violates closure segregation.")
        if (
            not isinstance(self.stub_fingerprint, str)
            or re.fullmatch(r"[0-9a-f]{64}", self.stub_fingerprint) is None
        ):
            raise PayrollError("Canonical payslip fingerprint is required.")


@dataclass(frozen=True, slots=True)
class PayrollBatch:
    id: UUID
    company_id: UUID
    competence: date
    prepared_by: UUID
    stubs: tuple[PayStub, ...] = field(default=(), repr=False)
    contributors: frozenset[UUID] = frozenset()
    status: PayrollBatchStatus = PayrollBatchStatus.DRAFT
    closed_by: UUID | None = None
    version: int = 1

    def __post_init__(self) -> None:
        for value in (self.id, self.company_id, self.prepared_by):
            identity(value)
        period(self.competence)
        integer(self.version, minimum=1)
        if (
            not isinstance(self.status, PayrollBatchStatus)
            or not isinstance(self.stubs, tuple)
            or any(not isinstance(stub, PayStub) for stub in self.stubs)
        ):
            raise PayrollError("Typed immutable batch state and stubs are required.")
        if not isinstance(self.contributors, frozenset):
            raise PayrollError("Contributor history must be a frozenset.")
        for actor in self.contributors:
            identity(actor)
        authors = {self.prepared_by, *self.contributors}
        for stub in self.stubs:
            if (stub.source.employee.company_id, stub.source.attendance.competence) != (
                self.company_id,
                self.competence,
            ):
                raise PayrollScopeError("Payslip belongs to another payroll batch scope.")
            authors.add(stub.source.prepared_by)
            authors.update(event.authored_by for event in stub.source.variables)
        object.__setattr__(self, "contributors", frozenset(authors))
        if len({stub.source.employee.employee_id for stub in self.stubs}) != len(self.stubs) or len(
            {stub.source.id for stub in self.stubs}
        ) != len(self.stubs):
            raise PayrollError("Batch employee/stub identities must be unique.")
        if self.status is not PayrollBatchStatus.DRAFT and not self.stubs:
            raise PayrollStateError("An empty batch cannot be submitted or closed.")
        if self.status is PayrollBatchStatus.CLOSED:
            if self.closed_by is None:
                raise PayrollStateError("A closed batch requires an approver.")
            identity(self.closed_by)
            if self.closed_by in self.contributors:
                raise PayrollSodError(
                    "Preparation/adjustment authors cannot approve payroll closure."
                )
        elif self.closed_by is not None:
            raise PayrollStateError("Only a closed batch has a closing actor.")

    def with_stub(self, stub: PayStub, actor_id: UUID) -> PayrollBatch:
        identity(actor_id)
        if self.status is not PayrollBatchStatus.DRAFT:
            raise PayrollStateError("Only draft batches can be adjusted.")
        if not isinstance(stub, PayStub):
            raise PayrollError("A typed immutable payslip is required.")
        stubs = tuple(
            item
            for item in self.stubs
            if item.source.employee.employee_id != stub.source.employee.employee_id
        )
        # Retain historical contributors when replacing a slip; replacing cannot launder SoD.
        return replace(
            self,
            stubs=(*stubs, stub),
            contributors=self.contributors | {actor_id},
            version=self.version + 1,
        )

    def submit(self) -> PayrollBatch:
        if self.status is not PayrollBatchStatus.DRAFT:
            raise PayrollStateError("Only a draft batch can be submitted.")
        return replace(self, status=PayrollBatchStatus.PENDING_APPROVAL, version=self.version + 1)

    def close(self, actor_id: UUID) -> PayrollBatch:
        identity(actor_id)
        if self.status is not PayrollBatchStatus.PENDING_APPROVAL:
            raise PayrollStateError("Only submitted batches may be approved and closed.")
        return replace(
            self, status=PayrollBatchStatus.CLOSED, closed_by=actor_id, version=self.version + 1
        )

    def return_for_review(self, actor_id: UUID, reason: str) -> PayrollBatch:
        identity(actor_id)
        reference(reason)
        if self.status is not PayrollBatchStatus.PENDING_APPROVAL:
            raise PayrollStateError("Only submitted payroll can return for review.")
        return replace(
            self,
            status=PayrollBatchStatus.DRAFT,
            contributors=self.contributors | {actor_id},
            version=self.version + 1,
        )

    @property
    def net_total(self) -> Decimal:
        with localcontext(calculation_context()):
            return sum((stub.net for stub in self.stubs), start=ZERO)

    def payment_instructions(self) -> tuple[PayrollPaymentInstruction, ...]:
        if self.status is not PayrollBatchStatus.CLOSED or self.closed_by is None:
            raise PayrollStateError("Payment requests require an independently closed batch.")
        return tuple(
            PayrollPaymentInstruction(
                self.company_id,
                self.id,
                stub.source.id,
                stub.source.employee.employee_id,
                self.competence,
                stub.source.payment_date,
                stub.net,
                self.contributors,
                self.closed_by,
                stub.fingerprint,
            )
            for stub in self.stubs
        )


__all__ = ["PayrollBatch", "PayrollBatchStatus", "PayrollPaymentInstruction"]
