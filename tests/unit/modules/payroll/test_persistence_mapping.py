"""Reject corrupt/foreign snapshots without disabling PostgreSQL evidence guards."""

import asyncio
from datetime import date
from decimal import Decimal as D
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from erp.modules.payroll.domain import (
    PayrollBatch,
    PayrollEngine,
    PayrollError,
    PayrollInput,
    RubricCatalog,
    brazil_2026,
)
from erp.modules.payroll.domain.errors import (
    ImmutablePayrollError,
    PayrollConflictError,
    PayrollVersionConflictError,
)
from erp.modules.payroll.infrastructure.codec import decode, digest, encode, restored, snapshot
from erp.modules.payroll.infrastructure.common import constraints
from erp.modules.payroll.infrastructure.definition_repository import RubricCatalogRepository
from erp.modules.payroll.infrastructure.inbox_repository import PayrollInboxRepository
from erp.modules.payroll.infrastructure.models import (
    PayStubModel,
    RubricCatalogModel,
    TimePeriodInboxModel,
    VariableEventModel,
)
from erp.modules.payroll.infrastructure.pay_stub_repository import map_stub
from erp.modules.payroll.infrastructure.variable_repository import map_variable
from tests.unit.modules.payroll.samples import COMPANY, MAKER, PERIOD, event, source


@pytest.mark.parametrize("bad", [1.5, {}, [], object(), D("NaN"), PayrollInput])
def test_unsupported_snapshot_shapes_fail_closed(bad: Any) -> None:
    if isinstance(bad, D):
        with pytest.raises(PayrollError):
            restored(encode(bad), RubricCatalog)
    else:
        with pytest.raises(PayrollError):
            encode(bad)


@pytest.mark.parametrize(
    "payload",
    [
        [],
        1.5,
        {"$type": "os.system", "fields": {}},
        {"$uuid": "bad"},
        {"$date": "2026-99-99"},
        {"$enum": "RubricKind", "value": "WRONG"},
    ],
)
def test_decoder_never_dynamic_imports_or_accepts_malformed_types(payload: Any) -> None:
    with pytest.raises(PayrollError):
        decode(payload)


def test_json_snapshot_helpers_support_plain_scalars_and_reject_wrong_root_type() -> None:
    assert decode(encode(1)) == 1
    assert decode(encode(None)) is None
    assert decode(encode(date(2026, 1, 1))) == date(2026, 1, 1)
    with pytest.raises(PayrollError):
        restored(snapshot(brazil_2026()), RubricCatalog)
    with pytest.raises(PayrollError):
        snapshot(None)
    batch = PayrollBatch(uuid4(), COMPANY, PERIOD, MAKER)
    assert restored(snapshot(batch), PayrollBatch) == batch


def test_corrupt_payslip_or_variable_row_never_returns_foreign_payload() -> None:
    stub = PayrollEngine().calculate(source(), brazil_2026())
    bad_stub = PayStubModel(
        company_id=COMPANY,
        id=stub.source.id,
        employee_id=stub.source.employee.employee_id,
        competence=stub.source.attendance.competence,
        payment_date=stub.source.payment_date,
        fingerprint="f" * 64,
        payload=snapshot(stub),
    )
    with pytest.raises(PayrollError):
        map_stub(bad_stub)
    variable = event()
    bad_event = VariableEventModel(
        company_id=uuid4(),
        id=variable.id,
        employee_id=variable.employee_id,
        competence=variable.competence,
        rubric_code=variable.rubric_code,
        version=1,
        payload=snapshot(variable),
    )
    with pytest.raises(PayrollError):
        map_variable(bad_event)


@pytest.mark.parametrize("corruption", ["hash", "version", "tenant"])
def test_catalog_corruption_is_rejected_before_returning_data(corruption: str) -> None:
    async def scenario() -> None:
        catalog = source().catalog
        payload = snapshot(catalog)
        row = RubricCatalogModel(
            company_id=COMPANY,
            id=uuid4(),
            version=1 if corruption != "version" else 2,
            payload=payload,
            payload_hash="f" * 64 if corruption == "hash" else digest(payload),
        )
        session = AsyncMock()
        session.scalar.return_value = row
        with pytest.raises(PayrollError):
            await RubricCatalogRepository(
                session, company_id=uuid4() if corruption == "tenant" else COMPANY
            ).get(row.id)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("message", "versioned", "expected"),
    [
        ("payroll_immutable", False, ImmutablePayrollError),
        ("duplicate", True, PayrollVersionConflictError),
        ("duplicate", False, PayrollConflictError),
        ("fk", True, PayrollConflictError),
    ],
)
def test_sql_conflicts_keep_domain_codes_and_never_end_the_callers_transaction(
    message: str, versioned: bool, expected: type[PayrollError]
) -> None:
    async def scenario() -> None:
        error: Any = RuntimeError(message)
        error.sqlstate = "23503" if message == "fk" else "23505"
        with pytest.raises(expected):
            async with constraints(versioned=versioned):
                raise IntegrityError("redacted SQL", {}, error)

    asyncio.run(scenario())


def test_inbox_corruption_rejected_on_read() -> None:
    from tests.unit.modules.payroll.event_samples import enriched

    async def scenario() -> None:
        envelope = enriched(COMPANY)
        payload = envelope.payload
        for corruption in ("hash", "scope"):
            row = TimePeriodInboxModel(
                company_id=COMPANY,
                event_id=envelope.message_id,
                period_id=uuid4(),
                employee_id=uuid4(),
                competence=date(2026, 11, 1),
                source_version=2,
                readiness="READY",
                payload=payload,
                payload_hash="f" * 64 if corruption == "hash" else digest(payload),
            )
            session = AsyncMock()
            session.scalar.return_value = row
            with pytest.raises(PayrollError):
                await PayrollInboxRepository(session, company_id=COMPANY).get(envelope.message_id)

    asyncio.run(scenario())
