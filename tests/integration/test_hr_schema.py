"""Reversible migration 0062 and HR schema/ORM parity on PostgreSQL."""

import asyncio
from importlib import import_module
from typing import Any

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import Connection, inspect, select

from erp.modules.hr.domain import Employee, RawClockPunch
from erp.modules.hr.infrastructure import (
    RawClockPunchRepository,
    models,  # register HR metadata
)
from erp.platform.config import get_settings
from erp.platform.database import Base, Database
from tests.integration.test_hr_repository import hr_fixture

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
                        return kind != "table" or (
                            obj.schema == "hr"
                            and name
                            in {"employee", "work_schedule", "raw_clock_punch", "monthly_timesheet"}
                        )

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


def test_migration_0063_is_reversible_and_preserves_the_attendance_foundation() -> None:
    # Load all FK targets before Alembic sorts metadata, including in isolated runs.
    import_module("erp.apps.api.app")
    configuration = Config("alembic.ini")
    expected_tables = {
        "rep_import",
        "rep_employee_binding",
        "attendance_assessment",
        "time_bank_entry",
    }

    async def seed_foundation() -> tuple[Employee, tuple[RawClockPunch, ...]]:
        async with hr_fixture() as data:
            punches = data.punches()
            async with data.database.session() as session, session.begin():
                repository = RawClockPunchRepository(session, company_id=data.employee.company_id)
                for punch in punches:
                    await repository.add(punch)
            return data.employee, punches

    employee, punches = asyncio.run(seed_foundation())

    async def verify(revision: str) -> None:
        database = Database(get_settings())
        try:
            async with database.engine.connect() as connection:

                def inspect_revision(sync: Connection) -> None:
                    inspector = inspect(sync)
                    assert MigrationContext.configure(sync).get_current_heads() == (revision,)
                    tables = set(inspector.get_table_names(schema="hr"))
                    assert {
                        "employee",
                        "work_schedule",
                        "raw_clock_punch",
                        "monthly_timesheet",
                    } <= tables
                    identity = sync.execute(
                        select(
                            models.EmployeeModel.employee_id,
                            models.EmployeeModel.registration_number,
                        ).where(
                            models.EmployeeModel.company_id == employee.company_id,
                            models.EmployeeModel.employee_id == employee.employee_id,
                        )
                    ).one()
                    assert tuple(identity) == (employee.employee_id, employee.registration_number)
                    persisted_punches = sync.execute(
                        select(
                            models.RawClockPunchModel.rep_serial,
                            models.RawClockPunchModel.nsr,
                            models.RawClockPunchModel.occurred_at,
                        )
                        .where(
                            models.RawClockPunchModel.company_id == employee.company_id,
                            models.RawClockPunchModel.employee_id == employee.employee_id,
                        )
                        .order_by(models.RawClockPunchModel.nsr)
                    ).all()
                    assert [tuple(row) for row in persisted_punches] == [
                        (punch.rep_serial, punch.nsr, punch.occurred_at) for punch in punches
                    ]
                    if revision == "0062":
                        assert expected_tables.isdisjoint(tables)
                    else:
                        assert expected_tables <= tables
                        assert any(
                            fk["constrained_columns"] == ["company_id", "employee_id", "competence"]
                            for fk in inspector.get_foreign_keys("time_bank_entry", schema="hr")
                        )

                        def only_hr(
                            obj: Any, name: str | None, kind: str, reflected: bool, compare_to: Any
                        ) -> bool:
                            return kind != "table" or obj.schema == "hr"

                        comparison = MigrationContext.configure(
                            sync,
                            opts={
                                "include_schemas": True,
                                "include_object": only_hr,
                                "compare_type": True,
                                "compare_server_default": True,
                            },
                        )
                        assert compare_metadata(comparison, Base.metadata) == []

                await connection.run_sync(inspect_revision)
        finally:
            await database.dispose()

    try:
        command.downgrade(configuration, "0062")
        asyncio.run(verify("0062"))
        command.upgrade(configuration, "0063")
        asyncio.run(verify("0063"))
    finally:
        command.upgrade(configuration, "head")
