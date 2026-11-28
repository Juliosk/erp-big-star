"""Authorize registered REP sources before parsing or contacting equipment."""

from typing import Any, Protocol
from uuid import UUID

from erp.modules.admin.contracts import SecurityContext
from erp.modules.hr.application.permissions import HR_TIME_PUNCH_INGEST, HrAuthorization
from erp.modules.hr.application.ports import HrCommandMetadata
from erp.modules.hr.application.rep import RepBatch, RepSource
from erp.modules.hr.application.service import HrApplicationService


class RepGateway(Protocol):
    def profiles(self, company_id: UUID) -> tuple[dict[str, str], ...]: ...
    def source(self, company_id: UUID, profile_id: str) -> RepSource: ...
    def parse(
        self, company_id: UUID, profile_id: str, original: bytes, *, push_actor: UUID | None = None
    ) -> RepBatch: ...
    async def download(self, company_id: UUID, profile_id: str, initial_nsr: int) -> RepBatch: ...


class HrIngestionService:
    def __init__(
        self, commands: HrApplicationService, authorization: HrAuthorization, gateway: RepGateway
    ) -> None:
        self.commands, self.authorization, self.gateway = commands, authorization, gateway

    async def profiles(
        self, context: SecurityContext, company_id: UUID
    ) -> tuple[dict[str, str], ...]:
        await self.authorization.require(context, company_id, HR_TIME_PUNCH_INGEST)
        return self.gateway.profiles(company_id)

    async def ingest(
        self,
        context: SecurityContext,
        company_id: UUID,
        profile_id: str,
        original: bytes,
        metadata: HrCommandMetadata,
        *,
        push: bool = False,
    ) -> dict[str, Any]:
        await self.authorization.require(context, company_id, HR_TIME_PUNCH_INGEST)
        batch = self.gateway.parse(
            company_id, profile_id, original, push_actor=context.principal.user_id if push else None
        )
        return await self.commands.ingest(context, company_id, batch, metadata)

    async def sync(
        self,
        context: SecurityContext,
        company_id: UUID,
        profile_id: str,
        initial_nsr: int,
        metadata: HrCommandMetadata,
    ) -> dict[str, Any]:
        await self.authorization.require(context, company_id, HR_TIME_PUNCH_INGEST)
        if initial_nsr < 1:
            raise ValueError("Initial NSR must be positive.")
        batch = await self.gateway.download(company_id, profile_id, initial_nsr)
        return await self.commands.ingest(context, company_id, batch, metadata)
