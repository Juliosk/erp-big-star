"""Real Chromium: returns beside frozen payroll, discrepancies and desktop/mobile privacy."""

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
from erp.modules.payroll.application.permissions import PAYROLL_ESOCIAL_READ
from erp.modules.payroll.domain.esocial import EventType
from erp.modules.payroll.infrastructure.esocial_parser import EsocialReturnParser
from erp.platform.config import get_settings
from tests.integration.test_esocial_reconciliation import closed_fixture
from tests.integration.test_payroll_operations import OperationsFixture, ctx
from tests.unit.modules.payroll.esocial_samples import xml

pytestmark = [pytest.mark.integration, pytest.mark.browser]
ARTIFACTS = Path("test-results/commit-235-browser")


class Resolver:
    def __init__(self, data: OperationsFixture) -> None:
        context = ctx(data.company, data.maker)
        self.contexts = {
            "esocial-operator": context,
            "esocial-reader": replace(context, permissions=frozenset({PAYROLL_ESOCIAL_READ})),
            "esocial-denied": replace(context, permissions=frozenset()),
        }

    async def resolve(self, access_token: str) -> SecurityContext | None:
        return self.contexts.get(access_token)


@contextmanager
def server() -> Iterator[tuple[str, OperationsFixture, bytes]]:
    with asyncio.Runner() as runner:
        fixture = closed_fixture()
        data, _, content = runner.run(fixture.__aenter__())
        app = create_app(get_settings(), security_context_resolver=Resolver(data))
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
                        raise RuntimeError("eSocial browser server failed to start.")
                    time.sleep(0.02)
                yield f"http://127.0.0.1:{listener.getsockname()[1]}", data, content
            finally:
                runtime.should_exit = True
                thread.join(20)
                assert not thread.is_alive()
                runner.run(fixture.__aexit__(None, None, None))


def connect(page: Page, data: OperationsFixture, token: str = "esocial-operator") -> None:
    page.get_by_label("Token de acesso").fill(token)
    page.get_by_role("button", name="Conectar à Conferência", exact=True).click()
    expect(page.locator("#workspace")).to_be_visible()
    page.get_by_label("Empresa de trabalho").fill(str(data.company))
    page.get_by_label("Competência da remuneração").fill("2026-10")
    page.get_by_role("button", name="Carregar conferência", exact=True).click()
    expect(page.locator("#notice")).to_contain_text("Empresa e competência carregadas")


def test_esocial_chromium_import_reconcile_explicit_conflict_choice_and_immutable_history() -> None:
    with server() as (url, data, content), sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1080})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            response = page.goto(url + "/ui/payroll/esocial/cockpit")
            assert response is not None
            assert response.headers["cache-control"] == "no-store"
            connect(page, data)
            expect(page.locator("#token")).to_have_value("")
            page.locator("#file").set_input_files(
                {"name": "returns.xml", "mimeType": "application/xml", "buffer": content}
            )
            with page.expect_response(
                lambda r: "/returns/upload" in r.url and r.request.method == "POST"
            ) as upload:
                page.get_by_role("button", name="Importar retornos", exact=True).click()
            documents = upload.value.json()["items"]
            original = next(r["id"] for r in documents if r["event_type"] == "S-5001")
            expect(page.locator("#notice")).to_contain_text("5 retorno(s) importado(s)")
            page.get_by_role("button", name="Executar conferência", exact=True).click()
            expect(page.locator("#matched")).to_have_text("13")
            expect(page.locator("#report-status")).to_have_text("Cobertura parcial")
            expect(page.locator("#different")).to_have_text("0")
            employer = EsocialReturnParser().parse(content)[0].employer_registration
            changed = xml(EventType.INSS, employer=employer, base="101.00")
            page.locator("#file").set_input_files(
                {"name": "new-source.xml", "mimeType": "application/xml", "buffer": changed}
            )
            page.get_by_role("button", name="Importar retornos", exact=True).click()
            expect(page.locator("#notice")).to_contain_text("1 retorno(s) importado(s)")
            page.locator('input[value="' + original + '"]').uncheck()
            page.get_by_role("button", name="Executar conferência", exact=True).click()
            expect(page.locator("#report-status")).to_have_text("Divergências detectadas")
            expect(page.locator("#different")).to_have_text("1")
            expect(page.locator('tr[data-status="VALUE_MISMATCH"]')).to_contain_text("101,00")
            expect(page.locator("#reports button")).to_have_count(2)
            ARTIFACTS.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(ARTIFACTS / "esocial-desktop.png"), full_page=True)
            page.set_viewport_size({"width": 390, "height": 844})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(ARTIFACTS / "esocial-mobile.png"), full_page=True)
            assert (
                page.evaluate(
                    "Object.keys(localStorage).length + Object.keys(sessionStorage).length"
                )
                == 0
            )
            assert "52998224725" not in page.content()
            assert "esocial-operator" not in page.content()
            page.get_by_label("Empresa de trabalho").fill(str(data.hr.other_company))
            expect(page.locator("#checks")).to_be_empty()
            expect(page.locator("#reports")).to_be_empty()
            page.get_by_role("button", name="Carregar conferência", exact=True).click()
            expect(page.locator("#notice")).to_contain_text("RESOURCE_NOT_FOUND")
            page.get_by_role("button", name="Encerrar sessão", exact=True).click()
            expect(page.locator("#workspace")).to_be_hidden()
            assert errors == []
        finally:
            browser.close()


def test_esocial_chromium_rbac_reader_and_denied_mobile() -> None:
    with server() as (url, data, _), sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        try:
            page.goto(url + "/ui/payroll/esocial/cockpit")
            page.locator("#token").fill("esocial-denied")
            page.get_by_role("button", name="Conectar à Conferência", exact=True).click()
            expect(page.locator("#notice")).to_contain_text("PERMISSION_DENIED")
            expect(page.locator("#workspace")).to_be_hidden()
            connect(page, data, "esocial-reader")
            expect(page.locator("#upload-form")).to_be_hidden()
            expect(page.locator("#run-form")).to_be_hidden()
            assert (
                page.evaluate(
                    "Object.keys(localStorage).length + Object.keys(sessionStorage).length"
                )
                == 0
            )
        finally:
            browser.close()
