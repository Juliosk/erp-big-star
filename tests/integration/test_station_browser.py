"""Real Chromium stations use only central HTTP APIs, without infrastructure configuration."""

import asyncio
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest
import uvicorn
from playwright.sync_api import Page, expect, sync_playwright

from erp.apps.api.app import create_app
from erp.modules.admin.contracts import SecurityContext
from erp.modules.system_settings.application.permissions import BOOTSTRAP
from erp.platform.config.deployment import DeploymentProfile
from tests.integration.test_hr_repository import HrFixture, hr_fixture
from tests.integration.test_system_settings_api import application, context

pytestmark = [pytest.mark.integration, pytest.mark.browser]
ARTIFACTS = Path("test-results/commit-236-browser")


class StationResolver:
    def __init__(self, data: HrFixture) -> None:
        admin = context(data.employee.company_id)
        self.contexts = {
            "station-admin": admin,
            "station-user": replace(admin, permissions=frozenset({BOOTSTRAP})),
            "station-denied": replace(admin, permissions=frozenset()),
        }

    async def resolve(self, token: str) -> SecurityContext | None:
        return self.contexts.get(token)


@contextmanager
def station_server() -> Iterator[tuple[str, HrFixture]]:
    with asyncio.Runner() as runner:
        fixture = hr_fixture()
        data = runner.run(fixture.__aenter__())
        prepared, _ = application(data)
        settings = prepared.state.settings.model_copy(
            update={
                "deployment_profile": DeploymentProfile.SERVER,
                "server_public_url": "http://127.0.0.1",
                "api_allowed_hosts": ("127.0.0.1",),
            }
        )
        app = create_app(settings, security_context_resolver=StationResolver(data))
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            runtime = uvicorn.Server(uvicorn.Config(app, log_config=None, log_level="warning"))
            thread = threading.Thread(
                target=runtime.run, kwargs={"sockets": [listener]}, daemon=True
            )
            thread.start()
            try:
                deadline = time.monotonic() + 20
                while not runtime.started:
                    if not thread.is_alive() or time.monotonic() > deadline:
                        raise RuntimeError("Station test server failed readiness.")
                    time.sleep(0.02)
                yield f"http://127.0.0.1:{listener.getsockname()[1]}", data
            finally:
                runtime.should_exit = True
                thread.join(20)
                assert not thread.is_alive()
                runner.run(fixture.__aexit__(None, None, None))


def connect(page: Page, data: HrFixture, token: str) -> None:
    page.get_by_label("Empresa de trabalho", exact=True).fill(str(data.employee.company_id))
    page.get_by_label("Token de acesso", exact=True).fill(token)
    page.get_by_role("button", name="Conectar estação", exact=True).click()


def test_station_chromium_bootstrap_diagnostics_desktop_mobile_and_company_switch() -> None:
    with station_server() as (url, data), sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1050})
        errors: list[str] = []
        urls: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda request: urls.append(request.url))
        try:
            response = page.goto(url + "/ui/station/")
            assert response is not None
            assert response.headers["cache-control"] == "no-store"
            expect(page.get_by_label("Servidor ERP", exact=True)).to_have_value(url)
            connect(page, data, "station-user")
            expect(page.locator("#workspace")).to_be_visible()
            expect(page.locator("#preferences article")).to_have_count(4)
            expect(page.locator("#token")).to_have_value("")
            page.get_by_role("button", name="Verificar servidor", exact=True).click()
            expect(page.locator("#notice")).to_contain_text("PERMISSION_FORBIDDEN")
            expect(page.locator("#workspace")).to_be_visible()
            page.get_by_role("button", name="Encerrar sessão", exact=True).click()
            expect(page.locator("#preferences")).to_be_empty()
            connect(page, data, "station-admin")
            expect(page.locator("#workspace")).to_be_visible()
            page.get_by_role("button", name="Verificar servidor", exact=True).click()
            expect(page.locator("#notice")).to_contain_text("Central disponível")
            expect(page.locator("#checks li")).to_have_count(5)
            ARTIFACTS.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(ARTIFACTS / "station-desktop.png"), full_page=True)
            page.set_viewport_size({"width": 390, "height": 844})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(ARTIFACTS / "station-mobile.png"), full_page=True)
            assert (
                page.evaluate("Object.keys(localStorage).length+Object.keys(sessionStorage).length")
                == 0
            )
            assert browser.contexts[0].cookies() == []
            assert "station-admin" not in page.content()
            assert all(request.startswith(url + "/") for request in urls)
            assert "postgres_password" not in page.content()
            page.get_by_label("Empresa de trabalho", exact=True).fill(str(data.other_company))
            expect(page.locator("#workspace")).to_be_hidden()
            expect(page.locator("#preferences")).to_be_empty()
            expect(page.locator("#checks")).to_be_empty()
            page.get_by_label("Token de acesso", exact=True).fill("station-admin")
            page.get_by_role("button", name="Conectar estação", exact=True).click()
            expect(page.locator("#notice")).to_contain_text("RESOURCE_NOT_FOUND")
            assert errors == []
        finally:
            browser.close()


def test_station_chromium_denies_unauthorized_bootstrap_on_mobile() -> None:
    with station_server() as (url, data), sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        try:
            page.goto(url + "/ui/station/")
            connect(page, data, "station-denied")
            expect(page.locator("#notice")).to_contain_text("PERMISSION_FORBIDDEN")
            expect(page.locator("#workspace")).to_be_hidden()
            expect(page.locator("#token")).to_have_value("")
            connect(page, data, "invalid-token")
            expect(page.locator("#notice")).to_contain_text("AUTHENTICATION_REQUIRED")
            expect(page.locator("#workspace")).to_be_hidden()
        finally:
            browser.close()
