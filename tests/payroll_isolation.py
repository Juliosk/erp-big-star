"""Opt-in global audit plugin: each destructive migration test owns a separate database.

Invoke only through scripts.check_payroll_operations --global. Regular tests share
the runner's disposable head database; migration tests cannot erase their evidence.
"""

import asyncio
import inspect
import os
import re
from collections.abc import Iterator
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config

from erp.platform.config import get_settings
from scripts.check_payroll_operations import database_command


@pytest.fixture(autouse=True)
def isolated_migration_database(request: pytest.FixtureRequest) -> Iterator[None]:
    source = inspect.getsource(request.function)
    operations = re.findall(r"command\.(upgrade|downgrade)\(", source)
    if not operations:
        yield
        return
    parent = get_settings().postgres_db
    if re.fullmatch(r"erp_payroll_232_[a-f0-9]{32}", parent) is None:
        pytest.fail("Migration isolation requires the exclusive Commit 232 runner.")
    name = "erp_payroll_232_" + uuid4().hex
    asyncio.run(database_command(name, create=True))
    os.environ["POSTGRES_DB"] = name
    get_settings.cache_clear()
    try:
        # Tests beginning with upgrade select their own historical baseline.
        if operations[0] == "downgrade" or "operations_schema" in str(request.node.fspath):
            command.upgrade(Config("alembic.ini"), "head")
        yield
    finally:
        get_settings.cache_clear()
        os.environ["POSTGRES_DB"] = parent
        asyncio.run(database_command(name, create=False))
        get_settings.cache_clear()
