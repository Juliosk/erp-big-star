"""Real Chromium: central revisions, secret privacy, stale writes and company isolation."""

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
from erp.modules.admin.domain import AuthenticationLevel
from erp.modules.system_settings.application.permissions import READ
from tests.integration.test_hr_repository import HrFixture, hr_fixture
from tests.integration.test_system_settings_api import application, context

pytestmark = [pytest.mark.integration, pytest.mark.browser]
ARTIFACTS = Path("test-results/commit-234-browser")


class Resolver:
    def __init__(self, data: HrFixture) -> None:
        ctx = context(data.employee.company_id)
        self.contexts = {
            "settings-admin": ctx,
            "settings-viewer": replace(ctx, permissions=frozenset({READ})),
            "settings-denied": replace(ctx, permissions=frozenset()),
            "settings-level-one": replace(
                ctx,
                principal=replace(ctx.principal, authentication_level=AuthenticationLevel.LEVEL_1),
            ),
        }

    async def resolve(self, access_token: str) -> SecurityContext | None:
        return self.contexts.get(access_token)


@contextmanager
def server() -> Iterator[tuple[str, HrFixture]]:
    with asyncio.Runner() as runner:
        fixture = hr_fixture()
        data = runner.run(fixture.__aenter__())
        prepared, _ = application(data)
        # A separate engine owns connections on the ASGI server thread/event loop.
        app = create_app(prepared.state.settings, security_context_resolver=Resolver(data))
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
                        raise RuntimeError("Settings test server failed to start.")
                    time.sleep(0.02)
                yield f"http://127.0.0.1:{listener.getsockname()[1]}", data
            finally:
                runtime.should_exit = True
                thread.join(20)
                assert not thread.is_alive()
                runner.run(fixture.__aexit__(None, None, None))


def connect(page: Page, data: HrFixture, token: str = "settings-admin") -> None:
    page.get_by_label("Token de acesso").fill(token)
    page.get_by_role("button", name="Conectar à Central", exact=True).click()
    expect(page.locator("#workspace")).to_be_visible()
    expect(page.locator("#token")).to_have_value("")
    page.get_by_label("Empresa de trabalho").fill(str(data.employee.company_id))
    page.get_by_role("button", name="Carregar empresa", exact=True).click()
    expect(page.locator("#notice")).to_contain_text("Empresa carregada")


def test_settings_chromium_revisions_secrets_conflicts_desktop_mobile() -> None:
    with server() as (url, data), sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1050})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        try:
            response = page.goto(url + "/ui/settings/cockpit")
            assert response is not None
            assert response.headers["cache-control"] == "no-store"
            connect(page, data)
            expect(page.locator("#groups button")).to_have_count(6)
            page.get_by_label("Nome de exibição", exact=True).fill("Big Star · Operação Central")
            page.get_by_label("Motivo da alteração", exact=False).fill(
                "Padronização da estação operacional"
            )
            page.get_by_role("button", name="Salvar nova revisão", exact=True).click()
            expect(page.locator("#revision")).to_have_text("REVISÃO 01")
            expect(page.locator("#history")).to_contain_text("Padronização da estação")
            other = browser.new_page()
            other.goto(url + "/ui/settings/cockpit")
            connect(other, data)
            page.get_by_label("Nome de exibição", exact=True).fill("Big Star · Empresa configurada")
            page.locator("#reason").fill("Atualização central de exibição")
            page.get_by_role("button", name="Salvar nova revisão", exact=True).click()
            expect(page.locator("#revision")).to_have_text("REVISÃO 02")
            expect(page.locator("#company-strip")).to_contain_text("Big Star · Empresa configurada")
            other.get_by_label("Nome de exibição", exact=True).fill("Escrita desatualizada")
            other.locator("#reason").fill("Tentativa de salvar revisão antiga")
            other.get_by_role("button", name="Salvar nova revisão", exact=True).click()
            expect(other.locator("#notice")).to_contain_text("VERSION_CONFLICT")
            other.close()
            page.get_by_role("button", name="Integrações", exact=False).click()
            expect(page.locator("#group-title")).to_have_text("Integrações")
            page.get_by_label("Token de acesso", exact=True).last.fill("never-render-private-value")
            page.locator("#reason").fill("Registro seguro da credencial da integração")
            page.get_by_role("button", name="Salvar nova revisão", exact=True).click()
            expect(page.locator("#revision")).to_have_text("REVISÃO 01")
            expect(page.locator("#field-access_token")).to_have_value("")
            expect(page.locator("#fields")).to_contain_text("Configurado · conteúdo protegido")
            assert "never-render-private-value" not in page.content()
            assert "settings-admin" not in page.content()
            page.get_by_role("button", name="Conectividade / Banco", exact=False).click()
            expect(page.locator("#field-primary_dialect")).to_be_disabled()
            expect(page.locator("#field-read_only")).to_be_disabled()
            page.get_by_role("button", name="Geral / Empresa", exact=False).click()
            expect(page.locator("#revision")).to_have_text("REVISÃO 02")
            ARTIFACTS.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(ARTIFACTS / "settings-desktop.png"), full_page=True)
            page.set_viewport_size({"width": 390, "height": 844})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(ARTIFACTS / "settings-mobile.png"), full_page=True)
            assert (
                page.evaluate(
                    "Object.keys(localStorage).length + Object.keys(sessionStorage).length"
                )
                == 0
            )
            assert browser.contexts[0].cookies() == []
            page.get_by_label("Empresa de trabalho").fill(str(data.other_company))
            expect(page.locator("#fields")).to_be_empty()
            expect(page.locator("#bootstrap")).to_be_empty()
            page.get_by_role("button", name="Carregar empresa", exact=True).click()
            expect(page.locator("#notice")).to_contain_text("RESOURCE_NOT_FOUND")
            page.get_by_role("button", name="Encerrar sessão", exact=True).click()
            expect(page.locator("#workspace")).to_be_hidden()
            assert errors == []
        finally:
            browser.close()


def test_settings_chromium_viewer_rbac_and_mfa() -> None:
    with server() as (url, data), sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        try:
            page.goto(url + "/ui/settings/cockpit")
            page.locator("#token").fill("settings-denied")
            page.get_by_role("button", name="Conectar à Central", exact=True).click()
            expect(page.locator("#notice")).to_contain_text("PERMISSION_DENIED")
            expect(page.locator("#workspace")).to_be_hidden()
            connect(page, data, "settings-viewer")
            expect(page.locator("#change-controls")).to_be_hidden()
            expect(page.locator("#field-display_name")).to_be_disabled()
            page.get_by_role("button", name="Encerrar sessão", exact=True).click()
            page.locator("#token").fill("settings-level-one")
            page.get_by_role("button", name="Conectar à Central", exact=True).click()
            page.locator("#company").fill(str(data.employee.company_id))
            page.locator("#load").click()
            expect(page.locator("#notice")).to_contain_text("STEP_UP_REQUIRED")
            expect(page.locator("#fields")).to_be_empty()
        finally:
            browser.close()
