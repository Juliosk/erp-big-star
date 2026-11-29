"""Composition root only: M1 public company directory and settings adapters."""

from erp.modules.admin.contracts import CompanyAccessService
from erp.modules.admin.infrastructure import PostgresCorporateDirectory
from erp.modules.system_settings.application.permissions import SettingsAuthorization
from erp.modules.system_settings.application.service import SettingsService
from erp.modules.system_settings.infrastructure.cipher import SettingsCipher
from erp.modules.system_settings.infrastructure.unit_of_work import PostgresSettingsUnitOfWork
from erp.platform.config import Settings
from erp.platform.database import Database


def compose_settings(database: Database, settings: Settings) -> SettingsService:
    return SettingsService(
        SettingsAuthorization(CompanyAccessService(PostgresCorporateDirectory(database))),
        PostgresSettingsUnitOfWork(
            database,
            SettingsCipher(
                settings.system_settings_keyring_json.get_secret_value(),
                settings.system_settings_active_key_id,
            ),
        ),
    )
