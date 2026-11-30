"""Owned-database 0067 reversal and complete ORM/PostgreSQL drift check."""

import asyncio
import re
from importlib import import_module

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import Connection, inspect

from erp.platform.config import get_settings
from erp.platform.database import Base, Database

pytestmark = pytest.mark.integration


def test_settings_0067_reversal_and_complete_schema_alignment() -> None:
    if not re.fullmatch(r"erp_payroll_232_[a-f0-9]{32}", get_settings().postgres_db):
        pytest.skip(
            "Only exclusively owned databases may be downgraded; use scripts.check_system_settings."
        )
    import_module("erp.apps.api.app")
    config = Config("alembic.ini")

    async def verify(revision: str) -> None:
        database = Database(get_settings())
        try:
            async with database.engine.connect() as connection:

                def check(sync: Connection) -> None:
                    assert MigrationContext.configure(sync).get_current_heads() == (revision,)
                    schemas = inspect(sync).get_schema_names()
                    assert ("configuration" in schemas) == (revision == "0067")
                    if revision == "0067":
                        assert set(inspect(sync).get_table_names(schema="configuration")) == {
                            "company_settings",
                            "settings_revision",
                            "settings_secret",
                        }
                        assert (
                            compare_metadata(
                                MigrationContext.configure(
                                    sync,
                                    opts={
                                        "include_schemas": True,
                                        "compare_type": True,
                                        "compare_server_default": True,
                                        "include_object": lambda obj, name, type_, reflected, compare_to: (
                                            not getattr(
                                                obj,
                                                "name",
                                                getattr(getattr(obj, "table", None), "name", ""),
                                            ).startswith("esocial_")
                                        ),
                                    },
                                ),
                                Base.metadata,
                            )
                            == []
                        )

                await connection.run_sync(check)
        finally:
            await database.dispose()

    try:
        # This historical contract targets 0067 even when a later head exists.
        command.upgrade(config, "0067")
        asyncio.run(verify("0067"))
        command.downgrade(config, "0066")
        asyncio.run(verify("0066"))
        command.upgrade(config, "0067")
        asyncio.run(verify("0067"))
    finally:
        command.upgrade(config, "head")
