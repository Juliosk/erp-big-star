"""One PostgreSQL transaction for MDM roots, contained data, Audit and Outbox."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.master_data.application.ports import MdmCommandMetadata, MdmTransaction
from erp.modules.master_data.infrastructure.bank_repository import BankAccountRepository
from erp.modules.master_data.infrastructure.partner_repository import BusinessPartnerRepository
from erp.platform.audit import AuditEvent, AuditService
from erp.platform.database import Database
from erp.platform.messaging import MessageEnvelope, MessageKind
from erp.platform.outbox import OutboxService


class PostgresMdmEffects:
    def __init__(
        self,
        session: AsyncSession,
        company_id: UUID,
        audit: AuditService,
        outbox: OutboxService,
    ) -> None:
        self.session, self.company_id, self.audit, self.outbox = session, company_id, audit, outbox

    async def record(
        self,
        *,
        entity_type: str,
        entity_id: UUID,
        event: str,
        version: int,
        actor_id: UUID,
        metadata: MdmCommandMetadata,
        before: dict[str, object] | None,
        after: dict[str, object],
    ) -> None:
        await self.audit.record(
            self.session,
            AuditEvent(
                actor_user_id=actor_id,
                company_id=self.company_id,
                branch_id=None,
                module="master_data",
                entity_type=entity_type,
                entity_id=entity_id,
                operation=event,
                request_id=metadata.request_id,
                correlation_id=metadata.correlation_id,
                source_ip=metadata.source_ip,
                before_snapshot=before,
                after_snapshot=after,
            ),
        )
        await self.outbox.enqueue(
            self.session,
            MessageEnvelope.new(
                message_kind=MessageKind.DOMAIN_EVENT,
                message_type=event,
                event_version=1,
                producer_module="master_data",
                producer_domain="master_data",
                aggregate_type=entity_type,
                aggregate_id=entity_id,
                aggregate_version=version,
                company_id=self.company_id,
                branch_id=None,
                correlation_id=metadata.correlation_id,
                causation_id=None,
                request_id=metadata.request_id,
                payload=after,
            ),
        )


class PostgresMdmUnitOfWork:
    def __init__(
        self,
        database: Database,
        *,
        audit: AuditService | None = None,
        outbox: OutboxService | None = None,
    ) -> None:
        self.database, self.audit, self.outbox = (
            database,
            audit or AuditService(),
            outbox or OutboxService(),
        )

    @asynccontextmanager
    async def open(self, company_id: UUID) -> AsyncIterator[MdmTransaction]:
        async with self.database.session() as session, session.begin():
            yield MdmTransaction(
                BusinessPartnerRepository(session, company_id=company_id),
                BankAccountRepository(session, company_id=company_id),
                PostgresMdmEffects(session, company_id, self.audit, self.outbox),
            )


__all__ = ["PostgresMdmUnitOfWork"]
