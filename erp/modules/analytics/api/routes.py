"""Read-only analytical APIs: exact Decimal strings, scoped snapshots and strong ETags."""

import hashlib
import json
from datetime import UTC, date, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from erp.modules.admin.api.router import resolve_security_context
from erp.modules.admin.contracts import SecurityContext
from erp.modules.analytics.api.boundary import AnalyticsRoute
from erp.modules.analytics.api.schemas import (
    MetricsResponse,
    SnapshotPageResponse,
    SnapshotResponse,
)
from erp.modules.analytics.application.queries import AnalyticsQueryService
from erp.modules.analytics.domain.facts import Channel
from erp.modules.analytics.domain.metrics import SPECS, KPIReport, MetricCode
from erp.modules.analytics.domain.values import AnalyticsScope, Period
from erp.platform.errors import ApplicationError, ErrorEnvelope

router = APIRouter(
    prefix="/api/v1/analytics",
    tags=["analytics"],
    route_class=AnalyticsRoute,
    responses={s: {"model": ErrorEnvelope} for s in (401, 403, 404, 422, 500, 503)},
)
Context = Annotated[SecurityContext, Depends(resolve_security_context)]


def service(request: Request) -> AnalyticsQueryService:
    instance = getattr(request.app.state, "analytics", None)
    if not isinstance(instance, AnalyticsQueryService):
        raise ApplicationError(
            code="ANALYTICS_UNAVAILABLE",
            message="Analytical connection is not configured.",
            status_code=503,
        )
    return instance


Service = Annotated[AnalyticsQueryService, Depends(service)]


def scope(
    company_id: UUID,
    start: date,
    end: date,
    as_of: datetime | None = None,
    currency: Annotated[str, Query(pattern=r"^[A-Z]{3}$")] = "BRL",
    timezone: Annotated[str, Query(min_length=1, max_length=64)] = "America/Sao_Paulo",
) -> AnalyticsScope:
    return AnalyticsScope(
        company_id, Period(start, end), as_of or datetime.now(UTC), currency, timezone
    )


Scope = Annotated[AnalyticsScope, Depends(scope)]


def codes(metric: Annotated[list[MetricCode] | None, Query()] = None) -> tuple[MetricCode, ...]:
    return tuple(metric) if metric is not None else tuple(MetricCode)


Codes = Annotated[tuple[MetricCode, ...], Depends(codes)]


def report_json(report: KPIReport) -> dict[str, Any]:
    s = report.scope
    return {
        "company_id": str(s.company_id),
        "period": {"start": s.period.start.isoformat(), "end": s.period.end.isoformat()},
        "as_of": s.as_of.isoformat(),
        "currency": s.currency,
        "timezone": s.timezone,
        "metrics": [
            {
                "code": m.code.value,
                "area": m.area.value,
                "unit": m.unit.value,
                "value": None if m.value is None else format(m.value, "f"),
                "status": m.status,
                "dimensions": dict(m.dimensions),
                "issues": [i.value for i in m.issues],
                "definition_version": m.definition_version,
            }
            for m in report.metrics
        ],
    }


def conditional(
    data: dict[str, Any], request: Request, response: Response
) -> dict[str, Any] | Response:
    etag = (
        '"'
        + hashlib.sha256(
            json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        + '"'
    )
    response.headers["ETag"] = etag
    # Authorization and filtering always precede conditional responses.
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "no-store"})
    return data


@router.get("/metrics", response_model=MetricsResponse)
@router.get("/cockpit", response_model=MetricsResponse)
async def metrics(
    context: Context,
    service: Service,
    scope: Scope,
    codes: Codes,
    request: Request,
    response: Response,
    channel: Channel | None = None,
    uom: Annotated[str, Query(pattern=r"^[A-Z][A-Z0-9_]{0,15}$")] = "EA",
) -> dict[str, Any] | Response:
    evidence_id, report = await service.metrics(
        context, scope, codes=codes, channel=channel, uom=uom
    )
    return conditional({"evidence_id": str(evidence_id), **report_json(report)}, request, response)


@router.get("/snapshots", response_model=SnapshotPageResponse)
async def snapshots(
    context: Context,
    service: Service,
    scope: Scope,
    codes: Codes,
    request: Request,
    response: Response,
    channel: Channel | None = None,
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dict[str, Any] | Response:
    rows = await service.snapshots(
        context, scope, codes=codes, channel=channel, offset=(page - 1) * page_size, limit=page_size
    )
    return conditional(
        {
            "items": [
                {
                    "id": str(p.id),
                    "version": p.version,
                    "evidence_id": str(p.evidence_id),
                    "uom": p.uom,
                    **report_json(p.report),
                }
                for p in rows
            ],
            "page": page,
            "page_size": page_size,
        },
        request,
        response,
    )


@router.get("/snapshots/{snapshot_id}", response_model=SnapshotResponse)
async def snapshot(
    snapshot_id: UUID,
    context: Context,
    service: Service,
    scope: Scope,
    codes: Codes,
    request: Request,
    response: Response,
    channel: Channel | None = None,
    version: Annotated[int | None, Query(ge=1, le=2147483647)] = None,
) -> dict[str, Any] | Response:
    p = await service.snapshot(
        context, scope, snapshot_id, codes=codes, channel=channel, version=version
    )
    return conditional(
        {
            "id": str(p.id),
            "version": p.version,
            "evidence_id": str(p.evidence_id),
            "uom": p.uom,
            **report_json(p.report),
        },
        request,
        response,
    )


@router.get("/catalog", response_model=None)
async def catalog(
    context: Context,
    service: Service,
    scope: Scope,
    codes: Codes,
    request: Request,
    response: Response,
) -> dict[str, Any] | Response:
    await service.require(context, scope, codes)
    return conditional(
        {
            "items": [
                {
                    "code": c.value,
                    "area": SPECS[c][0].value,
                    "unit": SPECS[c][1].value,
                    "definition_version": 1,
                }
                for c in codes
            ]
        },
        request,
        response,
    )
