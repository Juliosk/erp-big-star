"""Commit 231 PostgreSQL checks in an exclusively owned disposable database."""

import asyncio
import os
import re
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from erp.platform.config import get_settings
from erp.platform.database import Database


async def database_command(name: str, *, create: bool) -> None:
    if re.fullmatch(r"erp_payroll_231_[a-f0-9]{32}", name) is None:
        raise ValueError("Only this run's generated database may be created/dropped.")
    engine = create_async_engine(
        Database.build_url(get_settings()).set(database="postgres"),
        isolation_level="AUTOCOMMIT",
        hide_parameters=True,
    )
    try:
        async with engine.connect() as connection:
            await connection.execute(text(f'{"CREATE" if create else "DROP"} DATABASE "{name}"'))
    finally:
        await engine.dispose()


def main() -> None:
    name = "erp_payroll_231_" + uuid4().hex
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "POSTGRES_DB": name, "DEV_AUTH_ENABLED": "false"}
    asyncio.run(database_command(name, create=True))
    try:
        commands = [
            ["alembic", "upgrade", "head"],
            ["pytest", "--import-mode=importlib", "tests/integration/test_payroll_schema.py", "-q"],
            [
                "pytest",
                "--import-mode=importlib",
                "tests/unit/modules/payroll",
                "tests/unit/modules/hr/test_payroll_summary.py",
                "tests/integration/test_payroll_repository.py",
                "tests/integration/test_payroll_validation.py",
                "tests/integration/test_payroll_time_period.py",
                "tests/integration/test_hr_application.py",
                "--cov=erp.modules.payroll",
                "--cov-branch",
                "--cov-fail-under=100",
                "--cov-report=term-missing",
                "--cov-report=json:test-results/commit-231-payroll-coverage.json",
                "-q",
            ],
        ]
        for args in commands:
            subprocess.run([sys.executable, "-m", *args], cwd=root, env=env, check=True)
        print(
            "Commit 231: PostgreSQL round-trip, drift, repositories and enriched events passed.",
            flush=True,
        )
    finally:
        asyncio.run(database_command(name, create=False))
        print("Removed only the isolated database:", name, flush=True)


if __name__ == "__main__":
    main()
