"""Actual Chromium executive cockpit, desktop/mobile, RBAC and in-memory credentials."""

import asyncio
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
import uvicorn
from playwright.sync_api import Page, expect, sync_playwright

from tests.analytics_database import analytical_database
from tests.analytics_helpers import application, seed
from tests.unit.modules.payroll.test_permissions import COMPANY

pytestmark = [pytest.mark.integration, pytest.mark.browser]
ARTIFACTS = Path("test-results/commit-239-browser")


@contextmanager
def server() -> Iterator[str]:
    with asyncio.Runner() as runner:
        cm = analytical_database()
        fixture = runner.run(cm.__aenter__())
        _, saved = runner.run(seed(fixture.database))

        async def next_revision() -> None:
            async with fixture.database.transaction(COMPANY.id) as repo:
                await repo.save_projection(
                    replace(saved, version=2), expected_version=1, actor_id=uuid4()
                )

        runner.run(next_revision())
        app = application(fixture.configuration.attributes["analytics_settings"])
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
                        raise RuntimeError("BI test server failed to start.")
                    time.sleep(0.02)
                yield f"http://127.0.0.1:{listener.getsockname()[1]}"
            finally:
                runtime.should_exit = True
                thread.join(20)
                assert not thread.is_alive()
                runner.run(cm.__aexit__(None, None, None))


def connect(page: Page, token: str = "bi-admin") -> None:
    page.get_by_label("Token de acesso").fill(token)
    page.get_by_role("button", name="Conectar à Visão Executiva", exact=True).click()
    expect(page.locator("#token")).to_have_value("")
    expect(page.locator("#workspace")).to_be_visible()
    page.get_by_label("Empresa de trabalho").fill(str(COMPANY.id))
    page.locator("#start").fill("2026-10-01")
    page.locator("#end").fill("2026-10-31")
    page.get_by_role("button", name="Atualizar consulta", exact=True).click()


def test_analytics_chromium_kpis_sources_snapshots_and_responsive_desktop_mobile() -> None:
    with server() as url, sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1050})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            response = page.goto(url + "/ui/analytics/cockpit")
            assert response is not None
            assert response.headers["cache-control"] == "no-store"
            connect(page)
            expect(page.locator("#results")).to_be_visible()
            expect(page.locator("#commercial-metrics .metric")).to_have_count(6)
            expect(page.locator("#net-revenue")).to_have_text("R$ 700,00")
            expect(page.locator("#contribution")).to_have_text("R$ 280,00")
            expect(page.locator("#gaps")).to_contain_text("Fonte de contas a receber")
            expect(
                page.locator("#finance-metrics [data-metric=receivable_open] .metric-value")
            ).to_have_text("—")
            expect(page.locator("#snapshots .snapshot")).to_have_count(1)
            page.get_by_role("button", name="Abrir snapshot", exact=True).click()
            expect(page.locator("#snapshot-dialog")).to_be_visible()
            expect(page.locator("#snapshot-values .metric")).to_have_count(16)
            expect(page.locator("#snapshot-version")).to_have_value("2")
            page.get_by_label("Revisão do snapshot").fill("1")
            page.get_by_role("button", name="Abrir revisão", exact=True).click()
            expect(page.locator("#snapshot-meta")).to_contain_text("Revisão 1")
            page.get_by_role("button", name="Fechar", exact=True).click()
            ARTIFACTS.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(ARTIFACTS / "analytics-desktop.png"), full_page=True)
            page.set_viewport_size({"width": 390, "height": 844})
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
            page.screenshot(path=str(ARTIFACTS / "analytics-mobile.png"), full_page=True)
            page.get_by_label("Canal comercial").select_option("B2B")
            expect(page.locator("#results")).to_be_hidden()
            page.get_by_role("button", name="Atualizar consulta", exact=True).click()
            expect(page.locator("#results")).to_be_visible()
            expect(page.locator("#finance")).to_be_hidden()
            expect(page.locator("#commercial-metrics .metric")).to_have_count(6)
            assert (
                page.evaluate("Object.keys(localStorage).length+Object.keys(sessionStorage).length")
                == 0
            )
            assert browser.contexts[0].cookies() == []
            assert "bi-admin" not in page.content()
            page.get_by_label("Empresa de trabalho").fill("00000000-0000-0000-0000-000000000001")
            expect(page.locator("#results")).to_be_hidden()
            expect(page.locator("#snapshots")).to_be_empty()
            page.get_by_role("button", name="Atualizar consulta", exact=True).click()
            expect(page.locator("#notice")).to_contain_text("RESOURCE_NOT_FOUND")
            page.get_by_role("button", name="Encerrar sessão", exact=True).click()
            expect(page.locator("#workspace")).to_be_hidden()
            page.reload()
            expect(page.locator("#access")).to_be_visible()
            assert errors == []
        finally:
            browser.close()


def test_analytics_chromium_denied_mfa_and_restricted_field_visibility() -> None:
    with server() as url, sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        try:
            page.goto(url + "/ui/analytics/cockpit")
            page.locator("#token").fill("bi-denied")
            page.get_by_role("button", name="Conectar à Visão Executiva", exact=True).click()
            expect(page.locator("#notice")).to_contain_text("PERMISSION_FORBIDDEN")
            expect(page.locator("#workspace")).to_be_hidden()
            connect(page, "bi-level-one")
            expect(page.locator("#notice")).to_contain_text("STEP_UP_REQUIRED")
            expect(page.locator("#results")).to_be_hidden()
            page.locator("#logout").click()
            connect(page, "bi-commercial")
            expect(page.locator("#commercial-metrics .metric")).to_have_count(4)
            expect(page.locator("#finance")).to_be_hidden()
            expect(page.locator("#commercial-metrics [data-metric=contribution]")).to_have_count(0)
            expect(page.locator("#contribution")).to_have_text("—")
        finally:
            browser.close()
