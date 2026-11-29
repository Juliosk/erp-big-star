"""Run payroll checks only in an exclusively owned disposable PostgreSQL database."""

import asyncio
import os
import re
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import httpx2 as httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from erp.platform.config import get_settings
from erp.platform.database import Database


async def database_command(name: str, *, create: bool) -> None:
    if re.fullmatch(r"erp_payroll_232_[a-f0-9]{32}", name) is None:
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
    name = "erp_payroll_232_" + uuid4().hex
    root = Path(__file__).resolve().parents[1]
    env = {
        **os.environ,
        "POSTGRES_DB": name,
        "DEV_AUTH_ENABLED": "false",
        "COVERAGE_FILE": str(root / "test-results" / ("coverage-" + name)),
    }
    selected = sys.argv[1:]
    if "--global" in selected:
        selected = [
            "tests",
            "-p",
            "tests.payroll_isolation",
            "--cov=erp",
            "--cov-branch",
            "--cov-report=term:skip-covered",
            "--cov-report=json:test-results/commit-232-global-coverage.json",
            "--junitxml=test-results/commit-232-global.xml",
        ]
    commands = [
        ["alembic", "upgrade", "head"],
        [
            "pytest",
            "--import-mode=importlib",
            "tests/integration/test_payroll_operations_schema.py",
            "-q",
        ],
        [
            "pytest",
            "--import-mode=importlib",
            *(
                selected
                or [
                    "tests/unit/modules/payroll",
                    "tests/integration/test_payroll_operations.py",
                    "tests/integration/test_payroll_api.py",
                    "tests/integration/test_payroll_messaging.py",
                    "tests/integration/test_payroll_browser.py",
                ]
            ),
            "-q",
        ],
    ]
    asyncio.run(database_command(name, create=True))
    virtual_host = "erp_payroll_232_" + uuid4().hex
    settings = get_settings()
    env["RABBITMQ_VIRTUAL_HOST"] = virtual_host
    try:
        with httpx.Client(
            base_url=f"http://{settings.rabbitmq_host}:15672/api",
            auth=(
                settings.rabbitmq_default_user,
                settings.rabbitmq_default_pass.get_secret_value(),
            ),
            timeout=10,
        ) as manager:
            manager.put(f"/vhosts/{virtual_host}", json={}).raise_for_status()
            try:
                manager.put(
                    f"/permissions/{virtual_host}/{settings.rabbitmq_default_user}",
                    json={"configure": ".*", "write": ".*", "read": ".*"},
                ).raise_for_status()
                for args in commands:
                    subprocess.run(
                        [sys.executable, "-X", "utf8", "-m", *args], cwd=root, env=env, check=True
                    )
            finally:
                manager.delete(f"/vhosts/{virtual_host}").raise_for_status()
    finally:
        asyncio.run(database_command(name, create=False))
        print("Removed only this run's disposable database:", name, flush=True)


if __name__ == "__main__":
    main()
