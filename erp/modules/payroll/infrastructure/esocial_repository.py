"""Tenant-bound immutable evidence; transaction control belongs to application UoW."""

from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.payroll.application.esocial_ports import ReturnRecord
from erp.modules.payroll.application.esocial_service import return_view
from erp.modules.payroll.domain import PayrollBatchStatus
from erp.modules.payroll.domain.errors import (
    PayrollConflictError,
    PayrollError,
    PayrollNotFoundError,
)
from erp.modules.payroll.domain.esocial import EventType, PayrollEvidence, ReturnMetric, Totalizer
from erp.modules.payroll.infrastructure.batch_repository import PayrollBatchRepository
from erp.modules.payroll.infrastructure.codec import digest
from erp.modules.payroll.infrastructure.common import constraints
from erp.modules.payroll.infrastructure.esocial_models import (
    EsocialReconciliationModel,
    EsocialReturnModel,
    EsocialSourceModel,
)
from erp.modules.payroll.infrastructure.models import PayrollBatchModel
from erp.modules.payroll.infrastructure.operation_models import CalculationBindingModel
from erp.modules.payroll.infrastructure.revision_store import PostgresRevisionStore


def encode_return(value: Totalizer) -> dict[str, Any]:
    return {
        "event_id": value.event_id,
        "event_type": value.event_type.value,
        "period": value.period,
        "employer_kind": value.employer_kind,
        "employer_registration": value.employer_registration,
        "receipt": value.receipt,
        "cpf": value.cpf,
        "metrics": [
            {
                "name": m.name,
                "value": str(m.value),
                "reference_period": m.reference_period,
                "payment_date": None if m.payment_date is None else str(m.payment_date),
            }
            for m in value.metrics
        ],
        "gaps": list(value.gaps),
    }


def record(row: EsocialReturnModel) -> ReturnRecord:
    p = row.payload
    value = Totalizer(
        p["event_id"],
        EventType(p["event_type"]),
        p["period"],
        p["employer_kind"],
        p["employer_registration"],
        p["receipt"],
        p["cpf"],
        tuple(
            ReturnMetric(
                m["name"],
                Decimal(m["value"]),
                m["reference_period"],
                None if m["payment_date"] is None else date.fromisoformat(m["payment_date"]),
            )
            for m in p["metrics"]
        ),
        tuple(p["gaps"]),
    )
    if digest(p) != row.payload_hash or (value.event_id, value.event_type.value, value.period) != (
        row.event_id,
        row.event_type,
        row.assessment_period,
    ):
        raise PayrollConflictError("Stored return evidence is inconsistent.")
    return ReturnRecord(row.id, row.company_id, row.source_sha256, value)


class PostgresEsocialRepository:
    def __init__(self, session: AsyncSession, company_id: UUID) -> None:
        self.session, self.company_id = session, company_id

    async def add(
        self, value: Totalizer, source_sha256: str, actor: UUID
    ) -> tuple[ReturnRecord, bool]:
        payload = encode_return(value)
        fingerprint = digest(payload)
        current = await self.session.scalar(
            select(EsocialReturnModel).where(
                EsocialReturnModel.company_id == self.company_id,
                EsocialReturnModel.event_id == value.event_id,
            )
        )
        if current is not None:
            if current.payload_hash != fingerprint:
                raise PayrollConflictError("Event identity reused with different evidence.")
            return record(current), False
        row = EsocialReturnModel(
            company_id=self.company_id,
            id=uuid4(),
            event_id=value.event_id,
            event_type=value.event_type.value,
            assessment_period=value.period,
            source_sha256=source_sha256,
            payload_hash=fingerprint,
            payload=payload,
            imported_by=actor,
        )
        async with constraints():
            self.session.add(row)
            await self.session.flush()
        return record(row), True

    async def get(self, id: UUID) -> ReturnRecord:
        row = await self.session.get(EsocialReturnModel, (self.company_id, id))
        if row is None:
            raise PayrollNotFoundError("Return document not found.")
        return record(row)

    async def list(
        self, kind: str, *, period: str | None, limit: int, offset: int
    ) -> tuple[dict[str, Any], ...]:
        if kind == "batches":
            query_batches = select(PayrollBatchModel).where(
                PayrollBatchModel.company_id == self.company_id,
                PayrollBatchModel.status == "CLOSED",
            )
            if period is not None:
                if len(period) != 7:
                    return ()
                query_batches = query_batches.where(
                    PayrollBatchModel.competence == date.fromisoformat(period + "-01")
                )
            batches = await self.session.scalars(
                query_batches.order_by(PayrollBatchModel.competence.desc(), PayrollBatchModel.id)
                .limit(limit)
                .offset(offset)
            )
            return tuple(
                {
                    "id": str(b.id),
                    "competence": str(b.competence),
                    "version": b.version,
                    "status": b.status,
                }
                for b in batches
            )
        if kind == "returns":
            query = select(EsocialReturnModel).where(
                EsocialReturnModel.company_id == self.company_id
            )
            if period is not None:
                query = query.where(EsocialReturnModel.assessment_period == period)
            rows = await self.session.scalars(
                query.order_by(EsocialReturnModel.created_at.desc(), EsocialReturnModel.id)
                .limit(limit)
                .offset(offset)
            )
            return tuple(return_view(record(row)) for row in rows)
        if kind != "reconciliations":
            raise PayrollError("Unknown eSocial resource.")
        report_query = select(EsocialReconciliationModel).where(
            EsocialReconciliationModel.company_id == self.company_id
        )
        if period is not None:
            if len(period) != 7:
                return ()
            report_query = report_query.where(
                EsocialReconciliationModel.competence == date.fromisoformat(period + "-01")
            )
        reports = await self.session.scalars(
            report_query.order_by(
                EsocialReconciliationModel.created_at.desc(), EsocialReconciliationModel.id
            )
            .limit(limit)
            .offset(offset)
        )
        return tuple(
            {
                "id": str(r.id),
                "competence": str(r.competence),
                "status": r.status,
                "version": r.version,
                "created_at": r.created_at.isoformat(),
                "check_count": len(r.payload["checks"]),
                "gap_count": len(r.payload["gaps"]),
            }
            for r in reports
        )

    async def sources(
        self, competence: date, batch_ids: tuple[UUID, ...]
    ) -> tuple[PayrollEvidence, ...]:
        result = []
        closed_ids = set(
            (
                await self.session.scalars(
                    select(PayrollBatchModel.id).where(
                        PayrollBatchModel.company_id == self.company_id,
                        PayrollBatchModel.competence == competence,
                        PayrollBatchModel.status == "CLOSED",
                    )
                )
            ).all()
        )
        batches = PayrollBatchRepository(self.session, company_id=self.company_id)
        revisions = PostgresRevisionStore(self.session, self.company_id)
        for batch_id in sorted(batch_ids, key=str):
            batch = await batches.get(batch_id)
            if batch is None:
                raise PayrollNotFoundError("Payroll batch not found.")
            if batch.status is not PayrollBatchStatus.CLOSED or batch.competence != competence:
                raise PayrollConflictError(
                    "Reconciliation requires closed batches in the selected competence."
                )
            for stub in batch.stubs:
                binding = await self.session.get(
                    CalculationBindingModel, (self.company_id, stub.source.id)
                )
                enrollment = (
                    None
                    if binding is None
                    else await revisions.get(
                        "ENROLLMENT",
                        stub.source.employee.employee_id,
                        version=binding.enrollment_version,
                    )
                )
                if enrollment is None or enrollment.status != "APPROVED":
                    raise PayrollConflictError("Frozen approved employee identity is unavailable.")
                values = {
                    "INSS_BASE": stub.inss_base,
                    "INSS_DUE": stub.value("INSS"),
                    "INSS_WITHHELD": stub.value("INSS"),
                    "INSS_RUBRIC": stub.value("INSS"),
                    "IRRF_WAGES": stub.irrf_wages,
                    "IRRF_INSS": stub.value("INSS"),
                    "IRRF": stub.value("IRRF"),
                    "FGTS_BASE": stub.fgts_base,
                    "FGTS": stub.value("FGTS"),
                }
                result.append(
                    PayrollEvidence(
                        self.company_id,
                        stub.source.employee.employee_id,
                        stub.source.id,
                        batch.id,
                        enrollment.payload["cpf"],
                        competence,
                        stub.source.payment_date,
                        stub.fingerprint,
                        tuple(sorted(values.items())),
                    )
                )
                if len(result) > 10000:
                    raise PayrollError("Reconciliation exceeds the synchronous evidence bound.")
        if closed_ids - set(batch_ids):
            raise PayrollConflictError(
                "Select every closed batch of the competence before comparing employer totals."
            )
        return tuple(result)

    async def save_report(
        self, id: UUID, competence: date, payload: dict[str, Any], actor: UUID
    ) -> None:
        if payload.get("company_id") != str(self.company_id) or payload.get("id") != str(id):
            raise PayrollConflictError("Reconciliation scope mismatch.")
        async with constraints():
            self.session.add(
                EsocialReconciliationModel(
                    company_id=self.company_id,
                    id=id,
                    competence=competence,
                    status=payload["status"],
                    payload=payload,
                    payload_hash=digest(payload),
                    created_by=actor,
                )
            )
            await self.session.flush()

            for position, (return_id, batch_id) in enumerate(
                [
                    *[(UUID(i), None) for i in payload["return_ids"]],
                    *[(None, UUID(i)) for i in payload["batch_ids"]],
                ]
            ):
                self.session.add(
                    EsocialSourceModel(
                        company_id=self.company_id,
                        report_id=id,
                        position=position,
                        return_id=return_id,
                        batch_id=batch_id,
                    )
                )
            await self.session.flush()

    async def report(self, id: UUID) -> dict[str, Any]:
        row = await self.session.get(EsocialReconciliationModel, (self.company_id, id))
        if row is None:
            raise PayrollNotFoundError("Reconciliation not found.")
        if digest(row.payload) != row.payload_hash:
            raise PayrollConflictError("Reconciliation fingerprint differs.")
        return row.payload
