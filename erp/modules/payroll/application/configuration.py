"""Versioned rules, catalogs and variable earnings/deductions under restricted permissions."""

from typing import Any
from uuid import UUID, uuid4

from erp.modules.admin.contracts import SecurityContext
from erp.modules.payroll.application.commands import PayrollCommands
from erp.modules.payroll.application.operations import PayrollMetadata, PayrollTransaction
from erp.modules.payroll.application.permissions import (
    PAYROLL_BATCH_ADJUST,
    PAYROLL_RUBRIC_MANAGE,
    PAYROLL_TABLE_MANAGE,
)
from erp.modules.payroll.application.views import public_data
from erp.modules.payroll.domain import PayrollTaxRules, RubricCatalog, VariablePayrollEvent
from erp.modules.payroll.domain.errors import PayrollNotFoundError


class PayrollConfigurationService:
    def __init__(self, commands: PayrollCommands) -> None:
        self.commands = commands

    async def table(
        self,
        context: SecurityContext,
        company: UUID,
        rules: PayrollTaxRules,
        id: UUID | None,
        expected: int | None,
        key: str,
        metadata: PayrollMetadata,
    ) -> dict[str, Any]:
        async def work(tx: PayrollTransaction) -> dict[str, Any]:
            target = id or uuid4()
            if expected is not None and await tx.taxes.get(target) is None:
                raise PayrollNotFoundError("Payroll definition not found.")
            saved = (
                await tx.taxes.add(target, rules, actor_id=context.principal.user_id)
                if expected is None
                else await tx.taxes.save(
                    target, rules, expected_version=expected, actor_id=context.principal.user_id
                )
            )
            return {
                "id": str(target),
                "company_id": str(company),
                "version": saved.version,
                "value": public_data(saved.value),
            }

        return await self.commands.run(
            context,
            company,
            PAYROLL_TABLE_MANAGE,
            "PayrollTaxRuleSetSaved",
            key,
            {"id": str(id), "expected": expected, "rules": public_data(rules)},
            metadata,
            work,
        )

    async def catalog(
        self,
        context: SecurityContext,
        company: UUID,
        catalog: RubricCatalog,
        id: UUID | None,
        expected: int | None,
        key: str,
        metadata: PayrollMetadata,
    ) -> dict[str, Any]:
        async def work(tx: PayrollTransaction) -> dict[str, Any]:
            target = id or uuid4()
            if expected is not None and await tx.catalogs.get(target) is None:
                raise PayrollNotFoundError("Payroll definition not found.")
            saved = (
                await tx.catalogs.add(target, catalog, actor_id=context.principal.user_id)
                if expected is None
                else await tx.catalogs.save(
                    target, catalog, expected_version=expected, actor_id=context.principal.user_id
                )
            )
            return {
                "id": str(target),
                "company_id": str(company),
                "version": saved.version,
                "value": public_data(saved.value),
            }

        return await self.commands.run(
            context,
            company,
            PAYROLL_RUBRIC_MANAGE,
            "PayrollRubricCatalogSaved",
            key,
            {"id": str(id), "expected": expected, "catalog": public_data(catalog)},
            metadata,
            work,
        )

    async def variable(
        self,
        context: SecurityContext,
        company: UUID,
        value: VariablePayrollEvent,
        catalog_id: UUID,
        catalog_version: int,
        expected: int | None,
        key: str,
        metadata: PayrollMetadata,
    ) -> dict[str, Any]:
        async def work(tx: PayrollTransaction) -> dict[str, Any]:
            if expected is not None and await tx.variables.get(value.id) is None:
                raise PayrollNotFoundError("Payroll variable not found.")
            saved = (
                await tx.variables.add(
                    value, catalog_id=catalog_id, catalog_version=catalog_version
                )
                if expected is None
                else await tx.variables.save(value, expected_version=expected)
            )
            await tx.revisions.append(
                "VARIABLE",
                value.id,
                payload={"id": str(value.id), "deleted": False, "value": public_data(value)},
                actor=context.principal.user_id,
                expected_version=expected,
            )
            return {
                "id": str(value.id),
                "company_id": str(company),
                "version": saved.version,
                "value": public_data(saved.value),
            }

        return await self.commands.run(
            context,
            company,
            PAYROLL_BATCH_ADJUST,
            "PayrollVariableEventSaved",
            key,
            {
                "value": public_data(value),
                "catalog_id": str(catalog_id),
                "catalog_version": catalog_version,
                "expected": expected,
            },
            metadata,
            work,
        )

    async def delete_variable(
        self,
        context: SecurityContext,
        company: UUID,
        id: UUID,
        expected: int,
        key: str,
        metadata: PayrollMetadata,
    ) -> dict[str, Any]:
        async def work(tx: PayrollTransaction) -> dict[str, Any]:
            if await tx.variables.get(id) is None:
                raise PayrollNotFoundError("Payroll variable not found.")
            await tx.variables.delete(id, expected_version=expected)
            saved = await tx.revisions.append(
                "VARIABLE",
                id,
                payload={"id": str(id), "deleted": True},
                actor=context.principal.user_id,
                expected_version=expected,
            )
            return {"id": str(id), "version": saved.version, "status": "DELETED"}

        return await self.commands.run(
            context,
            company,
            PAYROLL_BATCH_ADJUST,
            "PayrollVariableEventDeleted",
            key,
            {"id": str(id), "expected": expected},
            metadata,
            work,
        )


__all__ = ["PayrollConfigurationService"]
