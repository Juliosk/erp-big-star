"""Trusted RH event ingestion and separately governed classifications of legacy/pending facts."""

from typing import Any
from uuid import UUID

from erp.modules.admin.contracts import SecurityContext
from erp.modules.hr.contracts import PayrollAttendanceAllocation
from erp.modules.payroll.application.commands import PayrollCommands
from erp.modules.payroll.application.operations import PayrollMetadata, PayrollTransaction
from erp.modules.payroll.application.permissions import (
    PAYROLL_BATCH_ADJUST,
    PAYROLL_BATCH_APPROVE,
    PAYROLL_BATCH_PREPARE,
)
from erp.modules.payroll.application.time_period import parse_time_period
from erp.modules.payroll.application.views import revision_view
from erp.modules.payroll.domain import PayrollError, PayrollStateError
from erp.modules.payroll.domain.errors import (
    PayrollConflictError,
    PayrollNotFoundError,
    PayrollVersionConflictError,
)
from erp.modules.payroll.domain.values import reference
from erp.platform.messaging import MessageEnvelope


class PayrollPeriodService:
    def __init__(self, commands: PayrollCommands) -> None:
        self.commands = commands

    async def ingest(
        self,
        context: SecurityContext,
        company: UUID,
        event_id: UUID,
        key: str,
        metadata: PayrollMetadata,
    ) -> dict[str, Any]:
        async def work(tx: PayrollTransaction) -> dict[str, Any]:
            event = await tx.directory.event(company, event_id)
            if event is None:
                raise PayrollNotFoundError("Closed RH event not found.")
            inserted, result = await tx.inbox.receive(event)
            return {
                "id": str(event_id),
                "version": result.version,
                "status": result.readiness,
                "employee_id": str(result.employee_id),
                "replayed": not inserted,
            }

        return await self.commands.run(
            context,
            company,
            PAYROLL_BATCH_PREPARE,
            "PayrollTimePeriodReceived",
            key,
            {"event_id": str(event_id)},
            metadata,
            work,
        )

    async def consume(self, event: MessageEnvelope) -> bool:
        if event.company_id is None:
            raise PayrollError("A company-bound RH event is required.")
        async with self.commands.transactions.open(event.company_id) as tx:
            canonical = await tx.directory.event(event.company_id, event.message_id)
            if canonical is None or canonical != event:
                raise PayrollConflictError("RH event differs from its authoritative source.")
            inserted, result = await tx.inbox.receive(event)
            if inserted:
                await tx.operations.record(
                    entity_id=event.message_id,
                    operation="PayrollTimePeriodReceived",
                    actor_id=None,
                    metadata=PayrollMetadata(event.request_id, event.correlation_id),
                    after={"id": str(event.message_id), "status": result.readiness},
                    version=result.version,
                )
            return inserted

    async def classify(
        self,
        context: SecurityContext,
        company: UUID,
        event_id: UUID,
        allocation: PayrollAttendanceAllocation,
        justification: str,
        expected: int,
        key: str,
        metadata: PayrollMetadata,
    ) -> dict[str, Any]:
        reference(justification)

        async def work(tx: PayrollTransaction) -> dict[str, Any]:
            incoming = await tx.inbox.get(event_id)
            if incoming is None:
                raise PayrollNotFoundError("Received period not found.")
            if incoming.summary is not None:
                raise PayrollStateError("RH already provided an authorized classified summary.")
            current = await tx.revisions.get("CLASSIFICATION", event_id)
            if (0 if current is None else current.version) != expected:
                raise PayrollVersionConflictError("Classification revision changed.")
            source = await tx.directory.event(company, event_id)
            evidence = await tx.directory.evidence(
                company, incoming.employee_id, incoming.competence
            )
            if (
                source is None
                or evidence is None
                or (evidence.version, evidence.source_hash, evidence.closed_by)
                != (
                    incoming.version,
                    source.payload["source_hash"],
                    UUID(source.payload["closed_by"]),
                )
            ):
                raise PayrollConflictError(
                    "Closed attendance evidence differs from the received event."
                )
            payload = {
                **source.payload,
                "payroll_summary": evidence.summary(allocation, context.principal.user_id),
            }
            parse_time_period(company, event_id, payload)
            saved = await tx.revisions.append(
                "CLASSIFICATION",
                event_id,
                payload={"event_payload": payload, "justification": justification},
                actor=context.principal.user_id,
                expected_version=None if current is None else expected,
            )
            return revision_view(saved)

        return await self.commands.run(
            context,
            company,
            PAYROLL_BATCH_ADJUST,
            "PayrollPeriodClassified",
            key,
            {
                "event_id": str(event_id),
                "allocation": allocation.snapshot(),
                "justification": justification,
                "expected": expected,
            },
            metadata,
            work,
        )

    async def approve(
        self,
        context: SecurityContext,
        company: UUID,
        event_id: UUID,
        expected: int,
        key: str,
        metadata: PayrollMetadata,
    ) -> dict[str, Any]:
        async def work(tx: PayrollTransaction) -> dict[str, Any]:
            current = await tx.revisions.get("CLASSIFICATION", event_id)
            if current is None:
                raise PayrollNotFoundError("Classification not found.")
            saved = await tx.revisions.append(
                "CLASSIFICATION",
                event_id,
                payload=current.payload,
                actor=context.principal.user_id,
                expected_version=expected,
                approve=True,
            )
            return revision_view(saved)

        return await self.commands.run(
            context,
            company,
            PAYROLL_BATCH_APPROVE,
            "PayrollPeriodClassificationApproved",
            key,
            {"event_id": str(event_id), "expected": expected},
            metadata,
            work,
        )


__all__ = ["PayrollPeriodService"]
