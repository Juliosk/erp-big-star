"""Authenticated, read-only public M21 queries. No OLTP access or mutable snapshots."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import replace
from decimal import Decimal
from uuid import UUID

from erp.modules.admin.contracts import SecurityContext
from erp.modules.analytics.application.aggregation import aggregate
from erp.modules.analytics.application.permissions import AnalyticsAuthorization
from erp.modules.analytics.application.read_models import (
    AnalyticalProjection,
    AnalyticsNotFoundError,
    AnalyticsRepositoryPort,
)
from erp.modules.analytics.domain.facts import Channel
from erp.modules.analytics.domain.metrics import KPI, SPECS, Area, KPIReport, MetricCode
from erp.modules.analytics.domain.values import AnalyticsError, AnalyticsScope, identity

type CompanyTransaction = Callable[[UUID], AbstractAsyncContextManager[AnalyticsRepositoryPort]]


def select_metrics(
    report: KPIReport, codes: tuple[MetricCode, ...], channel: Channel | None
) -> KPIReport:
    rows = tuple(
        m
        for m in report.metrics
        if m.code in codes
        and (
            (channel is None and not any(k == "channel" for k, _ in m.dimensions))
            or (channel is not None and m.dimensions == (("channel", channel.value),))
        )
    )
    if not rows:
        raise AnalyticsError("The requested metric/channel combination is unavailable.")
    return KPIReport(report.scope, rows)


class AnalyticsQueryService:
    def __init__(
        self, transaction: CompanyTransaction, authorization: AnalyticsAuthorization
    ) -> None:
        self.transaction, self.authorization = transaction, authorization

    async def require(
        self,
        context: SecurityContext,
        scope: AnalyticsScope,
        codes: tuple[MetricCode, ...],
        channel: Channel | None = None,
    ) -> None:
        if (
            not codes
            or len(codes) != len(set(codes))
            or any(not isinstance(c, MetricCode) for c in codes)
        ):
            raise AnalyticsError("Select distinct, typed metric definitions.")
        if channel is not None and (
            not isinstance(channel, Channel)
            or any(SPECS[c][0] is not Area.COMMERCIAL for c in codes)
        ):
            raise AnalyticsError("A channel filter applies exclusively to commercial KPIs.")
        # Authorize before lookup: existence, gaps, history and metadata cannot enumerate
        # companies or reveal sensitive fields through query timing/error differences.
        probe = KPIReport(scope, tuple(KPI(scope, code, Decimal(0)) for code in codes))
        await self.authorization.require_report(context, probe)

    async def metrics(
        self,
        context: SecurityContext,
        scope: AnalyticsScope,
        *,
        codes: tuple[MetricCode, ...],
        channel: Channel | None = None,
        uom: str = "EA",
    ) -> tuple[UUID, KPIReport]:
        await self.require(context, scope, codes, channel)
        async with self.transaction(scope.company_id) as repository:
            evidence = await repository.latest_evidence(scope)
            if evidence is None:
                raise AnalyticsNotFoundError("No analytical evidence covers this period.")
            actual = replace(scope, as_of=evidence.scope.as_of)
            result = select_metrics(aggregate(evidence, actual, uom=uom), codes, channel)
            return evidence.id, result

    async def snapshots(
        self,
        context: SecurityContext,
        scope: AnalyticsScope,
        *,
        codes: tuple[MetricCode, ...],
        channel: Channel | None = None,
        offset: int = 0,
        limit: int = 25,
    ) -> tuple[AnalyticalProjection, ...]:
        await self.require(context, scope, codes, channel)
        if type(offset) is not int or type(limit) is not int or offset < 0 or not 1 <= limit <= 100:
            raise AnalyticsError("Bounded pagination is required.")
        async with self.transaction(scope.company_id) as repository:
            rows = await repository.list_projections(scope, offset=offset, limit=limit)
            return tuple(replace(p, report=select_metrics(p.report, codes, channel)) for p in rows)

    async def snapshot(
        self,
        context: SecurityContext,
        scope: AnalyticsScope,
        id_: UUID,
        *,
        codes: tuple[MetricCode, ...],
        channel: Channel | None = None,
        version: int | None = None,
    ) -> AnalyticalProjection:
        await self.require(context, scope, codes, channel)
        identity(id_)
        async with self.transaction(scope.company_id) as repository:
            projection = await repository.get_projection(id_, version=version)
            if projection is None or (
                projection.report.scope.period.start < scope.period.start
                or projection.report.scope.period.end > scope.period.end
                or projection.report.scope.as_of > scope.as_of
                or projection.report.scope.currency != scope.currency
                or projection.report.scope.timezone != scope.timezone
            ):
                raise AnalyticsNotFoundError("Snapshot unavailable in the requested scope.")
            return replace(projection, report=select_metrics(projection.report, codes, channel))
