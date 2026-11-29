"""Explicit HR contract/MDM titularity bindings with cumulative maker/checker approval."""

from decimal import Decimal
from typing import Any
from uuid import UUID

from erp.modules.admin.contracts import SecurityContext
from erp.modules.payroll.application.commands import PayrollCommands
from erp.modules.payroll.application.operations import PayrollMetadata, PayrollTransaction
from erp.modules.payroll.application.permissions import (
    PAYROLL_BATCH_APPROVE,
    PAYROLL_BATCH_PREPARE,
    PAYROLL_STUB_READ,
)
from erp.modules.payroll.application.views import public_data, revision_view
from erp.modules.payroll.domain import EmployeePayrollSnapshot, PayrollPolicy
from erp.modules.payroll.domain.errors import PayrollNotFoundError, PayrollVersionConflictError


class PayrollEnrollmentService:
    def __init__(self, commands: PayrollCommands) -> None:
        self.commands = commands

    async def prepare(
        self,
        context: SecurityContext,
        company: UUID,
        employee_id: UUID,
        *,
        salary: Decimal,
        monthly_hours: Decimal,
        dependants: int,
        apprentice: bool,
        cpf: str,
        partner_id: UUID,
        account_id: UUID,
        pix_key: str | None,
        policy: PayrollPolicy,
        expected: int | None,
        key: str,
        metadata: PayrollMetadata,
    ) -> dict[str, Any]:
        await self.commands.authorization.require(context, company, PAYROLL_STUB_READ)
        request = {
            "employee_id": str(employee_id),
            "salary": str(salary),
            "monthly_hours": str(monthly_hours),
            "dependants": dependants,
            "apprentice": apprentice,
            "cpf": cpf,
            "partner_id": str(partner_id),
            "account_id": str(account_id),
            "pix_key": pix_key,
            "policy": public_data(policy),
            "expected": expected,
        }

        async def work(tx: PayrollTransaction) -> dict[str, Any]:
            employee = await tx.directory.employment(company, employee_id)
            if employee is None:
                raise PayrollNotFoundError("Employment reference not found.")
            contract = EmployeePayrollSnapshot(
                company,
                employee_id,
                employee.version,
                salary,
                monthly_hours,
                dependants=dependants,
                apprentice=apprentice,
            )
            bank = await tx.directory.banking(company, partner_id, account_id, cpf, pix_key)
            payload = {
                "employee_id": str(employee_id),
                "legal_name": employee.legal_name,
                "employee": public_data(contract),
                "policy": public_data(policy),
                "cpf": bank["holder_cpf"],
                "partner_id": str(partner_id),
                "account_id": str(account_id),
                "pix_key_selected": pix_key is not None,
                "bank_snapshot": bank,
            }
            saved = await tx.revisions.append(
                "ENROLLMENT",
                employee_id,
                payload=payload,
                actor=context.principal.user_id,
                expected_version=expected,
            )
            return revision_view(saved)

        return await self.commands.run(
            context,
            company,
            PAYROLL_BATCH_PREPARE,
            "PayrollEnrollmentPrepared",
            key,
            request,
            metadata,
            work,
        )

    async def approve(
        self,
        context: SecurityContext,
        company: UUID,
        employee_id: UUID,
        expected: int,
        key: str,
        metadata: PayrollMetadata,
    ) -> dict[str, Any]:
        await self.commands.authorization.require(context, company, PAYROLL_STUB_READ)

        async def work(tx: PayrollTransaction) -> dict[str, Any]:
            current = await tx.revisions.get("ENROLLMENT", employee_id)
            if current is None:
                raise PayrollNotFoundError("Payroll enrollment not found.")
            await validate_enrollment(tx, company, current.payload)
            saved = await tx.revisions.append(
                "ENROLLMENT",
                employee_id,
                payload=current.payload,
                actor=context.principal.user_id,
                expected_version=expected,
                approve=True,
            )
            return revision_view(saved)

        return await self.commands.run(
            context,
            company,
            PAYROLL_BATCH_APPROVE,
            "PayrollEnrollmentApproved",
            key,
            {"employee_id": str(employee_id), "expected": expected},
            metadata,
            work,
        )


async def validate_enrollment(
    tx: PayrollTransaction, company: UUID, payload: dict[str, Any]
) -> None:
    employee = await tx.directory.employment(company, UUID(payload["employee_id"]))
    if employee is None or employee.version != payload["employee"]["contract_version"]:
        raise PayrollVersionConflictError(
            "Employment changed; re-prepare and independently approve its payroll binding."
        )
    bank = payload["bank_snapshot"]
    current = await tx.directory.banking(
        company,
        UUID(payload["partner_id"]),
        UUID(payload["account_id"]),
        payload["cpf"],
        bank["pix_key"],
    )
    if current != bank:
        raise PayrollVersionConflictError(
            "Banking details changed; re-prepare and independently approve the payroll binding."
        )


__all__ = ["PayrollEnrollmentService", "validate_enrollment"]
