"""At-least-once event receipt with exact replay/conflict detection and tenant keys."""

from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.payroll.application.time_period import TimePeriodDelivery, parse_time_period
from erp.modules.payroll.domain import PayrollError
from erp.modules.payroll.domain.errors import PayrollConflictError
from erp.modules.payroll.domain.values import identity
from erp.modules.payroll.infrastructure.codec import digest
from erp.modules.payroll.infrastructure.common import scope
from erp.modules.payroll.infrastructure.models import TimePeriodInboxModel as Model
from erp.platform.messaging import MessageEnvelope, MessageKind


class PayrollInboxRepository:
    def __init__(self, session: AsyncSession, *, company_id: UUID) -> None:
        identity(company_id)
        self.session, self.company_id = session, company_id

    async def receive(self, event: MessageEnvelope) -> tuple[bool, TimePeriodDelivery]:
        if event.company_id is None:
            raise PayrollError("A tenant-bound attendance event is required.")
        scope(self.company_id, event.company_id)
        if (
            event.message_type != "TimePeriodClosed"
            or event.message_kind is not MessageKind.DOMAIN_EVENT
            or event.producer_module != "hr"
            or event.event_version != 1
        ):
            raise PayrollError("Unsupported payroll source event.")
        delivery = parse_time_period(self.company_id, event.message_id, event.payload)
        if event.aggregate_id != delivery.period_id or event.aggregate_version != delivery.version:
            raise PayrollError(
                "Attendance event aggregate identity/version differs from its payload."
            )
        fingerprint = digest(event.payload)
        inserted = await self.session.scalar(
            insert(Model)
            .values(
                company_id=self.company_id,
                event_id=event.message_id,
                period_id=delivery.period_id,
                employee_id=delivery.employee_id,
                competence=delivery.competence,
                source_version=delivery.version,
                readiness=delivery.readiness,
                payload_hash=fingerprint,
                payload=event.payload,
            )
            .on_conflict_do_nothing()
            .returning(Model.event_id)
        )
        rows = (
            await self.session.scalars(
                select(Model).where(
                    Model.company_id == self.company_id,
                    or_(
                        Model.event_id == event.message_id,
                        (Model.period_id == delivery.period_id)
                        & (Model.source_version == delivery.version),
                    ),
                )
            )
        ).all()
        if len(rows) != 1 or rows[0].payload_hash != fingerprint:
            raise PayrollConflictError(
                "Attendance event replay has conflicting identity or content."
            )
        return inserted is not None, parse_time_period(
            self.company_id, rows[0].event_id, rows[0].payload
        )

    async def get(self, event_id: UUID) -> TimePeriodDelivery | None:
        identity(event_id)
        row = await self.session.scalar(
            select(Model).where(Model.company_id == self.company_id, Model.event_id == event_id)
        )
        if row is None:
            return None
        if digest(row.payload) != row.payload_hash:
            raise PayrollError("Stored attendance evidence hash differs from its payload.")
        delivery = parse_time_period(self.company_id, row.event_id, row.payload)
        if (
            delivery.period_id,
            delivery.employee_id,
            delivery.competence,
            delivery.version,
            delivery.readiness,
        ) != (row.period_id, row.employee_id, row.competence, row.source_version, row.readiness):
            raise PayrollError("Stored attendance scope differs from its snapshot.")
        return delivery


__all__ = ["PayrollInboxRepository"]
