"""Server-owned database selection; business modules never select a backend."""

from enum import StrEnum


class DatabaseDialect(StrEnum):
    POSTGRESQL = "postgresql"
    MSSQL = "mssql"
    FIREBIRD = "firebird"


__all__ = ["DatabaseDialect"]
