"""Explicit M1 security integration surface; no persistence types are exported."""

from erp.modules.admin.application.authorization import require_permission
from erp.modules.admin.application.company_access import CompanyAccessService
from erp.modules.admin.application.security import SecurityContext, SecurityContextResolver
from erp.modules.admin.domain import (
    AuthenticationLevel,
    AuthorizationPolicy,
    DataClassification,
    Permission,
    PermissionCode,
    PermissionRegistry,
    PermissionRiskLevel,
)

__all__ = [
    "AuthenticationLevel",
    "AuthorizationPolicy",
    "CompanyAccessService",
    "DataClassification",
    "Permission",
    "PermissionCode",
    "PermissionRegistry",
    "PermissionRiskLevel",
    "SecurityContext",
    "SecurityContextResolver",
    "require_permission",
]
