"""Commit 236 validation in exclusively owned PostgreSQL databases and RabbitMQ vhosts."""

import os
import sys

from erp.platform.config import get_settings
from scripts.check_payroll_operations import main as isolated_main


def main() -> None:
    # Only this validation process changes mode. Never inherit production ingress/auth
    # policy into synthetic test clients; connection credentials still stay server-side.
    os.environ.update(
        {
            "ENVIRONMENT": "test",
            "DEPLOYMENT_PROFILE": "development",
            "DEBUG": "false",
            "API_ALLOWED_HOSTS": "[]",
            "API_CORS_ORIGINS": "[]",
            "DEV_AUTH_ENABLED": "false",
        }
    )
    get_settings.cache_clear()
    if len(sys.argv) == 1:
        sys.argv += [
            "tests",
            "-p",
            "tests.payroll_isolation",
            "--cov=erp",
            "--cov-branch",
            "--cov-report=term:skip-covered",
            "--cov-report=json:test-results/commit-236-global-coverage.json",
            "--junitxml=test-results/commit-236-global.xml",
        ]
    isolated_main()


if __name__ == "__main__":
    main()
