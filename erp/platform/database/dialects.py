"""Capabilities and physical names of infrastructure-owned database adapters."""

import re
from dataclasses import dataclass
from types import MappingProxyType

from erp.platform.config.database import DatabaseDialect


class DatabaseConfigurationError(ValueError):
    """Safe configuration failure; never carries a URL or credentials."""


@dataclass(frozen=True, slots=True)
class DialectProfile:
    name: DatabaseDialect
    primary: bool
    native_schemas: bool
    native_jsonb: bool
    native_timezone: bool
    max_identifier_length: int
    driver: str

    def table_name(self, schema: str | None, table: str) -> tuple[str | None, str]:
        if not isinstance(table, str) or not table:
            raise DatabaseConfigurationError("A physical table name is required.")
        for identifier in (schema, table):
            if identifier is not None and (
                not isinstance(identifier, str)
                or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", identifier)
                or len(identifier) > self.max_identifier_length
            ):
                raise DatabaseConfigurationError("Invalid physical database identifier.")
        if not self.native_schemas and schema is not None:
            raise DatabaseConfigurationError(
                "Firebird requires an explicit unqualified physical table mapping; schemas cannot be discarded."
            )
        return schema, table


PROFILES = MappingProxyType(
    {
        DatabaseDialect.POSTGRESQL: DialectProfile(
            DatabaseDialect.POSTGRESQL, True, True, True, True, 63, "postgresql+asyncpg"
        ),
        DatabaseDialect.MSSQL: DialectProfile(
            DatabaseDialect.MSSQL, False, True, False, True, 128, "mssql+pyodbc"
        ),
        DatabaseDialect.FIREBIRD: DialectProfile(
            DatabaseDialect.FIREBIRD, False, False, False, False, 31, "firebird+firebird"
        ),
    }
)


def profile(dialect: DatabaseDialect | str) -> DialectProfile:
    try:
        return PROFILES[DatabaseDialect(dialect)]
    except ValueError:
        raise DatabaseConfigurationError("Unsupported database dialect.") from None


__all__ = ["DatabaseConfigurationError", "DialectProfile", "profile"]
