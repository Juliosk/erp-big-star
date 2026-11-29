"""Bounded tenant-scoped reads from explicitly mapped compatibility sources.

No ORM metadata, generic SQL endpoint, schema creation or external writes are exposed.
Synchronous ODBC/Firebird work can be invoked with read_async without blocking FastAPI.
"""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from threading import Lock
from types import MappingProxyType
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import (
    BigInteger,
    Column,
    Date,
    DateTime,
    Engine,
    MetaData,
    Numeric,
    String,
    Table,
    select,
)
from sqlalchemy.exc import DBAPIError
from sqlalchemy.types import TypeEngine

from erp.platform.config import Settings
from erp.platform.database.dialects import DatabaseConfigurationError, DialectProfile, profile
from erp.platform.database.errors import translate_database_error
from erp.platform.database.factory import ConnectionFactory
from erp.platform.database.normalization import (
    DatabaseValueError,
    calendar_date,
    exact_decimal,
    utc_datetime,
)

type CompatibilityScalar = str | int | Decimal | date | datetime | None


class CompatibilityKind(StrEnum):
    TEXT = "text"
    INTEGER = "integer"
    DECIMAL = "decimal"
    DATE = "date"
    TIMESTAMP = "timestamp"


@dataclass(frozen=True, slots=True)
class CompatibilityField:
    name: str
    kind: CompatibilityKind
    scale: int = 2

    def __post_init__(self) -> None:
        if (
            not isinstance(self.kind, CompatibilityKind)
            or type(self.scale) is not int
            or not 0 <= self.scale <= 9
        ):
            raise DatabaseConfigurationError("Invalid compatibility field definition.")


@dataclass(frozen=True, slots=True)
class CompatibilityTable:
    name: str
    fields: tuple[CompatibilityField, ...]
    company_column: str
    key_column: str
    schema: str | None = None

    def mapped(self, dialect: DialectProfile) -> Table:
        dialect.table_name(self.schema, self.name)
        if not isinstance(self.fields, tuple) or not self.fields or len(self.fields) > 100:
            raise DatabaseConfigurationError("A bounded explicit column mapping is required.")
        if any(not isinstance(field, CompatibilityField) for field in self.fields):
            raise DatabaseConfigurationError("Typed compatibility fields are required.")
        names = [field.name for field in self.fields]
        if len(set(names)) != len(names) or not {self.key_column, self.company_column} <= set(
            names
        ):
            raise DatabaseConfigurationError(
                "Unique fields, tenant column and ordering key are required."
            )
        columns: list[Column[Any]] = []
        for field in self.fields:
            dialect.table_name(None, field.name)
            column_types: dict[CompatibilityKind, TypeEngine[Any]] = {
                CompatibilityKind.TEXT: String(1000),
                CompatibilityKind.INTEGER: BigInteger(),
                CompatibilityKind.DECIMAL: Numeric(18, field.scale, asdecimal=True),
                CompatibilityKind.DATE: Date(),
                CompatibilityKind.TIMESTAMP: DateTime(timezone=True),
            }
            column_type = column_types[field.kind]
            if field.name == self.company_column and field.kind is not CompatibilityKind.TEXT:
                raise DatabaseConfigurationError(
                    "Compatibility tenant identity must be an explicit ERP UUID text mapping."
                )
            columns.append(Column(field.name, column_type))
        return Table(self.name, MetaData(), *columns, schema=self.schema)


class CompatibilityDatabase:
    def __init__(self, settings: Settings, tables: tuple[CompatibilityTable, ...]) -> None:
        self._factory = ConnectionFactory(settings)
        self._factory.compatibility_url()  # Fail closed before importing optional drivers.
        self.profile = profile(settings.compatibility_database_dialect)
        if not tables or len({(t.schema, t.name) for t in tables}) != len(tables):
            raise DatabaseConfigurationError(
                "An explicit, unique compatibility table allowlist is required."
            )
        self._tables = {(t.schema, t.name): (t, t.mapped(self.profile)) for t in tables}
        assert settings.compatibility_database_timezone is not None  # Validated by the factory.
        self._timezone = ZoneInfo(settings.compatibility_database_timezone)
        self._engine: Engine | None = None
        self._engine_lock = Lock()

    def read(
        self, table: CompatibilityTable, *, company_id: UUID, limit: int = 100, offset: int = 0
    ) -> tuple[Mapping[str, CompatibilityScalar], ...]:
        if not isinstance(company_id, UUID) or company_id.int == 0:
            raise DatabaseConfigurationError("A nonzero company identity is required.")
        if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or offset < 0:
            raise DatabaseConfigurationError("Invalid bounded compatibility page.")
        registered = self._tables.get((table.schema, table.name))
        if registered is None or registered[0] != table:
            raise DatabaseConfigurationError(
                "The source table mapping is not registered on this server."
            )
        mapping = registered[1]
        statement = (
            select(mapping)
            .where(mapping.c[table.company_column] == str(company_id))
            .order_by(mapping.c[table.key_column])
            .limit(limit)
            .offset(offset)
        )
        # Create once before concurrent reads; engine pools are thread safe.
        engine = self._connection_engine()
        try:
            with engine.connect() as connection:
                rows = connection.execute(statement).mappings().all()
                result = []
                for row in rows:
                    normalized = {}
                    for field in table.fields:
                        value = row[field.name]
                        if value is not None:
                            if field.kind is CompatibilityKind.DECIMAL:
                                value = exact_decimal(value, scale=field.scale)
                            elif field.kind is CompatibilityKind.DATE:
                                value = calendar_date(value)
                            elif field.kind is CompatibilityKind.TIMESTAMP:
                                value = utc_datetime(value, source_timezone=self._timezone)
                            elif field.kind is CompatibilityKind.INTEGER:
                                if type(value) is not int or not -(2**63) <= value < 2**63:
                                    raise DatabaseValueError(
                                        "Invalid exact 64-bit integer in compatibility source."
                                    )
                            elif not isinstance(value, str):
                                raise DatabaseConfigurationError(
                                    "A text compatibility field returned an incompatible type."
                                )
                        normalized[field.name] = value
                    try:
                        returned_company = UUID(str(normalized[table.company_column]))
                    except ValueError:
                        raise DatabaseValueError(
                            "The source did not return a valid mapped tenant identity."
                        ) from None
                    if returned_company != company_id:
                        raise DatabaseValueError(
                            "The source returned a row outside the requested tenant."
                        )
                    normalized[table.company_column] = str(returned_company)
                    result.append(MappingProxyType(normalized))
                return tuple(result)
        except (DBAPIError, OSError) as error:
            raise translate_database_error(error) from None

    def _connection_engine(self) -> Engine:
        """Infrastructure composition only; never expose an engine to domain/API code."""
        with self._engine_lock:
            if self._engine is None:
                self._engine = self._factory.compatibility_engine()
            return self._engine

    async def read_async(
        self, table: CompatibilityTable, *, company_id: UUID, limit: int = 100, offset: int = 0
    ) -> tuple[Mapping[str, CompatibilityScalar], ...]:
        return await asyncio.to_thread(
            self.read, table, company_id=company_id, limit=limit, offset=offset
        )

    def dispose(self) -> None:
        if self._engine is not None:
            self._engine.dispose()


__all__ = ["CompatibilityDatabase", "CompatibilityField", "CompatibilityKind", "CompatibilityTable"]
