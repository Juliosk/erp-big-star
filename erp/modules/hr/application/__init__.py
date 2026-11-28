"""Application boundaries for M20."""

from erp.modules.hr.application.ports import HrCommandMetadata, HrUnitOfWork
from erp.modules.hr.application.service import HrApplicationService

__all__ = ["HrApplicationService", "HrCommandMetadata", "HrUnitOfWork"]
