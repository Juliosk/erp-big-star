"""Bind M1 identity and settings keyring to probes only at the composition root."""

from erp.modules.admin.contracts import SecurityContextResolver
from erp.modules.system_settings.infrastructure.cipher import SettingsCipher
from erp.platform.config import Settings
from erp.platform.database import ManagedDatabase
from erp.platform.deployment.probes import CentralDependencyProbes
from erp.platform.deployment.readiness import ServerReadiness


def compose_server_readiness(
    settings: Settings, database: ManagedDatabase, resolver: SecurityContextResolver | None
) -> ServerReadiness:
    probes = CentralDependencyProbes(settings)
    cipher = SettingsCipher(
        settings.system_settings_keyring_json.get_secret_value(),
        settings.system_settings_active_key_id,
    )

    async def keyring() -> None:
        cipher.validate_active()

    async def authentication() -> None:
        if resolver is None:
            raise RuntimeError("Identity adapter unavailable.")

    return ServerReadiness(
        {
            "keyring": keyring,
            "postgresql": database.ping,
            "rabbitmq": probes.rabbitmq,
            "redis": probes.redis,
            "authentication": authentication,
        },
        timeout=settings.server_dependency_timeout_seconds,
    )
