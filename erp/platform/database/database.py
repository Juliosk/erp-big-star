"""SQLAlchemy engine and session lifecycle."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import URL, text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
)
from sqlalchemy.orm.exc import StaleDataError

from erp.platform.config import Settings
from erp.platform.database.errors import (
    DatabaseErrorKind,
    classify_database_error,
    translate_database_error,
)
from erp.platform.database.factory import ConnectionFactory


class DatabaseUnavailableError(RuntimeError):
    """Raised when the configured database cannot answer a probe."""


class Database:
    """Own the asynchronous engine and unit-of-work session factory."""

    def __init__(self, settings: Settings) -> None:
        self._url = self.build_url(settings)
        self._engine = ConnectionFactory(settings).primary_engine()
        self._session_factory = async_sessionmaker(
            bind=self._engine,
            class_=AsyncSession,
            autoflush=False,
            expire_on_commit=False,
        )

    @staticmethod
    def build_url(settings: Settings) -> URL:
        """Build a password-safe PostgreSQL URL without string concatenation."""
        return ConnectionFactory(settings).primary_url()

    @property
    def engine(self) -> AsyncEngine:
        """Expose the engine for infrastructure integrations such as Alembic."""
        return self._engine

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        """Provide a transaction-neutral asynchronous database session."""
        try:
            async with self._session_factory() as session:
                yield session
        except (DBAPIError, StaleDataError) as error:
            failure = classify_database_error(error)
            if failure.retryable or failure.kind is DatabaseErrorKind.VERSION:
                raise translate_database_error(error) from None
            raise

    async def ping(self) -> None:
        """Execute the minimal PostgreSQL readiness probe."""
        try:
            async with self._engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
        except (OSError, SQLAlchemyError) as error:
            raise DatabaseUnavailableError from error

    async def dispose(self) -> None:
        """Release all pooled connections."""
        await self._engine.dispose()


__all__ = ["Database", "DatabaseUnavailableError"]
