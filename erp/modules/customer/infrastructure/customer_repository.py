"""Tenant-bound M14 persistence; transactions and authorization belong to the caller."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.customer.domain import (
    Customer,
    CustomerStatus,
    CustomerTaxId,
    CustomerType,
    TaxIdKind,
)
from erp.modules.customer.infrastructure.customer_model import CustomerModel
from erp.platform.concurrency import OptimisticLockError
from erp.platform.database.errors import constraint_sqlstate
from erp.platform.errors import ApplicationError


def _customer(model: CustomerModel) -> Customer:
    return Customer(
        id=model.id,
        company_id=model.company_id,
        customer_type=CustomerType(model.customer_type),
        tax_id=CustomerTaxId(TaxIdKind(model.identity_type), model.identity_value),
        legal_name=model.legal_name,
        trade_name=model.trade_name,
        status=CustomerStatus(model.status),
        version=model.version,
    )


class CustomerRepository:
    """One previously authorized company per instance, with no unscoped operations."""

    def __init__(self, session: AsyncSession, *, company_id: UUID) -> None:
        if not isinstance(company_id, UUID):
            raise ValueError("An explicit company UUID is required.")
        self._session = session
        self._company_id = company_id

    async def add(self, customer: Customer, *, actor_id: UUID) -> None:
        """Flush a new active customer; never commit or publish an event."""
        self._validate_write(customer, actor_id)
        if customer.version != 1 or customer.status is not CustomerStatus.ACTIVE:
            raise ValueError("A new customer must start active at version one.")
        self._session.add(
            CustomerModel(
                id=customer.id,
                company_id=self._company_id,
                customer_type=customer.customer_type,
                identity_type=customer.tax_id.kind,
                identity_value=customer.tax_id.value,
                legal_name=customer.legal_name,
                trade_name=customer.trade_name,
                status=customer.status,
                version=1,
                created_by=actor_id,
                updated_by=actor_id,
            )
        )
        try:
            await self._session.flush()
        except IntegrityError as error:
            if constraint_sqlstate(error) == "23505":
                raise ApplicationError(
                    code="CUSTOMER_DUPLICATE_EXACT_MATCH",
                    message="A customer with this CPF/CNPJ already exists for the selected company.",
                    status_code=409,
                ) from error
            raise

    async def get(self, customer_id: UUID) -> Customer | None:
        """Return no data for missing customers or another company's customer."""
        result = await self._session.scalars(
            select(CustomerModel)
            .where(
                CustomerModel.company_id == self._company_id,
                CustomerModel.id == customer_id,
            )
            .execution_options(populate_existing=True)
        )
        model = result.one_or_none()
        return None if model is None else _customer(model)

    async def list(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        status: CustomerStatus | None = None,
        customer_type: CustomerType | None = None,
    ) -> tuple[Customer, ...]:
        """Bounded, deterministic company directory; no cross-company consolidation."""
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit must be an integer between 1 and 100.")
        if type(offset) is not int or offset < 0:
            raise ValueError("offset must be a non-negative integer.")
        if status is not None and not isinstance(status, CustomerStatus):
            raise ValueError("status must be an official M14 status.")
        if customer_type is not None and not isinstance(customer_type, CustomerType):
            raise ValueError("customer_type must be an official M14 type.")
        statement = select(CustomerModel).where(CustomerModel.company_id == self._company_id)
        if status is not None:
            statement = statement.where(CustomerModel.status == status)
        if customer_type is not None:
            statement = statement.where(CustomerModel.customer_type == customer_type)
        result = await self._session.scalars(
            statement.order_by(CustomerModel.legal_name, CustomerModel.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return tuple(_customer(model) for model in result)

    async def save(
        self, customer: Customer, *, actor_id: UUID, expected_version: int | None = None
    ) -> Customer:
        """Compare and increment in one SQL statement, including the tenant predicate."""
        self._validate_write(customer, actor_id)
        compare_version = customer.version - 1 if expected_version is None else expected_version
        if compare_version < 1:
            raise ValueError("save requires a changed aggregate version.")
        result = await self._session.scalars(
            update(CustomerModel)
            .where(
                CustomerModel.company_id == self._company_id,
                CustomerModel.id == customer.id,
                CustomerModel.version == compare_version,
                CustomerModel.customer_type == customer.customer_type,
                CustomerModel.identity_type == customer.tax_id.kind,
                CustomerModel.identity_value == customer.tax_id.value,
            )
            .values(
                legal_name=customer.legal_name,
                trade_name=customer.trade_name,
                status=customer.status,
                version=customer.version,
                updated_by=actor_id,
                updated_at=datetime.now(UTC),
            )
            .returning(CustomerModel)
            .execution_options(synchronize_session=False, populate_existing=True)
        )
        model = result.one_or_none()
        if model is None:
            raise OptimisticLockError(expected_version=compare_version)
        return _customer(model)

    def _validate_write(self, customer: Customer, actor_id: UUID) -> None:
        if customer.company_id != self._company_id:
            raise ApplicationError(
                code="SCOPE_FORBIDDEN",
                message="The customer is outside the selected company.",
                status_code=403,
            )
        if not isinstance(actor_id, UUID):
            raise ValueError("An explicit actor UUID is required.")


__all__ = ["CustomerRepository", "_customer"]
