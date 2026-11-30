"""Restricted payroll authorization through the public M1 contracts."""

from uuid import UUID

from erp.modules.admin.contracts import (
    AuthenticationLevel,
    AuthorizationPolicy,
    CompanyAccessService,
    DataClassification,
    Permission,
    PermissionCode,
    PermissionRegistry,
    PermissionRiskLevel,
    SecurityContext,
    require_permission,
)

PAYROLL_BATCH_READ = PermissionCode("payroll.batch.read")
PAYROLL_BATCH_PREPARE = PermissionCode("payroll.batch.prepare")
PAYROLL_BATCH_ADJUST = PermissionCode("payroll.batch.adjust")
PAYROLL_BATCH_APPROVE = PermissionCode("payroll.batch.approve")
PAYROLL_BATCH_CLOSE = PermissionCode("payroll.batch.close")
PAYROLL_STUB_READ = PermissionCode("payroll.stub.read")
PAYROLL_RUBRIC_MANAGE = PermissionCode("payroll.rubric.manage")
PAYROLL_TABLE_MANAGE = PermissionCode("payroll.table.manage")
PAYROLL_ESOCIAL_READ = PermissionCode("payroll.esocial.read")
PAYROLL_ESOCIAL_IMPORT = PermissionCode("payroll.esocial.import")
PAYROLL_ESOCIAL_RECONCILE = PermissionCode("payroll.esocial.reconcile")


def payroll_permission_registry() -> PermissionRegistry:
    return PermissionRegistry(
        Permission(
            code=code,
            description=description,
            risk_level=PermissionRiskLevel.CRITICAL if privileged else PermissionRiskLevel.HIGH,
            data_classification=DataClassification.RESTRICTED,
            step_up_default=AuthenticationLevel.LEVEL_3 if privileged else None,
        )
        for code, description, privileged in (
            (PAYROLL_BATCH_READ, "Read payroll batch metadata", False),
            (PAYROLL_BATCH_PREPARE, "Prepare payroll batches", True),
            (PAYROLL_BATCH_ADJUST, "Adjust draft payroll", True),
            (PAYROLL_BATCH_APPROVE, "Approve independently prepared payroll", True),
            (PAYROLL_BATCH_CLOSE, "Close payroll batches", True),
            (PAYROLL_STUB_READ, "Read sensitive payslips", True),
            (PAYROLL_RUBRIC_MANAGE, "Manage approved rubric snapshots", True),
            (PAYROLL_TABLE_MANAGE, "Manage approved statutory tables", True),
            (PAYROLL_ESOCIAL_READ, "Read sensitive eSocial reconciliation evidence", True),
            (PAYROLL_ESOCIAL_IMPORT, "Import eSocial return evidence", True),
            (PAYROLL_ESOCIAL_RECONCILE, "Reconcile returns against closed payroll", True),
        )
    )


class PayrollAuthorization:
    def __init__(self, companies: CompanyAccessService) -> None:
        self._companies = companies
        self._policy = AuthorizationPolicy(payroll_permission_registry())

    async def require(
        self, context: SecurityContext, company_id: UUID, permission: PermissionCode
    ) -> None:
        require_permission(policy=self._policy, context=context, permission=permission)
        await self._companies.require_company(context, company_id, write=True)

    async def require_close(self, context: SecurityContext, company_id: UUID) -> None:
        await self.require(context, company_id, PAYROLL_BATCH_APPROVE)
        await self.require(context, company_id, PAYROLL_BATCH_CLOSE)


__all__ = [
    "PAYROLL_BATCH_ADJUST",
    "PAYROLL_BATCH_APPROVE",
    "PAYROLL_BATCH_CLOSE",
    "PAYROLL_BATCH_PREPARE",
    "PAYROLL_BATCH_READ",
    "PAYROLL_RUBRIC_MANAGE",
    "PAYROLL_STUB_READ",
    "PAYROLL_TABLE_MANAGE",
    "PayrollAuthorization",
    "payroll_permission_registry",
]
