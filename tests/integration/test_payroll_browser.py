"""Real Chromium maker/checker payroll journey, desktop/mobile and memory-only credentials."""

import asyncio
import socket
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest
import uvicorn
from playwright.sync_api import Page, expect, sync_playwright
from sqlalchemy import select

from erp.apps.api.app import create_app
from erp.modules.admin.contracts import PermissionCode, SecurityContext
from erp.modules.finance.infrastructure.payroll_request import PayrollTreasuryConsumer
from erp.platform.config import get_settings
from erp.platform.messaging import MessageEnvelope
from erp.platform.outbox import OutboxEventModel
from tests.integration.test_payroll_operations import OperationsFixture, ctx, operations_fixture

pytestmark = [pytest.mark.integration, pytest.mark.browser]
ARTIFACTS = Path("test-results/commit-232-browser")


class BrowserResolver:
    def __init__(self, data: OperationsFixture):
        self.contexts = {
            "payroll-maker": ctx(data.company, data.maker),
            "payroll-checker": ctx(data.company, data.checker),
        }
        self.contexts["payroll-viewer"] = replace(
            ctx(data.company), permissions=frozenset({PermissionCode("payroll.batch.read")})
        )
        self.contexts["payroll-denied"] = replace(ctx(data.company), permissions=frozenset())

    async def resolve(self, access_token: str) -> SecurityContext | None:
        return self.contexts.get(access_token)


@contextmanager
def payroll_server() -> Iterator[tuple[str, OperationsFixture, asyncio.Runner]]:
    with asyncio.Runner() as runner:
        fixture = operations_fixture()
        data = runner.run(fixture.__aenter__())
        app = create_app(get_settings(), security_context_resolver=BrowserResolver(data))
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
                    if not thread.is_alive() or time.monotonic() > deadline:
                        raise RuntimeError("Payroll browser server failed to start.")
                    time.sleep(0.02)
                yield f"http://127.0.0.1:{listener.getsockname()[1]}", data, runner
            finally:
                server.should_exit = True
                thread.join(20)
                assert not thread.is_alive()
                runner.run(fixture.__aexit__(None, None, None))


def connect(page: Page, data: OperationsFixture, token: str) -> None:
    page.get_by_label("Token de acesso").fill(token)
    page.get_by_role("button", name="Conectar à Folha", exact=True).click()
    expect(page.locator("#workspace")).to_be_visible()
    page.get_by_label("Empresa de trabalho").fill(str(data.company))
    page.get_by_role("button", name="Carregar empresa", exact=True).click()
    expect(page.locator("#notice")).to_contain_text("Empresa carregada")


def test_payroll_chromium_calculation_checker_close_m12_and_responsive_privacy() -> None:
    with payroll_server() as (url, data, runner), sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1080})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            response = page.goto(url + "/ui/payroll/cockpit")
            assert response is not None
            assert response.headers["cache-control"] == "no-store"
            connect(page, data, "payroll-maker")
            expect(page.locator("#token")).to_have_value("")
            page.get_by_role("button", name="Tabelas e verbas", exact=True).click()
            page.get_by_role("button", name="Carregar referência 2026", exact=True).click()
            expect(page.locator("#tax-json")).not_to_have_value("")
            page.get_by_role("button", name="Registrar nova tabela", exact=True).click()
            expect(page.locator("#tables-list .record")).to_have_count(1)
            page.locator("#catalog-start").fill("2026-01-01")
            page.locator("#catalog-end").fill("2026-12-31")
            page.locator("#catalog-reference").fill("ACT/2026")
            page.get_by_role("button", name="Registrar catálogo", exact=True).click()
            expect(page.locator("#catalogs-list .record")).to_have_count(1)
            page.get_by_role("button", name="Vínculos e ponto", exact=True).click()
            page.locator("#cpf").fill("52998224725")
            page.get_by_role("button", name="Buscar contas próprias no MDM", exact=True).click()
            expect(page.locator("#bank option")).to_have_count(1)
            for field, value in {
                "salary": "3000",
                "monthly-hours": "220",
                "policy": "ACT/2026",
            }.items():
                page.locator("#" + field).fill(value)
            page.get_by_role("button", name="Preparar vínculo", exact=True).click()
            expect(page.locator("#enrollments")).to_contain_text("DRAFT")
            page.get_by_role("button", name="Aprovar vínculo", exact=True).click()
            expect(page.locator("#notice")).to_contain_text("SOD_VIOLATION")
            page.get_by_role("button", name="Receber período", exact=True).click()
            expect(page.locator("#period-list")).to_contain_text("CLASSIFICATION_REQUIRED")
            for field in (
                "overtime_50_seconds",
                "overtime_100_seconds",
                "night_overtime_50_seconds",
                "night_overtime_100_seconds",
                "absence_seconds",
                "absence_days",
                "lateness_seconds",
                "unpaid_rest_days",
                "dsr_rest_days",
            ):
                page.locator("#" + field).fill("0")
            page.locator("#dsr_workdays").fill("1")
            page.locator("#allocation-policy").fill("ACT/2026")
            page.locator("#classification-reason").fill("Conferência de ponto Chromium")
            page.get_by_role("button", name="Preparar classificação", exact=True).click()
            expect(page.locator("#classifications")).to_contain_text("DRAFT")
            page.get_by_role("button", name="Encerrar sessão", exact=True).click()
            connect(page, data, "payroll-checker")
            page.get_by_role("button", name="Vínculos e ponto", exact=True).click()
            page.get_by_role("button", name="Aprovar vínculo", exact=True).click()
            expect(page.locator("#enrollments")).to_contain_text("APPROVED")
            page.get_by_role("button", name="Aprovar classificação", exact=True).click()
            expect(page.locator("#classifications")).to_contain_text("APPROVED")
            page.get_by_role("button", name="Encerrar sessão", exact=True).click()
            connect(page, data, "payroll-maker")
            page.get_by_role("button", name="Lotes e holerites", exact=True).click()
            page.locator("#competence").fill("2026-10")
            page.get_by_role("button", name="Criar lote", exact=True).click()
            expect(page.locator("#batch-status")).to_have_text("DRAFT")
            page.locator("#payment-date").fill("2026-11-05")
            page.locator("#salary-days").fill("1")
            page.get_by_text("Histórico tributário da competência / caixa", exact=True).click()
            for field in (
                "previous_inss_base",
                "previous_cash_income",
                "previous_cash_legal_deductions",
                "previous_irrf_withheld",
                "other_legal_irrf_deductions",
            ):
                page.locator("#" + field).fill("0")
            page.locator("#history-reference").fill(
                "Histórico revisado pela DP, sem outras retenções"
            )
            page.get_by_role("button", name="Calcular holerite", exact=True).click()
            expect(page.locator("#net")).to_contain_text("92,50")
            page.get_by_role("button", name="Submeter à conferência", exact=True).click()
            expect(page.locator("#batch-status")).to_have_text("PENDING_APPROVAL")
            page.get_by_role("button", name="Aprovar e fechar", exact=True).click()
            expect(page.locator("#notice")).to_contain_text("SOD_VIOLATION")
            page.get_by_role("button", name="Encerrar sessão", exact=True).click()
            connect(page, data, "payroll-checker")
            page.get_by_role("button", name="Lotes e holerites", exact=True).click()
            page.locator("#batch-list button").first.click()
            page.get_by_role("button", name="Aprovar e fechar", exact=True).click()
            expect(page.locator("#batch-status")).to_have_text("CLOSED")

            async def receive() -> None:
                async with data.hr.database.session() as session:
                    event = await session.scalar(
                        select(OutboxEventModel).where(
                            OutboxEventModel.event_type == "PayrollPayableRequested",
                            OutboxEventModel.payload["company_id"].astext == str(data.company),
                        )
                    )
                    assert event is not None
                    envelope = MessageEnvelope.model_validate(event.payload)
                assert (await PayrollTreasuryConsumer(data.hr.database).consume(envelope)).processed

            with ThreadPoolExecutor(max_workers=1) as executor:
                executor.submit(runner.run, receive()).result(timeout=20)
            page.get_by_role("button", name="Atualizar", exact=True).click()
            expect(page.locator("#receipts")).to_contain_text("PENDING_APPROVAL")
            expect(page.locator("#stub-list")).not_to_contain_text("undefined")
            expect(page.locator("#stub-list")).to_contain_text("Salário")
            ARTIFACTS.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(ARTIFACTS / "payroll-desktop.png"), full_page=True)
            page.set_viewport_size({"width": 390, "height": 844})
            expect(page.locator("#net")).to_contain_text("92,50")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(ARTIFACTS / "payroll-mobile.png"), full_page=True)
            assert page.evaluate("Object.keys(localStorage).length") == 0
            assert page.evaluate("Object.keys(sessionStorage).length") == 0
            assert "payroll-checker" not in page.content()
            page.get_by_role("button", name="Encerrar sessão", exact=True).click()
            expect(page.locator("#workspace")).to_be_hidden()
            expect(page.locator("#stub-list")).to_be_empty()
            assert errors == []
        finally:
            browser.close()


def test_payroll_chromium_rbac_and_company_switch_clear_sensitive_views() -> None:
    with payroll_server() as (url, data, _runner), sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        try:
            page.goto(url + "/ui/payroll/cockpit")
            page.get_by_label("Token de acesso").fill("payroll-denied")
            page.get_by_role("button", name="Conectar à Folha", exact=True).click()
            expect(page.locator("#denied")).to_be_visible()
            expect(page.locator("#workspace")).to_be_hidden()
            page.reload()
            connect(page, data, "payroll-viewer")
            expect(page.locator("#batch-form")).to_be_hidden()
            expect(page.locator("#calculation")).to_be_hidden()
            page.locator("#company").fill(str(data.hr.other_company))
            expect(page.locator("#stub-list")).to_be_empty()
            page.get_by_role("button", name="Carregar empresa", exact=True).click()
            expect(page.locator("#notice")).to_contain_text("RESOURCE_NOT_FOUND")
            expect(page.locator("#batch-list")).to_be_empty()
            assert (
                page.evaluate(
                    "Object.keys(localStorage).length + Object.keys(sessionStorage).length"
                )
                == 0
            )
        finally:
            browser.close()
