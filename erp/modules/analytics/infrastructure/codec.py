"""Versioned, exact JSON codec for immutable analytical evidence and reports."""

import hashlib
import json
from collections.abc import Callable
from dataclasses import fields, is_dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any
from uuid import UUID

from erp.modules.analytics.application.read_models import AnalyticalEvidence, AnalyticalProjection
from erp.modules.analytics.domain.facts import (
    AttendanceFact,
    BankPositionFact,
    Channel,
    OpenItemFact,
    OrderCohortFact,
    OrderOutcome,
    PayrollExpenseFact,
    ProductionDueFact,
    ProductionState,
    ProductionYieldFact,
    RevenueEntry,
)
from erp.modules.analytics.domain.metrics import KPI, Issue, KPIReport, MetricCode
from erp.modules.analytics.domain.values import (
    AnalyticsError,
    AnalyticsScope,
    FactKey,
    FactSet,
    Period,
    Source,
)

TYPES: dict[str, Any] = {
    cls.__name__: cls
    for cls in (
        AnalyticalEvidence,
        AnalyticalProjection,
        AnalyticsScope,
        Period,
        FactKey,
        FactSet,
        RevenueEntry,
        OrderCohortFact,
        ProductionDueFact,
        ProductionYieldFact,
        OpenItemFact,
        BankPositionFact,
        PayrollExpenseFact,
        AttendanceFact,
        KPI,
        KPIReport,
        Channel,
        Source,
        OrderOutcome,
        ProductionState,
        MetricCode,
        Issue,
    )
}


def _encode(value: Any) -> Any:
    if isinstance(value, StrEnum):
        return {"type": type(value).__name__, "value": value.value}
    if value is None or type(value) in (str, int, bool):
        return value
    if isinstance(value, UUID | Decimal | date):
        return {
            "type": type(value).__name__,
            "value": value.isoformat() if isinstance(value, date) else str(value),
        }
    if isinstance(value, tuple):
        return [_encode(v) for v in value]
    if is_dataclass(value) and not isinstance(value, type) and type(value).__name__ in TYPES:
        return {
            "type": type(value).__name__,
            "fields": {f.name: _encode(getattr(value, f.name)) for f in fields(value)},
        }
    raise AnalyticsError("Unsupported analytical payload type.")


def _decode(value: Any) -> Any:
    if value is None or type(value) in (str, int, bool):
        return value
    if isinstance(value, list):
        return tuple(_decode(v) for v in value)
    if not isinstance(value, dict):
        raise AnalyticsError("Invalid analytical payload.")
    name = value["type"]
    scalars: dict[str, Callable[[Any], Any]] = {
        "UUID": UUID,
        "Decimal": Decimal,
        "date": date.fromisoformat,
        "datetime": datetime.fromisoformat,
    }
    if name in scalars:
        return scalars[name](value["value"])
    cls = TYPES[name]
    if issubclass(cls, StrEnum):
        return cls(value["value"])
    return cls(**{k: _decode(v) for k, v in value["fields"].items()})


def pack(value: AnalyticalEvidence | AnalyticalProjection) -> tuple[dict[str, Any], str]:
    payload = {"schema_version": 1, "data": _encode(value)}
    return payload, digest(payload)


def digest(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    if len(raw) > 16 * 1024 * 1024:
        raise AnalyticsError("Analytical evidence exceeds the bounded snapshot size.")
    return hashlib.sha256(raw).hexdigest()


def unpack[T: (AnalyticalEvidence, AnalyticalProjection)](
    payload: dict[str, Any], checksum: str, expected: type[T]
) -> T:
    try:
        if digest(payload) != checksum or payload["schema_version"] != 1:
            raise AnalyticsError("Analytical snapshot integrity/version mismatch.")
        result = _decode(payload["data"])
        if not isinstance(result, expected):
            raise AnalyticsError("Unexpected analytical snapshot type.")
        return result
    except KeyError, TypeError, ValueError, ArithmeticError, RecursionError:
        raise AnalyticsError("Invalid or corrupt analytical snapshot.") from None
