"""Explicit composition-root translations of owner read models; background read-only only.

M21 never imports these owners. No source business state or source Outbox is written.
Missing fiscal/order attribution, return registries and full employer charges are gaps.
"""

import calendar
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4, uuid5
from zoneinfo import ZoneInfo

from sqlalchemy import Select, exists, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.analytics.application.ingestion import RefreshSpec
from erp.modules.analytics.application.read_models import AnalyticalEvidence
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
)
from erp.modules.analytics.domain.values import (
    AnalyticsError,
    AnalyticsScope,
    FactKey,
    FactSet,
    Source,
)
from erp.modules.finance.infrastructure.bank_statement_model import BankStatementModel
from erp.modules.finance.infrastructure.payable_model import (
    PayableInstallmentModel,
    PayableModel,
    ProvisionalEntryModel,
)
from erp.modules.hr.infrastructure.models import EmployeeModel, MonthlyTimesheetModel
from erp.modules.payroll.domain import PayStub
from erp.modules.payroll.infrastructure.codec import restored
from erp.modules.payroll.infrastructure.models import (
    BatchStubModel,
    PayrollBatchModel,
    PayStubModel,
)
from erp.modules.production.infrastructure.production_order_model import (
    ProductionOrderModel,
    ProductionOrderOperationExecutionModel,
)
from erp.modules.production.infrastructure.shop_floor_model import (
    ScrapRecordModel,
    ShopFloorOperationLogModel,
)
from erp.modules.sales.infrastructure.channel_model import ChannelSalesOrderModel
from erp.modules.sales.infrastructure.order_model import SalesOrderModel
from erp.platform.database import Database


async def bounded[T](session: AsyncSession, query: Select[tuple[T]]) -> tuple[T, ...]:
    rows = tuple((await session.scalars(query.limit(10001))).unique())
    if len(rows) > 10000:
        raise AnalyticsError(
            "Source window exceeds the governed 10000-row limit; split the period."
        )
    return rows


def production_yields(
    scope: AnalyticsScope,
    orders: tuple[ProductionOrderModel, ...],
    operations: tuple[ProductionOrderOperationExecutionModel, ...],
    logs: tuple[ShopFloorOperationLogModel, ...],
    scraps: tuple[ScrapRecordModel, ...],
    *,
    complete: bool,
) -> FactSet[ProductionYieldFact]:
    """Normalize finished-output units; raw-material scrap cannot enter that denominator."""
    zone = ZoneInfo(scope.timezone)
    products = {o.id: o.product_id for o in orders}
    units = {o.id: o.planned_uom for o in orders}
    final: dict[UUID, int] = {}
    for operation in operations:
        final[operation.production_order_id] = max(
            final.get(operation.production_order_id, 0), operation.sequence
        )

    def key(id_: UUID, on: date) -> FactKey:
        return FactKey(scope.company_id, Source.PRODUCTION, id_, on, scope.as_of, scope.currency)

    good = tuple(
        ProductionYieldFact(
            key(r.id, r.occurred_at.astimezone(zone).date()),
            units[r.production_order_id],
            r.good_quantity,
            Decimal(0),
        )
        for r in logs
        if r.production_order_id in units
        and r.operation_sequence == final.get(r.production_order_id)
        and scope.period.contains(r.occurred_at.astimezone(zone).date())
        and r.good_quantity > 0
    )
    relevant = tuple(
        r for r in scraps if scope.period.contains(r.occurred_at.astimezone(zone).date())
    )
    waste = tuple(
        ProductionYieldFact(
            key(r.id, r.occurred_at.astimezone(zone).date()),
            units[r.production_order_id],
            Decimal(0),
            r.quantity,
        )
        for r in relevant
        if r.production_order_id in units and r.product_id == products[r.production_order_id]
    )
    return FactSet(
        good + waste,
        complete and all(r.product_id == products.get(r.production_order_id) for r in relevant),
    )


class OperationalAnalyticalSource:
    def __init__(self, database: Database, *, bank_accounts: tuple[UUID, ...] = ()) -> None:
        self.database, self.bank_accounts = database, bank_accounts

    async def capture(self, spec: RefreshSpec, cutoff: datetime) -> AnalyticalEvidence:
        scope = spec.scope(cutoff)
        zone = ZoneInfo(spec.timezone)

        def key(source: Source, id_: UUID, on: object) -> FactKey:
            return FactKey(spec.company_id, source, id_, on, cutoff, spec.currency)  # type: ignore[arg-type]

        async with self.database.session() as session, session.begin():
            # First statement of this transaction: stable read snapshot and no accidental writes.
            await session.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
            await session.execute(text("SET LOCAL statement_timeout = '5000ms'"))
            production = await bounded(
                session,
                select(ProductionOrderModel).where(
                    ProductionOrderModel.company_id == spec.company_id
                ),
            )
            due = tuple(
                ProductionDueFact(
                    key(Source.PRODUCTION, p.id, p.due_on),
                    ProductionState.CANCELLED
                    if p.status == "CANCELLED"
                    else (
                        ProductionState.COMPLETED
                        if p.completed_at and p.completed_at <= cutoff
                        else ProductionState.OPEN
                    ),
                    None
                    if not p.completed_at or p.completed_at > cutoff
                    else p.completed_at.astimezone(zone).date(),
                )
                for p in production
                if scope.period.contains(p.due_on)
            )
            pcomplete = all(p.updated_at <= cutoff for p in production) and spec.currency == "BRL"
            logs = await bounded(
                session,
                select(ShopFloorOperationLogModel).where(
                    ShopFloorOperationLogModel.company_id == spec.company_id,
                    ShopFloorOperationLogModel.occurred_at <= cutoff,
                ),
            )
            scraps = await bounded(
                session,
                select(ScrapRecordModel).where(
                    ScrapRecordModel.company_id == spec.company_id,
                    ScrapRecordModel.occurred_at <= cutoff,
                ),
            )
            operations = await bounded(
                session,
                select(ProductionOrderOperationExecutionModel).where(
                    ProductionOrderOperationExecutionModel.company_id == spec.company_id
                ),
            )
            yields = production_yields(
                scope, production, operations, logs, scraps, complete=pcomplete
            )
            b2b = await bounded(
                session,
                select(SalesOrderModel).where(
                    SalesOrderModel.company_id == spec.company_id,
                    SalesOrderModel.currency == spec.currency,
                ),
            )
            channels = await bounded(
                session,
                select(ChannelSalesOrderModel).where(
                    ChannelSalesOrderModel.company_id == spec.company_id,
                    ChannelSalesOrderModel.currency == spec.currency,
                ),
            )
            order_rows: list[tuple[SalesOrderModel | ChannelSalesOrderModel, Channel]] = [
                (r, Channel.B2B) for r in b2b
            ]
            order_rows.extend(
                (r, Channel(r.marketplace))
                for r in channels
                if r.marketplace in {"MERCADO_LIVRE", "SHOPEE", "NUVEMSHOP"}
            )
            cohorts = tuple(
                OrderCohortFact(
                    key(Source.ORDERS, r.id, r.created_at.astimezone(zone).date()),
                    channel,
                    OrderOutcome.CANCELLED
                    if r.status == "CANCELLED"
                    else OrderOutcome.COMPLETED
                    if r.status in {"COMPLETED", "SHIPPED"}
                    else OrderOutcome.OPEN,
                )
                for r, channel in order_rows
                if scope.period.contains(r.created_at.astimezone(zone).date())
                and r.created_at <= cutoff
            )
            position_current = scope.period.end == cutoff.astimezone(zone).date()
            installments = await bounded(
                session,
                select(PayableInstallmentModel)
                .join(
                    PayableModel,
                    (PayableModel.company_id == PayableInstallmentModel.company_id)
                    & (PayableModel.id == PayableInstallmentModel.payable_id),
                )
                .outerjoin(
                    ProvisionalEntryModel,
                    (ProvisionalEntryModel.company_id == PayableModel.company_id)
                    & (ProvisionalEntryModel.id == PayableModel.provisional_entry_id),
                )
                .where(
                    PayableInstallmentModel.company_id == spec.company_id,
                    PayableModel.currency == spec.currency,
                    PayableModel.status.in_(("APPROVED", "SCHEDULED")),
                    PayableInstallmentModel.status.in_(("OPEN", "SCHEDULED")),
                    (PayableModel.provisional_entry_id.is_(None))
                    | (ProvisionalEntryModel.status != "VOIDED"),
                    PayableModel.updated_at <= cutoff,
                    PayableInstallmentModel.updated_at <= cutoff,
                ),
            )
            payables = (
                tuple(
                    OpenItemFact(key(Source.FINANCE, r.id, scope.period.end), r.due_date, r.amount)
                    for r in installments
                )
                if position_current
                else ()
            )
            payable_race = await session.scalar(
                select(
                    exists(
                        select(PayableModel.id).where(
                            PayableModel.company_id == spec.company_id,
                            PayableModel.currency == spec.currency,
                            PayableModel.updated_at > cutoff,
                        )
                    )
                )
            )
            installment_race = await session.scalar(
                select(
                    exists(
                        select(PayableInstallmentModel.id).where(
                            PayableInstallmentModel.company_id == spec.company_id,
                            PayableInstallmentModel.updated_at > cutoff,
                        )
                    )
                )
            )
            bank_rows = await bounded(
                session,
                select(BankStatementModel)
                .where(
                    BankStatementModel.company_id == spec.company_id,
                    BankStatementModel.imported_at <= cutoff,
                    BankStatementModel.updated_at <= cutoff,
                    BankStatementModel.period_end == scope.period.end,
                    BankStatementModel.closing_balance.is_not(None),
                )
                .order_by(BankStatementModel.imported_at.desc(), BankStatementModel.id),
            )
            positions: dict[UUID, BankPositionFact] = {}
            for row in bank_rows:
                if (
                    row.bank_account_id in self.bank_accounts
                    and row.bank_account_id not in positions
                ):
                    assert row.closing_balance is not None
                    positions[row.bank_account_id] = BankPositionFact(
                        key(Source.FINANCE, row.id, scope.period.end), row.closing_balance
                    )
            bank = (
                None
                if not self.bank_accounts or spec.currency != "BRL"
                else FactSet(tuple(positions.values()), set(positions) == set(self.bank_accounts))
            )
            sheets = await bounded(
                session,
                select(MonthlyTimesheetModel).where(
                    MonthlyTimesheetModel.company_id == spec.company_id
                ),
            )
            staff = await bounded(
                session, select(EmployeeModel).where(EmployeeModel.company_id == spec.company_id)
            )
            months: list[date] = []
            month = scope.period.start.replace(day=1)
            while month <= scope.period.end:
                if scope.period.contains(month):
                    months.append(month)
                month = (
                    date(month.year + 1, 1, 1)
                    if month.month == 12
                    else date(month.year, month.month + 1, 1)
                )
            expected = {
                (e.employee_id, m)
                for e in staff
                for m in months
                if e.hired_on <= m.replace(day=calendar.monthrange(m.year, m.month)[1])
                and (e.terminated_on is None or e.terminated_on >= m)
            }
            ready = tuple(
                s
                for s in sheets
                if scope.period.contains(s.competence)
                and s.closed_by is not None
                and s.snapshot.get("payroll_summary", {}).get("readiness") == "READY"
            )
            hours: list[AttendanceFact] = []
            for sheet in ready:
                totals = sheet.snapshot["payroll_summary"]["totals"]
                worked, overtime = totals["worked_seconds"], totals["overtime_seconds"]
                if (
                    type(worked) is int
                    and type(overtime) is int
                    and worked % 60 == 0
                    and overtime % 60 == 0
                ):
                    hours.append(
                        AttendanceFact(
                            key(
                                Source.HR,
                                uuid5(sheet.employee_id, str(sheet.competence)),
                                sheet.competence,
                            ),
                            worked // 60,
                            overtime // 60,
                        )
                    )
            stubs = await bounded(
                session,
                select(PayStubModel).where(
                    PayStubModel.company_id == spec.company_id,
                    PayStubModel.created_at <= cutoff,
                    exists(
                        select(BatchStubModel.stub_id)
                        .join(
                            PayrollBatchModel,
                            (PayrollBatchModel.company_id == BatchStubModel.company_id)
                            & (PayrollBatchModel.id == BatchStubModel.batch_id),
                        )
                        .where(
                            BatchStubModel.company_id == spec.company_id,
                            BatchStubModel.stub_id == PayStubModel.id,
                            PayrollBatchModel.status == "CLOSED",
                        )
                    ),
                ),
            )
            expenses = tuple(
                PayrollExpenseFact(
                    key(Source.PAYROLL, r.id, r.competence),
                    restored(r.payload, PayStub).gross,
                    None,
                )
                for r in stubs
                if scope.period.contains(r.competence) and spec.currency == "BRL"
            )
            # Revenue attribution/costs and return outcomes have no complete owner export
            # contract in the current checkout. Do not turn invoices/orders into revenue.
            return AnalyticalEvidence(
                uuid4(),
                scope,
                FactSet((), False),
                FactSet(cohorts, False),
                FactSet(due, pcomplete),
                yields,
                FactSet(payables, position_current and not payable_race and not installment_race),
                None,
                bank,
                FactSet(expenses, False),
                FactSet(tuple(hours), bool(expected) and len(hours) == len(expected)),
            )
