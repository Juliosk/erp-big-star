"""Commit 238 global validation on owned disposable PostgreSQL databases/vhosts."""

import sys

from scripts.check_server_station import main as isolated_main


def main() -> None:
    if len(sys.argv) == 1:
        sys.argv += [
            "tests",
            "-p",
            "tests.payroll_isolation",
            "--cov=erp",
            "--cov-branch",
            "--cov-report=term:skip-covered",
            "--cov-report=json:test-results/commit-238-global-coverage.json",
            "--junitxml=test-results/commit-238-global.xml",
        ]
    isolated_main()


if __name__ == "__main__":
    main()
