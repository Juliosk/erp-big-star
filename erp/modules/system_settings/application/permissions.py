"""Named settings grants and company-only administration through M1."""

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

READ = PermissionCode("settings.configuration.read")
MANAGE = PermissionCode("settings.configuration.manage")
SECRETS = PermissionCode("settings.secret.manage")
CONNECTIVITY = PermissionCode("settings.connectivity.manage")
BOOTSTRAP = PermissionCode("settings.bootstrap.read")
DIAGNOSTICS = PermissionCode("settings.diagnostics.read")


def settings_permission_registry() -> PermissionRegistry:
    return PermissionRegistry(
        Permission(
            code=code,
            description=description,
            risk_level=PermissionRiskLevel.CRITICAL
            if code != BOOTSTRAP
            else PermissionRiskLevel.MEDIUM,
            data_classification=DataClassification.RESTRICTED
            if code != BOOTSTRAP
            else DataClassification.PUBLIC_INTERNAL,
            step_up_default=AuthenticationLevel.LEVEL_3 if code != BOOTSTRAP else None,
        )
        for code, description in (
            (READ, "Read company configuration"),
            (MANAGE, "Manage company configuration"),
            (SECRETS, "Replace or clear server-side secrets"),
            (CONNECTIVITY, "Manage compatibility connection profiles"),
            (BOOTSTRAP, "Load safe station defaults"),
            (DIAGNOSTICS, "Diagnose central services without exposing credentials"),
        )
    )


class SettingsAuthorization:
    def __init__(self, companies: CompanyAccessService):
        self.companies = companies
        self.policy = AuthorizationPolicy(settings_permission_registry())

    async def require(
        self, context: SecurityContext, company: UUID, permission: PermissionCode
    ) -> None:
        require_permission(policy=self.policy, context=context, permission=permission)
        await self.companies.require_company(context, company, write=permission != BOOTSTRAP)
