"""Framework-neutral JSON contracts; sensitive banking snapshots never enter cockpit views."""

from dataclasses import fields, is_dataclass
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID

from erp.modules.payroll.application.operations import OperationalRevision
from erp.modules.payroll.domain import PayrollBatch, PayStub


def public_data(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: public_data(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, tuple | frozenset | list):
        return [public_data(item) for item in value]
    if isinstance(value, dict):
        return {str(key): public_data(item) for key, item in value.items()}
    return value


def batch_view(batch: PayrollBatch, *, sensitive: bool = False) -> dict[str, Any]:
    result: dict[str, Any] = {
        "id": str(batch.id),
        "company_id": str(batch.company_id),
        "competence": batch.competence.isoformat(),
        "status": batch.status.value,
        "version": batch.version,
        "employee_count": len(batch.stubs),
        "prepared_by": str(batch.prepared_by),
        "closed_by": None if batch.closed_by is None else str(batch.closed_by),
        "stub_ids": [str(stub.source.id) for stub in batch.stubs],
    }
    if sensitive:
        result.update(
            net_total=str(batch.net_total), stubs=[stub_view(stub) for stub in batch.stubs]
        )
    return result


def stub_view(stub: PayStub) -> dict[str, Any]:
    return {
        "id": str(stub.source.id),
        "company_id": str(stub.source.employee.company_id),
        "employee_id": str(stub.source.employee.employee_id),
        "competence": stub.source.attendance.competence.isoformat(),
        "payment_date": stub.source.payment_date.isoformat(),
        "version": 1,
        "fingerprint": stub.fingerprint,
        "gross": str(stub.gross),
        "deductions": str(stub.deductions),
        "net": str(stub.net),
        "employer_charges": str(stub.employer_charges),
        "lines": public_data(stub.lines),
        "income_tax": public_data(stub.income_tax),
        "source_event_id": str(stub.source.attendance.event_id),
        "source_hash": stub.source.attendance.source_hash,
    }


def revision_view(record: OperationalRevision) -> dict[str, Any]:
    result: dict[str, Any] = {
        "id": str(record.id),
        "company_id": str(record.company_id),
        "kind": record.kind,
        "version": record.version,
        "status": record.status,
        "prepared_by": str(record.prepared_by),
        "approved_by": None if record.approved_by is None else str(record.approved_by),
    }
    if record.kind == "ENROLLMENT":
        result.update(
            {k: v for k, v in record.payload.items() if k not in {"bank_snapshot", "cpf"}}
        )
        result["cpf_masked"] = "***" + record.payload["cpf"][-2:]
        bank = record.payload["bank_snapshot"]
        result["bank_masked"] = "***" + bank["account_number"][-4:]
    else:
        result.update(record.payload)
    return result


__all__ = ["batch_view", "public_data", "revision_view", "stub_view"]
