"""Composition root: M1 employer identity is translated to a payroll-owned contract."""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.admin.contracts import CompanyAccessService
from erp.modules.admin.infrastructure import PostgresCorporateDirectory
from erp.modules.admin.infrastructure.corporate_models import CompanyModel
from erp.modules.payroll.application.esocial_ports import EmployerRegistration
from erp.modules.payroll.application.esocial_service import EsocialReconciliationService
from erp.modules.payroll.application.permissions import PayrollAuthorization
from erp.modules.payroll.domain.errors import PayrollNotFoundError
from erp.modules.payroll.infrastructure.esocial_parser import EsocialReturnParser
from erp.modules.payroll.infrastructure.unit_of_work import PostgresEsocialUnitOfWork
from erp.platform.database import Database


class CorporateEmployerDirectory:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, company_id: UUID) -> EmployerRegistration:
        company = await self.session.get(CompanyModel, company_id)
        if company is None:
            raise PayrollNotFoundError("Employer company unavailable.")
        count = await self.session.scalar(
            select(func.count())
            .select_from(CompanyModel)
            .where(func.left(CompanyModel.tax_id, 8) == company.tax_id[:8])
        )
        return EmployerRegistration("1", company.tax_id, count == 1)


def compose_esocial(
    database: Database, *, ttl_seconds: int = 86400
) -> EsocialReconciliationService:
    return EsocialReconciliationService(
        PayrollAuthorization(CompanyAccessService(PostgresCorporateDirectory(database))),
        PostgresEsocialUnitOfWork(database, CorporateEmployerDirectory, ttl_seconds=ttl_seconds),
        EsocialReturnParser(),
    )
