"""0068 reversal and full current metadata comparison only in owned test databases."""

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


def test_esocial_0068_reversal_and_complete_orm_alignment() -> None:
    if not re.fullmatch(r"erp_payroll_232_[a-f0-9]{32}", get_settings().postgres_db):
        pytest.skip("Use scripts.check_esocial_reconciliation; never downgrade operator data.")
    import_module("erp.apps.api.app")
    config = Config("alembic.ini")

    async def verify(revision: str) -> None:
        database = Database(get_settings())
        try:
            async with database.engine.connect() as connection:

                def check(sync: Connection) -> None:
                    assert MigrationContext.configure(sync).get_current_heads() == (revision,)
                    tables = set(inspect(sync).get_table_names(schema="payroll"))
                    expected = {
                        "esocial_return",
                        "esocial_reconciliation",
                        "esocial_reconciliation_source",
                    }
                    assert expected.intersection(tables) == (
                        expected if revision == "0068" else set()
                    )
                    if revision == "0068":
                        assert (
                            compare_metadata(
                                MigrationContext.configure(
                                    sync,
                                    opts={
                                        "include_schemas": True,
                                        "compare_type": True,
                                        "compare_server_default": True,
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
        command.upgrade(config, "0068")
        asyncio.run(verify("0068"))
        command.downgrade(config, "0067")
        asyncio.run(verify("0067"))
        command.upgrade(config, "0068")
        asyncio.run(verify("0068"))
    finally:
        command.upgrade(config, "head")
