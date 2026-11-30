"""Commit 235 validation exclusively in owned disposable PostgreSQL/RabbitMQ resources."""

import sys

from scripts.check_payroll_operations import main as isolated_main


def main() -> None:
    if len(sys.argv) == 1:
        sys.argv += [
            "tests",
            "-p",
            "tests.payroll_isolation",
            "--cov=erp",
            "--cov-branch",
            "--cov-report=term:skip-covered",
            "--cov-report=json:test-results/commit-235-global-coverage.json",
            "--junitxml=test-results/commit-235-global.xml",
        ]
    isolated_main()


if __name__ == "__main__":
    main()
