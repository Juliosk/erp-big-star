"""Payroll PostgreSQL adapters; transaction boundaries belong to the caller."""

from erp.modules.payroll.infrastructure.batch_repository import PayrollBatchRepository
from erp.modules.payroll.infrastructure.definition_repository import (
    RubricCatalogRepository,
    TaxRuleRepository,
)
from erp.modules.payroll.infrastructure.inbox_repository import PayrollInboxRepository
from erp.modules.payroll.infrastructure.pay_stub_repository import PayStubRepository
from erp.modules.payroll.infrastructure.variable_repository import VariableEventRepository

__all__ = [
    "PayStubRepository",
    "PayrollBatchRepository",
    "PayrollInboxRepository",
    "RubricCatalogRepository",
    "TaxRuleRepository",
    "VariableEventRepository",
]
