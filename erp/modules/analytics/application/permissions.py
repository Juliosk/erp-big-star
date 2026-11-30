"""Default-deny BI permissions and exact company-level analytical access."""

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
from erp.modules.analytics.domain.metrics import Area, KPIReport, MetricCode

DASHBOARD_READ = PermissionCode("analytics.dashboard.read")
COMMERCIAL_READ = PermissionCode("analytics.commercial.read")
MANUFACTURING_READ = PermissionCode("analytics.manufacturing.read")
FINANCE_READ = PermissionCode("analytics.finance.read")
HR_READ = PermissionCode("analytics.hr.read")
MARGIN_READ = PermissionCode("analytics.margin.read")

AREA_PERMISSIONS = {
    Area.COMMERCIAL: COMMERCIAL_READ,
    Area.MANUFACTURING: MANUFACTURING_READ,
    Area.FINANCE: FINANCE_READ,
    Area.PEOPLE: HR_READ,
}


def analytics_permission_registry() -> PermissionRegistry:
    entries = (
        (DASHBOARD_READ, "Read authorized analytical dashboards", None),
        (COMMERCIAL_READ, "Read commercial aggregates without margin", None),
        (MANUFACTURING_READ, "Read manufacturing aggregates", None),
        (FINANCE_READ, "Read restricted financial positions", AuthenticationLevel.LEVEL_3),
        (HR_READ, "Read restricted people/payroll aggregates", AuthenticationLevel.LEVEL_3),
        (MARGIN_READ, "Read contribution costs and margins", AuthenticationLevel.LEVEL_3),
        (
            PermissionCode("analytics.self_service.use"),
            "Use governed semantic queries",
            AuthenticationLevel.LEVEL_2,
        ),
        (
            PermissionCode("analytics.metric.manage"),
            "Manage semantic definitions",
            AuthenticationLevel.LEVEL_3,
        ),
        (
            PermissionCode("analytics.metric.activate"),
            "Activate semantic versions",
            AuthenticationLevel.LEVEL_3,
        ),
        (
            PermissionCode("analytics.target.manage"),
            "Manage analytical targets",
            AuthenticationLevel.LEVEL_3,
        ),
        (
            PermissionCode("analytics.budget.manage"),
            "Manage analytical budgets",
            AuthenticationLevel.LEVEL_3,
        ),
        (
            PermissionCode("analytics.alert.manage"),
            "Manage analytical alert rules",
            AuthenticationLevel.LEVEL_3,
        ),
    )
    return PermissionRegistry(
        Permission(
            code=code,
            description=description,
            risk_level=PermissionRiskLevel.CRITICAL
            if level is AuthenticationLevel.LEVEL_3
            else PermissionRiskLevel.MEDIUM,
            data_classification=DataClassification.RESTRICTED
            if level is AuthenticationLevel.LEVEL_3
            else DataClassification.CONFIDENTIAL,
            step_up_default=level,
        )
        for code, description, level in entries
    )


class AnalyticsAuthorization:
    def __init__(self, companies: CompanyAccessService) -> None:
        self.companies = companies
        self.policy = AuthorizationPolicy(analytics_permission_registry())

    async def require_report(self, context: SecurityContext, report: KPIReport) -> None:
        required = {DASHBOARD_READ, *(AREA_PERMISSIONS[m.area] for m in report.metrics)}
        if any(
            m.code in {MetricCode.CONTRIBUTION, MetricCode.CONTRIBUTION_MARGIN}
            for m in report.metrics
        ):
            required.add(MARGIN_READ)
        if any(m.code is MetricCode.PAYROLL_REVENUE_RATIO for m in report.metrics):
            required.add(COMMERCIAL_READ)
        for permission in sorted(required, key=str):
            require_permission(policy=self.policy, context=context, permission=permission)
        # M1's company/group-only gate also applies to aggregate reads: branch visibility
        # must not be escalated to a whole-company report. This flag performs no writes.
        await self.companies.require_company(context, report.scope.company_id, write=True)
