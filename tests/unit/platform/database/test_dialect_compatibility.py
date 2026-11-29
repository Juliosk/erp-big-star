"""Server dialect selection, genuine SQL compilers and lossless scalar boundaries."""

import asyncio
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal, localcontext
from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.dialects import registry
from sqlalchemy.dialects.mssql.base import MSDialect
from sqlalchemy.dialects.postgresql.base import PGDialect
from sqlalchemy.engine.interfaces import Dialect
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from erp.platform.config import Settings
from erp.platform.config.database import DatabaseDialect
from erp.platform.database import Database
from erp.platform.database.compatibility import (
    CompatibilityField,
    CompatibilityKind,
    CompatibilityTable,
)
from erp.platform.database.dialects import DatabaseConfigurationError, profile
from erp.platform.database.errors import (
    DatabaseErrorKind,
    classify_database_error,
    constraint_sqlstate,
    translate_database_error,
)
from erp.platform.database.factory import ConnectionFactory
from erp.platform.database.normalization import (
    DatabaseValueError,
    calendar_date,
    exact_decimal,
    utc_datetime,
)


def configured(dialect: str = "mssql", **overrides: Any) -> Settings:
    return Settings.model_validate(
        {
            "environment": "test",
            "database_dialect": "postgresql",
            "compatibility_database_enabled": True,
            "compatibility_database_dialect": dialect,
            "compatibility_database_host": "legacy.internal",
            "compatibility_database_name": "ERP",
            "compatibility_database_user": "reader",
            "compatibility_database_timezone": "UTC",
            "compatibility_database_password": "synthetic@:/password",
            **overrides,
        }
    )


def source() -> CompatibilityTable:
    return CompatibilityTable(
        "ERP_SOURCE",
        (
            CompatibilityField("company_id", CompatibilityKind.TEXT),
            CompatibilityField("id", CompatibilityKind.TEXT),
            CompatibilityField("amount", CompatibilityKind.DECIMAL, 4),
            CompatibilityField("due_on", CompatibilityKind.DATE),
            CompatibilityField("occurred_at", CompatibilityKind.TIMESTAMP),
        ),
        "company_id",
        "id",
    )


@pytest.mark.parametrize("dialect", ["postgresql", "mssql", "firebird"])
def test_configured_dialect_profiles_preserve_capability_boundaries(dialect: str) -> None:
    p = profile(dialect)
    assert p.primary == (dialect == "postgresql")
    assert p.native_schemas == (dialect != "firebird")
    assert p.native_jsonb == (dialect == "postgresql")
    assert p.table_name(None, "ERP_SOURCE") == (None, "ERP_SOURCE")


@pytest.mark.parametrize("dialect", ["sqlite", "postgres", "sqlserver", None])
def test_unknown_dialects_are_not_silently_replaced(dialect: Any) -> None:
    with pytest.raises(DatabaseConfigurationError):
        profile(dialect)
    with pytest.raises(ValidationError):
        configured(database_dialect=dialect)


@pytest.mark.parametrize("dialect", ["mssql", "firebird"])
def test_compatibility_does_not_redirect_primary_or_migration_urls(dialect: str) -> None:
    s = configured(dialect)
    factory = ConnectionFactory(s)
    assert factory.primary_url().drivername == "postgresql+asyncpg"
    url = factory.compatibility_url()
    assert url.drivername == profile(dialect).driver
    assert url.password == "synthetic@:/password"
    assert "synthetic" not in url.render_as_string(hide_password=True)
    assert url.port == (1433 if dialect == "mssql" else 3050)
    with pytest.raises(DatabaseConfigurationError):
        Database(s.model_copy(update={"database_dialect": DatabaseDialect(dialect)}))


def test_primary_and_unpooled_migration_engines_use_the_same_async_driver() -> None:
    async def check() -> None:
        for pooled in (True, False):
            engine = ConnectionFactory(configured()).primary_engine(pooled=pooled)
            assert engine.url.drivername == "postgresql+asyncpg"
            await engine.dispose()

    asyncio.run(check())


@pytest.mark.parametrize(
    "changes",
    [
        {"compatibility_database_enabled": False},
        {"compatibility_database_dialect": "postgresql"},
        {"compatibility_database_host": ""},
        {"compatibility_database_user": ""},
        {"compatibility_database_name": ""},
        {"compatibility_database_password": ""},
        {"compatibility_database_host": "server;extra"},
        {"compatibility_database_timezone": "not/a/zone"},
        {"compatibility_database_timezone": None},
    ],
)
def test_incomplete_or_uncontrolled_configuration_fails_closed(changes: dict[str, Any]) -> None:
    with pytest.raises(DatabaseConfigurationError):
        ConnectionFactory(configured(**changes)).compatibility_url()


def test_mssql_tls_and_firebird_native_client_remain_explicit() -> None:
    sql = ConnectionFactory(configured(compatibility_database_port=1444)).compatibility_url()
    assert sql.port == 1444
    assert sql.query["Encrypt"] == "yes"
    assert sql.query["TrustServerCertificate"] == "no"
    assert sql.query["ApplicationIntent"] == "ReadOnly"
    fb = ConnectionFactory(
        configured(
            "firebird",
            compatibility_database_name="C:/data/ERP.fdb",
            compatibility_firebird_client_library="C:/Firebird/fbclient.dll",
        )
    ).compatibility_url()
    assert fb.database == "C:/data/ERP.fdb"
    assert fb.query["fb_client_library"] == "C:/Firebird/fbclient.dll"
    assert fb.query["charset"] == "UTF8"


@pytest.mark.parametrize("name", ["", "x; DROP TABLE x", "a.b", "a b", "á", "x" * 129])
def test_identifiers_never_turn_into_sql_fragments(name: str) -> None:
    with pytest.raises(DatabaseConfigurationError):
        profile("mssql").table_name(None, name)


def test_firebird_never_discards_logical_schema_or_conflates_same_table_names() -> None:
    with pytest.raises(DatabaseConfigurationError):
        profile("firebird").table_name("sales", "customer")
    with pytest.raises(DatabaseConfigurationError):
        profile("firebird").table_name(None, "x" * 32)
    assert profile("mssql").table_name("sales", "customer") == ("sales", "customer")


def test_real_postgres_and_mssql_select_compilers_keep_tenant_filter_and_ordering() -> None:
    table = source().mapped(profile("mssql"))
    company = uuid4()
    statement = (
        select(table)
        .where(table.c.company_id == str(company))
        .order_by(table.c.id)
        .limit(25)
        .offset(5)
    )
    dialects = (cast(Callable[[], Dialect], PGDialect)(), cast(Callable[[], Dialect], MSDialect)())
    for dialect in dialects:
        compiled = statement.compile(dialect=dialect)
        assert str(company) in compiled.params.values()
        assert "WHERE" in str(compiled)
        assert "company_id" in str(compiled)
        assert "ORDER BY" in str(compiled)
    assert "ROW_NUMBER" in str(statement.compile(dialect=dialects[1]))


def test_actual_optional_firebird_dialect_compiles_flat_bounded_query() -> None:
    pytest.importorskip("sqlalchemy_firebird")
    dialect = registry.load("firebird.firebird")()
    table = source().mapped(profile("firebird"))
    compiled = (
        select(table)
        .where(table.c.company_id == str(uuid4()))
        .order_by(table.c.id)
        .limit(10)
        .offset(2)
        .compile(dialect=dialect)
    )
    assert "ERP_SOURCE" in str(compiled)
    assert "company_id" in str(compiled)
    assert "ROWS" in str(compiled)
    assert not dialect.supports_schemas


@pytest.mark.parametrize("value", [Decimal("1.2300"), "1.23", 1])
def test_decimal_normalization_is_exact_and_ignores_ambient_precision(value: Any) -> None:
    with localcontext() as context:
        context.prec = 2
        assert exact_decimal(value) == Decimal(str(value))
        assert exact_decimal("1234567890123456.12") == Decimal("1234567890123456.12")


@pytest.mark.parametrize(
    "value",
    [1.1, True, None, "not-money", "NaN", "Infinity", "1.001", "1e1000000", "10000000000000000"],
)
def test_decimal_values_are_never_rounded_or_guessed(value: Any) -> None:
    with pytest.raises(DatabaseValueError):
        exact_decimal(value)


@pytest.mark.parametrize(("precision", "scale"), [(0, 2), (39, 2), (18, -1), (2, 3), (True, 1)])
def test_invalid_numeric_definitions_are_rejected(precision: Any, scale: int) -> None:
    with pytest.raises(DatabaseValueError):
        exact_decimal("0", precision=precision, scale=scale)


def test_dates_and_timestamps_preserve_calendar_and_instant_separately() -> None:
    day = date(2026, 11, 29)
    assert calendar_date(day) == day
    aware = datetime(2026, 11, 29, 22, tzinfo=timezone(timedelta(hours=-3)))
    assert utc_datetime(aware) == datetime(2026, 11, 30, 1, tzinfo=UTC)
    assert utc_datetime(
        datetime(2026, 11, 29, 22, tzinfo=UTC).replace(tzinfo=None),
        source_timezone=ZoneInfo("America/Sao_Paulo"),
    ) == utc_datetime(aware)
    for value in (aware, "2026-11-29", None):
        with pytest.raises(DatabaseValueError):
            calendar_date(value)
    for bad_timestamp in (day, None, datetime(2026, 11, 29, 22, tzinfo=UTC).replace(tzinfo=None)):
        with pytest.raises(DatabaseValueError):
            utc_datetime(bad_timestamp)


@pytest.mark.parametrize(
    "value",
    [
        datetime(2026, 3, 8, 2, 30, tzinfo=UTC).replace(tzinfo=None),
        datetime(2026, 11, 1, 1, 30, tzinfo=UTC).replace(tzinfo=None),
    ],
)
def test_nonexistent_and_ambiguous_legacy_timestamps_are_blocked(value: datetime) -> None:
    with pytest.raises(DatabaseValueError):
        utc_datetime(value, source_timezone=ZoneInfo("America/New_York"))


@pytest.mark.parametrize(
    ("original", "state", "kind"),
    [
        (SimpleNamespace(sqlstate="23505"), "23505", DatabaseErrorKind.UNIQUE),
        (SimpleNamespace(pgcode="23503"), "23503", DatabaseErrorKind.FOREIGN_KEY),
        (
            SimpleNamespace(args=("23000", "[SQL Server] duplicate value (2627) (SQLExecDirectW)")),
            "23505",
            DatabaseErrorKind.UNIQUE,
        ),
        (SimpleNamespace(number=2601), "23505", DatabaseErrorKind.UNIQUE),
        (
            SimpleNamespace(args=("40001", "[SQL Server] deadlock victim (1205)")),
            "40P01",
            DatabaseErrorKind.DEADLOCK,
        ),
        (SimpleNamespace(number=3960), "40001", DatabaseErrorKind.SERIALIZATION),
        (SimpleNamespace(number=1222), "55P03", DatabaseErrorKind.LOCK_TIMEOUT),
        (SimpleNamespace(number=547), "23000", DatabaseErrorKind.INTEGRITY),
        (SimpleNamespace(number=515), "23502", DatabaseErrorKind.NOT_NULL),
        (SimpleNamespace(gds_codes=(335544569, 335544665)), "23505", DatabaseErrorKind.UNIQUE),
        (SimpleNamespace(gdscode=335544349), "23505", DatabaseErrorKind.UNIQUE),
        (
            SimpleNamespace(gds_codes=[335544336, 335544451]),
            "40001",
            DatabaseErrorKind.SERIALIZATION,
        ),
        (SimpleNamespace(gdscode=335544466), "23503", DatabaseErrorKind.FOREIGN_KEY),
        (SimpleNamespace(gdscode=335544558), "23514", DatabaseErrorKind.CHECK),
        (SimpleNamespace(gdscode=335544347), "23502", DatabaseErrorKind.NOT_NULL),
        (SimpleNamespace(gdscode=335544336), "40P01", DatabaseErrorKind.DEADLOCK),
        (
            SimpleNamespace(args=(-913, "lock timeout", 335544510)),
            "55P03",
            DatabaseErrorKind.LOCK_TIMEOUT,
        ),
        (SimpleNamespace(gdscode=335544345), "55P03", DatabaseErrorKind.LOCK_TIMEOUT),
    ],
)
def test_vendor_codes_translate_without_inspecting_business_values(
    original: Any, state: str, kind: DatabaseErrorKind
) -> None:
    error = IntegrityError("SQL containing a sensitive value", {}, cast(Exception, original))
    assert constraint_sqlstate(error) == state
    failure = classify_database_error(error)
    assert failure.kind is kind
    assert "sensitive" not in str(translate_database_error(error))


def test_error_translation_does_not_confuse_constraint_classes_or_embedded_numbers() -> None:
    original = SimpleNamespace(sqlstate="23514", args=("CHECK value '(2627)'",))
    assert constraint_sqlstate(IntegrityError(None, None, cast(Exception, original))) == "23514"
    original = SimpleNamespace(args=("23000", "FK failed on value (2627); native constraint (547)"))
    assert constraint_sqlstate(IntegrityError(None, None, cast(Exception, original))) == "23000"
    assert classify_database_error(StaleDataError()).kind is DatabaseErrorKind.VERSION
    assert classify_database_error(OSError()).retryable
    disconnected = DBAPIError(None, None, Exception(), connection_invalidated=True)
    assert classify_database_error(disconnected).kind is DatabaseErrorKind.UNAVAILABLE
    assert classify_database_error(ValueError()).kind is DatabaseErrorKind.UNKNOWN
    assert classify_database_error(
        IntegrityError(None, None, cast(Exception, SimpleNamespace(sqlstate="08001")))
    ).retryable
