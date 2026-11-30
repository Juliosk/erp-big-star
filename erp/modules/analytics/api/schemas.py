"""Explicit public read contracts. Financial numbers are exact decimal strings."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from erp.modules.analytics.domain.metrics import Area, Issue, MetricCode, Unit


class PeriodResponse(BaseModel):
    start: date
    end: date


class MetricResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: MetricCode
    area: Area
    unit: Unit
    value: str | None = Field(pattern=r"^-?[0-9]+(?:\.[0-9]+)?$")
    status: Literal["AVAILABLE", "INCOMPLETE", "UNDEFINED"]
    dimensions: dict[str, str]
    issues: list[Issue]
    definition_version: Literal[1]


class MetricsResponse(BaseModel):
    company_id: UUID
    period: PeriodResponse
    as_of: datetime
    currency: str
    timezone: str
    evidence_id: UUID
    metrics: list[MetricResponse]


class SnapshotResponse(MetricsResponse):
    id: UUID
    version: int
    uom: str


class SnapshotPageResponse(BaseModel):
    items: list[SnapshotResponse]
    page: int
    page_size: int
