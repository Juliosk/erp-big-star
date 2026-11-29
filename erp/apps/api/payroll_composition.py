"""Composition root joins only explicit RH/MDM public read contracts to payroll ports."""

from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.admin.contracts import CompanyAccessService
from erp.modules.admin.infrastructure import PostgresCorporateDirectory
from erp.modules.finance.infrastructure.payroll_request import PayrollTreasuryReceiptDirectory
from erp.modules.hr.contracts import ClosedAttendanceEvidence, EmploymentReference
from erp.modules.hr.infrastructure.payroll_directory import PostgresPayrollHrDirectory
from erp.modules.master_data.domain import MasterDataError
from erp.modules.master_data.infrastructure.payment_directory import (
    PostgresPaymentBeneficiaryDirectory,
)
from erp.modules.payroll.application.batches import PayrollBatchService
from erp.modules.payroll.application.commands import PayrollCommands
from erp.modules.payroll.application.configuration import PayrollConfigurationService
from erp.modules.payroll.application.enrollments import PayrollEnrollmentService
from erp.modules.payroll.application.periods import PayrollPeriodService
from erp.modules.payroll.application.permissions import PayrollAuthorization
from erp.modules.payroll.application.queries import PayrollQueries
from erp.modules.payroll.application.views import public_data
from erp.modules.payroll.domain.errors import PayrollConflictError
from erp.modules.payroll.infrastructure.unit_of_work import PostgresPayrollUnitOfWork
from erp.platform.database import Database
from erp.platform.messaging import MessageEnvelope


class PayrollDirectoryAdapter:
    async def events(
        self, company_id: UUID, limit: int, offset: int
    ) -> tuple[dict[str, object], ...]:
        return await self.hr.events(company_id, limit, offset)

    def __init__(self, session: AsyncSession) -> None:
        self.hr = PostgresPayrollHrDirectory(session)
        self.mdm = PostgresPaymentBeneficiaryDirectory(session)
        self.finance = PayrollTreasuryReceiptDirectory(session)

    async def employees(self, company_id: UUID) -> tuple[dict[str, Any], ...]:
        return tuple(public_data(record) for record in await self.hr.options(company_id))

    async def beneficiaries(self, company_id: UUID, cpf: str) -> tuple[dict[str, Any], ...]:
        try:
            return await self.mdm.options(company_id, cpf)
        except MasterDataError:
            raise PayrollConflictError(
                "Beneficiary search requires a valid employee CPF."
            ) from None

    async def receipts(self, company_id: UUID, batch_id: UUID) -> tuple[dict[str, Any], ...]:
        return await self.finance.receipts(company_id, batch_id)

    async def employment(self, company_id: UUID, employee_id: UUID) -> EmploymentReference | None:
        return await self.hr.get(company_id, employee_id)

    async def event(self, company_id: UUID, event_id: UUID) -> MessageEnvelope | None:
        return await self.hr.event(company_id, event_id)

    async def evidence(
        self, company_id: UUID, employee_id: UUID, competence: date
    ) -> ClosedAttendanceEvidence | None:
        return await self.hr.evidence(company_id, employee_id, competence)

    async def banking(
        self, company_id: UUID, partner_id: UUID, account_id: UUID, cpf: str, pix_key: str | None
    ) -> dict[str, Any]:
        try:
            return (
                await self.mdm.resolve(company_id, partner_id, account_id, cpf, pix_key)
            ).payload()
        except MasterDataError:
            raise PayrollConflictError(
                "Employee banking reference is unavailable or its titularity is invalid."
            ) from None


@dataclass(frozen=True)
class PayrollRuntime:
    commands: PayrollCommands
    configuration: PayrollConfigurationService
    enrollments: PayrollEnrollmentService
    periods: PayrollPeriodService
    batches: PayrollBatchService
    queries: PayrollQueries


def compose_payroll(database: Database, *, ttl_seconds: int = 86400) -> PayrollRuntime:
    authorization = PayrollAuthorization(CompanyAccessService(PostgresCorporateDirectory(database)))
    commands = PayrollCommands(
        PostgresPayrollUnitOfWork(database, PayrollDirectoryAdapter, ttl_seconds=ttl_seconds),
        authorization,
    )
    return PayrollRuntime(
        commands,
        PayrollConfigurationService(commands),
        PayrollEnrollmentService(commands),
        PayrollPeriodService(commands),
        PayrollBatchService(commands),
        PayrollQueries(commands),
    )


__all__ = ["PayrollDirectoryAdapter", "PayrollRuntime", "compose_payroll"]
