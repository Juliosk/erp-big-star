"""Reversible migration 0062 and HR schema/ORM parity on PostgreSQL."""

import asyncio
from importlib import import_module
from typing import Any

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import Connection, inspect

from erp.modules.hr.infrastructure import models  # register HR metadata
from erp.platform.config import get_settings
from erp.platform.database import Base, Database

pytestmark = pytest.mark.integration


def test_migration_0062_is_reversible_and_hr_matches_orm() -> None:
    import_module("erp.apps.api.app")
    configuration = Config("alembic.ini")

    async def verify(expected: str) -> None:
        database = Database(get_settings())
        try:
            async with database.engine.connect() as connection:

                def compare(sync: Connection) -> None:
                    inspector = inspect(sync)
                    context = MigrationContext.configure(sync)
                    assert context.get_current_heads() == (expected,)
                    if expected == "0061":
                        assert "hr" not in inspector.get_schema_names()
                        return
                    assert set(inspector.get_table_names(schema="hr")) == {
                        "employee",
                        "work_schedule",
                        "raw_clock_punch",
                        "monthly_timesheet",
                    }
                    for table in ("work_schedule", "raw_clock_punch", "monthly_timesheet"):
                        assert any(
                            fk["constrained_columns"] == ["company_id", "employee_id"]
                            for fk in inspector.get_foreign_keys(table, schema="hr")
                        )
                    assert inspector.get_pk_constraint("raw_clock_punch", schema="hr")[
                        "constrained_columns"
                    ] == ["company_id", "rep_serial", "nsr"]
                    assert models.EmployeeModel.metadata is Base.metadata

                    def only_hr(
                        obj: Any, name: str | None, kind: str, reflected: bool, compare_to: Any
                    ) -> bool:
                        return kind != "table" or obj.schema == "hr"

                    context = MigrationContext.configure(
                        sync,
                        opts={
                            "include_schemas": True,
                            "include_object": only_hr,
                            "compare_type": True,
                            "compare_server_default": True,
                        },
                    )
                    assert compare_metadata(context, Base.metadata) == []

                await connection.run_sync(compare)
        finally:
            await database.dispose()

    try:
        command.downgrade(configuration, "0061")
        asyncio.run(verify("0061"))
        command.upgrade(configuration, "0062")
        asyncio.run(verify("0062"))
    finally:
        command.upgrade(configuration, "head")
