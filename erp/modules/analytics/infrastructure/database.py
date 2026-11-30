"""Dedicated M21 connection configuration and tenant-local analytical transactions."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from erp.modules.analytics.application.read_models import AnalyticsRepositoryPort
from erp.modules.analytics.domain.values import identity
from erp.modules.analytics.infrastructure.repository import AnalyticsRepository
from erp.platform.config import Settings, get_settings


class AnalyticsDatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ANALYTICS_POSTGRES_", extra="ignore")

    host: str = "localhost"
    port: int = Field(default=5432, ge=1, le=65535)
    db: str = Field(min_length=1, max_length=63)
    user: str = Field(min_length=1)
    password: SecretStr

    def url(self, operational: Settings | None = None) -> URL:
        primary = operational or get_settings()
        # Fail closed even for host aliases resolving to the same server. A separate
        # database name is mandatory; there is no OLTP credential/URL fallback.
        if self.db in {primary.postgres_db, "postgres", "template0", "template1"}:
            raise ValueError("M21 requires a distinct analytical database.")
        if not self.password.get_secret_value():
            raise ValueError("An explicit analytical password is required.")
        return URL.create(
            "postgresql+asyncpg",
            username=self.user,
            password=self.password.get_secret_value(),
            host=self.host,
            port=self.port,
            database=self.db,
        )


class AnalyticsDatabase:
    def __init__(self, settings: AnalyticsDatabaseSettings) -> None:
        self.engine = create_async_engine(
            settings.url(),
            pool_pre_ping=True,
            hide_parameters=True,
            connect_args={"server_settings": {"timezone": "UTC", "application_name": "erp_m21"}},
        )
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False, autoflush=False)

    @asynccontextmanager
    async def transaction(self, company_id: UUID) -> AsyncIterator[AnalyticsRepositoryPort]:
        identity(company_id)
        async with self.sessions() as session, session.begin():
            yield AnalyticsRepository(session, company_id=company_id)

    async def dispose(self) -> None:
        await self.engine.dispose()


async def bind_tenant(session: AsyncSession, company_id: UUID) -> None:
    identity(company_id)
    if not session.in_transaction():
        raise ValueError("The application must open an analytical transaction.")
    bound = session.info.get("analytics_company_id")
    if bound is not None and bound != company_id:
        raise ValueError("A session cannot switch analytical tenants.")
    session.info["analytics_company_id"] = company_id
    await session.execute(
        text("SELECT set_config('erp.analytics_company', :company, true)"),
        {"company": str(company_id)},
    )
