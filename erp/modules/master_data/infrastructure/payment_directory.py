"""MDM owns titularity checks; exporters require a verified tenant/employee CPF binding."""

import hashlib
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.master_data.contracts import PaymentBeneficiarySnapshot
from erp.modules.master_data.domain import (
    BankAccountStatus,
    MasterDataError,
    PartnerRole,
    TaxIdentity,
    TaxIdentityKind,
)
from erp.modules.master_data.infrastructure.bank_repository import BankAccountRepository
from erp.modules.master_data.infrastructure.models import BankAccountModel, BusinessPartnerModel
from erp.modules.master_data.infrastructure.partner_repository import BusinessPartnerRepository


class PostgresPaymentBeneficiaryDirectory:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def resolve(
        self, company_id: UUID, partner_id: UUID, account_id: UUID, cpf: str, pix_key: str | None
    ) -> PaymentBeneficiarySnapshot:
        identity = TaxIdentity(TaxIdentityKind.CPF, cpf)
        # Lock roots in a fixed order; MDM mutations acquire these same root row locks.
        await self.session.execute(
            select(BusinessPartnerModel.id)
            .where(
                BusinessPartnerModel.company_id == company_id, BusinessPartnerModel.id == partner_id
            )
            .with_for_update()
        )
        await self.session.execute(
            select(BankAccountModel.id)
            .where(BankAccountModel.company_id == company_id, BankAccountModel.id == account_id)
            .with_for_update()
        )
        partner = await BusinessPartnerRepository(self.session, company_id=company_id).get(
            partner_id
        )
        account = await BankAccountRepository(self.session, company_id=company_id).get(account_id)
        if (
            partner is None
            or account is None
            or PartnerRole.EMPLOYEE not in partner.roles
            or account.status is not BankAccountStatus.ACTIVE
            or account.holder_identity != identity
        ):
            raise MasterDataError("Approved employee-owned banking reference unavailable.")
        account.validate_partner(partner)
        selected = None
        if pix_key is not None:
            selected = next(
                (
                    key
                    for key in account.pix_keys
                    if key.value == pix_key
                    or "sha256:" + hashlib.sha256(key.value.encode()).hexdigest() == pix_key
                ),
                None,
            )
            if selected is None:
                raise MasterDataError(
                    "Selected PIX key is not bound to this employee-owned account."
                )
        coordinates = account.coordinates
        return PaymentBeneficiarySnapshot(
            partner.id,
            account.id,
            account.version,
            partner.version,
            identity.value,
            coordinates.bank_code,
            coordinates.ispb,
            coordinates.branch_number,
            coordinates.branch_digit,
            coordinates.account_number,
            coordinates.account_digit,
            account.account_type.value,
            None if selected is None else selected.kind.value,
            None if selected is None else selected.value,
        )

    async def options(self, company_id: UUID, cpf: str) -> tuple[dict[str, Any], ...]:
        identity = TaxIdentity(TaxIdentityKind.CPF, cpf)
        partners = await BusinessPartnerRepository(self.session, company_id=company_id).list(
            tax_identity=identity, limit=100
        )
        result = []
        for partner in partners:
            if PartnerRole.EMPLOYEE not in partner.roles:
                continue
            accounts = await BankAccountRepository(self.session, company_id=company_id).list(
                partner_id=partner.id, status=BankAccountStatus.ACTIVE, limit=100
            )
            for account in accounts:
                account.validate_partner(partner)
                result.append(
                    {
                        "partner_id": str(partner.id),
                        "account_id": str(account.id),
                        "partner_name": partner.legal_name,
                        "label": f"{account.coordinates.bank_code or account.coordinates.ispb} · ***{account.coordinates.account_number[-4:]}",
                        "pix_options": [
                            {
                                "label": f"{key.kind.value} · ***",
                                "selection": "sha256:"
                                + hashlib.sha256(key.value.encode()).hexdigest(),
                            }
                            for key in account.pix_keys
                        ],
                    }
                )
        return tuple(result)


__all__ = ["PostgresPaymentBeneficiaryDirectory"]
