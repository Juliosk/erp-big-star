"""Company-wide BI requires explicit section grants, independent margin/HR gates and MFA."""

import asyncio
from dataclasses import replace
from decimal import Decimal
from uuid import uuid4

import pytest

from erp.modules.admin.contracts import (
    AuthenticationLevel,
    CompanyAccessService,
    DataClassification,
    PermissionCode,
    SecurityContext,
)
from erp.modules.admin.domain import AuthenticatedPrincipal, Scope, ScopeType
from erp.modules.analytics.application.permissions import (
    COMMERCIAL_READ,
    DASHBOARD_READ,
    FINANCE_READ,
    HR_READ,
    MANUFACTURING_READ,
    MARGIN_READ,
    AnalyticsAuthorization,
    analytics_permission_registry,
)
from erp.modules.analytics.domain.metrics import KPI, KPIReport
from erp.modules.analytics.domain.metrics import MetricCode as C
from erp.platform.config import Settings
from erp.platform.errors import ApplicationError
from tests.unit.modules.analytics.samples import SCOPE
from tests.unit.modules.payroll.test_permissions import BRANCH, COMPANY, Directory


def report(*codes: C) -> KPIReport:
    scope = replace(SCOPE, company_id=COMPANY.id)
    return KPIReport(scope, tuple(KPI(scope, c, Decimal(1)) for c in codes))


def context(
    *,
    level: AuthenticationLevel = AuthenticationLevel.LEVEL_3,
    permissions: frozenset[PermissionCode] | None = None,
    scopes: frozenset[Scope] | None = None,
) -> SecurityContext:
    return SecurityContext(
        AuthenticatedPrincipal(uuid4(), uuid4(), level),
        frozenset(p.code for p in analytics_permission_registry().all())
        if permissions is None
        else permissions,
        frozenset({Scope(ScopeType.COMPANY, COMPANY.id)}) if scopes is None else scopes,
    )


def test_registry_matches_canonical_and_granular_grants_without_enabling_mock_auth() -> None:
    registry = analytics_permission_registry()
    expected = {
        "dashboard.read",
        "self_service.use",
        "metric.manage",
        "metric.activate",
        "target.manage",
        "budget.manage",
        "alert.manage",
        "commercial.read",
        "manufacturing.read",
        "finance.read",
        "hr.read",
        "margin.read",
    }
    assert {str(p.code) for p in registry.all()} == {"analytics." + c for c in expected}
    for code in (FINANCE_READ, HR_READ, MARGIN_READ):
        assert registry.get(code).step_up_default is AuthenticationLevel.LEVEL_3
        assert registry.get(code).data_classification is DataClassification.RESTRICTED
    assert (
        registry.get(PermissionCode("analytics.self_service.use")).step_up_default
        is AuthenticationLevel.LEVEL_2
    )
    settings = Settings.model_validate({"environment": "test"})
    assert {str(p.code) for p in registry.all()} <= set(settings.dev_auth_permissions)
    assert not settings.dev_auth_enabled
    assert settings.dev_auth_authentication_level == "LEVEL_1"


@pytest.mark.parametrize(
    ("code", "required"),
    [
        (C.NET_REVENUE, {DASHBOARD_READ, COMMERCIAL_READ}),
        (C.ORDER_FULFILLMENT_RATE, {DASHBOARD_READ, MANUFACTURING_READ}),
        (C.PAYABLE_OPEN, {DASHBOARD_READ, FINANCE_READ}),
        (C.PAYROLL_COST, {DASHBOARD_READ, HR_READ}),
        (C.CONTRIBUTION, {DASHBOARD_READ, COMMERCIAL_READ, MARGIN_READ}),
        (C.CONTRIBUTION_MARGIN, {DASHBOARD_READ, COMMERCIAL_READ, MARGIN_READ}),
        (C.PAYROLL_REVENUE_RATIO, {DASHBOARD_READ, HR_READ, COMMERCIAL_READ}),
    ],
)
def test_each_report_requires_all_derived_grants(code: C, required: set[PermissionCode]) -> None:
    service = AnalyticsAuthorization(CompanyAccessService(Directory()))
    asyncio.run(service.require_report(context(permissions=frozenset(required)), report(code)))
    for removed in required:
        with pytest.raises(ApplicationError) as caught:
            asyncio.run(
                service.require_report(
                    context(permissions=frozenset(required - {removed})), report(code)
                )
            )
        assert caught.value.code == "PERMISSION_FORBIDDEN"


@pytest.mark.parametrize("code", [C.CONTRIBUTION, C.CASH_POSITION, C.PAYROLL_REVENUE_RATIO])
@pytest.mark.parametrize("level", [AuthenticationLevel.LEVEL_1, AuthenticationLevel.LEVEL_2])
def test_sensitive_analytics_require_real_level_three(code: C, level: AuthenticationLevel) -> None:
    with pytest.raises(ApplicationError) as caught:
        asyncio.run(
            AnalyticsAuthorization(CompanyAccessService(Directory())).require_report(
                context(level=level), report(code)
            )
        )
    assert caught.value.code == "STEP_UP_REQUIRED"


def test_company_group_scope_is_required_and_branch_is_never_promoted_to_company() -> None:
    service = AnalyticsAuthorization(CompanyAccessService(Directory()))
    asyncio.run(
        service.require_report(
            context(scopes=frozenset({Scope(ScopeType.GROUP, COMPANY.group_id)})),
            report(C.NET_REVENUE),
        )
    )
    asyncio.run(
        service.require_report(context(level=AuthenticationLevel.LEVEL_1), report(C.NET_REVENUE))
    )
    for scopes, error in (
        (frozenset(), "SCOPE_FORBIDDEN"),
        (frozenset({Scope(ScopeType.COMPANY, uuid4())}), "RESOURCE_NOT_FOUND"),
        (frozenset({Scope(ScopeType.BRANCH, BRANCH)}), "RESOURCE_NOT_FOUND"),
    ):
        with pytest.raises(ApplicationError) as caught:
            asyncio.run(service.require_report(context(scopes=scopes), report(C.NET_REVENUE)))
        assert caught.value.code == error
