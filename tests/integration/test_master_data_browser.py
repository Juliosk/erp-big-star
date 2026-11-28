"""Real Chromium MDM journeys on desktop/mobile against the official API and PostgreSQL."""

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
from fastapi import FastAPI
from playwright.sync_api import expect, sync_playwright

from erp.apps.api.app import create_app
from erp.modules.admin.domain import Scope, ScopeType
from erp.platform.config import get_settings
from tests.integration.test_master_data_api import TOKEN, MdmResolver
from tests.integration.test_master_data_application import context
from tests.integration.test_master_data_repository import MdmFixture, mdm_fixture

pytestmark = [pytest.mark.integration, pytest.mark.browser]
ARTIFACTS = Path("test-results/commit-229-browser")


@contextmanager
def mdm_server() -> Iterator[tuple[str, FastAPI, MdmFixture, MdmResolver]]:
    # Seed and cleanup share one event loop. Uvicorn owns a separate Database/pool.
    with asyncio.Runner() as runner:
        fixture = mdm_fixture()
        data = runner.run(fixture.__aenter__())
        ctx = context(data.company_id)
        ctx = replace(ctx, scopes=ctx.scopes | {Scope(ScopeType.COMPANY, data.other_company_id)})
        resolver = MdmResolver(ctx)
        app = create_app(get_settings(), security_context_resolver=resolver)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            server = uvicorn.Server(uvicorn.Config(app, log_config=None, log_level="warning"))
            thread = threading.Thread(
                target=server.run, kwargs={"sockets": [listener]}, daemon=True
            )
            thread.start()
            try:
                deadline = time.monotonic() + 20
                while not server.started:
                    if not thread.is_alive() or time.monotonic() >= deadline:
                        raise RuntimeError("MDM browser server did not start.")
                    time.sleep(0.02)
                yield f"http://127.0.0.1:{listener.getsockname()[1]}", app, data, resolver
            finally:
                server.should_exit = True
                thread.join(timeout=20)
                assert not thread.is_alive()
                runner.run(fixture.__aexit__(None, None, None))


def test_mdm_chromium_partner_roles_addresses_bank_pix_tenant_and_mobile() -> None:
    with mdm_server() as (url, _app, data, _resolver), sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1080})
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            response = page.goto(url + "/ui/master-data/cockpit")
            assert response is not None
            assert response.ok
            assert response.headers["cache-control"] == "no-store"
            page.get_by_label("Token de acesso").fill(TOKEN)
            page.get_by_role("button", name="Conectar ao MDM").click()
            expect(page.locator("#workspace")).to_be_visible()
            page.locator("#company").select_option(str(data.company_id))
            expect(page.locator("#directory-empty")).to_be_visible()
            page.get_by_role("button", name="Novo parceiro", exact=True).click()
            page.locator("#new-document").fill("12.abc.345/01de-35")
            page.locator("#new-name").fill("Parceiro Chromium MDM")
            page.locator("#new-trade").fill("Integração de cadastro")
            page.locator("#new-roles").get_by_label("Fornecedor").check()
            page.locator("#partner-form").get_by_role(
                "button", name="Cadastrar parceiro", exact=True
            ).click()
            expect(page.locator("#identity-name")).to_have_text("Parceiro Chromium MDM")
            expect(page.locator("#identity-document")).to_contain_text("12ABC34501DE35")
            page.locator("#edit-name").fill("Parceiro Chromium Atualizado")
            page.get_by_role("button", name="Salvar dados mestre", exact=True).click()
            expect(page.locator("#identity-name")).to_have_text("Parceiro Chromium Atualizado")
            page.locator("#edit-roles").get_by_label("Transportadora").check()
            page.get_by_role("button", name="Salvar papéis", exact=True).click()
            expect(page.locator("#identity-roles")).to_contain_text("Transportadora")
            page.get_by_role("button", name="Endereços", exact=True).click()
            page.get_by_text("Adicionar endereço", exact=True).click()
            for identifier, value in {
                "address-code": "MATRIZ",
                "street": "Rua do Cadastro",
                "number": "15",
                "district": "Centro",
                "city": "São Paulo",
                "region": "SP",
                "postal-code": "01001-000",
            }.items():
                page.locator("#" + identifier).fill(value)
            page.locator("#address-primary").check()
            page.get_by_role("button", name="Vincular endereço", exact=True).click()
            expect(page.locator("#address-list")).to_contain_text("MATRIZ")
            page.get_by_role("button", name="Contas e PIX", exact=True).click()
            page.get_by_text("Cadastrar ou corrigir conta", exact=True).click()
            for identifier, value in {
                "bank-code": "001",
                "branch": "0001",
                "account-number": "000123456789",
                "account-digit": "09",
            }.items():
                page.locator("#" + identifier).fill(value)
            page.get_by_role("button", name="Salvar vínculo bancário", exact=True).click()
            expect(page.locator("#bank-summary")).to_contain_text("***6789")
            page.locator("#pix-value").fill("chromium-private@example.com")
            page.get_by_role("button", name="Vincular chave PIX", exact=True).click()
            expect(page.locator("#pix-list")).to_contain_text("EMAIL · ***")
            expect(page.locator("#pix-list")).not_to_contain_text("chromium-private@example.com")
            page.get_by_role("button", name="Consultar dados sensíveis", exact=True).click()
            expect(page.locator("#bank-summary")).to_contain_text("000123456789")
            expect(page.locator("#pix-list")).to_contain_text("chromium-private@example.com")
            page.get_by_role("button", name="Ocultar dados sensíveis", exact=True).click()
            expect(page.locator("#bank-summary")).not_to_contain_text("000123456789")
            ARTIFACTS.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(ARTIFACTS / "mdm-desktop.png"), full_page=True)
            # A stale revision is explained; the UI never silently retries/overwrites.
            current_id = page.locator("#partner-list button[aria-current=true]").get_attribute(
                "data-id"
            )
            assert current_id is not None
            partner = page.request.get(
                f"{url}/api/v1/master-data/partners/{current_id}",
                params={"company_id": str(data.company_id)},
                headers={"Authorization": f"Bearer {TOKEN}"},
            ).json()
            external = page.request.patch(
                f"{url}/api/v1/master-data/partners/{current_id}",
                params={"company_id": str(data.company_id)},
                headers={"Authorization": f"Bearer {TOKEN}", "If-Match": f'"{partner["version"]}"'},
                data={"legal_name": "Revisão concorrente"},
            )
            assert external.ok
            page.get_by_role("button", name="Dados mestre", exact=True).click()
            page.locator("#edit-name").fill("Não sobrescrever")
            page.get_by_role("button", name="Salvar dados mestre", exact=True).click()
            expect(page.locator("#notice")).to_contain_text("VERSION_CONFLICT")
            page.locator("#partner-list button[aria-current=true]").click()
            expect(page.locator("#identity-name")).to_have_text("Revisão concorrente")
            page.set_viewport_size({"width": 390, "height": 844})
            expect(page.get_by_role("button", name="Dados mestre", exact=True)).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            page.screenshot(path=str(ARTIFACTS / "mdm-mobile.png"), full_page=True)
            assert page.evaluate("localStorage.length") == 0
            assert page.evaluate("sessionStorage.length") == 0
            assert TOKEN not in page.content()
            assert page.locator("#token").input_value() == ""
            page.locator("#company").select_option(str(data.other_company_id))
            expect(page.locator("#directory-empty")).to_be_visible()
            expect(page.locator("#partner-detail")).to_be_hidden()
            assert "Revisão concorrente" not in page.locator("#identity-name").inner_text()
            assert "chromium-private@example.com" not in page.content()
            assert page.locator("#account-number").input_value() == ""
            page.get_by_role("button", name="Encerrar sessão", exact=True).click()
            expect(page.locator("#access")).to_be_visible()
            assert page.locator("#partner-list").inner_text() == ""
            assert not errors
        finally:
            browser.close()


def test_mdm_chromium_denied_profile_and_reload_do_not_persist_credentials() -> None:
    with mdm_server() as (url, _app, _data, resolver), sync_playwright() as playwright:
        assert resolver.context is not None
        resolver.context = replace(resolver.context, permissions=frozenset())
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        try:
            page.goto(url + "/ui/master-data/cockpit")
            page.get_by_label("Token de acesso").fill(TOKEN)
            page.get_by_role("button", name="Conectar ao MDM").click()
            expect(page.locator("#denied")).to_be_visible()
            expect(page.locator("#workspace")).to_be_hidden()
            ARTIFACTS.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(ARTIFACTS / "mdm-denied-mobile.png"), full_page=True)
            assert page.evaluate("localStorage.length + sessionStorage.length") == 0
            assert TOKEN not in page.content()
            page.reload()
            expect(page.locator("#access")).to_be_visible()
            assert page.locator("#token").input_value() == ""
        finally:
            browser.close()
