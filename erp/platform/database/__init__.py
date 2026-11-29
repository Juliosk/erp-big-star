"""PostgreSQL primary and controlled external database compatibility infrastructure."""

from erp.platform.config.database import DatabaseDialect
from erp.platform.database.base import Base
from erp.platform.database.compatibility import CompatibilityDatabase
from erp.platform.database.contracts import DatabaseHealthProbe, ManagedDatabase
from erp.platform.database.database import Database, DatabaseUnavailableError
from erp.platform.database.dialects import DatabaseConfigurationError
from erp.platform.database.factory import ConnectionFactory

__all__ = [
    "Base",
    "CompatibilityDatabase",
    "ConnectionFactory",
    "Database",
    "DatabaseConfigurationError",
    "DatabaseDialect",
    "DatabaseHealthProbe",
    "DatabaseUnavailableError",
    "ManagedDatabase",
]
