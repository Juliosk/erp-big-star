"""Reversible MDM migration and full ERP ORM/PostgreSQL agreement."""

import asyncio
from importlib import import_module

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, inspect, text

from erp.platform.config import get_settings
from erp.platform.database import Base, Database

pytestmark = pytest.mark.integration

TABLES = {"business_partner", "business_partner_role", "partner_address", "bank_account", "pix_key"}


def test_migration_0064_reverses_without_touching_previous_schemas_and_has_no_drift() -> None:
    import_module("erp.apps.api.app")
    import_module("erp.modules.hr.infrastructure")
    import_module("erp.modules.master_data.infrastructure")
    configuration = Config("alembic.ini")

    async def verify(revision: str) -> None:
        database = Database(get_settings())
        try:
            async with database.engine.connect() as connection:

                def compare(sync: Connection) -> None:
                    inspector = inspect(sync)
                    assert MigrationContext.configure(sync).get_current_heads() == (revision,)
                    assert {"employee", "raw_clock_punch", "time_bank_entry"} <= set(
                        inspector.get_table_names(schema="hr")
                    )
                    if revision == "0063":
                        assert "master_data" not in inspector.get_schema_names()
                        return
                    assert set(inspector.get_table_names(schema="master_data")) == TABLES
                    for name in TABLES:
                        assert (
                            inspector.get_pk_constraint(name, schema="master_data")[
                                "constrained_columns"
                            ][0]
                            == "company_id"
                        )
                    for name in (
                        "business_partner_role",
                        "partner_address",
                        "bank_account",
                        "pix_key",
                    ):
                        for fk in inspector.get_foreign_keys(name, schema="master_data"):
                            assert fk["constrained_columns"][0] == "company_id"
                    account_fk = inspector.get_foreign_keys("bank_account", schema="master_data")[0]
                    assert account_fk["constrained_columns"] == [
                        "company_id",
                        "partner_id",
                        "holder_kind",
                        "holder_country_code",
                        "holder_value",
                    ]
                    context = MigrationContext.configure(
                        sync,
                        opts={
                            "include_schemas": True,
                            "include_object": lambda obj, name, kind, reflected, target: (
                                kind != "table" or obj.schema == "master_data"
                            ),
                            "compare_type": True,
                            "compare_server_default": True,
                        },
                    )
                    assert compare_metadata(context, Base.metadata) == []
                    triggers = (
                        sync.execute(
                            text(
                                "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal "
                                "AND tgrelid IN ('master_data.business_partner'::regclass, "
                                "'master_data.business_partner_role'::regclass)"
                            )
                        )
                        .scalars()
                        .all()
                    )
                    assert {"mdm_partner_requires_role", "mdm_partner_retains_role"} <= set(
                        triggers
                    )

                await connection.run_sync(compare)
        finally:
            await database.dispose()

    try:
        command.upgrade(configuration, "0064")
        asyncio.run(verify("0064"))
        command.downgrade(configuration, "0063")
        asyncio.run(verify("0063"))
        command.upgrade(configuration, "0064")
        asyncio.run(verify("0064"))
        # Re-running head is a no-op, with identical metadata and triggers.
        command.upgrade(configuration, "head")
        asyncio.run(verify(str(ScriptDirectory.from_config(configuration).get_current_head())))
    finally:
        command.upgrade(configuration, "head")
