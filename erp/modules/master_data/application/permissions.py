"""Restricted MDM access via the public M1 authorization contracts."""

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

MDM_PARTNER_READ = PermissionCode("mdm.partner.read")
MDM_PARTNER_CREATE = PermissionCode("mdm.partner.create")
MDM_PARTNER_UPDATE = PermissionCode("mdm.partner.update")
MDM_PARTNER_ROLE_MANAGE = PermissionCode("mdm.partner.role_manage")
MDM_PARTNER_STATUS_MANAGE = PermissionCode("mdm.partner.status_manage")
MDM_BANKING_READ = PermissionCode("mdm.banking.read")
MDM_BANKING_MANAGE = PermissionCode("mdm.banking.manage")
MDM_BANKING_READ_SENSITIVE = PermissionCode("mdm.banking.read_sensitive")


def mdm_permission_registry() -> PermissionRegistry:
    specifications = (
        (MDM_PARTNER_READ, "Read canonical business partners", False),
        (MDM_PARTNER_CREATE, "Create canonical business partners", False),
        (MDM_PARTNER_UPDATE, "Update canonical master data", False),
        (MDM_PARTNER_ROLE_MANAGE, "Manage compositional partner roles", True),
        (MDM_PARTNER_STATUS_MANAGE, "Manage partner operational blocks", True),
        (MDM_BANKING_READ, "Read masked banking references", False),
        (MDM_BANKING_MANAGE, "Manage beneficiary banking data", True),
        (MDM_BANKING_READ_SENSITIVE, "Read unmasked banking data", True),
    )
    return PermissionRegistry(
        Permission(
            code=code,
            description=description,
            risk_level=PermissionRiskLevel.CRITICAL if privileged else PermissionRiskLevel.HIGH,
            data_classification=DataClassification.RESTRICTED,
            step_up_default=AuthenticationLevel.LEVEL_3 if privileged else None,
        )
        for code, description, privileged in specifications
    )


class MdmAuthorization:
    def __init__(self, companies: CompanyAccessService) -> None:
        self._companies = companies
        self._policy = AuthorizationPolicy(mdm_permission_registry())

    async def require(
        self, context: SecurityContext, company_id: UUID, permission: PermissionCode
    ) -> None:
        require_permission(policy=self._policy, context=context, permission=permission)
        # Canonical partner/banking records are company-wide, including their reads.
        await self._companies.require_company(context, company_id, write=True)


__all__ = [
    "MDM_BANKING_MANAGE",
    "MDM_BANKING_READ",
    "MDM_BANKING_READ_SENSITIVE",
    "MDM_PARTNER_CREATE",
    "MDM_PARTNER_READ",
    "MDM_PARTNER_ROLE_MANAGE",
    "MDM_PARTNER_STATUS_MANAGE",
    "MDM_PARTNER_UPDATE",
    "MdmAuthorization",
    "mdm_permission_registry",
]
