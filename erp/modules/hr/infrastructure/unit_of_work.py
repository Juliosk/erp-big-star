"""One PostgreSQL transaction for HR state, Audit and Outbox."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.hr.application.ports import HrCommandMetadata, HrTransaction
from erp.modules.hr.infrastructure.attendance_store import PostgresAttendanceStore
from erp.modules.hr.infrastructure.repositories import (
    EmployeeRepository,
    MonthlyTimesheetRepository,
    RawClockPunchRepository,
    WorkScheduleRepository,
)
from erp.platform.audit import AuditEvent, AuditService
from erp.platform.database import Database
from erp.platform.messaging import MessageEnvelope, MessageKind
from erp.platform.outbox import OutboxService


class PostgresHrEffects:
    def __init__(
        self, session: AsyncSession, company_id: UUID, audit: AuditService, outbox: OutboxService
    ) -> None:
        self._session, self._company_id, self._audit, self._outbox = (
            session,
            company_id,
            audit,
            outbox,
        )

    async def record(
        self,
        *,
        entity_id: UUID,
        operation: str,
        actor_id: UUID,
        metadata: HrCommandMetadata,
        before: dict[str, Any] | None,
        after: dict[str, Any],
        event: str | None = None,
        version: int = 1,
    ) -> None:
        await self._audit.record(
            self._session,
            AuditEvent(
                actor_user_id=actor_id,
                company_id=self._company_id,
                branch_id=None,
                module="hr",
                entity_type="attendance",
                entity_id=entity_id,
                operation=operation,
                request_id=metadata.request_id,
                correlation_id=metadata.correlation_id,
                source_ip=metadata.source_ip,
                before_snapshot=before,
                after_snapshot=after,
            ),
        )
        if event is not None:
            await self._outbox.enqueue(
                self._session,
                MessageEnvelope.new(
                    message_kind=MessageKind.DOMAIN_EVENT,
                    message_type=event,
                    event_version=1,
                    producer_module="hr",
                    producer_domain="hr",
                    aggregate_type="attendance",
                    aggregate_id=entity_id,
                    aggregate_version=version,
                    company_id=self._company_id,
                    branch_id=None,
                    correlation_id=metadata.correlation_id,
                    causation_id=None,
                    request_id=metadata.request_id,
                    payload=after,
                ),
            )


class PostgresHrUnitOfWork:
    def __init__(
        self,
        database: Database,
        *,
        audit: AuditService | None = None,
        outbox: OutboxService | None = None,
    ) -> None:
        self._database, self._audit, self._outbox = (
            database,
            audit or AuditService(),
            outbox or OutboxService(),
        )

    @asynccontextmanager
    async def open(self, company_id: UUID) -> AsyncIterator[HrTransaction]:
        async with self._database.session() as session, session.begin():
            yield HrTransaction(
                employees=EmployeeRepository(session, company_id=company_id),
                schedules=WorkScheduleRepository(session, company_id=company_id),
                punches=RawClockPunchRepository(session, company_id=company_id),
                sheets=MonthlyTimesheetRepository(session, company_id=company_id),
                attendance=PostgresAttendanceStore(session, company_id),
                effects=PostgresHrEffects(session, company_id, self._audit, self._outbox),
            )
