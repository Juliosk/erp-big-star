"""Frozen read-model contracts and transactional ports; no persistence dependencies."""

import re
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from erp.modules.analytics.domain.facts import (
    AttendanceFact,
    BankPositionFact,
    OpenItemFact,
    OrderCohortFact,
    PayrollExpenseFact,
    ProductionDueFact,
    ProductionYieldFact,
    RevenueEntry,
)
from erp.modules.analytics.domain.metrics import KPIReport
from erp.modules.analytics.domain.values import AnalyticsError, AnalyticsScope, FactSet, identity


class AnalyticsConflictError(AnalyticsError):
    code = "ANALYTICS_CONFLICT"


class AnalyticsVersionConflictError(AnalyticsError):
    code = "VERSION_CONFLICT"


class AnalyticsNotFoundError(AnalyticsError):
    code = "ANALYTICS_NOT_FOUND"


@dataclass(frozen=True, slots=True, repr=False)
class AnalyticalEvidence:
    """One curated coverage window; missing sources are explicit, never inferred complete."""

    id: UUID
    scope: AnalyticsScope
    revenue: FactSet[RevenueEntry]
    orders: FactSet[OrderCohortFact]
    production_orders: FactSet[ProductionDueFact]
    production_yields: FactSet[ProductionYieldFact]
    payables: FactSet[OpenItemFact]
    receivables: FactSet[OpenItemFact] | None
    bank: FactSet[BankPositionFact] | None
    payroll: FactSet[PayrollExpenseFact]
    attendance: FactSet[AttendanceFact]

    def __post_init__(self) -> None:
        identity(self.id)
        if not isinstance(self.scope, AnalyticsScope) or any(
            not isinstance(facts, FactSet)
            for facts in (
                self.revenue,
                self.orders,
                self.production_orders,
                self.production_yields,
                self.payables,
                self.payroll,
                self.attendance,
            )
        ):
            raise AnalyticsError(
                "Typed scope and explicit completeness for every source are required."
            )
        if any(
            facts is not None and not isinstance(facts, FactSet)
            for facts in (self.receivables, self.bank)
        ):
            raise AnalyticsError(
                "Optional analytical sources must be typed or explicitly unavailable."
            )
        for facts, kind, position in (
            (self.revenue, RevenueEntry, False),
            (self.orders, OrderCohortFact, False),
            (self.production_orders, ProductionDueFact, False),
            (self.production_yields, ProductionYieldFact, False),
            (self.payables, OpenItemFact, True),
            (self.receivables, OpenItemFact, True),
            (self.bank, BankPositionFact, True),
            (self.payroll, PayrollExpenseFact, False),
            (self.attendance, AttendanceFact, False),
        ):
            if facts is not None:
                # The heterogeneous manifest is checked by each typed domain selector.
                facts.select(self.scope, kind, position=position)  # type: ignore[arg-type]
                if any(
                    f.key.observed_at > self.scope.as_of or not self.scope.period.contains(f.key.on)
                    for f in facts.facts
                ):
                    raise AnalyticsError("Evidence lies outside its declared coverage window.")


@dataclass(frozen=True, slots=True, repr=False)
class AnalyticalProjection:
    id: UUID
    evidence_id: UUID
    version: int
    uom: str
    report: KPIReport

    def __post_init__(self) -> None:
        identity(self.id)
        identity(self.evidence_id)
        if (
            not isinstance(self.report, KPIReport)
            or not isinstance(self.uom, str)
            or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,15}", self.uom)
        ):
            raise AnalyticsError("A typed report and normalized production UOM are required.")
        if type(self.version) is not int or not 1 <= self.version <= 2147483647:
            raise AnalyticsError("A positive projection version is required.")


class AnalyticsRepositoryPort(Protocol):
    async def add_evidence(self, evidence: AnalyticalEvidence, *, actor_id: UUID) -> None: ...
    async def get_evidence(self, evidence_id: UUID) -> AnalyticalEvidence | None: ...
    async def latest_evidence(self, scope: AnalyticsScope) -> AnalyticalEvidence | None: ...
    async def save_projection(
        self, projection: AnalyticalProjection, *, expected_version: int, actor_id: UUID
    ) -> None: ...
    async def get_projection(
        self, projection_id: UUID, *, version: int | None = None
    ) -> AnalyticalProjection | None: ...
    async def list_projections(
        self, scope: AnalyticsScope, *, offset: int, limit: int
    ) -> tuple[AnalyticalProjection, ...]: ...


type AnalyticsTransaction = Callable[[], AbstractAsyncContextManager[AnalyticsRepositoryPort]]
type AuthorizeReport = Callable[[KPIReport], Awaitable[None]]
