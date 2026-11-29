"""Connection creation and session setup, exclusively selected by server configuration."""

from importlib import import_module
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import URL, Engine, create_engine, event, pool
from sqlalchemy.exc import NoSuchModuleError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from erp.platform.config import Settings
from erp.platform.config.database import DatabaseDialect
from erp.platform.database.dialects import DatabaseConfigurationError, profile


class ConnectionFactory:
    def __init__(self, settings: Settings):
        self.settings = settings

    def primary_url(self) -> URL:
        s = self.settings
        if not profile(s.database_dialect).primary:
            raise DatabaseConfigurationError(
                "The ERP transaction store requires PostgreSQL; use a compatibility adapter for other backends."
            )
        return URL.create(
            profile(s.database_dialect).driver,
            username=s.postgres_user,
            password=s.postgres_password.get_secret_value(),
            host=s.postgres_host,
            port=s.postgres_port,
            database=s.postgres_db,
        )

    def primary_engine(self, *, pooled: bool = True) -> AsyncEngine:
        s = self.settings
        options: dict[str, Any] = (
            {
                "pool_size": s.database_pool_size,
                "max_overflow": s.database_max_overflow,
                "pool_timeout": s.database_pool_timeout,
            }
            if pooled
            else {"poolclass": pool.NullPool}
        )
        return create_async_engine(
            self.primary_url(),
            pool_pre_ping=True,
            hide_parameters=True,
            **options,
            connect_args={
                "server_settings": {"timezone": "UTC", "application_name": "erp_bigstar"}
            },
        )

    def compatibility_url(self) -> URL:
        s = self.settings
        if not s.compatibility_database_enabled:
            raise DatabaseConfigurationError("Database compatibility is disabled on this server.")
        p = profile(s.compatibility_database_dialect)
        if p.primary:
            raise DatabaseConfigurationError("Use the PostgreSQL primary factory for this backend.")
        if not all(
            (
                s.compatibility_database_host.strip(),
                s.compatibility_database_name.strip(),
                s.compatibility_database_user.strip(),
                s.compatibility_database_password.get_secret_value(),
            )
        ):
            raise DatabaseConfigurationError(
                "Compatibility connection configuration is incomplete."
            )
        if s.compatibility_database_timezone is None:
            raise DatabaseConfigurationError(
                "An explicit compatibility source timezone is required."
            )
        try:
            ZoneInfo(s.compatibility_database_timezone)
        except ValueError, ZoneInfoNotFoundError:
            raise DatabaseConfigurationError("Invalid compatibility source timezone.") from None
        if any(c in s.compatibility_database_host for c in ";{}\r\n\x00"):
            raise DatabaseConfigurationError("Invalid compatibility server name.")
        query = (
            {
                "driver": s.compatibility_mssql_driver,
                "Encrypt": "yes",
                "TrustServerCertificate": "no",
                "ApplicationIntent": "ReadOnly",
            }
            if p.name is DatabaseDialect.MSSQL
            else {"charset": "UTF8"}
        )
        if p.name is DatabaseDialect.FIREBIRD and s.compatibility_firebird_client_library:
            query["fb_client_library"] = s.compatibility_firebird_client_library
        return URL.create(
            p.driver,
            username=s.compatibility_database_user,
            password=s.compatibility_database_password.get_secret_value(),
            host=s.compatibility_database_host,
            port=s.compatibility_database_port
            or (1433 if p.name is DatabaseDialect.MSSQL else 3050),
            database=s.compatibility_database_name,
            query=query,
        )

    def compatibility_engine(self) -> Engine:
        s = self.settings
        url = self.compatibility_url()
        try:
            engine = create_engine(
                url,
                pool_pre_ping=True,
                hide_parameters=True,
                pool_size=s.database_pool_size,
                max_overflow=s.database_max_overflow,
                pool_timeout=s.database_pool_timeout,
                connect_args={"timeout": s.compatibility_database_timeout}
                if s.compatibility_database_dialect is DatabaseDialect.MSSQL
                else {},
            )
        except ImportError, NoSuchModuleError:
            raise DatabaseConfigurationError(
                "Install the pinned optional database compatibility extra and its native client."
            ) from None
        event.listen(engine, "connect", self._initialize_compatibility_connection)
        return engine

    def _initialize_compatibility_connection(self, connection: Any, _record: object) -> None:
        # DB-API objects are vendor-defined. Dynamic access stops at this infrastructure boundary.
        if self.settings.compatibility_database_dialect is DatabaseDialect.MSSQL:
            connection.timeout = self.settings.compatibility_database_timeout
            cursor = connection.cursor()
            try:
                cursor.execute(
                    "SET LANGUAGE us_english; SET DATEFORMAT ymd; SET DATEFIRST 1; SET XACT_ABORT ON; SET LOCK_TIMEOUT "
                    + str(self.settings.compatibility_database_timeout * 1000)
                )
            finally:
                cursor.close()
        else:
            driver = import_module("firebird.driver")
            buffer = driver.tpb(
                driver.Isolation.READ_COMMITTED_RECORD_VERSION,
                lock_timeout=self.settings.compatibility_database_timeout,
                access_mode=driver.TraAccessMode.READ,
            )
            connection.default_tpb = buffer
            connection.main_transaction.default_tpb = buffer


__all__ = ["ConnectionFactory"]
