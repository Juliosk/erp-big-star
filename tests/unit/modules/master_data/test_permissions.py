"""MDM default deny, company-wide scope, MFA and restricted banking permissions."""

import asyncio
from uuid import uuid4

import pytest

from erp.modules.admin.contracts import (
    AuthenticationLevel,
    CompanyAccessService,
    DataClassification,
    PermissionCode,
    PermissionRiskLevel,
    SecurityContext,
)
from erp.modules.admin.domain import (
    AuthenticatedPrincipal,
    Company,
    CorporateStatus,
    Scope,
    ScopeType,
    TenantContext,
)
from erp.modules.master_data.application.permissions import (
    MDM_BANKING_MANAGE,
    MDM_BANKING_READ,
    MDM_BANKING_READ_SENSITIVE,
    MDM_PARTNER_READ,
    MDM_PARTNER_ROLE_MANAGE,
    MDM_PARTNER_STATUS_MANAGE,
    MdmAuthorization,
    mdm_permission_registry,
)
from erp.platform.config import Settings
from erp.platform.errors import ApplicationError

COMPANY = Company.create(
    group_id=uuid4(),
    code="MDM-TEST",
    legal_name="MDM Test",
    trade_name=None,
    tax_id="04.252.011/0001-10",
    timezone="America/Sao_Paulo",
)
BRANCH_ID = uuid4()


class Directory:
    async def list_companies(
        self, context: TenantContext, *, status: CorporateStatus | None = None
    ) -> tuple[Company, ...]:
        if (
            COMPANY.id in context.company_ids
            or COMPANY.group_id in context.group_ids
            or BRANCH_ID in context.branch_ids
        ):
            return (COMPANY,)
        return ()


def test_registry_risk_metadata_step_up_and_dev_defaults_are_explicit() -> None:
    registry = mdm_permission_registry()
    assert {str(permission.code) for permission in registry.all()} == {
        "mdm.partner.read",
        "mdm.partner.create",
        "mdm.partner.update",
        "mdm.partner.role_manage",
        "mdm.partner.status_manage",
        "mdm.banking.read",
        "mdm.banking.manage",
        "mdm.banking.read_sensitive",
    }
    assert all(
        permission.data_classification is DataClassification.RESTRICTED
        for permission in registry.all()
    )
    critical = {
        MDM_BANKING_MANAGE,
        MDM_BANKING_READ_SENSITIVE,
        MDM_PARTNER_ROLE_MANAGE,
        MDM_PARTNER_STATUS_MANAGE,
    }
    for permission in registry.all():
        assert permission.risk_level is (
            PermissionRiskLevel.CRITICAL
            if permission.code in critical
            else PermissionRiskLevel.HIGH
        )
        assert permission.step_up_default is (
            AuthenticationLevel.LEVEL_3 if permission.code in critical else None
        )
    settings = Settings.model_validate({"environment": "test"})
    assert {str(permission.code) for permission in registry.all()} <= set(
        settings.dev_auth_permissions
    )
    assert not settings.dev_auth_enabled


@pytest.mark.parametrize(
    ("scope", "permission", "granted", "level", "error"),
    [
        (
            Scope(ScopeType.COMPANY, COMPANY.id),
            MDM_PARTNER_READ,
            True,
            AuthenticationLevel.LEVEL_1,
            None,
        ),
        (
            Scope(ScopeType.GROUP, COMPANY.group_id),
            MDM_BANKING_READ,
            True,
            AuthenticationLevel.LEVEL_1,
            None,
        ),
        (
            Scope(ScopeType.COMPANY, COMPANY.id),
            MDM_BANKING_MANAGE,
            True,
            AuthenticationLevel.LEVEL_3,
            None,
        ),
        (
            Scope(ScopeType.COMPANY, COMPANY.id),
            MDM_BANKING_READ_SENSITIVE,
            True,
            AuthenticationLevel.LEVEL_1,
            "STEP_UP_REQUIRED",
        ),
        (
            Scope(ScopeType.COMPANY, COMPANY.id),
            MDM_PARTNER_READ,
            False,
            AuthenticationLevel.LEVEL_3,
            "PERMISSION_FORBIDDEN",
        ),
        (
            Scope(ScopeType.COMPANY, uuid4()),
            MDM_PARTNER_READ,
            True,
            AuthenticationLevel.LEVEL_3,
            "RESOURCE_NOT_FOUND",
        ),
        (
            Scope(ScopeType.BRANCH, BRANCH_ID),
            MDM_PARTNER_READ,
            True,
            AuthenticationLevel.LEVEL_3,
            "RESOURCE_NOT_FOUND",
        ),
        (None, MDM_PARTNER_READ, True, AuthenticationLevel.LEVEL_3, "SCOPE_FORBIDDEN"),
    ],
)
def test_mdm_scope_and_permission_never_degrade_to_global_or_branch_access(
    scope: Scope | None,
    permission: PermissionCode,
    granted: bool,
    level: AuthenticationLevel,
    error: str | None,
) -> None:
    context = SecurityContext(
        AuthenticatedPrincipal(uuid4(), uuid4(), level),
        frozenset({permission}) if granted else frozenset(),
        frozenset({scope}) if scope is not None else frozenset(),
    )
    service = MdmAuthorization(CompanyAccessService(Directory()))
    if error is None:
        asyncio.run(service.require(context, COMPANY.id, permission))
    else:
        with pytest.raises(ApplicationError) as caught:
            asyncio.run(service.require(context, COMPANY.id, permission))
        assert caught.value.code == error
