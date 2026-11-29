"""Global audit using the existing exclusive PostgreSQL/RabbitMQ isolation harness."""

import sys

from scripts.check_payroll_operations import main as isolated_check


def main() -> None:
    arguments = sys.argv[1:] or [
        "tests",
        "-p",
        "tests.payroll_isolation",
        "--cov=erp",
        "--cov-branch",
        "--cov-report=term:skip-covered",
        "--cov-report=json:test-results/commit-233-global-coverage.json",
        "--junitxml=test-results/commit-233-global.xml",
    ]
    sys.argv = [sys.argv[0], *arguments]
    isolated_check()


if __name__ == "__main__":
    main()
