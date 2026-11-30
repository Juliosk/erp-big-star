"""Server entry point. Infrastructure configuration is read only on the central host."""

import argparse

import uvicorn

from erp.platform.config import get_settings
from erp.platform.config.deployment import server_profile


def main() -> None:
    parser = argparse.ArgumentParser(description="Start the hardened central ERP API.")
    parser.add_argument(
        "--factory",
        default="erp.apps.api.app:create_app",
        help="Installed trusted application factory with an M1 identity resolver.",
    )
    args = parser.parse_args()
    settings = get_settings()
    if not server_profile(settings):
        parser.error("Set DEPLOYMENT_PROFILE=server on the central server.")
    uvicorn.run(
        args.factory,
        factory=True,
        host=settings.server_bind_host,
        port=settings.server_bind_port,
        proxy_headers=True,
        forwarded_allow_ips=",".join(settings.server_trusted_proxy_ips),
        access_log=False,
        log_config=None,
    )


if __name__ == "__main__":
    main()
