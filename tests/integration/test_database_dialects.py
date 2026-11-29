"""Primary PostgreSQL behavior stays authoritative after introducing compatibility adapters."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from erp.platform.config import get_settings
from erp.platform.database import Database
from erp.platform.database.errors import DatabaseErrorKind, classify_database_error

pytestmark = pytest.mark.integration


def test_primary_session_is_utc_and_preserves_exact_numeric_and_calendar_values() -> None:
    async def scenario() -> None:
        database = Database(get_settings())
        try:
            async with database.session() as session:
                assert await session.scalar(text("SHOW TIME ZONE")) == "UTC"
                value = await session.scalar(
                    text("SELECT CAST(:value AS NUMERIC(18,4))"),
                    {"value": Decimal("12345678901234.1234")},
                )
                assert value == Decimal("12345678901234.1234")
                stamp = await session.scalar(text("SELECT TIMESTAMPTZ '2026-11-29 22:00:00-03'"))
                assert stamp == datetime(2026, 11, 30, 1, tzinfo=UTC)
                assert (
                    await session.scalar(text("SELECT current_setting('application_name')"))
                    == "erp_bigstar"
                )
        finally:
            await database.dispose()

    asyncio.run(scenario())


def test_real_unique_and_version_conflicts_are_distinct_and_transaction_remains_caller_owned() -> (
    None
):
    async def scenario() -> None:
        database = Database(get_settings())
        try:
            async with database.session() as session, session.begin():
                await session.execute(
                    text(
                        "CREATE TEMPORARY TABLE dialect_probe (company_id UUID NOT NULL, id UUID NOT NULL, version INTEGER NOT NULL, amount NUMERIC(18,4) NOT NULL, PRIMARY KEY (company_id,id)) ON COMMIT DROP"
                    )
                )
                params = {"company": uuid4(), "id": uuid4()}
                await session.execute(
                    text("INSERT INTO dialect_probe VALUES (:company,:id,1,123.4567)"), params
                )
                async with session.begin_nested() as savepoint:
                    with pytest.raises(IntegrityError) as captured:
                        await session.execute(
                            text("INSERT INTO dialect_probe VALUES (:company,:id,1,123.4567)"),
                            params,
                        )
                    assert classify_database_error(captured.value).kind is DatabaseErrorKind.UNIQUE
                    await savepoint.rollback()
                result = await session.execute(
                    text(
                        "UPDATE dialect_probe SET version=version+1 WHERE company_id=:company AND id=:id AND version=2 RETURNING version"
                    ),
                    params,
                )
                assert result.scalar_one_or_none() is None
                assert (
                    await session.scalar(
                        text(
                            "SELECT version FROM dialect_probe WHERE company_id=:company AND id=:id"
                        ),
                        params,
                    )
                    == 1
                )
        finally:
            await database.dispose()

    asyncio.run(scenario())
