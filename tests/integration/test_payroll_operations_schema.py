"""0066 reversal and full live schema alignment in an empty, owned database."""

import asyncio
import re
from importlib import import_module

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, inspect

from erp.platform.config import get_settings
from erp.platform.database import Base, Database

pytestmark = pytest.mark.integration


def test_payroll_0066_reverse_and_full_metadata_alignment() -> None:
    if not re.fullmatch(r"erp_payroll_232_[a-f0-9]{32}", get_settings().postgres_db):
        pytest.skip(
            "Use scripts/check_payroll_operations.py; operator databases are never downgraded."
        )
    import_module("erp.apps.api.app")
    config = Config("alembic.ini")

    async def verify(revision: str) -> None:
        database = Database(get_settings())
        try:
            async with database.engine.connect() as connection:

                def check(sync: Connection) -> None:
                    assert MigrationContext.configure(sync).get_current_heads() == (revision,)
                    tables = inspect(sync).get_table_names(schema="payroll")
                    assert ("payment_handoff" in tables) == (revision == "0066")
                    if revision == "0066":
                        context = MigrationContext.configure(
                            sync,
                            opts={
                                "include_schemas": True,
                                "compare_type": True,
                                "compare_server_default": True,
                                "include_object": lambda obj, name, type_, reflected, compare_to: (
                                    getattr(
                                        obj,
                                        "schema",
                                        getattr(getattr(obj, "table", None), "schema", None),
                                    )
                                    != "configuration"
                                    and not getattr(
                                        obj,
                                        "name",
                                        getattr(getattr(obj, "table", None), "name", ""),
                                    ).startswith("esocial_")
                                ),
                            },
                        )
                        assert compare_metadata(context, Base.metadata) == []

                await connection.run_sync(check)
        finally:
            await database.dispose()

    try:
        command.downgrade(config, "0066")
        asyncio.run(verify("0066"))
        command.downgrade(config, "0065")
        asyncio.run(verify("0065"))
        command.upgrade(config, "0066")
        asyncio.run(verify("0066"))
    finally:
        head = ScriptDirectory.from_config(config).get_current_head()
        assert head is not None
        command.upgrade(config, head)
