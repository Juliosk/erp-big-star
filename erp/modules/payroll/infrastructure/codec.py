"""Lossless, allowlisted JSON snapshots; no pickle or dynamic imports."""

import hashlib
import json
from dataclasses import fields, is_dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Any
from uuid import UUID

from erp.modules.payroll.domain import (
    ClosedTimePeriodSnapshot,
    DeductionMethod,
    EmployeePayrollSnapshot,
    IncomeTaxResult,
    PayrollBatch,
    PayrollBatchStatus,
    PayrollError,
    PayrollInput,
    PayrollPolicy,
    PayrollTaxRules,
    PayStub,
    PayStubLine,
    ProgressiveTable,
    Rubric,
    RubricCatalog,
    RubricKind,
    TaxBand,
    VariablePayrollEvent,
)

CLASSES = {
    cls.__name__: cls
    for cls in (
        ClosedTimePeriodSnapshot,
        EmployeePayrollSnapshot,
        IncomeTaxResult,
        PayStub,
        PayStubLine,
        PayrollBatch,
        PayrollInput,
        PayrollPolicy,
        PayrollTaxRules,
        ProgressiveTable,
        Rubric,
        RubricCatalog,
        TaxBand,
        VariablePayrollEvent,
    )
}
ENUMS = {cls.__name__: cls for cls in (DeductionMethod, PayrollBatchStatus, RubricKind)}


def encode(value: Any) -> Any:
    if isinstance(value, StrEnum):
        return {"$enum": type(value).__name__, "value": value.value}
    if value is None or type(value) in (str, int, bool):
        return value
    if isinstance(value, Decimal):
        return {"$decimal": str(value)}
    if isinstance(value, UUID):
        return {"$uuid": str(value)}
    if type(value) is date:
        return {"$date": value.isoformat()}
    if isinstance(value, tuple):
        return {"$tuple": [encode(item) for item in value]}
    if isinstance(value, frozenset):
        return {"$set": [encode(item) for item in sorted(value, key=str)]}
    if (
        is_dataclass(value)
        and not isinstance(value, type)
        and CLASSES.get(type(value).__name__) is type(value)
    ):
        return {
            "$type": type(value).__name__,
            "fields": {f.name: encode(getattr(value, f.name)) for f in fields(value)},
        }
    raise PayrollError("Unsupported payroll snapshot value.")


def decode(value: Any) -> Any:
    if value is None or type(value) in (str, int, bool):
        return value
    if not isinstance(value, dict):
        raise PayrollError("Invalid payroll snapshot encoding.")
    try:
        if "$decimal" in value:
            return Decimal(value["$decimal"])
        if "$uuid" in value:
            return UUID(value["$uuid"])
        if "$date" in value:
            return date.fromisoformat(value["$date"])
        if "$enum" in value:
            return ENUMS[value["$enum"]](value["value"])
        if "$tuple" in value:
            return tuple(decode(item) for item in value["$tuple"])
        if "$set" in value:
            return frozenset(decode(item) for item in value["$set"])
        return CLASSES[value["$type"]](
            **{key: decode(item) for key, item in value["fields"].items()}
        )
    except (KeyError, TypeError, ValueError, ArithmeticError) as error:
        raise PayrollError("Invalid or incompatible payroll snapshot.") from error


def snapshot(value: object) -> dict[str, Any]:
    result = encode(value)
    if not isinstance(result, dict) or "$type" not in result:
        raise PayrollError("A registered payroll aggregate snapshot is required.")
    return result


def restored[T](payload: dict[str, Any], expected: type[T]) -> T:
    value = decode(payload)
    if not isinstance(value, expected):
        raise PayrollError("Unexpected payroll snapshot type.")
    return value


def digest(payload: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


__all__ = ["decode", "digest", "encode", "restored", "snapshot"]
