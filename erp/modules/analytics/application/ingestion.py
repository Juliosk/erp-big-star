"""Ports and immutable refresh configuration for the independent BI worker."""

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID, uuid5

from erp.modules.analytics.application.read_models import AnalyticalEvidence
from erp.modules.analytics.domain.values import AnalyticsError, AnalyticsScope, Period


@dataclass(frozen=True, slots=True)
class RefreshSpec:
    company_id: UUID
    period: Period
    currency: str = "BRL"
    timezone: str = "America/Sao_Paulo"
    uom: str = "EA"

    def __post_init__(self) -> None:
        if not isinstance(self.uom, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,15}", self.uom):
            raise AnalyticsError("A normalized output UOM is required.")

    def scope(self, cutoff: datetime) -> AnalyticsScope:
        return AnalyticsScope(self.company_id, self.period, cutoff, self.currency, self.timezone)

    @property
    def id(self) -> UUID:
        return uuid5(
            self.company_id,
            f"M21:{self.period.start}:{self.period.end}:{self.currency}:{self.timezone}:{self.uom}",
        )


class AnalyticalSourcePort(Protocol):
    async def capture(self, spec: RefreshSpec, cutoff: datetime) -> AnalyticalEvidence: ...
