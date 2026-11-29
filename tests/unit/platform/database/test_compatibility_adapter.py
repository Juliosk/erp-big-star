"""Controlled compatibility reads; transport doubles never stand in for live DB validation."""

import asyncio
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine
from sqlalchemy.exc import IntegrityError, NoSuchModuleError

from erp.platform.database import Database
from erp.platform.database.compatibility import (
    CompatibilityDatabase,
    CompatibilityField,
    CompatibilityKind,
    CompatibilityTable,
)
from erp.platform.database.dialects import DatabaseConfigurationError
from erp.platform.database.errors import DatabaseErrorKind, DatabaseOperationError
from erp.platform.database.factory import ConnectionFactory
from erp.platform.database.normalization import DatabaseValueError
from tests.unit.platform.database.test_dialect_compatibility import configured, source


class ReadEngine:
    def __init__(self, company: UUID, *, changes: dict[str, Any] | None = None) -> None:
        self.statements: list[Any] = []
        self.closed = False
        self.row = {
            "company_id": str(company),
            "id": "row-1",
            "amount": Decimal("123.4567"),
            "due_on": date(2026, 11, 29),
            "occurred_at": datetime(2026, 11, 29, 22, tzinfo=UTC).replace(tzinfo=None),
            **(changes or {}),
        }
        self.failure: BaseException | None = None

    @contextmanager
    def connect(self) -> Iterator[Any]:
        def execute(statement: Any) -> Any:
            self.statements.append(statement)
            if self.failure is not None:
                raise self.failure
            return SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: [self.row]))

        yield SimpleNamespace(execute=execute)

    def dispose(self) -> None:
        self.closed = True


def test_tenant_bounded_read_normalizes_exact_values_and_immutable_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = uuid4()
    engine = ReadEngine(company)
    monkeypatch.setattr(
        ConnectionFactory, "compatibility_engine", lambda self: cast(Engine, engine)
    )
    adapter = CompatibilityDatabase(
        configured(compatibility_database_timezone="America/Sao_Paulo"), (source(),)
    )
    row = adapter.read(source(), company_id=company, limit=20, offset=3)[0]
    assert row["amount"] == Decimal("123.4567")
    assert row["due_on"] == date(2026, 11, 29)
    assert row["occurred_at"] == datetime(2026, 11, 30, 1, tzinfo=UTC)
    assert str(company) in engine.statements[0].compile().params.values()
    with pytest.raises(TypeError):
        cast(Any, row)["amount"] = Decimal(0)
    adapter.dispose()
    assert engine.closed


def test_async_reads_share_one_pool_without_blocking_or_duplicate_engine_creation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = uuid4()
    engine = ReadEngine(company)
    creations = []

    def create(self: ConnectionFactory) -> Engine:
        time.sleep(0.01)
        creations.append(1)
        return cast(Engine, engine)

    monkeypatch.setattr(ConnectionFactory, "compatibility_engine", create)
    adapter = CompatibilityDatabase(configured(), (source(),))

    async def run() -> None:
        rows = await asyncio.gather(
            *(adapter.read_async(source(), company_id=company) for _ in range(6))
        )
        assert len(rows) == 6

    asyncio.run(run())
    assert len(creations) == 1
    adapter.dispose()


@pytest.mark.parametrize(
    "changes",
    [
        {"amount": 0.1},
        {"amount": Decimal("1.12345")},
        {"due_on": datetime(2026, 11, 29, tzinfo=UTC)},
        {"occurred_at": "bad"},
        {"id": 123},
    ],
)
def test_incompatible_source_values_are_not_silently_coerced(
    monkeypatch: pytest.MonkeyPatch, changes: dict[str, Any]
) -> None:
    company = uuid4()
    engine = ReadEngine(company, changes=changes)
    monkeypatch.setattr(
        ConnectionFactory, "compatibility_engine", lambda self: cast(Engine, engine)
    )
    adapter = CompatibilityDatabase(configured(), (source(),))
    with pytest.raises(DatabaseValueError if "id" not in changes else DatabaseConfigurationError):
        adapter.read(source(), company_id=company)


def test_null_values_remain_null_and_database_errors_are_sanitized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = uuid4()
    engine = ReadEngine(company, changes={"amount": None, "due_on": None, "occurred_at": None})
    monkeypatch.setattr(
        ConnectionFactory, "compatibility_engine", lambda self: cast(Engine, engine)
    )
    adapter = CompatibilityDatabase(configured(), (source(),))
    assert adapter.read(source(), company_id=company)[0]["amount"] is None
    engine.failure = OSError("sensitive password and source data")
    with pytest.raises(DatabaseOperationError, match="DATABASE_UNAVAILABLE") as captured:
        adapter.read(source(), company_id=company)
    assert "sensitive" not in str(captured.value)


@pytest.mark.parametrize(("limit", "offset"), [(0, 0), (101, 0), (True, 0), (1, -1), (1, False)])
def test_unbounded_or_invalid_pages_fail_before_any_connection(limit: Any, offset: Any) -> None:
    adapter = CompatibilityDatabase(configured(), (source(),))
    with pytest.raises(DatabaseConfigurationError):
        adapter.read(source(), company_id=uuid4(), limit=limit, offset=offset)
    adapter.dispose()


def test_unregistered_objects_and_missing_tenant_keys_are_rejected() -> None:
    adapter = CompatibilityDatabase(configured(), (source(),))
    with pytest.raises(DatabaseConfigurationError):
        adapter.read(source(), company_id=UUID(int=0))
    changed = CompatibilityTable("OTHER", source().fields, "company_id", "id")
    with pytest.raises(DatabaseConfigurationError):
        adapter.read(changed, company_id=uuid4())
    for tables in (
        (),
        (source(), source()),
        (CompatibilityTable("X", (), "company_id", "id"),),
        (CompatibilityTable("X", source().fields, "missing", "id"),),
        (
            CompatibilityTable(
                "X",
                (CompatibilityField("company_id", CompatibilityKind.DECIMAL),),
                "company_id",
                "company_id",
            ),
        ),
    ):
        with pytest.raises(DatabaseConfigurationError):
            CompatibilityDatabase(configured(), tables)


def test_optional_driver_failure_is_explicit_and_contains_no_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing(*args: Any, **kwargs: Any) -> Engine:
        raise NoSuchModuleError("driver with a secret URL")

    monkeypatch.setattr("erp.platform.database.factory.create_engine", missing)
    with pytest.raises(DatabaseConfigurationError) as captured:
        ConnectionFactory(configured()).compatibility_engine()
    assert "optional" in str(captured.value)
    assert "secret" not in str(captured.value)


def test_mssql_session_initializes_language_dates_timeouts_without_credentials() -> None:
    statements: list[str] = []
    cursor = SimpleNamespace(execute=statements.append, close=lambda: statements.append("closed"))
    connection = SimpleNamespace(cursor=lambda: cursor)
    ConnectionFactory(configured())._initialize_compatibility_connection(connection, None)
    assert connection.timeout == 5
    assert "SET DATEFORMAT ymd" in statements[0]
    assert "SET LOCK_TIMEOUT 5000" in statements[0]
    assert statements[-1] == "closed"


def test_optional_firebird_session_uses_a_native_read_only_tpb() -> None:
    driver = pytest.importorskip("firebird.driver")
    connection = SimpleNamespace(main_transaction=SimpleNamespace())
    ConnectionFactory(configured("firebird"))._initialize_compatibility_connection(connection, None)
    expected = driver.tpb(
        driver.Isolation.READ_COMMITTED_RECORD_VERSION,
        lock_timeout=5,
        access_mode=driver.TraAccessMode.READ,
    )
    assert connection.default_tpb == expected
    assert connection.main_transaction.default_tpb == expected


def test_primary_session_translates_concurrency_without_retry_or_transaction_ownership() -> None:
    async def run() -> None:
        database = Database(configured())
        try:
            error = IntegrityError(None, None, cast(Exception, SimpleNamespace(sqlstate="40001")))
            with pytest.raises(DatabaseOperationError) as captured:
                async with database.session():
                    raise error
            assert captured.value.failure.kind is DatabaseErrorKind.SERIALIZATION
            assert captured.value.retryable
            constraint = IntegrityError(
                None, None, cast(Exception, SimpleNamespace(sqlstate="23514"))
            )
            with pytest.raises(IntegrityError) as unchanged:
                async with database.session():
                    raise constraint
            assert unchanged.value is constraint
        finally:
            await database.dispose()

    asyncio.run(run())


@pytest.mark.parametrize("tenant", [None, "invalid", str(uuid4())])
def test_foreign_or_missing_tenant_in_source_rows_is_rejected(
    monkeypatch: pytest.MonkeyPatch, tenant: str | None
) -> None:
    company = uuid4()
    engine = ReadEngine(company, changes={"company_id": tenant})
    monkeypatch.setattr(
        ConnectionFactory, "compatibility_engine", lambda self: cast(Engine, engine)
    )
    adapter = CompatibilityDatabase(configured(), (source(),))
    with pytest.raises(DatabaseValueError):
        adapter.read(source(), company_id=company)


@pytest.mark.parametrize(
    ("dialect", "module"), [("mssql", "pyodbc"), ("firebird", "sqlalchemy_firebird")]
)
def test_optional_real_driver_engines_are_constructed_without_connecting(
    dialect: str, module: str
) -> None:
    pytest.importorskip(module)
    engine = ConnectionFactory(configured(dialect)).compatibility_engine()
    try:
        assert engine.url.drivername.startswith(dialect + "+")
        assert engine.hide_parameters
    finally:
        engine.dispose()


@pytest.mark.parametrize("value", [1, 2**63 - 1, True, 1.0, "1", 2**63])
def test_integer_legacy_identifiers_are_exact_not_coerced(
    monkeypatch: pytest.MonkeyPatch, value: Any
) -> None:
    company = uuid4()
    engine = ReadEngine(company, changes={"id": value})
    monkeypatch.setattr(
        ConnectionFactory, "compatibility_engine", lambda self: cast(Engine, engine)
    )
    original = source()
    table = CompatibilityTable(
        original.name,
        tuple(
            CompatibilityField("id", CompatibilityKind.INTEGER) if field.name == "id" else field
            for field in original.fields
        ),
        original.company_column,
        original.key_column,
    )
    adapter = CompatibilityDatabase(configured(), (table,))
    if type(value) is int and value < 2**63:
        assert adapter.read(table, company_id=company)[0]["id"] == value
    else:
        with pytest.raises(DatabaseValueError):
            adapter.read(table, company_id=company)
