"""Deterministic cents, source scope, absent evidence and real XML hierarchy contracts."""

from dataclasses import replace
from datetime import date
from decimal import Decimal as D
from decimal import localcontext
from uuid import uuid4

import pytest

from erp.modules.payroll.domain.errors import PayrollScopeError
from erp.modules.payroll.domain.esocial import (
    CheckStatus,
    EsocialError,
    EsocialReconciliationEngine,
    EventType,
    PayrollEvidence,
    ReturnMetric,
    assessment,
    exact,
)
from erp.modules.payroll.infrastructure.esocial_parser import EsocialReturnParser
from tests.unit.modules.payroll.esocial_samples import CPF, metrics, xml


def evidence() -> PayrollEvidence:
    return PayrollEvidence(
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        CPF,
        date(2026, 10, 1),
        date(2026, 11, 5),
        "a" * 64,
        metrics(),
    )


def test_all_five_official_totalizers_compare_without_mixing_worker_employer_and_cash_month() -> (
    None
):
    source = evidence()
    returns = tuple(EsocialReturnParser().parse(xml(kind))[0] for kind in EventType)
    with localcontext() as context:
        context.prec = 3
        result = EsocialReconciliationEngine().reconcile(
            source.company_id, source.competence, (source,), returns
        )
    assert len(result.checks) == 13
    assert all(c.status is CheckStatus.MATCHED for c in result.checks)
    assert result.status == "INCOMPLETE"
    assert "RUBRIC_DETAIL_REQUIRES_SOURCE_S1200_S1210" in result.gaps
    assert all(CPF not in str(c) for c in result.checks)
    assert returns[1].period == "2026-11"
    assert {m.reference_period for m in returns[1].metrics} == {"2026-10"}


def test_differences_missing_items_ambiguity_and_rounding_are_explainable() -> None:
    source = evidence()
    engine = EsocialReconciliationEngine()
    bad = EsocialReturnParser().parse(xml(EventType.INSS, base="101.00"))[0]
    result = engine.reconcile(source.company_id, source.competence, (source,), (bad,))
    check = next(c for c in result.checks if c.metric == "INSS_BASE")
    assert (check.expected, check.actual, check.delta, check.status) == (
        D("100.00"),
        D("101.00"),
        D("1.00"),
        CheckStatus.VALUE_MISMATCH,
    )
    assert result.status == "DISCREPANCY_DETECTED"
    assert any(c.status is CheckStatus.MISSING_RETURN for c in result.checks)
    near = replace(
        bad,
        metrics=tuple(
            replace(m, value=D("100.01")) if m.name == "INSS_BASE" else m for m in bad.metrics
        ),
    )
    relaxed = engine.reconcile(
        source.company_id, source.competence, (source,), (near,), tolerance=D("0.01")
    )
    assert relaxed.checks[0].status is CheckStatus.MATCHED
    repeated = replace(bad, event_id="ID" + uuid4().hex)
    assert (
        engine.reconcile(source.company_id, source.competence, (source,), (bad, repeated))
        .checks[0]
        .status
        is CheckStatus.AMBIGUOUS
    )
    outsider = replace(bad, cpf="12345678909")
    result = engine.reconcile(source.company_id, source.competence, (source,), (outsider,))
    assert any(c.status is CheckStatus.MISSING_PAYROLL for c in result.checks)
    assert (
        engine.reconcile(source.company_id, source.competence, (), (bad,)).status
        == "DISCREPANCY_DETECTED"
    )


def test_missing_amount_is_not_zero_and_payment_dates_must_correspond() -> None:
    source = evidence()
    irrf = EsocialReturnParser().parse(xml(EventType.IRRF))[0]
    wrong = replace(
        irrf, metrics=tuple(replace(m, payment_date=date(2026, 11, 6)) for m in irrf.metrics)
    )
    result = EsocialReconciliationEngine().reconcile(
        source.company_id, source.competence, (source,), (wrong,)
    )
    assert any(c.status is CheckStatus.NOT_COMPARABLE for c in result.checks)
    absent = replace(EsocialReturnParser().parse(xml(EventType.FGTS))[0], metrics=())
    assert any(
        c.actual is None and c.status is CheckStatus.NOT_COMPARABLE
        for c in EsocialReconciliationEngine()
        .reconcile(source.company_id, source.competence, (source,), (absent,))
        .checks
    )
    annual = replace(irrf, period="2026", metrics=())
    assert (
        "ANNUAL_RETURN_OUTSIDE_MONTHLY_PAYROLL"
        in EsocialReconciliationEngine()
        .reconcile(source.company_id, source.competence, (source,), (annual,))
        .gaps
    )


@pytest.mark.parametrize(
    "value", [D("NaN"), D("Infinity"), D("-0.01"), D("0.001"), D("100000000000000"), 1.0]
)
def test_nonexact_money_is_rejected(value: object) -> None:
    with pytest.raises(EsocialError):
        exact(value)  # type: ignore[arg-type]


@pytest.mark.parametrize("period", ["2026-00", "2026-13", "26-10", "2026-10-01", "invalid"])
def test_invalid_periods(period: str) -> None:
    with pytest.raises(EsocialError):
        assessment(period)


@pytest.mark.parametrize(
    "changes",
    [
        {"event_type": "S-5001"},
        {"event_id": "invalid"},
        {"receipt": ""},
        {"cpf": None},
        {"employer_kind": "3"},
        {"employer_registration": "bad"},
        {"metrics": []},
        {"gaps": ["gap"]},
        {"gaps": ("not allowed!",)},
    ],
)
def test_totalizer_invariants(changes: dict) -> None:  # type: ignore[type-arg]
    original = EsocialReturnParser().parse(xml(EventType.INSS))[0]
    with pytest.raises(EsocialError):
        replace(original, **changes)


def test_engine_refuses_cross_company_duplicate_sources_and_unbounded_policy() -> None:
    source = evidence()
    engine = EsocialReconciliationEngine()
    with pytest.raises(PayrollScopeError):
        engine.reconcile(uuid4(), source.competence, (source,), ())
    with pytest.raises(EsocialError):
        engine.reconcile(source.company_id, source.competence, (source, source), ())
    with pytest.raises(EsocialError):
        engine.reconcile(source.company_id, source.competence, (source,), (), tolerance=D("0.02"))
    with pytest.raises(EsocialError):
        ReturnMetric("UNKNOWN", D(0), "2026-10")


@pytest.mark.parametrize(
    "changes",
    [
        {"company_id": "invalid"},
        {"cpf": "123"},
        {"competence": date(2026, 10, 2)},
        {"payment_date": date(2025, 1, 1)},
        {"fingerprint": "wrong"},
        {"values": []},
        {"values": ()},
        {"values": (("INSS_BASE", D(1)), ("INSS_BASE", D(2)))},
    ],
)
def test_frozen_payroll_source_invariants(changes: dict) -> None:  # type: ignore[type-arg]
    with pytest.raises(EsocialError):
        replace(evidence(), **changes)


def test_engine_scope_types_duplicate_returns_and_missing_metric_types() -> None:
    source = evidence()
    engine = EsocialReconciliationEngine()
    with pytest.raises(EsocialError):
        engine.reconcile(source.company_id, date(2026, 10, 2), (source,), ())
    with pytest.raises(EsocialError):
        engine.reconcile(source.company_id, source.competence, [], ())  # type: ignore[arg-type]
    value = EsocialReturnParser().parse(xml(EventType.INSS))[0]
    with pytest.raises(EsocialError):
        engine.reconcile(source.company_id, source.competence, (source,), (value, value))
    with pytest.raises(EsocialError):
        ReturnMetric("IRRF", D(0), "2026-10", "2026-11-05")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"not xml",
        b'<!DOCTYPE x [<!ENTITY e "bad">]><x>&e;</x>',
        b"<x/>",
        b"<eSocial><evtBasesTrab/></eSocial>",
        xml(EventType.INSS).replace(b"v_S_01_03_00", b"v_S_01_02_00"),
        xml(EventType.INSS).replace(b"100.00", b"100,00"),
        xml(EventType.INSS).replace(b"100.00", b"1e2"),
        xml(EventType.INSS).replace(b"100.00", b"-1.00"),
        xml(EventType.IRRF).replace(b"2026-11-05", b"2026-10-05"),
    ],
)
def test_parser_rejects_unsafe_namespace_numeric_and_cash_period_errors(content: bytes) -> None:
    with pytest.raises(EsocialError):
        EsocialReturnParser().parse(content)


def test_parser_preserves_unmapped_context_and_does_not_double_sum_irrf_summary() -> None:
    parser = EsocialReturnParser()
    base = xml(EventType.INSS).replace(b"108201", b"109901").replace(b"<tpValor>11", b"<tpValor>12")
    value = parser.parse(base)[0]
    assert "UNMAPPED_CP_CR:109901" in value.gaps
    assert "UNMAPPED_CP_BASE:12" in value.gaps
    assert all(m.name != "INSS_BASE" for m in value.metrics)
    irrf = xml(EventType.IRRF).replace(
        b"</ideTrabalhador>",
        b"<totInfoIR><consolidApurMen><vlrCRMen>999.00</vlrCRMen></consolidApurMen></totInfoIR></ideTrabalhador>",
    )
    assert next(m.value for m in parser.parse(irrf)[0].metrics if m.name == "IRRF") == 0


def test_optional_absent_fgts_deposit_is_explicit_gap_not_a_fabricated_zero() -> None:
    value = EsocialReturnParser().parse(
        xml(EventType.FGTS).replace(b"<dpsFGTS>8.00</dpsFGTS>", b"")
    )[0]
    assert "MISSING_FIELD:DPSFGTS" in value.gaps
    assert all(m.name != "FGTS" for m in value.metrics)


@pytest.mark.parametrize(
    "content",
    [
        b"<r>" + b"<x>" * 65 + b"</x>" * 65 + b"</r>",
        b"<r>" + b"<x/>" * 100001 + b"</r>",
        b"<r>" + b"".join(xml(EventType.INSS) for _ in range(101)) + b"</r>",
        b"<r>" + xml(EventType.INSS, id="ID" + "0" * 34) * 2 + b"</r>",
        xml(EventType.INSS).replace(
            b"</ideEvento>", b"</ideEvento><ideEvento><perApur>2026-10</perApur></ideEvento>"
        ),
        xml(EventType.INSS).replace(
            b"<vrDescSeg>", b'<vrDescSeg xmlns="https://untrusted.example">'
        ),
        xml(EventType.IRRF).replace(b"2026-11-05", b"not-a-date"),
        xml(EventType.COMPANY_FGTS).replace(b"<indExistInfo>1", b"<indExistInfo>4"),
    ],
    ids=[
        "depth",
        "nodes",
        "events",
        "duplicate-id",
        "duplicate-group",
        "namespace",
        "date",
        "movement",
    ],
)
def test_structural_bounds_duplicate_groups_and_spoofed_namespaces(content: bytes) -> None:
    with pytest.raises(EsocialError):
        EsocialReturnParser().parse(content)


def test_large_file_and_explicit_no_movement_semantics() -> None:
    with pytest.raises(EsocialError):
        EsocialReturnParser().parse(b"x" * (8 * 1024 * 1024 + 1))
    source = xml(EventType.COMPANY_FGTS)
    start = source.index(b"<ideEstab>")
    end = source.index(b"</ideEstab>") + len(b"</ideEstab>")
    empty = source[:start] + source[end:]
    empty = empty.replace(b"<indExistInfo>1", b"<indExistInfo>3")
    value = EsocialReturnParser().parse(empty)[0]
    assert {m.name: m.value for m in value.metrics} == {"FGTS_BASE": D("0.00"), "FGTS": D("0.00")}
