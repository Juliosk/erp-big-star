"""Company-authorized diagnostics; operational checks are injected by the root."""

from typing import Any, Protocol
from uuid import UUID

from erp.modules.admin.contracts import SecurityContext
from erp.modules.system_settings.application.permissions import DIAGNOSTICS, SettingsAuthorization


class OperationalSnapshot(Protocol):
    def public(self) -> dict[str, object]: ...


class OperationalChecks(Protocol):
    async def snapshot(self) -> OperationalSnapshot: ...


class SettingsDiagnosticsService:
    def __init__(self, authorization: SettingsAuthorization, checks: OperationalChecks) -> None:
        self.authorization, self.checks = authorization, checks

    async def get(self, context: SecurityContext, company_id: UUID) -> dict[str, Any]:
        await self.authorization.require(context, company_id, DIAGNOSTICS)
        return {
            "company_id": str(company_id),
            "contract_version": 1,
            **(await self.checks.snapshot()).public(),
        }
