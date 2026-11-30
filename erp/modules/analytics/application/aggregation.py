"""Compose all sixteen KPI definitions from the isolated analytical read model."""

from dataclasses import replace
from uuid import UUID

from erp.modules.analytics.application.read_models import (
    AnalyticalEvidence,
    AnalyticalProjection,
    AnalyticsNotFoundError,
    AnalyticsTransaction,
    AuthorizeReport,
)
from erp.modules.analytics.domain.engines import (
    CommercialKPIEngine,
    FinanceKPIEngine,
    ManufacturingKPIEngine,
    PeopleKPIEngine,
)
from erp.modules.analytics.domain.facts import Channel
from erp.modules.analytics.domain.metrics import (
    Area,
    Issue,
    KPIReport,
    MetricCode,
    measure,
)
from erp.modules.analytics.domain.values import ZERO, AnalyticsError, AnalyticsScope, FactSet


def aggregate(evidence: AnalyticalEvidence, scope: AnalyticsScope, *, uom: str) -> KPIReport:
    coverage = evidence.scope
    if (
        scope.company_id != coverage.company_id
        or scope.currency != coverage.currency
        or scope.timezone != coverage.timezone
        or scope.as_of != coverage.as_of
        or scope.period.start < coverage.period.start
        or scope.period.end > coverage.period.end
    ):
        raise AnalyticsError("Query must stay within the evidence's tenant, cutoff and coverage.")
    commercial = CommercialKPIEngine().calculate(scope, evidence.revenue, evidence.orders)
    manufacturing = ManufacturingKPIEngine().calculate(
        scope, evidence.production_orders, evidence.production_yields, uom=uom
    )
    # Historical stock positions cannot be reconstructed from a later position.
    same_position = scope.period.end == coverage.period.end
    finance = FinanceKPIEngine().calculate(
        scope,
        evidence.payables if same_position else FactSet((), False),
        evidence.receivables if same_position else None,
        evidence.bank if same_position else None,
    )
    if scope.period.calendar_months is not None:
        people = PeopleKPIEngine().calculate(
            scope,
            evidence.payroll,
            evidence.attendance,
            net_revenue=commercial.get(MetricCode.NET_REVENUE),
        )
    else:
        # Monthly competence cannot be prorated into an arbitrary day/week filter.
        people = KPIReport(
            scope,
            tuple(
                measure(scope, code, ZERO, (issue,))
                for code, issue in (
                    (MetricCode.PAYROLL_COST, Issue.PAYROLL_INCOMPLETE),
                    (MetricCode.PAYROLL_REVENUE_RATIO, Issue.PAYROLL_INCOMPLETE),
                    (MetricCode.OVERTIME_RATE, Issue.ATTENDANCE_INCOMPLETE),
                )
            ),
        )
    return KPIReport(
        scope, commercial.metrics + manufacturing.metrics + finance.metrics + people.metrics
    )


def filter_channel(report: KPIReport, channel: Channel | None) -> KPIReport:
    if channel is None:
        return report
    if not isinstance(channel, Channel):
        raise AnalyticsError("A typed commercial channel is required.")
    # A channel filter returns commercial metrics only. It never assigns company-wide
    # payroll/cash/production to a channel or redefines the payroll burden denominator.
    return KPIReport(
        report.scope,
        tuple(
            m
            for m in report.metrics
            if m.area is Area.COMMERCIAL and m.dimensions == (("channel", channel.value),)
        ),
    )


class AnalyticsReadService:
    def __init__(self, transaction: AnalyticsTransaction, authorize: AuthorizeReport) -> None:
        self.transaction = transaction
        self.authorize = authorize

    async def calculate(
        self,
        evidence_id: UUID,
        scope: AnalyticsScope,
        *,
        uom: str,
        channel: Channel | None = None,
    ) -> KPIReport:
        async with self.transaction() as repository:
            evidence = await repository.get_evidence(evidence_id)
            if evidence is None:
                raise AnalyticsNotFoundError("Analytical evidence is unavailable in this scope.")
            report = filter_channel(aggregate(evidence, scope, uom=uom), channel)
            await self.authorize(report)
            return report

    async def project(
        self,
        evidence_id: UUID,
        scope: AnalyticsScope,
        *,
        projection_id: UUID,
        expected_version: int,
        actor_id: UUID,
        uom: str,
    ) -> AnalyticalProjection:
        if type(expected_version) is not int or expected_version < 0:
            raise AnalyticsError("Expected version is required; zero creates a projection.")
        async with self.transaction() as repository:
            evidence = await repository.get_evidence(evidence_id)
            if evidence is None:
                raise AnalyticsNotFoundError("Analytical evidence is unavailable in this scope.")
            report = aggregate(evidence, scope, uom=uom)
            await self.authorize(report)
            projection = AnalyticalProjection(
                projection_id, evidence_id, expected_version + 1, uom, report
            )
            await repository.save_projection(
                projection, expected_version=expected_version, actor_id=actor_id
            )
            return projection

    async def get(
        self, projection_id: UUID, *, version: int | None = None, channel: Channel | None = None
    ) -> AnalyticalProjection:
        async with self.transaction() as repository:
            projection = await repository.get_projection(projection_id, version=version)
            if projection is None:
                raise AnalyticsNotFoundError("Analytical projection is unavailable in this scope.")
            result = replace(projection, report=filter_channel(projection.report, channel))
            await self.authorize(result.report)
            return result

    async def list(
        self, scope: AnalyticsScope, *, offset: int = 0, limit: int = 50
    ) -> tuple[AnalyticalProjection, ...]:
        if type(offset) is not int or type(limit) is not int or offset < 0 or not 1 <= limit <= 100:
            raise AnalyticsError("Bounded pagination is required.")
        async with self.transaction() as repository:
            projections = await repository.list_projections(scope, offset=offset, limit=limit)
            for projection in projections:
                await self.authorize(projection.report)
            return projections
