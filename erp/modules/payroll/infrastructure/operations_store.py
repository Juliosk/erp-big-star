"""Transaction-bound operational queries, command deduplication and Audit/Outbox effects."""

from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.payroll.application.operations import PayrollMetadata
from erp.modules.payroll.application.views import batch_view, public_data, revision_view, stub_view
from erp.modules.payroll.domain import (
    PayrollError,
    PayrollTaxRules,
    RubricCatalog,
    VariablePayrollEvent,
)
from erp.modules.payroll.domain.errors import PayrollConflictError
from erp.modules.payroll.infrastructure.batch_repository import PayrollBatchRepository
from erp.modules.payroll.infrastructure.codec import restored
from erp.modules.payroll.infrastructure.common import constraints, pagination
from erp.modules.payroll.infrastructure.models import (
    RubricCatalogModel,
    TaxRuleSetModel,
    TimePeriodInboxModel,
    VariableEventModel,
)
from erp.modules.payroll.infrastructure.operation_models import (
    CalculationBindingModel,
    PaymentHandoffModel,
    PeriodAssignmentModel,
    RevisionModel,
)
from erp.modules.payroll.infrastructure.pay_stub_repository import PayStubRepository
from erp.modules.payroll.infrastructure.revision_store import revision
from erp.platform.audit import AuditEvent, AuditService
from erp.platform.idempotency import IdempotencyDecision, IdempotencyService
from erp.platform.messaging import MessageEnvelope, MessageKind
from erp.platform.outbox import OutboxService


class PostgresPayrollOperations:
    def __init__(
        self,
        session: AsyncSession,
        company_id: UUID,
        *,
        audit: AuditService,
        outbox: OutboxService,
        idempotency: IdempotencyService,
    ) -> None:
        self.session, self.company_id, self.audit, self.outbox, self.idempotency = (
            session,
            company_id,
            audit,
            outbox,
            idempotency,
        )

    async def list(
        self, kind: str, *, filters: dict[str, Any], limit: int, offset: int
    ) -> tuple[dict[str, Any], ...]:
        pagination(limit, offset)
        if kind == "batches":
            return tuple(
                batch_view(row)
                for row in await PayrollBatchRepository(
                    self.session, company_id=self.company_id
                ).list(limit=limit, offset=offset, **filters)
            )
        if kind == "stubs":
            return tuple(
                stub_view(row)
                for row in await PayStubRepository(self.session, company_id=self.company_id).list(
                    limit=limit, offset=offset, **filters
                )
            )
        if kind in {"enrollments", "classifications"}:
            tag = "ENROLLMENT" if kind == "enrollments" else "CLASSIFICATION"
            rows = await self.session.scalars(
                select(RevisionModel)
                .where(RevisionModel.company_id == self.company_id, RevisionModel.kind == tag)
                .distinct(RevisionModel.id)
                .order_by(RevisionModel.id, RevisionModel.version.desc())
                .limit(limit)
                .offset(offset)
            )
            return tuple(revision_view(revision(row)) for row in rows)
        if kind == "periods":
            query = select(TimePeriodInboxModel).where(
                TimePeriodInboxModel.company_id == self.company_id
            )
            for key, value in filters.items():
                query = query.where(getattr(TimePeriodInboxModel, key) == value)
            period_rows = await self.session.scalars(
                query.order_by(TimePeriodInboxModel.competence, TimePeriodInboxModel.event_id)
                .limit(limit)
                .offset(offset)
            )
            return tuple(
                {
                    "id": str(row.event_id),
                    "employee_id": str(row.employee_id),
                    "competence": str(row.competence),
                    "version": row.source_version,
                    "readiness": row.readiness,
                    "source_hash": row.payload["source_hash"],
                }
                for row in period_rows
            )
        models: dict[str, Any] = {
            "tables": TaxRuleSetModel,
            "rubrics": RubricCatalogModel,
            "variables": VariableEventModel,
        }
        if kind not in models:
            raise PayrollError("Unknown payroll query.")
        model = models[kind]
        definition_query = select(model).where(model.company_id == self.company_id)
        if kind in {"tables", "rubrics"}:
            definition_query = definition_query.distinct(model.id).order_by(
                model.id, model.version.desc()
            )
        else:
            definition_query = definition_query.order_by(model.id)
        definition_rows = await self.session.scalars(definition_query.limit(limit).offset(offset))
        types: dict[str, Any] = {
            "tables": PayrollTaxRules,
            "rubrics": RubricCatalog,
            "variables": VariablePayrollEvent,
        }
        return tuple(
            {
                "id": str(row.id),
                "company_id": str(self.company_id),
                "version": row.version,
                "value": public_data(restored(row.payload, types[kind])),
            }
            for row in definition_rows
        )

    async def bind_calculation(
        self,
        *,
        stub_id: UUID,
        employee_id: UUID,
        enrollment_version: int,
        event_id: UUID,
        classification_version: int | None,
        history_reference: str,
    ) -> None:
        self.session.add(
            CalculationBindingModel(
                company_id=self.company_id,
                stub_id=stub_id,
                employee_id=employee_id,
                enrollment_kind="ENROLLMENT",
                enrollment_version=enrollment_version,
                event_id=event_id,
                classification_kind="CLASSIFICATION",
                classification_version=classification_version,
                history_reference=history_reference,
            )
        )
        await self.session.flush()

    async def assign(self, *, batch_id: UUID, event_id: UUID, stub_id: UUID) -> None:
        source = await self.session.scalar(
            select(TimePeriodInboxModel).where(
                TimePeriodInboxModel.company_id == self.company_id,
                TimePeriodInboxModel.event_id == event_id,
            )
        )
        if source is None:
            raise PayrollError("Received attendance source required.")
        await self.session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"payroll-period:{self.company_id}:{source.employee_id}:{source.competence}"},
        )
        current = await self.session.scalar(
            select(PeriodAssignmentModel)
            .where(
                PeriodAssignmentModel.company_id == self.company_id,
                PeriodAssignmentModel.employee_id == source.employee_id,
                PeriodAssignmentModel.competence == source.competence,
            )
            .with_for_update()
        )
        if current is not None and current.batch_id != batch_id:
            raise PayrollConflictError("The period already belongs to another payroll batch.")
        if current is None:
            self.session.add(
                PeriodAssignmentModel(
                    company_id=self.company_id,
                    event_id=event_id,
                    batch_id=batch_id,
                    stub_id=stub_id,
                    employee_id=source.employee_id,
                    competence=source.competence,
                )
            )
        else:
            current.stub_id = stub_id
            current.event_id = event_id
        await self.session.flush()

    async def calculation(self, stub_id: UUID) -> dict[str, Any]:
        row = await self.session.scalar(
            select(CalculationBindingModel).where(
                CalculationBindingModel.company_id == self.company_id,
                CalculationBindingModel.stub_id == stub_id,
            )
        )
        if row is None:
            raise PayrollError("Payslip lacks an authorized calculation binding.")
        return {
            "employee_id": row.employee_id,
            "enrollment_version": row.enrollment_version,
            "event_id": row.event_id,
            "classification_version": row.classification_version,
        }

    async def handoff(
        self, *, batch_id: UUID, stub_id: UUID, request_id: UUID, payload: dict[str, Any]
    ) -> None:
        async with constraints():
            self.session.add(
                PaymentHandoffModel(
                    company_id=self.company_id,
                    batch_id=batch_id,
                    stub_id=stub_id,
                    request_id=request_id,
                    payload=payload,
                )
            )
            await self.session.flush()

    async def record(
        self,
        *,
        entity_id: UUID,
        operation: str,
        actor_id: UUID | None,
        metadata: PayrollMetadata,
        after: dict[str, Any],
        version: int,
        event_payload: dict[str, Any] | None = None,
    ) -> None:
        await self.audit.record(
            self.session,
            AuditEvent(
                actor_user_id=actor_id,
                company_id=self.company_id,
                branch_id=None,
                module="payroll",
                entity_type="payroll",
                entity_id=entity_id,
                operation=operation,
                request_id=metadata.request_id,
                correlation_id=metadata.correlation_id,
                source_ip=metadata.source_ip,
                before_snapshot=None,
                after_snapshot=after,
            ),
        )
        await self.outbox.enqueue(
            self.session,
            MessageEnvelope.new(
                message_kind=MessageKind.DOMAIN_EVENT,
                message_type=operation,
                event_version=1,
                producer_module="payroll",
                producer_domain="payroll",
                aggregate_type="payroll",
                aggregate_id=entity_id,
                aggregate_version=version,
                company_id=self.company_id,
                branch_id=None,
                correlation_id=metadata.correlation_id,
                causation_id=None,
                request_id=metadata.request_id,
                payload={
                    "company_id": str(self.company_id),
                    **(after if event_payload is None else event_payload),
                },
            ),
        )

    async def claim(
        self, *, actor: UUID, operation: str, key: str, payload: dict[str, Any]
    ) -> tuple[UUID, dict[str, Any] | None]:
        # Serialize short payroll write commands within a company, including approval head checks.
        await self.session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"payroll-command:{self.company_id}"},
        )
        decision = await self.idempotency.begin(
            self.session,
            scope=f"payroll:{self.company_id}:{actor}",
            operation=operation,
            key=key,
            payload=payload,
        )
        return decision.record_id, decision.response_body if decision.replayed else None

    async def complete(self, id: UUID, body: dict[str, Any]) -> None:
        await self.idempotency.complete(
            self.session, IdempotencyDecision(id, False), response_status=200, response_body=body
        )


__all__ = ["PostgresPayrollOperations"]
