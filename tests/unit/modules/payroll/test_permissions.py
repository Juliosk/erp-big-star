"""Default deny, company scope, step-up and two grants required for closure."""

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
from erp.modules.payroll.application.permissions import (
    PAYROLL_BATCH_APPROVE,
    PAYROLL_BATCH_CLOSE,
    PAYROLL_BATCH_READ,
    PAYROLL_STUB_READ,
    PayrollAuthorization,
    payroll_permission_registry,
)
from erp.platform.config import Settings
from erp.platform.errors import ApplicationError

COMPANY = Company.create(
    group_id=uuid4(),
    code="PAYROLL-TEST",
    legal_name="Payroll Test",
    trade_name=None,
    tax_id="04.252.011/0001-10",
    timezone="America/Sao_Paulo",
)
BRANCH = uuid4()


class Directory:
    async def list_companies(
        self, context: TenantContext, *, status: CorporateStatus | None = None
    ) -> tuple[Company, ...]:
        return (
            (COMPANY,)
            if COMPANY.id in context.company_ids
            or COMPANY.group_id in context.group_ids
            or BRANCH in context.branch_ids
            else ()
        )


def test_registry_and_mock_defaults_do_not_enable_dev_auth_or_elevate_auth_level() -> None:
    registry = payroll_permission_registry()
    codes = {str(permission.code) for permission in registry.all()}
    assert codes == {
        f"payroll.{suffix}"
        for suffix in (
            "batch.read",
            "batch.prepare",
            "batch.adjust",
            "batch.approve",
            "batch.close",
            "stub.read",
            "rubric.manage",
            "table.manage",
            "esocial.read",
            "esocial.import",
            "esocial.reconcile",
        )
    }
    for permission in registry.all():
        assert permission.data_classification is DataClassification.RESTRICTED
        privileged = permission.code != PAYROLL_BATCH_READ
        assert permission.risk_level is (
            PermissionRiskLevel.CRITICAL if privileged else PermissionRiskLevel.HIGH
        )
        assert permission.step_up_default is (AuthenticationLevel.LEVEL_3 if privileged else None)
    settings = Settings.model_validate({"environment": "test"})
    assert codes <= set(settings.dev_auth_permissions)
    assert not settings.dev_auth_enabled
    assert settings.dev_auth_authentication_level == "LEVEL_1"


@pytest.mark.parametrize(
    ("scope", "permission", "granted", "level", "error"),
    [
        (
            Scope(ScopeType.COMPANY, COMPANY.id),
            PAYROLL_BATCH_READ,
            True,
            AuthenticationLevel.LEVEL_1,
            None,
        ),
        (
            Scope(ScopeType.GROUP, COMPANY.group_id),
            PAYROLL_STUB_READ,
            True,
            AuthenticationLevel.LEVEL_3,
            None,
        ),
        (
            Scope(ScopeType.COMPANY, COMPANY.id),
            PAYROLL_STUB_READ,
            True,
            AuthenticationLevel.LEVEL_1,
            "STEP_UP_REQUIRED",
        ),
        (
            Scope(ScopeType.COMPANY, COMPANY.id),
            PAYROLL_BATCH_READ,
            False,
            AuthenticationLevel.LEVEL_3,
            "PERMISSION_FORBIDDEN",
        ),
        (
            Scope(ScopeType.COMPANY, uuid4()),
            PAYROLL_BATCH_READ,
            True,
            AuthenticationLevel.LEVEL_3,
            "RESOURCE_NOT_FOUND",
        ),
        (
            Scope(ScopeType.BRANCH, BRANCH),
            PAYROLL_BATCH_READ,
            True,
            AuthenticationLevel.LEVEL_3,
            "RESOURCE_NOT_FOUND",
        ),
        (None, PAYROLL_BATCH_READ, True, AuthenticationLevel.LEVEL_3, "SCOPE_FORBIDDEN"),
    ],
)
def test_company_scope_permission_and_mfa(
    scope: Scope | None,
    permission: PermissionCode,
    granted: bool,
    level: AuthenticationLevel,
    error: str | None,
) -> None:
    context = SecurityContext(
        AuthenticatedPrincipal(uuid4(), uuid4(), level),
        frozenset({permission}) if granted else frozenset(),
        frozenset({scope}) if scope else frozenset(),
    )
    service = PayrollAuthorization(CompanyAccessService(Directory()))
    if error is None:
        asyncio.run(service.require(context, COMPANY.id, permission))
    else:
        with pytest.raises(ApplicationError) as caught:
            asyncio.run(service.require(context, COMPANY.id, permission))
        assert caught.value.code == error


def test_closure_requires_both_approve_and_close_grants() -> None:
    service = PayrollAuthorization(CompanyAccessService(Directory()))
    for permissions in (
        {PAYROLL_BATCH_APPROVE},
        {PAYROLL_BATCH_CLOSE},
        {PAYROLL_BATCH_APPROVE, PAYROLL_BATCH_CLOSE},
    ):
        context = SecurityContext(
            AuthenticatedPrincipal(uuid4(), uuid4(), AuthenticationLevel.LEVEL_3),
            frozenset(permissions),
            frozenset({Scope(ScopeType.COMPANY, COMPANY.id)}),
        )
        if len(permissions) == 2:
            asyncio.run(service.require_close(context, COMPANY.id))
        else:
            with pytest.raises(ApplicationError) as caught:
                asyncio.run(service.require_close(context, COMPANY.id))
            assert caught.value.code == "PERMISSION_FORBIDDEN"
