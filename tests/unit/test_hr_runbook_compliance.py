"""Executable operational contract for the M20 runbook and closure report."""

import ast
import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any, cast
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest
from fastapi.routing import APIRoute

from erp.modules.hr.api.routes import router
from erp.modules.hr.application.permissions import hr_permission_registry
from erp.modules.hr.domain import AttendanceCalculator, RawClockPunch, WorkInterval, WorkSchedule

ROOT = Path(__file__).resolve().parents[2]
RUNBOOK = ROOT / "docs" / "hr-runbook.md"
REPORT = ROOT / "docs" / "hr-closure.md"
HR = ROOT / "erp" / "modules" / "hr"


def section(title: str) -> str:
    content = RUNBOOK.read_text(encoding="utf-8")
    headings = list(re.finditer(r"^(#{1,3}) (.+)$", content, re.MULTILINE))
    current = next((item for item in headings if item[2] == title), None)
    assert current is not None, f"Missing operational section: {title}"
    end = next(
        (
            item.start()
            for item in headings
            if item.start() > current.start() and len(item[1]) <= len(current[1])
        ),
        len(content),
    )
    return content[current.end() : end]


def normalized(content: str) -> str:
    return " ".join(content.casefold().split())


@pytest.mark.parametrize(
    ("title", "required"),
    [
        (
            "Acesso e proteção de dados",
            (
                "company_id",
                "Cache-Control: no-store",
                "memória",
                "Local Storage",
                "Session Storage",
                "filial",
                "DEV_AUTH_ACTOR_ID",
            ),
        ),
        (
            "REP agnóstico, Control iD e AFD",
            (
                "Portaria MTP 671/2021",
                "REP-C",
                "REP-A",
                "REP-P",
                "HR_REP_PROFILES_JSON",
                "ISO-8859-1/CRLF",
                "16 MiB",
                "CRC",
                "KERMIT",
                "get_afd.fcgi",
                "mode=671",
                "headerTop=true",
                "logout",
                "HTTPS",
                "push_actor_id",
                "firmware",
            ),
        ),
        (
            "API operacional e revisões",
            (
                "company_id",
                "Bearer",
                "page_size",
                "If-Match",
                "ETag",
                "428",
                "SHA-256",
                "rep_serial, nsr",
                "revisão vigente",
            ),
        ),
        (
            "Regras de apuração implementadas",
            (
                "5 minutos por marca",
                "10 minutos no total diário",
                "desvios absolutos",
                "22:00\u201305:00",
                "52 minutos e 30 segundos",
                "3600 / 3150",
                "REVIEW",
                "APPLY",
                "EXCLUDE",
                "justificativa",
                "SAME_MONTH",
                "INDIVIDUAL_WRITTEN",
                "COLLECTIVE",
                "allow_debits",
            ),
        ),
        (
            "Ocorrências, banco de horas e SoD",
            (
                "SOD_VIOLATION",
                "preparador",
                "autor de ajuste",
                "segundo usuário",
                "não insere batidas sintéticas",
                "somente fechar",
                "TimePeriodClosed",
                "AuditEvent",
                "Outbox",
                "mesma transação PostgreSQL",
                "rollback",
                "request/correlation IDs",
            ),
        ),
        (
            "Contingência operacional",
            (
                "último NSR",
                "arquivos originais",
                "SHA-256",
                "company_id, rep_serial, nsr",
                "NSR conflitante",
                "correlation ID",
                "Audit/Outbox",
                "rollback",
                "late_employee_ids",
                "Não reabra",
            ),
        ),
        (
            "Pendências e limites do encerramento",
            (
                "HR-PILOT-001",
                "Equipamento real",
                "HR-PILOT-002",
                "P7S",
                "PENDENTE",
                "NOT_PERFORMED",
                "AEJ",
                "FORA DO SLICE",
                "Folha",
                "férias",
                "benefícios",
                "regimes especiais",
                "hr-closure.md",
            ),
        ),
    ],
    ids=[
        "security",
        "rep-adapters",
        "http-concurrency",
        "clt-rules",
        "sod-atomicity",
        "recovery",
        "pilot-gates",
    ],
)
def test_runbook_covers_each_operational_responsibility(
    title: str, required: tuple[str, ...]
) -> None:
    content = normalized(section(title))
    missing = [item for item in required if normalized(item) not in content]
    assert missing == [], f"{title}: missing {missing}"


def test_runbook_documents_every_official_hr_route_and_method() -> None:
    documented = {
        (method, router.prefix + path)
        for methods, path in re.findall(
            r"^\| `([A-Z/]+) ([^`]+)`", section("API operacional e revisões"), re.MULTILINE
        )
        for method in methods.split("/")
    }
    actual = {
        (method, route.path)
        for route in router.routes
        if isinstance(route, APIRoute)
        for method in (route.methods or ())
    }
    assert documented == actual


def test_runbook_rbac_table_matches_the_authoritative_permission_registry() -> None:
    documented = set(
        re.findall(
            r"^\| `(hr\.[a-z_]+\.[a-z_]+)` \|", section("Acesso e proteção de dados"), re.MULTILINE
        )
    )
    assert documented == {str(permission.code) for permission in hr_permission_registry().all()}


def test_runbook_error_catalog_covers_hr_http_error_codes() -> None:
    codes = {
        keyword.value.value
        for path in (HR / "api").glob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call)
        for keyword in node.keywords
        if keyword.arg == "code"
        and isinstance(keyword.value, ast.Constant)
        and isinstance(keyword.value.value, str)
    }
    assert codes
    catalog = section("Catálogo de falhas e recuperação")
    documented = set(re.findall(r"`([A-Z][A-Z0-9_]+)`", catalog))
    assert codes <= documented, f"Undocumented HTTP errors: {codes - documented}"


def test_runbook_occurrence_matrix_matches_real_blocking_flags() -> None:
    actual: dict[str, bool] = {}
    source = ast.parse((HR / "application" / "attendance.py").read_text(encoding="utf-8"))
    for node in ast.walk(source):
        if (
            not isinstance(node, ast.Call)
            or not isinstance(node.func, ast.Name)
            or node.func.id != "_occurrence"
        ):
            continue
        flag = next(keyword.value for keyword in node.keywords if keyword.arg == "blocking")
        assert isinstance(flag, ast.Constant)
        assert isinstance(flag.value, bool)
        for value in ast.walk(node.args[0]):
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                actual[value.value] = flag.value
    documented = {
        code: flag == "Sim"
        for code, flag in re.findall(
            r"^\| `([A-Z_]+)` \| (Sim|Não) \|", section("Matriz de ocorrências"), re.MULTILINE
        )
    }
    assert actual
    assert documented == actual


def examples() -> list[dict[str, Any]]:
    match = re.search(
        r"```json\s*\n(.*?)\n```", section("Exemplos executáveis de apuração"), re.DOTALL
    )
    assert match is not None
    values = cast(list[dict[str, Any]], json.loads(match[1]))
    assert {item["id"] for item in values} == {
        "tolerancia_dentro_dos_dois_limites",
        "limite_por_marca_excedido",
        "limite_diario_excedido",
        "noturno_com_prorrogacao_em_revisao",
    }
    return values


@pytest.mark.parametrize("example", examples(), ids=lambda value: str(value["id"]))
def test_documented_examples_execute_against_the_public_attendance_calculator(
    example: dict[str, Any],
) -> None:
    company_id, employee_id = UUID(int=1), UUID(int=2)
    schedule = WorkSchedule(
        company_id,
        employee_id,
        date.fromisoformat(example["work_date"]),
        ZoneInfo(example["zone"]),
        tuple(
            WorkInterval(datetime.fromisoformat(start), datetime.fromisoformat(end))
            for start, end in example["planned"]
        ),
    )
    punches = tuple(
        RawClockPunch(company_id, employee_id, "REP-DOC", index, datetime.fromisoformat(stamp))
        for index, stamp in enumerate(example["punches"], start=1)
    )
    result = AttendanceCalculator().calculate(schedule, punches)
    assert {
        "worked_seconds": result.worked_seconds,
        "credited_seconds": result.credited_seconds,
        "night_seconds": result.night_seconds,
        "pending_night_extension_seconds": result.pending_night_extension_seconds,
        "night_equivalent_seconds": str(result.night_equivalent_seconds),
    } == example["expected"]


def test_hr_documentation_links_resolve_within_the_repository() -> None:
    for path in (RUNBOOK, REPORT):
        for target in re.findall(r"\]\(([^)]+)\)", path.read_text(encoding="utf-8")):
            if target.startswith("https://"):
                continue
            resolved = (path.parent / target.split("#", maxsplit=1)[0]).resolve()
            assert resolved.is_relative_to(ROOT)
            assert resolved.exists(), f"Broken documentation link: {path.name} -> {target}"


def test_closure_report_records_scope_quality_gates_and_unresolved_pilot_requirements() -> None:
    report = normalized(REPORT.read_text(encoding="utf-8"))
    required = (
        "222\u2013226",
        "hr-runbook.md",
        "0063 → 0062 → 0063",
        "compare_metadata",
        "compare_type",
        "compare_server_default",
        "erp_audit_226",
        "alembic current",
        "alembic check",
        "ruff check .",
        "mypy erp tests migrations",
        "pytest --import-mode=importlib",
        "--cov-branch",
        "commit-226-global-coverage.json",
        "HR-PILOT-001",
        "HR-PILOT-002",
        "PENDENTE",
        "NOT_PERFORMED",
        "FORA DO SLICE",
        "AEJ",
        "Folha",
    )
    assert [fragment for fragment in required if normalized(fragment) not in report] == []
