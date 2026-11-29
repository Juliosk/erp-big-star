"""Full ORM drift and reversible 0065 checks, strictly outside the operator's database."""

import asyncio
import re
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
TABLES = {
    "tax_rule_set",
    "rubric_catalog",
    "rubric",
    "variable_event",
    "payroll_batch",
    "pay_stub",
    "batch_stub",
    "stub_variable",
    "time_period_inbox",
}


def test_migration_0065_round_trip_and_full_orm_alignment() -> None:
    if re.fullmatch(r"erp_payroll_23[12]_[a-f0-9]{32}", get_settings().postgres_db) is None:
        pytest.skip(
            "Run scripts/check_payroll_persistence.py; never downgrade an operator database."
        )
    import_module("erp.apps.api.app")
    import_module("erp.modules.payroll.infrastructure")
    configuration = Config("alembic.ini")

    async def verify(revision: str) -> None:
        database = Database(get_settings())
        try:
            async with database.engine.connect() as connection:

                def check(sync: Connection) -> None:
                    inspector = inspect(sync)
                    assert MigrationContext.configure(sync).get_current_heads() == (revision,)
                    assert "employee" in inspector.get_table_names(schema="hr")
                    assert "bank_account" in inspector.get_table_names(schema="master_data")
                    if revision == "0064":
                        assert "payroll" not in inspector.get_schema_names()
                        return
                    actual = set(inspector.get_table_names(schema="payroll"))
                    assert actual >= TABLES
                    if revision == "0065":
                        assert actual == TABLES
                    for table in TABLES:
                        assert (
                            inspector.get_pk_constraint(table, schema="payroll")[
                                "constrained_columns"
                            ][0]
                            == "company_id"
                        )
                        assert all(
                            fk["constrained_columns"][0] == "company_id"
                            for fk in inspector.get_foreign_keys(table, schema="payroll")
                        )
                    context = MigrationContext.configure(
                        sync,
                        opts={
                            "include_schemas": True,
                            "include_object": lambda obj, name, kind, reflected, target: (
                                kind != "table" or (obj.schema == "payroll" and name in TABLES)
                            ),
                            "compare_type": True,
                            "compare_server_default": True,
                        },
                    )
                    assert compare_metadata(context, Base.metadata) == []
                    triggers = set(
                        sync.execute(
                            text(
                                "SELECT tgname FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='payroll' AND NOT t.tgisinternal"
                            )
                        ).scalars()
                    )
                    assert {
                        "payroll_immutable",
                        "payroll_batch_governance",
                        "payroll_membership_governance",
                        "payroll_no_truncate",
                    } <= triggers

                await connection.run_sync(check)
        finally:
            await database.dispose()

    command.upgrade(configuration, "0065")
    asyncio.run(verify("0065"))
    command.downgrade(configuration, "0064")
    asyncio.run(verify("0064"))
    command.upgrade(configuration, "0065")
    asyncio.run(verify("0065"))
    command.upgrade(configuration, "head")
    asyncio.run(verify(str(ScriptDirectory.from_config(configuration).get_current_head())))
