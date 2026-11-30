"""Server-only ingress policy; deployment settings are not company preferences."""

import ipaddress
import re
from enum import StrEnum
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from erp.platform.config.settings import Settings


class DeploymentProfile(StrEnum):
    DEVELOPMENT = "development"
    SERVER = "server"
    STATION = "station"


def origin(value: str, *, tls_required: bool) -> str:
    try:
        url = urlsplit(value)
        if (
            not value
            or len(value) > 500
            or any(c.isspace() for c in value)
            or url.scheme not in ({"https"} if tls_required else {"http", "https"})
            or not url.hostname
            or url.username is not None
            or url.password is not None
            or url.path not in {"", "/"}
            or url.query
            or url.fragment
            or url.port == 0
            or "*" in value
            or "\\" in value
        ):
            raise ValueError
    except ValueError:
        raise ValueError(
            "Use an explicit ERP origin without credentials, path or parameters."
        ) from None
    return value.rstrip("/")


def server_profile(settings: Settings) -> bool:
    return settings.deployment_profile is DeploymentProfile.SERVER or settings.environment in {
        "staging",
        "production",
    }


def validate_ingress(settings: Settings) -> None:
    if settings.deployment_profile is DeploymentProfile.STATION:
        raise ValueError("Stations use browser bootstrap; they cannot run the ERP server.")
    hardened = server_profile(settings)
    tls_required = settings.environment in {"staging", "production"}
    for host in settings.api_allowed_hosts:
        if not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", host) or ".." in host:
            raise ValueError("Trusted hosts must be explicit DNS names or IPv4 addresses.")
    for value in settings.api_cors_origins:
        if origin(value, tls_required=tls_required) != value:
            raise ValueError("CORS entries must be canonical origins without a trailing slash.")
    for value in settings.server_trusted_proxy_ips:
        try:
            network = ipaddress.ip_network(value, strict=False)
        except ValueError:
            raise ValueError("Proxy trust requires explicit IP addresses or CIDRs.") from None
        if network.prefixlen == 0:
            raise ValueError("Unrestricted forwarding-header trust is forbidden.")
    if hardened:
        public = origin(settings.server_public_url, tls_required=tls_required)
        if urlsplit(public).hostname not in settings.api_allowed_hosts:
            raise ValueError("The public hostname must be present in the trusted host list.")
        if settings.debug:
            raise ValueError("Debug is forbidden in the central server profile.")
        if not all(
            secret.get_secret_value()
            for secret in (
                settings.postgres_password,
                settings.rabbitmq_default_pass,
                settings.redis_password,
            )
        ):
            raise ValueError("Central database, broker and cache credentials must be configured.")
