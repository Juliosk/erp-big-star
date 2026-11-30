"""Deterministic read-only KPI aggregation from curated owner-normalized facts."""

import re
from decimal import Decimal, localcontext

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
from erp.modules.analytics.domain.metrics import KPI, Dimensions, Issue, KPIReport, measure, ratio
from erp.modules.analytics.domain.metrics import MetricCode as C
from erp.modules.analytics.domain.values import (
    ARITHMETIC,
    ZERO,
    AnalyticsError,
    AnalyticsScope,
    FactSet,
)


class CommercialKPIEngine:
    def calculate(
        self,
        scope: AnalyticsScope,
        revenue: FactSet[RevenueEntry],
        orders: FactSet[OrderCohortFact],
    ) -> KPIReport:
        entries, cohorts = (
            revenue.select(scope, RevenueEntry),
            orders.select(scope, OrderCohortFact),
        )
        metrics: list[KPI] = []
        with localcontext(ARITHMETIC):
            for channel in (None, *Channel):
                rows = tuple(r for r in entries if channel is None or r.channel is channel)
                outcomes = tuple(o for o in cohorts if channel is None or o.channel is channel)
                dims: Dimensions = () if channel is None else (("channel", channel.value),)
                revenue_issues = () if revenue.complete else (Issue.REVENUE_INCOMPLETE,)
                order_issues = () if orders.complete else (Issue.ORDERS_INCOMPLETE,)
                net = sum((r.gross - r.discounts - r.returns - r.sales_taxes for r in rows), ZERO)
                costs = sum(
                    (
                        v
                        for r in rows
                        for v in (r.variable_cost, r.channel_fees, r.outbound_freight)
                        if v is not None
                    ),
                    ZERO,
                )
                cost_issues = tuple(
                    issue
                    for name, issue in (
                        ("variable_cost", Issue.VARIABLE_COST_UNKNOWN),
                        ("channel_fees", Issue.CHANNEL_FEES_UNKNOWN),
                        ("outbound_freight", Issue.FREIGHT_UNKNOWN),
                    )
                    if any(getattr(r, name) is None for r in rows)
                )
                profit_issues = revenue_issues + cost_issues
                ticket_count = Decimal(len({r.order_id for r in rows if r.gross > 0}))
                metrics.extend(
                    (
                        measure(scope, C.NET_REVENUE, net, revenue_issues, dims),
                        measure(scope, C.CONTRIBUTION, net - costs, profit_issues, dims),
                        ratio(scope, C.CONTRIBUTION_MARGIN, net - costs, net, profit_issues, dims),
                        ratio(scope, C.AVERAGE_TICKET, net, ticket_count, revenue_issues, dims),
                        ratio(
                            scope,
                            C.CANCELLATION_RATE,
                            Decimal(sum(o.outcome is OrderOutcome.CANCELLED for o in outcomes)),
                            Decimal(len(outcomes)),
                            order_issues,
                            dims,
                        ),
                        ratio(
                            scope,
                            C.RETURN_RATE,
                            Decimal(
                                sum(
                                    o.outcome
                                    in {OrderOutcome.PARTIALLY_RETURNED, OrderOutcome.RETURNED}
                                    for o in outcomes
                                )
                            ),
                            Decimal(len(outcomes)),
                            order_issues,
                            dims,
                        ),
                    )
                )
        return KPIReport(scope, tuple(metrics))


class ManufacturingKPIEngine:
    def calculate(
        self,
        scope: AnalyticsScope,
        orders: FactSet[ProductionDueFact],
        yields: FactSet[ProductionYieldFact],
        *,
        uom: str,
    ) -> KPIReport:
        if not isinstance(uom, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,15}", uom):
            raise AnalyticsError("Select one explicit normalized UOM.")
        due = tuple(
            o
            for o in orders.select(scope, ProductionDueFact)
            if o.state is not ProductionState.CANCELLED
        )
        output = tuple(y for y in yields.select(scope, ProductionYieldFact) if y.uom == uom)
        if any(o.completed_on is not None and o.completed_on > scope.as_of_on for o in due):
            raise AnalyticsError("Completion evidence exceeds the business cutoff.")
        with localcontext(ARITHMETIC):
            on_time = sum(o.completed_on is not None and o.completed_on <= o.key.on for o in due)
            good, scrap = sum((y.good for y in output), ZERO), sum((y.scrap for y in output), ZERO)
            return KPIReport(
                scope,
                (
                    ratio(
                        scope,
                        C.ORDER_FULFILLMENT_RATE,
                        Decimal(on_time),
                        Decimal(len(due)),
                        () if orders.complete else (Issue.PRODUCTION_INCOMPLETE,),
                    ),
                    ratio(
                        scope,
                        C.SCRAP_RATE,
                        scrap,
                        good + scrap,
                        () if yields.complete else (Issue.PRODUCTION_INCOMPLETE,),
                        (("uom", uom),),
                    ),
                ),
            )


class FinanceKPIEngine:
    def calculate(
        self,
        scope: AnalyticsScope,
        payables: FactSet[OpenItemFact],
        receivables: FactSet[OpenItemFact] | None,
        bank: FactSet[BankPositionFact] | None,
    ) -> KPIReport:
        payable_rows = payables.select(scope, OpenItemFact, position=True)
        receivable_rows = (
            () if receivables is None else receivables.select(scope, OpenItemFact, position=True)
        )
        bank_rows = () if bank is None else bank.select(scope, BankPositionFact, position=True)
        receivable_issues = (
            (Issue.RECEIVABLES_UNAVAILABLE,)
            if receivables is None
            else (() if receivables.complete else (Issue.RECEIVABLES_INCOMPLETE,))
        )
        bank_issues = (
            (Issue.BANK_POSITION_UNAVAILABLE,)
            if bank is None
            else (() if bank.complete else (Issue.BANK_POSITION_INCOMPLETE,))
        )
        with localcontext(ARITHMETIC):
            total = sum((r.outstanding for r in receivable_rows), ZERO)
            overdue = sum(
                (r.outstanding for r in receivable_rows if r.due_on < scope.period.end), ZERO
            )
            return KPIReport(
                scope,
                (
                    measure(
                        scope,
                        C.PAYABLE_OPEN,
                        sum((r.outstanding for r in payable_rows), ZERO),
                        () if payables.complete else (Issue.PAYABLES_INCOMPLETE,),
                    ),
                    measure(scope, C.RECEIVABLE_OPEN, total, receivable_issues),
                    measure(scope, C.OVERDUE_RECEIVABLE, overdue, receivable_issues),
                    ratio(scope, C.DELINQUENCY_RATE, overdue, total, receivable_issues),
                    measure(
                        scope,
                        C.CASH_POSITION,
                        sum((r.balance for r in bank_rows), ZERO),
                        bank_issues,
                    ),
                ),
            )


class PeopleKPIEngine:
    def calculate(
        self,
        scope: AnalyticsScope,
        payroll: FactSet[PayrollExpenseFact],
        attendance: FactSet[AttendanceFact],
        *,
        net_revenue: KPI,
    ) -> KPIReport:
        if scope.period.calendar_months is None:
            raise AnalyticsError(
                "Payroll/attendance require complete calendar competences; no proration."
            )
        if (
            net_revenue.scope != scope
            or net_revenue.code is not C.NET_REVENUE
            or net_revenue.dimensions
        ):
            raise AnalyticsError(
                "Payroll burden requires the same company's overall net-revenue metric."
            )
        expenses = payroll.select(scope, PayrollExpenseFact)
        hours = attendance.select(scope, AttendanceFact)
        issues: tuple[Issue, ...] = () if payroll.complete else (Issue.PAYROLL_INCOMPLETE,)
        if any(p.employer_charges is None for p in expenses):
            issues += (Issue.EMPLOYER_CHARGES_UNAVAILABLE,)
        with localcontext(ARITHMETIC):
            cost = sum(
                (
                    p.gross_payroll
                    + (p.employer_charges if p.employer_charges is not None else ZERO)
                    for p in expenses
                ),
                ZERO,
            )
            return KPIReport(
                scope,
                (
                    measure(scope, C.PAYROLL_COST, cost, issues),
                    ratio(
                        scope,
                        C.PAYROLL_REVENUE_RATIO,
                        cost,
                        net_revenue.value if net_revenue.value is not None else ZERO,
                        issues + net_revenue.issues,
                    ),
                    ratio(
                        scope,
                        C.OVERTIME_RATE,
                        Decimal(sum(h.overtime_minutes for h in hours)),
                        Decimal(sum(h.worked_minutes for h in hours)),
                        () if attendance.complete else (Issue.ATTENDANCE_INCOMPLETE,),
                    ),
                ),
            )
