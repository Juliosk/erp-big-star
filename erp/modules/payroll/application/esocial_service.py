"""Company-bound immutable return ingestion and deterministic closed-payroll comparison."""

import hashlib
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from erp.modules.admin.contracts import SecurityContext
from erp.modules.payroll.application.esocial_ports import (
    EsocialUnitOfWork,
    ReturnParser,
    ReturnRecord,
)
from erp.modules.payroll.application.operations import PayrollMetadata
from erp.modules.payroll.application.permissions import (
    PAYROLL_ESOCIAL_IMPORT,
    PAYROLL_ESOCIAL_READ,
    PAYROLL_ESOCIAL_RECONCILE,
    PayrollAuthorization,
)
from erp.modules.payroll.domain.errors import PayrollError, PayrollScopeError
from erp.modules.payroll.domain.esocial import EsocialReconciliationEngine, assessment


def return_view(record: ReturnRecord) -> dict[str, Any]:
    value = record.value
    return {
        "id": str(record.id),
        "company_id": str(record.company_id),
        "version": 1,
        "event_id": value.event_id,
        "event_type": value.event_type.value,
        "period": value.period,
        "receipt": value.receipt,
        "cpf_masked": None if value.cpf is None else "***" + value.cpf[-2:],
        "source_sha256": record.source_sha256,
        "signature_verification": "NOT_PERFORMED",
        "schema_validation": "STRUCTURAL_S1_3",
        "gaps": list(value.gaps),
        "metrics": [
            {
                "name": m.name,
                "value": str(m.value),
                "reference_period": m.reference_period,
                "payment_date": None if m.payment_date is None else str(m.payment_date),
            }
            for m in value.metrics
        ],
    }


class EsocialReconciliationService:
    def __init__(
        self,
        authorization: PayrollAuthorization,
        unit_of_work: EsocialUnitOfWork,
        parser: ReturnParser,
    ) -> None:
        self.authorization, self.unit_of_work, self.parser = authorization, unit_of_work, parser

    async def upload(
        self,
        context: SecurityContext,
        company: UUID,
        content: bytes,
        key: str,
        metadata: PayrollMetadata,
    ) -> dict[str, Any]:
        await self.authorization.require(context, company, PAYROLL_ESOCIAL_IMPORT)
        values = self.parser.parse(content)
        digest = hashlib.sha256(content).hexdigest()
        async with self.unit_of_work.open(company) as tx:
            claim, replay = await tx.effects.claim(
                actor=context.principal.user_id,
                operation="EsocialReturnsImported",
                key=key,
                payload={"sha256": digest},
            )
            if replay is not None:
                return replay
            employer = await tx.employer.get(company)
            if any(not employer.accepts(value) for value in values):
                raise PayrollScopeError(
                    "Return employer differs from the selected company or its root is ambiguous."
                )
            records = []
            inserted = 0
            for value in values:
                record, new = await tx.repository.add(value, digest, context.principal.user_id)
                records.append(return_view(record))
                if new:
                    inserted += 1
                    await tx.effects.record(
                        entity_id=record.id,
                        operation="EsocialReturnImported",
                        actor_id=context.principal.user_id,
                        metadata=metadata,
                        after={
                            "id": str(record.id),
                            "event_type": value.event_type.value,
                            "period": value.period,
                            "source_sha256": digest,
                        },
                        version=1,
                    )
            result = {"items": records, "inserted": inserted, "duplicates": len(records) - inserted}
            await tx.effects.complete(claim, result)
            return result

    async def reconcile(
        self,
        context: SecurityContext,
        company: UUID,
        competence: date,
        batch_ids: tuple[UUID, ...],
        return_ids: tuple[UUID, ...],
        tolerance: Decimal,
        key: str,
        metadata: PayrollMetadata,
    ) -> dict[str, Any]:
        await self.authorization.require(context, company, PAYROLL_ESOCIAL_RECONCILE)
        if (
            not 1 <= len(batch_ids) <= 100
            or not 1 <= len(return_ids) <= 1000
            or len(set(batch_ids)) != len(batch_ids)
            or len(set(return_ids)) != len(return_ids)
        ):
            raise PayrollError("Select bounded, unique closed batches and return documents.")
        async with self.unit_of_work.open(company) as tx:
            claim, replay = await tx.effects.claim(
                actor=context.principal.user_id,
                operation="EsocialReconciliationCompleted",
                key=key,
                payload={
                    "competence": str(competence),
                    "batches": sorted(str(i) for i in batch_ids),
                    "returns": sorted(str(i) for i in return_ids),
                    "tolerance": str(tolerance),
                },
            )
            if replay is not None:
                return replay
            source = await tx.repository.sources(competence, batch_ids)
            records = tuple([await tx.repository.get(id) for id in sorted(return_ids, key=str)])
            result = EsocialReconciliationEngine().reconcile(
                company, competence, source, tuple(r.value for r in records), tolerance=tolerance
            )
            id = uuid4()
            payload = {
                "id": str(id),
                "company_id": str(company),
                "version": 1,
                "competence": str(competence),
                "status": result.status,
                "tolerance": str(tolerance),
                "batch_ids": sorted(str(i) for i in batch_ids),
                "return_ids": [str(r.id) for r in records],
                "sources": [
                    {
                        "stub_id": str(s.stub_id),
                        "employee_id": str(s.employee_id),
                        "batch_id": str(s.batch_id),
                        "fingerprint": s.fingerprint,
                        "payment_date": str(s.payment_date),
                    }
                    for s in source
                ],
                "gaps": list(result.gaps),
                "checks": [
                    {
                        "event_type": c.event_type.value,
                        "employee_ids": [str(i) for i in c.employee_ids],
                        "cpf_masked": c.cpf_masked,
                        "metric": c.metric,
                        "expected": None if c.expected is None else str(c.expected),
                        "actual": None if c.actual is None else str(c.actual),
                        "delta": None if c.delta is None else str(c.delta),
                        "status": c.status.value,
                        "event_ids": list(c.event_ids),
                    }
                    for c in result.checks
                ],
            }
            await tx.repository.save_report(id, competence, payload, context.principal.user_id)
            await tx.effects.record(
                entity_id=id,
                operation="EsocialReconciliationCompleted",
                actor_id=context.principal.user_id,
                metadata=metadata,
                after={
                    "id": str(id),
                    "competence": str(competence),
                    "status": result.status,
                    "return_count": len(records),
                    "check_count": len(result.checks),
                    "source_count": len(source),
                },
                version=1,
            )
            await tx.effects.complete(claim, payload)
            return payload

    async def get(
        self, context: SecurityContext, company: UUID, kind: str, id: UUID
    ) -> dict[str, Any]:
        await self.authorization.require(context, company, PAYROLL_ESOCIAL_READ)
        async with self.unit_of_work.open(company) as tx:
            if kind == "returns":
                return return_view(await tx.repository.get(id))
            if kind == "reconciliations":
                return await tx.repository.report(id)
            raise PayrollError("Unknown eSocial resource.")

    async def list(
        self,
        context: SecurityContext,
        company: UUID,
        kind: str,
        *,
        period: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> dict[str, Any]:
        await self.authorization.require(context, company, PAYROLL_ESOCIAL_READ)
        if not 1 <= limit <= 100 or offset < 0:
            raise PayrollError("Invalid eSocial pagination.")
        if period is not None:
            assessment(period)
        async with self.unit_of_work.open(company) as tx:
            rows = await tx.repository.list(kind, period=period, limit=limit + 1, offset=offset)
        return {
            "items": list(rows[:limit]),
            "has_more": len(rows) > limit,
            "query_adapter": "AWAITING_A1_HOMOLOGATION",
            "schema_profile": "S-1.3_NT07_2026_2026-11-23",
        }
