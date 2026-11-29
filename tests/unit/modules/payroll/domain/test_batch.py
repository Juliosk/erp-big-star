"""Closure maker/checker includes adjustments, historical authors and variable-event authors."""

from dataclasses import FrozenInstanceError, replace
from datetime import date
from typing import Any
from uuid import UUID

import pytest

from erp.modules.payroll.domain import (
    PayrollBatch,
    PayrollBatchStatus,
    PayrollEngine,
    PayrollError,
    PayrollSodError,
    brazil_2026,
)
from tests.unit.modules.payroll.samples import (
    ADJUSTER,
    CHECKER,
    COMPANY,
    MAKER,
    PERIOD,
    event,
    source,
)


def batch() -> PayrollBatch:
    return PayrollBatch(UUID(int=100), COMPANY, PERIOD, MAKER)


def test_return_for_review_preserves_every_author_and_never_reopens_closed_payroll() -> None:
    stub = PayrollEngine().calculate(source(), brazil_2026())
    pending = batch().with_stub(stub, MAKER).submit()
    draft = pending.return_for_review(ADJUSTER, "Conferir vínculo bancário")
    assert draft.status is PayrollBatchStatus.DRAFT
    assert draft.stubs == pending.stubs
    assert draft.contributors >= {MAKER, ADJUSTER}
    with pytest.raises(PayrollSodError):
        draft.submit().close(ADJUSTER)
    for immutable in (batch(), pending.close(CHECKER)):
        with pytest.raises(PayrollError):
            immutable.return_for_review(ADJUSTER, "Revisão")


def test_batch_closure_preserves_hashes_sources_and_emits_only_pure_payment_instructions() -> None:
    stub = PayrollEngine().calculate(source(), brazil_2026())
    original = batch()
    assert original.net_total == 0
    draft = original.with_stub(stub, ADJUSTER)
    pending = draft.submit()
    closed = pending.close(CHECKER)
    assert original.stubs == ()
    assert closed.version == 4
    assert closed.status is PayrollBatchStatus.CLOSED
    assert closed.net_total == stub.net
    (instruction,) = closed.payment_instructions()
    assert instruction.amount == stub.net
    assert instruction.stub_fingerprint == stub.fingerprint
    assert instruction.prepared_by == frozenset({MAKER, ADJUSTER})
    assert instruction.closed_by == CHECKER
    with pytest.raises(FrozenInstanceError):
        closed.version = 20  # type: ignore[misc]


def test_sod_includes_replaced_calculators_variable_authors_and_every_adjuster() -> None:
    stub = PayrollEngine().calculate(source(variables=(event(),)), brazil_2026())
    calculator = UUID(int=30)
    former_adjuster = UUID(int=31)
    draft = batch().with_stub(stub, former_adjuster)
    replacement = PayrollEngine().calculate(source(prepared_by=calculator), brazil_2026())
    pending = draft.with_stub(replacement, UUID(int=32)).submit()
    assert len(pending.stubs) == 1
    for actor in (MAKER, ADJUSTER, calculator, former_adjuster, UUID(int=32)):
        with pytest.raises(PayrollSodError):
            pending.close(actor)
    assert pending.close(CHECKER).status is PayrollBatchStatus.CLOSED


def test_transitions_scope_and_identity_uniqueness() -> None:
    stub = PayrollEngine().calculate(source(), brazil_2026())
    for invalid in (batch(), batch().with_stub(stub, MAKER)):
        with pytest.raises(PayrollError):
            invalid.close(CHECKER)
        with pytest.raises(PayrollError):
            invalid.payment_instructions()
    with pytest.raises(PayrollError):
        batch().submit()
    with pytest.raises(PayrollError):
        batch().with_stub(None, MAKER)  # type: ignore[arg-type]
    pending = batch().with_stub(stub, MAKER).submit()
    closed = pending.close(CHECKER)
    for frozen in (pending, closed):
        with pytest.raises(PayrollError):
            frozen.with_stub(stub, MAKER)
        with pytest.raises(PayrollError):
            frozen.submit()
    with pytest.raises(PayrollError):
        closed.close(CHECKER)
    for changes in ({"company_id": UUID(int=99)}, {"competence": date(2026, 10, 1)}):
        with pytest.raises(PayrollError):
            replace(pending, **changes)
    with pytest.raises(PayrollError):
        replace(pending, stubs=(stub, stub))
    other = source()
    other = replace(
        other,
        employee=replace(other.employee, employee_id=UUID(int=99)),
        attendance=replace(other.attendance, employee_id=UUID(int=99)),
    )
    other_stub = PayrollEngine().calculate(other, brazil_2026())
    with pytest.raises(PayrollError):
        replace(pending, stubs=(stub, other_stub))  # Different employee, duplicate slip ID.


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("status", "DRAFT"),
        ("stubs", []),
        ("stubs", (None,)),
        ("contributors", set()),
        ("contributors", frozenset({UUID(int=0)})),
        ("closed_by", CHECKER),
        ("status", PayrollBatchStatus.CLOSED),
    ],
)
def test_batch_invariants(field: str, bad: Any) -> None:
    with pytest.raises(PayrollError):
        replace(batch(), **{field: bad})


def test_closed_constructor_requires_independent_approver() -> None:
    stub = PayrollEngine().calculate(source(), brazil_2026())
    pending = batch().with_stub(stub, MAKER).submit()
    with pytest.raises(PayrollError):
        replace(pending, status=PayrollBatchStatus.CLOSED)


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("company_id", UUID(int=0)),
        ("payment_date", None),
        ("payment_date", date(2026, 10, 31)),
        ("prepared_by", set()),
        ("prepared_by", frozenset()),
        ("prepared_by", frozenset({UUID(int=0)})),
        ("closed_by", MAKER),
        ("stub_fingerprint", None),
        ("stub_fingerprint", "x" * 64),
    ],
)
def test_payment_contract_cannot_forge_scope_evidence_or_sod(field: str, bad: Any) -> None:
    (instruction,) = (
        batch()
        .with_stub(PayrollEngine().calculate(source(), brazil_2026()), MAKER)
        .submit()
        .close(CHECKER)
        .payment_instructions()
    )
    with pytest.raises(PayrollError):
        replace(instruction, **{field: bad})
