"""M20 authorization through the public corporate access contracts."""

from uuid import UUID

from erp.modules.admin.contracts import (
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

HR_EMPLOYEE_READ = PermissionCode("hr.employee.read")
HR_CONTRACT_MANAGE = PermissionCode("hr.contract.manage")
HR_TIME_SCHEDULE_MANAGE = PermissionCode("hr.time_schedule.manage")
HR_TIME_PUNCH_READ = PermissionCode("hr.time_punch.read")
HR_TIME_PUNCH_INGEST = PermissionCode("hr.time_punch.ingest")
HR_TIME_ADJUSTMENT_CREATE = PermissionCode("hr.time_adjustment.create")
HR_TIME_PERIOD_READ = PermissionCode("hr.time_period.read")
HR_TIME_PERIOD_CLOSE = PermissionCode("hr.time_period.close")


def hr_permission_registry() -> PermissionRegistry:
    specifications = (
        (HR_EMPLOYEE_READ, "Read employee employment records", PermissionRiskLevel.HIGH),
        (HR_CONTRACT_MANAGE, "Manage employment contracts", PermissionRiskLevel.CRITICAL),
        (HR_TIME_SCHEDULE_MANAGE, "Manage contracted work schedules", PermissionRiskLevel.HIGH),
        (HR_TIME_PUNCH_READ, "Read original REP punches", PermissionRiskLevel.HIGH),
        (HR_TIME_PUNCH_INGEST, "Ingest original REP records", PermissionRiskLevel.CRITICAL),
        (
            HR_TIME_ADJUSTMENT_CREATE,
            "Propose audited treatment of attendance records",
            PermissionRiskLevel.CRITICAL,
        ),
        (HR_TIME_PERIOD_READ, "Read monthly attendance", PermissionRiskLevel.HIGH),
        (HR_TIME_PERIOD_CLOSE, "Close monthly attendance under SoD", PermissionRiskLevel.CRITICAL),
    )
    return PermissionRegistry(
        Permission(
            code=code,
            description=description,
            risk_level=risk,
            data_classification=DataClassification.RESTRICTED,
        )
        for code, description, risk in specifications
    )


class HrAuthorization:
    """Require company-wide scope for company-wide personal data."""

    def __init__(self, companies: CompanyAccessService) -> None:
        self._companies = companies
        self._policy = AuthorizationPolicy(hr_permission_registry())

    async def require(
        self, context: SecurityContext, company_id: UUID, permission: PermissionCode
    ) -> None:
        require_permission(policy=self._policy, context=context, permission=permission)
        # M1's write scope excludes branch-only grants, including for these reads.
        await self._companies.require_company(context, company_id, write=True)


__all__ = [
    "HR_CONTRACT_MANAGE",
    "HR_EMPLOYEE_READ",
    "HR_TIME_ADJUSTMENT_CREATE",
    "HR_TIME_PERIOD_CLOSE",
    "HR_TIME_PERIOD_READ",
    "HR_TIME_PUNCH_INGEST",
    "HR_TIME_PUNCH_READ",
    "HR_TIME_SCHEDULE_MANAGE",
    "HrAuthorization",
    "hr_permission_registry",
]
