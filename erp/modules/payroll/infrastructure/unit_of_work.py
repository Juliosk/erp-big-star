"""One PostgreSQL transaction for payroll state, deduplication, Audit and Outbox."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.payroll.application.esocial_ports import EmployerDirectory, EsocialTransaction
from erp.modules.payroll.application.operations import PayrollDirectory, PayrollTransaction
from erp.modules.payroll.infrastructure import (
    PayrollBatchRepository,
    PayrollInboxRepository,
    PayStubRepository,
    RubricCatalogRepository,
    TaxRuleRepository,
    VariableEventRepository,
)
from erp.modules.payroll.infrastructure.esocial_repository import PostgresEsocialRepository
from erp.modules.payroll.infrastructure.operations_store import PostgresPayrollOperations
from erp.modules.payroll.infrastructure.revision_store import PostgresRevisionStore
from erp.platform.audit import AuditService
from erp.platform.database import Database
from erp.platform.idempotency import IdempotencyService
from erp.platform.outbox import OutboxService


class PostgresPayrollUnitOfWork:
    def __init__(
        self,
        database: Database,
        directory: Callable[[AsyncSession], PayrollDirectory],
        *,
        ttl_seconds: int = 86400,
        audit: AuditService | None = None,
        outbox: OutboxService | None = None,
    ) -> None:
        self.database, self.directory = database, directory
        self.audit, self.outbox = audit or AuditService(), outbox or OutboxService()
        self.idempotency = IdempotencyService(ttl_seconds=ttl_seconds)

    @asynccontextmanager
    async def open(self, company_id: UUID) -> AsyncIterator[PayrollTransaction]:
        async with self.database.session() as session, session.begin():
            yield PayrollTransaction(
                TaxRuleRepository(session, company_id=company_id),
                RubricCatalogRepository(session, company_id=company_id),
                VariableEventRepository(session, company_id=company_id),
                PayrollBatchRepository(session, company_id=company_id),
                PayStubRepository(session, company_id=company_id),
                PayrollInboxRepository(session, company_id=company_id),
                PostgresRevisionStore(session, company_id),
                self.directory(session),
                PostgresPayrollOperations(
                    session,
                    company_id,
                    audit=self.audit,
                    outbox=self.outbox,
                    idempotency=self.idempotency,
                ),
            )


__all__ = ["PostgresPayrollUnitOfWork"]


class PostgresEsocialUnitOfWork:
    """Atomic evidence-only reconciliation with the same corporate effects infrastructure."""

    def __init__(
        self,
        database: Database,
        employer: Callable[[AsyncSession], EmployerDirectory],
        *,
        audit: AuditService | None = None,
        outbox: OutboxService | None = None,
        ttl_seconds: int = 86400,
    ) -> None:
        self.database, self.employer = database, employer
        self.audit, self.outbox = audit or AuditService(), outbox or OutboxService()
        self.idempotency = IdempotencyService(ttl_seconds=ttl_seconds)

    @asynccontextmanager
    async def open(self, company_id: UUID) -> AsyncIterator[EsocialTransaction]:
        async with self.database.session() as session, session.begin():
            yield EsocialTransaction(
                PostgresEsocialRepository(session, company_id),
                self.employer(session),
                PostgresPayrollOperations(
                    session,
                    company_id,
                    audit=self.audit,
                    outbox=self.outbox,
                    idempotency=self.idempotency,
                ),
            )
