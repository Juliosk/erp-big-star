"""Commit 239 audit using exclusively owned databases and RabbitMQ vhost."""

import os
import sys

from scripts.check_server_station import main as isolated_main


def main() -> None:
    # Tests inject exclusively owned analytical connections. Never auto-compose an
    # operator BI connection inherited from the service environment during an audit.
    os.environ["ANALYTICS_ENABLED"] = "false"
    if len(sys.argv) == 1:
        sys.argv += [
            "tests",
            "-p",
            "tests.payroll_isolation",
            "--cov=erp",
            "--cov-branch",
            "--cov-report=term:skip-covered",
            "--cov-report=json:test-results/commit-239-global-coverage.json",
            "--junitxml=test-results/commit-239-global.xml",
        ]
    isolated_main()


if __name__ == "__main__":
    main()
