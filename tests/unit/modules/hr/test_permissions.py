"""M20 RBAC and company-wide access."""

import asyncio
from uuid import uuid4

import pytest

from erp.modules.admin.contracts import (
    CompanyAccessService,
    DataClassification,
    PermissionCode,
    PermissionRiskLevel,
    SecurityContext,
)
from erp.modules.admin.domain import (
    AuthenticatedPrincipal,
    AuthenticationLevel,
    Company,
    CorporateStatus,
    Scope,
    ScopeType,
    TenantContext,
)
from erp.modules.hr.application.permissions import (
    HR_EMPLOYEE_READ,
    HR_TIME_PERIOD_CLOSE,
    HR_TIME_PUNCH_INGEST,
    HrAuthorization,
    hr_permission_registry,
)
from erp.platform.errors import ApplicationError

COMPANY = Company.create(
    group_id=uuid4(),
    code="RH-TEST",
    legal_name="Empresa de Teste Ltda",
    trade_name="Empresa Teste",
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


def test_registry_contains_the_eight_restricted_hr_permissions() -> None:
    registry = hr_permission_registry()
    assert {str(permission.code) for permission in registry.all()} == {
        "hr.employee.read",
        "hr.contract.manage",
        "hr.time_schedule.manage",
        "hr.time_punch.read",
        "hr.time_punch.ingest",
        "hr.time_adjustment.create",
        "hr.time_period.read",
        "hr.time_period.close",
    }
    assert all(
        permission.data_classification is DataClassification.RESTRICTED
        for permission in registry.all()
    )
    assert registry.get(HR_TIME_PERIOD_CLOSE).risk_level is PermissionRiskLevel.CRITICAL
    assert registry.get(HR_TIME_PUNCH_INGEST).risk_level is PermissionRiskLevel.CRITICAL


@pytest.mark.parametrize(
    ("scope", "granted", "error"),
    [
        (Scope(ScopeType.COMPANY, COMPANY.id), True, None),
        (Scope(ScopeType.GROUP, COMPANY.group_id), True, None),
        (Scope(ScopeType.COMPANY, COMPANY.id), False, "PERMISSION_FORBIDDEN"),
        (Scope(ScopeType.COMPANY, uuid4()), True, "RESOURCE_NOT_FOUND"),
        (Scope(ScopeType.BRANCH, BRANCH_ID), True, "RESOURCE_NOT_FOUND"),
        (None, True, "SCOPE_FORBIDDEN"),
    ],
)
def test_permission_and_company_scope_are_required_for_reads(
    scope: Scope | None, granted: bool, error: str | None
) -> None:
    permissions: frozenset[PermissionCode] = (
        frozenset({HR_EMPLOYEE_READ}) if granted else frozenset()
    )
    context = SecurityContext(
        principal=AuthenticatedPrincipal(uuid4(), uuid4(), AuthenticationLevel.LEVEL_1),
        permissions=permissions,
        scopes=frozenset({scope}) if scope is not None else frozenset(),
    )
    authorization = HrAuthorization(CompanyAccessService(Directory()))
    if error is None:
        asyncio.run(authorization.require(context, COMPANY.id, HR_EMPLOYEE_READ))
    else:
        with pytest.raises(ApplicationError) as caught:
            asyncio.run(authorization.require(context, COMPANY.id, HR_EMPLOYEE_READ))
        assert caught.value.code == error
