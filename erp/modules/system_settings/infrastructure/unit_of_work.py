"""Single PostgreSQL transaction for settings, evidence, secrets and retry receipts."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.system_settings.application.ports import Metadata, Transaction
from erp.modules.system_settings.application.service import view
from erp.modules.system_settings.domain.catalog import Group, Scalar
from erp.modules.system_settings.domain.configuration import Configuration, SecretChange
from erp.modules.system_settings.infrastructure.cipher import SettingsCipher
from erp.modules.system_settings.infrastructure.models import SettingsRevisionModel
from erp.modules.system_settings.infrastructure.repository import SettingsRepository
from erp.platform.audit import AuditEvent, AuditService
from erp.platform.database import Database
from erp.platform.idempotency import IdempotencyDecision, IdempotencyService
from erp.platform.messaging import MessageEnvelope, MessageKind
from erp.platform.outbox import OutboxService


class SettingsEffects:
    def __init__(
        self,
        session: AsyncSession,
        company_id: UUID,
        cipher: SettingsCipher,
        audit: AuditService,
        outbox: OutboxService,
    ) -> None:
        self.session, self.company_id, self.cipher, self.audit, self.outbox = (
            session,
            company_id,
            cipher,
            audit,
            outbox,
        )
        self.idempotency = IdempotencyService(ttl_seconds=86400)

    async def claim(
        self,
        *,
        actor_id: UUID,
        group: Group,
        key: str,
        expected: int,
        values: dict[str, Scalar],
        secrets: tuple[SecretChange, ...],
        reason: str,
    ) -> tuple[UUID, dict[str, Any] | None]:
        decision = await self.idempotency.begin(
            self.session,
            scope=f"settings:{self.company_id}:{actor_id}",
            operation=f"patch:{group.value}",
            key=key,
            payload={
                "expected": expected,
                "values": values,
                "reason": reason,
                "secrets": [
                    {
                        "key": s.key,
                        "action": s.action,
                        "verifier": self.cipher.fingerprint(s.value)
                        if s.value is not None
                        else None,
                    }
                    for s in secrets
                ],
            },
        )
        return decision.record_id, decision.response_body if decision.replayed else None

    async def record(
        self,
        *,
        before: Configuration,
        after: Configuration,
        actor_id: UUID,
        changed: tuple[str, ...],
        reason: str,
        metadata: Metadata,
    ) -> None:
        revision = uuid4()
        snapshot = view(after)
        self.session.add(
            SettingsRevisionModel(
                company_id=self.company_id,
                setting_group=after.group.value,
                version=after.version,
                id=revision,
                actor_id=actor_id,
                reason=reason,
                snapshot=snapshot,
                changed_keys=list(changed),
                request_id=metadata.request_id,
                correlation_id=metadata.correlation_id,
            )
        )
        await self.session.flush()
        await self.audit.record(
            self.session,
            AuditEvent(
                actor_user_id=actor_id,
                company_id=self.company_id,
                branch_id=None,
                module="system_settings",
                entity_type="company_settings",
                entity_id=after.id,
                operation="CompanySettingsUpdated",
                request_id=metadata.request_id,
                correlation_id=metadata.correlation_id,
                source_ip=metadata.source_ip,
                reason_code="CONFIGURATION_CHANGE",
                before_snapshot=view(before),
                after_snapshot={
                    **snapshot,
                    "revision_id": str(revision),
                    "changed_keys": list(changed),
                },
            ),
        )
        await self.outbox.enqueue(
            self.session,
            MessageEnvelope.new(
                message_kind=MessageKind.DOMAIN_EVENT,
                message_type="CompanySettingsUpdated",
                event_version=1,
                producer_module="system_settings",
                producer_domain="configuration",
                aggregate_type="company_settings",
                aggregate_id=after.id,
                aggregate_version=after.version,
                company_id=self.company_id,
                branch_id=None,
                correlation_id=metadata.correlation_id,
                causation_id=None,
                request_id=metadata.request_id,
                payload={
                    "company_id": str(self.company_id),
                    "group": after.group.value,
                    "version": after.version,
                    "revision_id": str(revision),
                    "changed_keys": list(changed),
                },
            ),
        )

    async def complete(self, id: UUID, body: dict[str, Any]) -> None:
        await self.idempotency.complete(
            self.session, IdempotencyDecision(id, False), response_status=200, response_body=body
        )


class PostgresSettingsUnitOfWork:
    def __init__(
        self,
        database: Database,
        cipher: SettingsCipher,
        *,
        audit: AuditService | None = None,
        outbox: OutboxService | None = None,
    ) -> None:
        self.database, self.cipher, self.audit, self.outbox = (
            database,
            cipher,
            audit or AuditService(),
            outbox or OutboxService(),
        )

    @asynccontextmanager
    async def open(self, company_id: UUID) -> AsyncIterator[Transaction]:
        async with self.database.session() as session, session.begin():
            yield Transaction(
                SettingsRepository(session, company_id, self.cipher),
                SettingsEffects(session, company_id, self.cipher, self.audit, self.outbox),
            )
