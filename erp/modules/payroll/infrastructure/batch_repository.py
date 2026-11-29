"""Versioned payroll batches; root locks serialize their membership and closure."""

from collections.abc import Sequence
from datetime import date
from uuid import UUID

from sqlalchemy import Select, and_, delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.payroll.domain import PayrollBatch, PayrollBatchStatus, PayrollError, PayStub
from erp.modules.payroll.domain.errors import ImmutablePayrollError
from erp.modules.payroll.domain.values import identity, integer
from erp.modules.payroll.infrastructure.common import (
    advancing,
    changed,
    constraints,
    pagination,
    scope,
)
from erp.modules.payroll.infrastructure.models import BatchStubModel as Link
from erp.modules.payroll.infrastructure.models import PayrollBatchModel as Model
from erp.modules.payroll.infrastructure.models import PayStubModel
from erp.modules.payroll.infrastructure.pay_stub_repository import map_stub


class PayrollBatchRepository:
    def __init__(self, session: AsyncSession, *, company_id: UUID) -> None:
        identity(company_id)
        self.session, self.company_id = session, company_id

    async def add(self, batch: PayrollBatch) -> PayrollBatch:
        scope(self.company_id, batch.company_id)
        if batch.version != 1 or batch.status is not PayrollBatchStatus.DRAFT:
            raise PayrollError("New payroll batches must start as draft revision 1.")
        async with constraints():
            self.session.add(
                Model(
                    company_id=self.company_id,
                    id=batch.id,
                    competence=batch.competence,
                    status=batch.status.value,
                    version=batch.version,
                    prepared_by=batch.prepared_by,
                    closed_by=None,
                    contributors=sorted(str(actor) for actor in batch.contributors),
                )
            )
            await self.session.flush()
            await self._members(batch)
        return batch

    async def get(self, id: UUID, *, for_update: bool = False) -> PayrollBatch | None:
        identity(id)
        query = self._statement().where(Model.id == id)
        if for_update:
            query = query.with_for_update(of=Model)
        rows = (
            (await self.session.execute(query.execution_options(populate_existing=True)))
            .tuples()
            .all()
        )
        result = self._map(rows)
        return result[0] if result else None

    def _statement(self) -> Select[tuple[Model, PayStubModel]]:
        return (
            select(Model, PayStubModel)
            .outerjoin(Link, and_(Link.company_id == Model.company_id, Link.batch_id == Model.id))
            .outerjoin(
                PayStubModel,
                and_(PayStubModel.company_id == Link.company_id, PayStubModel.id == Link.stub_id),
            )
            .where(Model.company_id == self.company_id)
            .order_by(Model.competence, Model.id, Link.position)
        )

    def _map(self, rows: Sequence[tuple[Model, PayStubModel | None]]) -> tuple[PayrollBatch, ...]:
        roots: dict[UUID, Model] = {}
        slips: dict[UUID, list[PayStub]] = {}
        for row, stub in rows:
            roots[row.id] = row
            slips.setdefault(row.id, [])
            if stub is not None:
                slips[row.id].append(map_stub(stub))
        return tuple(
            PayrollBatch(
                row.id,
                self.company_id,
                row.competence,
                row.prepared_by,
                tuple(slips[id]),
                frozenset(UUID(actor) for actor in row.contributors),
                PayrollBatchStatus(row.status),
                row.closed_by,
                row.version,
            )
            for id, row in roots.items()
        )

    async def save(self, batch: PayrollBatch, *, expected_version: int) -> PayrollBatch:
        scope(self.company_id, batch.company_id)
        advancing(batch.version, expected_version)
        current = await self.get(batch.id, for_update=True)
        changed(current if current is not None and current.version == expected_version else None)
        assert current is not None
        if current.status is PayrollBatchStatus.CLOSED:
            raise ImmutablePayrollError("A closed payroll batch cannot change.")
        if (
            batch.competence != current.competence
            or batch.prepared_by != current.prepared_by
            or not current.contributors <= batch.contributors
        ):
            raise PayrollError("Payroll scope and historical preparation authors cannot change.")
        if current.status is PayrollBatchStatus.PENDING_APPROVAL and (
            batch.status not in {PayrollBatchStatus.CLOSED, PayrollBatchStatus.DRAFT}
            or batch.stubs != current.stubs
        ):
            raise PayrollError(
                "Submitted payroll only permits independent closure of its frozen slips."
            )
        if current.status is PayrollBatchStatus.DRAFT and batch.status is PayrollBatchStatus.CLOSED:
            raise PayrollError("Payroll must be submitted before closure.")
        async with constraints():
            if current.stubs != batch.stubs:
                await self.session.execute(
                    delete(Link).where(
                        Link.company_id == self.company_id, Link.batch_id == batch.id
                    )
                )
                await self._members(batch)
            changed(
                (
                    await self.session.execute(
                        update(Model)
                        .where(
                            Model.company_id == self.company_id,
                            Model.id == batch.id,
                            Model.version == expected_version,
                        )
                        .values(
                            status=batch.status.value,
                            version=batch.version,
                            closed_by=batch.closed_by,
                            contributors=sorted(str(actor) for actor in batch.contributors),
                        )
                        .returning(Model.id)
                    )
                ).scalar_one_or_none()
            )
        return batch

    async def list(
        self, *, competence: date | None = None, limit: int = 50, offset: int = 0
    ) -> tuple[PayrollBatch, ...]:
        pagination(limit, offset)
        query = select(Model.id).where(Model.company_id == self.company_id)
        if competence is not None:
            query = query.where(Model.competence == competence)
        selected = query.order_by(Model.competence, Model.id).limit(limit).offset(offset)
        rows = (
            (
                await self.session.execute(
                    self._statement()
                    .where(Model.id.in_(selected))
                    .execution_options(populate_existing=True)
                )
            )
            .tuples()
            .all()
        )
        return self._map(rows)

    async def delete(self, id: UUID, *, expected_version: int) -> None:
        identity(id)
        integer(expected_version, minimum=1)
        current = await self.get(id, for_update=True)
        changed(current if current is not None and current.version == expected_version else None)
        assert current is not None
        if current.status is not PayrollBatchStatus.DRAFT:
            raise ImmutablePayrollError("Only an unsubmitted draft batch can be removed.")
        async with constraints():
            changed(
                (
                    await self.session.execute(
                        delete(Model)
                        .where(
                            Model.company_id == self.company_id,
                            Model.id == id,
                            Model.version == expected_version,
                        )
                        .returning(Model.id)
                    )
                ).scalar_one_or_none()
            )

    async def _members(self, batch: PayrollBatch) -> None:
        for index, stub in enumerate(batch.stubs):
            stored = await self.session.scalar(
                select(PayStubModel).where(
                    PayStubModel.company_id == self.company_id, PayStubModel.id == stub.source.id
                )
            )
            if stored is None or map_stub(stored) != stub:
                raise PayrollError("The payroll batch must reference its exact persisted payslips.")
            self.session.add(
                Link(
                    company_id=self.company_id,
                    batch_id=batch.id,
                    employee_id=stub.source.employee.employee_id,
                    competence=batch.competence,
                    stub_id=stub.source.id,
                    position=index,
                )
            )
        await self.session.flush()


__all__ = ["PayrollBatchRepository"]
