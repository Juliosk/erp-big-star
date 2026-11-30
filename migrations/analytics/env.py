"""Dedicated M21 migration environment; never uses operational database credentials."""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from erp.modules.analytics.infrastructure import ingestion_models  # noqa: F401
from erp.modules.analytics.infrastructure.database import AnalyticsDatabaseSettings
from erp.modules.analytics.infrastructure.models import AnalyticsBase

config = context.config
if config.config_file_name:
    fileConfig(config.config_file_name)


def settings() -> AnalyticsDatabaseSettings:
    configured = config.attributes.get("analytics_settings")
    return (
        configured
        if isinstance(configured, AnalyticsDatabaseSettings)
        else AnalyticsDatabaseSettings.model_validate({})
    )


def apply(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=AnalyticsBase.metadata,
        include_schemas=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def online() -> None:
    engine = create_async_engine(settings().url(), poolclass=NullPool, hide_parameters=True)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(apply)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    context.configure(
        url=settings().url(),
        target_metadata=AnalyticsBase.metadata,
        literal_binds=True,
        include_schemas=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(online())
