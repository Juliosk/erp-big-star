"""Deterministic batch calculations and atomic, independently governed M12 handoffs."""

from calendar import monthrange
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from erp.modules.admin.contracts import SecurityContext
from erp.modules.finance.payroll_contracts import PayrollBankSnapshot, PayrollPaymentRequestData
from erp.modules.payroll.application.commands import PayrollCommands
from erp.modules.payroll.application.enrollments import validate_enrollment
from erp.modules.payroll.application.operations import PayrollMetadata, PayrollTransaction
from erp.modules.payroll.application.permissions import (
    PAYROLL_BATCH_ADJUST,
    PAYROLL_BATCH_CLOSE,
    PAYROLL_BATCH_PREPARE,
    PAYROLL_STUB_READ,
)
from erp.modules.payroll.application.time_period import parse_time_period
from erp.modules.payroll.application.views import batch_view, public_data
from erp.modules.payroll.domain import (
    DeductionMethod,
    EmployeePayrollSnapshot,
    PayrollBatch,
    PayrollBatchStatus,
    PayrollEngine,
    PayrollInput,
    PayrollPolicy,
    PayrollStateError,
)
from erp.modules.payroll.domain.errors import PayrollNotFoundError, PayrollVersionConflictError


@dataclass(frozen=True, slots=True)
class PeriodCalculation:
    event_id: UUID
    salary_days: Decimal
    history_reference: str
    previous_inss_base: Decimal
    previous_cash_income: Decimal
    previous_cash_legal_deductions: Decimal
    previous_irrf_withheld: Decimal
    other_legal_irrf_deductions: Decimal


async def load_batch(tx: PayrollTransaction, id: UUID, expected: int) -> PayrollBatch:
    current = await tx.batches.get(id)
    if current is None:
        raise PayrollNotFoundError("Payroll batch not found.")
    if current.version != expected:
        raise PayrollVersionConflictError("Payroll batch changed.")
    return current


class PayrollBatchService:
    def __init__(self, commands: PayrollCommands) -> None:
        self.commands = commands

    async def create(
        self,
        context: SecurityContext,
        company: UUID,
        competence: date,
        key: str,
        metadata: PayrollMetadata,
    ) -> dict[str, Any]:
        async def work(tx: PayrollTransaction) -> dict[str, Any]:
            batch = PayrollBatch(uuid4(), company, competence, context.principal.user_id)
            await tx.batches.add(batch)
            return batch_view(batch)

        return await self.commands.run(
            context,
            company,
            PAYROLL_BATCH_PREPARE,
            "PayrollBatchCreated",
            key,
            {"competence": str(competence)},
            metadata,
            work,
        )

    async def calculate(
        self,
        context: SecurityContext,
        company: UUID,
        batch_id: UUID,
        expected: int,
        periods: tuple[PeriodCalculation, ...],
        rules_id: UUID,
        rules_version: int,
        catalog_id: UUID,
        catalog_version: int,
        payment_date: date,
        key: str,
        metadata: PayrollMetadata,
    ) -> dict[str, Any]:
        await self.commands.authorization.require(context, company, PAYROLL_STUB_READ)
        if not periods or len(periods) > 100 or len({p.event_id for p in periods}) != len(periods):
            raise PayrollStateError("Select between 1 and 100 unique closed periods.")

        async def work(tx: PayrollTransaction) -> dict[str, Any]:
            before = await load_batch(tx, batch_id, expected)
            if before.status is not PayrollBatchStatus.DRAFT:
                raise PayrollStateError("Only draft payroll can be calculated.")
            rules = await tx.taxes.get(rules_id, version=rules_version)
            catalog = await tx.catalogs.get(catalog_id, version=catalog_version)
            if rules is None or catalog is None:
                raise PayrollNotFoundError("Payroll definition revision not found.")
            candidate = before
            seen: set[UUID] = set()
            resolved = [(selected, await tx.inbox.get(selected.event_id)) for selected in periods]
            for selected, incoming in sorted(
                resolved, key=lambda pair: "" if pair[1] is None else str(pair[1].employee_id)
            ):
                if (
                    incoming is None
                    or incoming.competence != before.competence
                    or incoming.employee_id in seen
                ):
                    raise PayrollStateError(
                        "Closed periods must match the payroll competence and contain unique employees."
                    )
                seen.add(incoming.employee_id)
                source = incoming.summary
                classification = None
                if source is None:
                    classification = await tx.revisions.get("CLASSIFICATION", selected.event_id)
                    if classification is None or classification.status != "APPROVED":
                        raise PayrollStateError(
                            "Unclassified attendance requires independent classification approval."
                        )
                    source = parse_time_period(
                        company, selected.event_id, classification.payload["event_payload"]
                    ).summary
                assert source is not None
                enrollment = await tx.revisions.get("ENROLLMENT", incoming.employee_id)
                if enrollment is None or enrollment.status != "APPROVED":
                    raise PayrollStateError(
                        "An independently approved payroll enrollment is required."
                    )
                await validate_enrollment(tx, company, enrollment.payload)
                employment = await tx.directory.employment(company, incoming.employee_id)
                assert employment is not None
                month_end = before.competence.replace(
                    day=monthrange(before.competence.year, before.competence.month)[1]
                )
                if (
                    payment_date < before.competence
                    or employment.hired_on > month_end
                    or (
                        employment.terminated_on is not None
                        and employment.terminated_on < before.competence
                    )
                ):
                    raise PayrollStateError(
                        "Payroll does not cover an eligible employment/payment period."
                    )
                e, p = enrollment.payload["employee"], enrollment.payload["policy"]
                employee = EmployeePayrollSnapshot(
                    company,
                    incoming.employee_id,
                    e["contract_version"],
                    Decimal(e["salary"]),
                    Decimal(e["monthly_hours"]),
                    selected.salary_days,
                    e["dependants"],
                    e["apprentice"],
                )
                policy = PayrollPolicy(
                    p["reference"],
                    Decimal(p["night_premium_rate"]),
                    p["night_hour_seconds"],
                    DeductionMethod(p["deduction_method"]),
                )
                variables = await tx.variables.list(
                    employee_id=incoming.employee_id, competence=before.competence, limit=100
                )
                if len(variables) == 100:
                    more = await tx.variables.list(
                        employee_id=incoming.employee_id,
                        competence=before.competence,
                        limit=1,
                        offset=100,
                    )
                    if more:
                        raise PayrollStateError(
                            "More than 100 variable events require a smaller reviewed batch of inputs."
                        )
                from erp.modules.payroll.domain.values import reference

                reference(selected.history_reference)
                input = PayrollInput(
                    uuid4(),
                    context.principal.user_id,
                    employee,
                    source,
                    payment_date,
                    policy,
                    catalog.value,
                    tuple(v.value for v in variables),
                    other_legal_irrf_deductions=selected.other_legal_irrf_deductions,
                    previous_inss_base=selected.previous_inss_base,
                    previous_cash_income=selected.previous_cash_income,
                    previous_cash_legal_deductions=selected.previous_cash_legal_deductions,
                    previous_irrf_withheld=selected.previous_irrf_withheld,
                )
                stub = PayrollEngine().calculate(input, rules.value)
                await tx.stubs.add(
                    stub,
                    rules_id=rules_id,
                    rules_version=rules_version,
                    catalog_id=catalog_id,
                    catalog_version=catalog_version,
                )
                await tx.operations.bind_calculation(
                    stub_id=stub.source.id,
                    employee_id=incoming.employee_id,
                    enrollment_version=enrollment.version,
                    event_id=incoming.event_id,
                    classification_version=None
                    if classification is None
                    else classification.version,
                    history_reference=selected.history_reference,
                )
                await tx.operations.assign(
                    batch_id=batch_id, event_id=incoming.event_id, stub_id=stub.source.id
                )
                candidate = candidate.with_stub(stub, context.principal.user_id)
                authors = enrollment.contributors | (
                    frozenset() if classification is None else classification.contributors
                )
                for variable in variables:
                    history = await tx.revisions.get("VARIABLE", variable.id)
                    authors |= (
                        frozenset({variable.value.authored_by})
                        if history is None
                        else history.contributors
                    )
                candidate = replace(candidate, contributors=candidate.contributors | authors)
            await tx.batches.save(candidate, expected_version=before.version)
            return batch_view(candidate, sensitive=True)

        return await self.commands.run(
            context,
            company,
            PAYROLL_BATCH_ADJUST,
            "PayrollBatchCalculated",
            key,
            {
                "id": str(batch_id),
                "expected": expected,
                "periods": public_data(periods),
                "rules_id": str(rules_id),
                "rules_version": rules_version,
                "catalog_id": str(catalog_id),
                "catalog_version": catalog_version,
                "payment_date": str(payment_date),
            },
            metadata,
            work,
        )

    async def submit(
        self,
        context: SecurityContext,
        company: UUID,
        id: UUID,
        expected: int,
        key: str,
        metadata: PayrollMetadata,
    ) -> dict[str, Any]:
        async def work(tx: PayrollTransaction) -> dict[str, Any]:
            current = await load_batch(tx, id, expected)
            candidate = current.submit()
            await tx.batches.save(candidate, expected_version=expected)
            return batch_view(candidate)

        return await self.commands.run(
            context,
            company,
            PAYROLL_BATCH_PREPARE,
            "PayrollBatchSubmitted",
            key,
            {"id": str(id), "expected": expected},
            metadata,
            work,
        )

    async def close(
        self,
        context: SecurityContext,
        company: UUID,
        id: UUID,
        expected: int,
        key: str,
        metadata: PayrollMetadata,
    ) -> dict[str, Any]:
        await self.commands.authorization.require_close(context, company)
        await self.commands.authorization.require(context, company, PAYROLL_STUB_READ)

        async def work(tx: PayrollTransaction) -> dict[str, Any]:
            before = await load_batch(tx, id, expected)
            if before.status is PayrollBatchStatus.CLOSED:
                return {**batch_view(before), "replayed": True}
            closed = before.close(context.principal.user_id)
            assert closed.closed_by is not None
            await tx.batches.save(closed, expected_version=before.version)
            requests = []
            for stub in sorted(closed.stubs, key=lambda s: str(s.source.employee.employee_id)):
                binding = await tx.operations.calculation(stub.source.id)
                enrollment = await tx.revisions.get("ENROLLMENT", binding["employee_id"])
                if (
                    enrollment is None
                    or enrollment.status != "APPROVED"
                    or enrollment.version != binding["enrollment_version"]
                ):
                    raise PayrollVersionConflictError(
                        "Payroll enrollment changed after calculation; recalculate before submission."
                    )
                if binding["classification_version"] is not None:
                    classification = await tx.revisions.get("CLASSIFICATION", binding["event_id"])
                    if (
                        classification is None
                        or classification.status != "APPROVED"
                        or classification.version != binding["classification_version"]
                    ):
                        raise PayrollVersionConflictError(
                            "Attendance classification changed after calculation."
                        )
                await validate_enrollment(tx, company, enrollment.payload)
                if stub.net == 0:
                    continue
                bank = dict(enrollment.payload["bank_snapshot"])
                bank["partner_id"], bank["account_id"] = (
                    UUID(bank["partner_id"]),
                    UUID(bank["account_id"]),
                )
                request_id = uuid5(
                    NAMESPACE_URL,
                    f"payroll-payment:{company}:{closed.id}:{stub.source.id}:{stub.fingerprint}",
                )
                request = PayrollPaymentRequestData(
                    request_id,
                    company,
                    closed.id,
                    stub.source.id,
                    stub.source.employee.employee_id,
                    closed.competence,
                    stub.source.payment_date,
                    stub.net,
                    closed.contributors,
                    closed.closed_by,
                    stub.fingerprint,
                    PayrollBankSnapshot(**bank),
                )
                payload = request.payload()
                await tx.operations.handoff(
                    batch_id=closed.id,
                    stub_id=stub.source.id,
                    request_id=request_id,
                    payload=payload,
                )
                await tx.operations.record(
                    entity_id=request_id,
                    operation="PayrollPayableRequested",
                    actor_id=context.principal.user_id,
                    metadata=metadata,
                    after={
                        "id": str(request_id),
                        "batch_id": str(closed.id),
                        "stub_id": str(stub.source.id),
                        "status": "QUEUED",
                    },
                    version=closed.version,
                    event_payload=payload,
                )
                requests.append(str(request_id))
            return {
                **batch_view(closed),
                "payment_request_ids": requests,
                "payment_status": "QUEUED" if requests else "NO_PAYMENT_REQUIRED",
            }

        return await self.commands.run(
            context,
            company,
            PAYROLL_BATCH_CLOSE,
            "PayrollBatchClosed",
            key,
            {"id": str(id), "expected": expected},
            metadata,
            work,
        )

    async def review(
        self,
        context: SecurityContext,
        company: UUID,
        id: UUID,
        expected: int,
        reason: str,
        key: str,
        metadata: PayrollMetadata,
    ) -> dict[str, Any]:
        async def work(tx: PayrollTransaction) -> dict[str, Any]:
            before = await load_batch(tx, id, expected)
            changed = before.return_for_review(context.principal.user_id, reason)
            await tx.batches.save(changed, expected_version=expected)
            return {**batch_view(changed), "review_reason": reason}

        return await self.commands.run(
            context,
            company,
            PAYROLL_BATCH_ADJUST,
            "PayrollBatchReturnedForReview",
            key,
            {"id": str(id), "expected": expected, "reason": reason},
            metadata,
            work,
        )


__all__ = ["PayrollBatchService", "PeriodCalculation"]
