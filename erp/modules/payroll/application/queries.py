"""Company-scoped payroll queries with a separate grant for salary-bearing responses."""

from typing import Any
from uuid import UUID

from erp.modules.admin.contracts import SecurityContext
from erp.modules.payroll.application.commands import PayrollCommands
from erp.modules.payroll.application.permissions import PAYROLL_BATCH_READ, PAYROLL_STUB_READ
from erp.modules.payroll.application.views import batch_view, public_data, revision_view, stub_view
from erp.modules.payroll.domain.errors import PayrollNotFoundError


class PayrollQueries:
    def __init__(self, commands: PayrollCommands) -> None:
        self.commands = commands

    async def list(
        self,
        context: SecurityContext,
        company: UUID,
        kind: str,
        *,
        filters: dict[str, Any] | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> tuple[dict[str, Any], ...]:
        permission = (
            PAYROLL_STUB_READ
            if kind in {"stubs", "variables", "enrollments"}
            else PAYROLL_BATCH_READ
        )
        await self.commands.authorization.require(context, company, permission)
        async with self.commands.transactions.open(company) as tx:
            return await tx.operations.list(kind, filters=filters or {}, limit=limit, offset=offset)

    async def get(
        self,
        context: SecurityContext,
        company: UUID,
        kind: str,
        id: UUID,
        *,
        sensitive: bool = False,
    ) -> dict[str, Any]:
        permission = (
            PAYROLL_STUB_READ
            if kind in {"stubs", "variables", "enrollments"} or sensitive
            else PAYROLL_BATCH_READ
        )
        await self.commands.authorization.require(context, company, permission)
        async with self.commands.transactions.open(company) as tx:
            result: dict[str, Any] | None = None
            if kind == "batches":
                batch = await tx.batches.get(id)
                result = None if batch is None else batch_view(batch, sensitive=sensitive)
            elif kind == "stubs":
                stub = await tx.stubs.get(id)
                result = None if stub is None else stub_view(stub)
            elif kind in {"enrollments", "classifications"}:
                row = await tx.revisions.get(
                    "ENROLLMENT" if kind == "enrollments" else "CLASSIFICATION", id
                )
                result = None if row is None else revision_view(row)
                if (
                    result is None
                    and kind == "classifications"
                    and await tx.inbox.get(id) is not None
                ):
                    result = {"id": str(id), "version": 0, "status": "UNCLASSIFIED"}
            elif kind == "variables":
                variable = await tx.variables.get(id)
                result = (
                    None
                    if variable is None
                    else {
                        "id": str(id),
                        "version": variable.version,
                        "value": public_data(variable.value),
                    }
                )
            elif kind == "tables":
                tax = await tx.taxes.get(id)
                result = (
                    None
                    if tax is None
                    else {"id": str(id), "version": tax.version, "value": public_data(tax.value)}
                )
            elif kind == "rubrics":
                catalog = await tx.catalogs.get(id)
                result = (
                    None
                    if catalog is None
                    else {
                        "id": str(id),
                        "version": catalog.version,
                        "value": public_data(catalog.value),
                    }
                )
            elif kind == "periods":
                incoming = await tx.inbox.get(id)
                result = (
                    None
                    if incoming is None
                    else {
                        "id": str(id),
                        "version": incoming.version,
                        "readiness": incoming.readiness,
                        "employee_id": str(incoming.employee_id),
                        "competence": str(incoming.competence),
                        "summary": public_data(incoming.summary),
                    }
                )
            if result is None:
                raise PayrollNotFoundError("Payroll resource not found.")
            return result

    async def employees(
        self, context: SecurityContext, company: UUID
    ) -> tuple[dict[str, Any], ...]:
        await self.commands.authorization.require(context, company, PAYROLL_STUB_READ)
        async with self.commands.transactions.open(company) as tx:
            return await tx.directory.employees(company)

    async def beneficiaries(
        self, context: SecurityContext, company: UUID, cpf: str
    ) -> tuple[dict[str, Any], ...]:
        await self.commands.authorization.require(context, company, PAYROLL_STUB_READ)
        async with self.commands.transactions.open(company) as tx:
            return await tx.directory.beneficiaries(company, cpf)

    async def receipts(
        self, context: SecurityContext, company: UUID, batch_id: UUID
    ) -> tuple[dict[str, Any], ...]:
        await self.commands.authorization.require(context, company, PAYROLL_BATCH_READ)
        async with self.commands.transactions.open(company) as tx:
            if await tx.batches.get(batch_id) is None:
                raise PayrollNotFoundError("Payroll batch not found.")
            return await tx.directory.receipts(company, batch_id)

    async def events(
        self, context: SecurityContext, company: UUID, limit: int, offset: int
    ) -> tuple[dict[str, object], ...]:
        await self.commands.authorization.require(context, company, PAYROLL_BATCH_READ)
        async with self.commands.transactions.open(company) as tx:
            return await tx.directory.events(company, limit, offset)


__all__ = ["PayrollQueries"]
