"""Only generated, exclusively owned databases may host destructive M21 tests."""

import asyncio
import os
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from uuid import uuid4

from alembic import command
from alembic.config import Config
from pydantic import SecretStr

from erp.modules.analytics.infrastructure.database import (
    AnalyticsDatabase,
    AnalyticsDatabaseSettings,
)
from erp.platform.config import get_settings
from scripts.check_payroll_operations import database_command


@dataclass
class AnalyticsFixture:
    database: AnalyticsDatabase
    configuration: Config
    name: str


@contextmanager
def operational_migration_database() -> Iterator[None]:
    """A direct pytest invocation also owns its destructive OLTP migration target."""
    name = "erp_payroll_232_" + uuid4().hex
    original = os.environ.get("POSTGRES_DB")
    asyncio.run(database_command(name, create=True))
    os.environ["POSTGRES_DB"] = name
    get_settings.cache_clear()
    try:
        yield
    finally:
        if original is None:
            os.environ.pop("POSTGRES_DB", None)
        else:
            os.environ["POSTGRES_DB"] = original
        get_settings.cache_clear()
        asyncio.run(database_command(name, create=False))


@asynccontextmanager
async def analytical_database() -> AsyncIterator[AnalyticsFixture]:
    primary = get_settings()
    name = "erp_payroll_232_" + uuid4().hex
    settings = AnalyticsDatabaseSettings(
        host=primary.postgres_host,
        port=primary.postgres_port,
        db=name,
        user=primary.postgres_user,
        password=SecretStr(primary.postgres_password.get_secret_value()),
    )
    config = Config("alembic.ini", ini_section="analytics")
    config.attributes["analytics_settings"] = settings
    await database_command(name, create=True)
    database = AnalyticsDatabase(settings)
    try:
        await asyncio.to_thread(command.upgrade, config, "head")
        yield AnalyticsFixture(database, config, name)
    finally:
        await database.dispose()
        await database_command(name, create=False)
