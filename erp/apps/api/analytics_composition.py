"""Independent analytical connections; disabled/misconfigured BI never blocks OLTP boot."""

import logging

from pydantic import ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from erp.modules.admin.contracts import CompanyAccessService
from erp.modules.admin.infrastructure import PostgresCorporateDirectory
from erp.modules.analytics.application.permissions import AnalyticsAuthorization
from erp.modules.analytics.application.queries import AnalyticsQueryService
from erp.modules.analytics.infrastructure.database import (
    AnalyticsDatabase,
    AnalyticsDatabaseSettings,
)
from erp.platform.database import Database

logger = logging.getLogger(__name__)


class AnalyticsRuntimeSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ANALYTICS_", extra="ignore")
    enabled: bool = False


def compose_analytics(
    operational: Database,
) -> tuple[AnalyticsQueryService | None, AnalyticsDatabase | None]:
    try:
        if not AnalyticsRuntimeSettings().enabled:
            return None, None
        database = AnalyticsDatabase(AnalyticsDatabaseSettings.model_validate({}))
    except ValidationError, ValueError:
        logger.error("analytics.configuration_unavailable")
        return None, None
    return AnalyticsQueryService(
        database.transaction,
        AnalyticsAuthorization(CompanyAccessService(PostgresCorporateDirectory(operational))),
    ), database
