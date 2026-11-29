"""Authorized, idempotent command transaction boundary without HTTP or SQLAlchemy."""

from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

from erp.modules.admin.contracts import PermissionCode, SecurityContext
from erp.modules.payroll.application.operations import (
    PayrollMetadata,
    PayrollTransaction,
    PayrollUnitOfWork,
)
from erp.modules.payroll.application.permissions import PayrollAuthorization

type PayrollWork = Callable[[PayrollTransaction], Awaitable[dict[str, Any]]]


class PayrollCommands:
    def __init__(
        self, transactions: PayrollUnitOfWork, authorization: PayrollAuthorization
    ) -> None:
        self.transactions, self.authorization = transactions, authorization

    async def run(
        self,
        context: SecurityContext,
        company: UUID,
        permission: PermissionCode,
        operation: str,
        key: str,
        payload: dict[str, Any],
        metadata: PayrollMetadata,
        work: PayrollWork,
    ) -> dict[str, Any]:
        await self.authorization.require(context, company, permission)
        async with self.transactions.open(company) as tx:
            id, replay = await tx.operations.claim(
                actor=context.principal.user_id, operation=operation, key=key, payload=payload
            )
            if replay is not None:
                return replay
            result = await work(tx)
            if not result.get("replayed", False):
                await tx.operations.record(
                    entity_id=UUID(result["id"]),
                    operation=operation,
                    actor_id=context.principal.user_id,
                    metadata=metadata,
                    after={
                        k: result[k]
                        for k in ("id", "status", "version", "stub_ids", "review_reason")
                        if k in result
                    },
                    version=result["version"],
                )
            await tx.operations.complete(id, result)
            return result


__all__ = ["PayrollCommands", "PayrollWork"]
