"""Chromium desktop/mobile journey against the real HR API and PostgreSQL."""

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
from playwright.sync_api import expect, sync_playwright

from erp.modules.admin.contracts import PermissionCode
from tests.integration.test_hr_api import TOKEN, application
from tests.integration.test_hr_application import context, prepare
from tests.integration.test_hr_repository import HrFixture, hr_fixture

pytestmark = [pytest.mark.integration, pytest.mark.browser]


@contextmanager
def hr_server() -> Iterator[tuple[str, object]]:
    async def seed() -> tuple[HrFixture, bytes]:
        async with hr_fixture() as data:
            _, batch = await prepare(data, context(data.employee.company_id))
            return data, batch.original

    data, original = asyncio.run(seed())
    ctx = context(data.employee.company_id)
    ctx = replace(ctx, permissions=ctx.permissions | {PermissionCode("admin.company.read")})
    app, resolver = application(data, ctx)
    app.state.hr_browser_original = original
    app.state.hr_browser_resolver = resolver
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_config=None, log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 15
            while not server.started:
                if not thread.is_alive() or time.monotonic() >= deadline:
                    raise RuntimeError("HR browser server failed to start.")
                time.sleep(0.02)
            yield f"http://127.0.0.1:{listener.getsockname()[1]}", app
        finally:
            server.should_exit = True
            thread.join(timeout=15)
            assert not thread.is_alive()


def test_hr_chromium_monthly_review_rep_replay_sod_and_mobile() -> None:
    from fastapi import FastAPI

    with hr_server() as (url, value), sync_playwright() as playwright:
        assert isinstance(value, FastAPI)
        app = value
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1050})
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            response = page.goto(url + "/ui/hr/cockpit")
            assert response is not None
            assert response.ok
            assert "no-store" in response.headers["cache-control"]
            page.locator("#competence").evaluate("element => element.value = '2026-10'")
            page.get_by_label("Token de acesso").fill(TOKEN)
            page.get_by_role("button", name="Conectar ao RH").click()
            expect(page.locator("#employee")).to_contain_text("Test Employee")
            expect(page.locator("#period-status")).to_have_text("Aguardando apuração")
            page.get_by_role("button", name="03 · Integração REP").click()
            expect(page.locator("#profile")).to_contain_text("galpao")
            page.locator("#afd").set_input_files(
                {
                    "name": "original.afd",
                    "mimeType": "text/plain",
                    "buffer": app.state.hr_browser_original,
                }
            )
            page.get_by_role("button", name="Validar e importar AFD").click()
            expect(page.locator("#import-result")).to_contain_text("4 marcações incluídas")
            page.locator("#afd").set_input_files(
                {
                    "name": "replay.afd",
                    "mimeType": "text/plain",
                    "buffer": app.state.hr_browser_original,
                }
            )
            page.get_by_role("button", name="Validar e importar AFD").click()
            expect(page.locator("#import-result")).to_contain_text(
                "0 marcações incluídas · 4 replays"
            )
            page.get_by_role("button", name="01 · Conferência mensal").click()
            page.get_by_label("Referência da política").fill("RH-2026-1")
            page.get_by_role("button", name="Apurar e registrar ocorrências").click()
            expect(page.locator("#period-status")).to_contain_text("Em conferência")
            expect(page.locator("#days")).to_contain_text("8h06")
            expect(page.locator("#occurrences")).to_contain_text(
                "Saldo sem acordo de banco de horas"
            )
            expect(page.locator("#close")).to_be_enabled()
            page.get_by_text("Acordo de banco de horas", exact=True).click()
            page.get_by_label("Referência do acordo").fill("ACT-2026")
            page.locator("#bank-from").fill("2026-10-31")
            page.locator("#bank-until").fill("2026-12-31")
            page.get_by_role("button", name="Apurar e registrar ocorrências").click()
            expect(page.locator("#period-status")).to_contain_text("v2")
            expect(page.locator("#close")).to_be_enabled()
            page.get_by_role("button", name="Fechar competência").click()
            expect(page.locator("#notice")).to_contain_text("SOD_VIOLATION")
            artifacts = Path("test-results")
            artifacts.mkdir(exist_ok=True)
            page.screenshot(path=str(artifacts / "hr-cockpit-desktop.png"), full_page=True)
            resolver = app.state.hr_browser_resolver
            resolver.context = replace(
                resolver.context, principal=replace(resolver.context.principal, user_id=uuid4())
            )
            page.get_by_role("button", name="Fechar competência").click()
            expect(page.locator("#period-status")).to_have_text("Fechado")
            expect(page.locator("#bank-total")).to_have_text("0h06")
            expect(page.locator("#close")).to_be_disabled()
            page.get_by_role("button", name="Consultar marcações").click()
            expect(page.locator("#punches")).to_contain_text("REP-001")
            page.set_viewport_size({"width": 390, "height": 844})
            expect(page.get_by_role("heading", name="Pessoas e ponto", exact=True)).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            page.screenshot(path=str(artifacts / "hr-cockpit-mobile.png"), full_page=True)
            assert page.evaluate("Object.keys(localStorage).length") == 0
            assert page.evaluate("Object.keys(sessionStorage).length") == 0
            assert page.context.cookies() == []
            expect(page.locator("#token")).to_have_value("")
            page.get_by_role("button", name="Encerrar sessão").click()
            expect(page.locator("#access")).to_be_visible()
            assert not page.locator("#days").text_content()
            resolver.context = replace(
                resolver.context, permissions=frozenset({PermissionCode("admin.company.read")})
            )
            page.get_by_label("Token de acesso").fill(TOKEN)
            page.get_by_role("button", name="Conectar ao RH").click()
            expect(page.locator("#denied")).to_be_visible()
            assert errors == []
        finally:
            browser.close()
