"""Real closed payroll, XML ingestion, exact reports, tenant security and atomic effects."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import httpx2 as httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from erp.apps.api.app import create_app
from erp.apps.api.esocial_composition import CorporateEmployerDirectory, compose_esocial
from erp.modules.admin.domain import AuthenticationLevel
from erp.modules.payroll.application.esocial_service import EsocialReconciliationService
from erp.modules.payroll.domain.esocial import EventType
from erp.modules.payroll.infrastructure.esocial_models import (
    EsocialReconciliationModel,
    EsocialReturnModel,
    EsocialSourceModel,
)
from erp.modules.payroll.infrastructure.unit_of_work import PostgresEsocialUnitOfWork
from erp.platform.audit import AuditEventModel
from erp.platform.config import get_settings
from erp.platform.outbox import OutboxEventModel
from tests.integration.test_hr_api import HrResolver
from tests.integration.test_payroll_operations import (
    OperationsFixture,
    ctx,
    meta,
    operations_fixture,
    prepared_batch,
)
from tests.unit.modules.payroll.esocial_samples import xml

pytestmark = pytest.mark.integration
BASE = "/api/v1/payroll/esocial"


@asynccontextmanager
async def closed_fixture() -> AsyncIterator[tuple[OperationsFixture, dict[str, Any], bytes]]:
    async with operations_fixture(ready=True) as data:
        pending = await prepared_batch(data)
        closed = await data.runtime.batches.close(
            ctx(data.company, data.checker),
            data.company,
            UUID(pending["id"]),
            pending["version"],
            uuid4().hex,
            meta(),
        )
        async with data.hr.database.session() as session:
            employer = await CorporateEmployerDirectory(session).get(data.company)
        content = (
            b"<totalizadores>"
            + b"".join(xml(kind, employer=employer.number) for kind in EventType)
            + b"</totalizadores>"
        )
        yield data, closed, content


def application(data: OperationsFixture) -> tuple[FastAPI, HrResolver]:
    resolver = HrResolver(ctx(data.company, data.maker))
    return create_app(
        get_settings(), database=data.hr.database, security_context_resolver=resolver
    ), resolver


def headers(version: int | None = None, key: str | None = None) -> dict[str, str]:
    result = {"Authorization": "Bearer hr-api-test-token", "Idempotency-Key": key or uuid4().hex}
    if version is not None:
        result["If-Match"] = f'"{version}"'
    return result


async def upload(
    client: httpx.AsyncClient, company: UUID, content: bytes, *, key: str | None = None
) -> httpx.Response:
    return await client.post(
        BASE + "/returns/upload",
        params={"company_id": str(company)},
        files={"file": ("returns.xml", content, "application/xml")},
        headers=headers(key=key),
    )


def test_esocial_real_payroll_upload_replay_complete_report_and_privacy() -> None:
    async def scenario() -> None:
        async with closed_fixture() as (data, batch, content):
            app, _ = application(data)
            params = {"company_id": str(data.company)}
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://test", headers=headers()
            ) as client:
                key = uuid4().hex
                imported = await upload(client, data.company, content, key=key)
                assert imported.status_code == 201, imported.text
                assert imported.json()["inserted"] == 5
                assert "52998224725" not in imported.text
                assert (
                    await upload(client, data.company, content, key=key)
                ).json() == imported.json()
                assert (await upload(client, data.company, content)).json()["duplicates"] == 5
                payload = {
                    "competence": "2026-10-01",
                    "batch_ids": [batch["id"]],
                    "return_ids": [r["id"] for r in imported.json()["items"]],
                }
                key = uuid4().hex
                result = await client.post(
                    BASE + "/reconciliations", params=params, json=payload, headers=headers(0, key)
                )
                assert result.status_code == 201, result.text
                assert result.headers["etag"] == '"1"'
                assert all(c["status"] == "MATCHED" for c in result.json()["checks"])
                assert result.json()["status"] == "INCOMPLETE"
                assert len(result.json()["sources"]) == 1
                assert (
                    await client.post(
                        BASE + "/reconciliations",
                        params=params,
                        json=payload,
                        headers=headers(0, key),
                    )
                ).json() == result.json()
                for path in (
                    "/returns",
                    "/cockpit",
                    "/reconciliations",
                    "/reconciliations/" + result.json()["id"],
                    "/returns/" + imported.json()["items"][0]["id"],
                ):
                    read = await client.get(BASE + path, params=params)
                    assert read.status_code == 200, read.text
                    assert read.headers["cache-control"] == "no-store"
                    assert "52998224725" not in read.text
                source = await data.runtime.queries.get(
                    ctx(data.company), data.company, "batches", UUID(batch["id"])
                )
                assert source["status"] == "CLOSED"
                assert source["version"] == batch["version"]
            async with data.hr.database.session() as session:
                assert (
                    await session.scalar(
                        select(func.count())
                        .select_from(EsocialSourceModel)
                        .where(EsocialSourceModel.company_id == data.company)
                    )
                    == 6
                )
                events = (
                    await session.scalars(
                        select(OutboxEventModel).where(
                            OutboxEventModel.event_type.in_(
                                ("EsocialReturnImported", "EsocialReconciliationCompleted")
                            ),
                            OutboxEventModel.payload["company_id"].astext == str(data.company),
                        )
                    )
                ).all()
                assert len(events) == 6
                assert "52998224725" not in repr([e.payload for e in events])
                audits = (
                    await session.scalars(
                        select(AuditEventModel).where(
                            AuditEventModel.company_id == data.company,
                            AuditEventModel.operation.in_(
                                ("EsocialReturnImported", "EsocialReconciliationCompleted")
                            ),
                        )
                    )
                ).all()
                assert len(audits) == 6
                assert "52998224725" not in repr([a.after_snapshot for a in audits])

    asyncio.run(scenario())


def test_esocial_rbac_mfa_employer_scope_preconditions_and_conflicts() -> None:
    async def scenario() -> None:
        async with closed_fixture() as (data, batch, content):
            app, resolver = application(data)
            context = resolver.context
            params = {"company_id": str(data.company)}
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://test", headers=headers()
            ) as client:
                assert (await upload(client, data.company, xml(EventType.INSS))).status_code == 404
                imported = await upload(client, data.company, content)
                id = imported.json()["items"][0]["id"]
                assert (
                    await client.get(
                        BASE + "/returns/" + id, params={"company_id": str(data.hr.other_company)}
                    )
                ).status_code == 404
                resolver.context = ctx(data.hr.other_company)
                assert (
                    await client.get(
                        BASE + "/returns/" + id, params={"company_id": str(data.hr.other_company)}
                    )
                ).status_code == 404
                resolver.context = replace(context, permissions=frozenset())
                assert (await client.get(BASE + "/cockpit", params=params)).status_code == 403
                assert (await upload(client, data.company, content)).status_code == 403
                resolver.context = replace(
                    context,
                    principal=replace(
                        context.principal, authentication_level=AuthenticationLevel.LEVEL_1
                    ),
                )
                assert (await client.get(BASE + "/returns", params=params)).status_code == 403
                resolver.context = context
                assert (await upload(client, data.company, b"<!DOCTYPE x><x/>")).status_code == 422
                conflict = await upload(client, data.company, content.replace(b"100.00", b"101.00"))
                assert conflict.status_code == 409
                payload = {
                    "competence": "2026-10-01",
                    "batch_ids": [batch["id"]],
                    "return_ids": [id],
                }
                assert (
                    await client.post(BASE + "/reconciliations", params=params, json=payload)
                ).status_code == 428
                assert (
                    await client.post(
                        BASE + "/reconciliations", params=params, json=payload, headers=headers(1)
                    )
                ).status_code == 409
                assert (
                    await client.post(
                        BASE + "/reconciliations",
                        params=params,
                        json={**payload, "batch_ids": [str(uuid4())]},
                        headers=headers(0),
                    )
                ).status_code == 404
                assert (
                    await client.post(
                        BASE + "/reconciliations",
                        params=params,
                        json={**payload, "tolerance": 0.01},
                        headers=headers(0),
                    )
                ).status_code == 422
                assert (
                    await client.get(BASE + "/returns", params={**params, "page_size": 101})
                ).status_code == 422
                del client.headers["Authorization"]
                assert (await client.get(BASE + "/returns", params=params)).status_code == 401

    asyncio.run(scenario())


def test_esocial_atomic_effects_roll_back_and_same_key_recovers() -> None:
    from tests.integration.test_hr_application import FailingOutbox

    async def scenario() -> None:
        async with closed_fixture() as (data, batch, content):
            normal = compose_esocial(data.hr.database)
            failing = EsocialReconciliationService(
                normal.authorization,
                PostgresEsocialUnitOfWork(
                    data.hr.database, CorporateEmployerDirectory, outbox=FailingOutbox()
                ),
                normal.parser,
            )
            key = uuid4().hex
            actor = ctx(data.company, data.maker)
            with pytest.raises(RuntimeError):
                await failing.upload(actor, data.company, content, key, meta())
            async with data.hr.database.session() as session:
                assert (
                    await session.scalar(
                        select(func.count())
                        .select_from(EsocialReturnModel)
                        .where(EsocialReturnModel.company_id == data.company)
                    )
                    == 0
                )
            imported = await normal.upload(actor, data.company, content, key, meta())
            key = uuid4().hex
            with pytest.raises(RuntimeError):
                await failing.reconcile(
                    actor,
                    data.company,
                    date(2026, 10, 1),
                    (UUID(batch["id"]),),
                    tuple(UUID(r["id"]) for r in imported["items"]),
                    Decimal("0.00"),
                    key,
                    meta(),
                )
            async with data.hr.database.session() as session:
                assert (
                    await session.scalar(
                        select(func.count())
                        .select_from(EsocialReconciliationModel)
                        .where(EsocialReconciliationModel.company_id == data.company)
                    )
                    == 0
                )
                assert (
                    await session.scalar(
                        select(func.count())
                        .select_from(EsocialSourceModel)
                        .where(EsocialSourceModel.company_id == data.company)
                    )
                    == 0
                )

            recovered = await normal.reconcile(
                actor,
                data.company,
                date(2026, 10, 1),
                (UUID(batch["id"]),),
                tuple(UUID(r["id"]) for r in imported["items"]),
                Decimal("0.00"),
                key,
                meta(),
            )
            assert recovered["status"] == "INCOMPLETE"

    asyncio.run(scenario())


def test_concurrent_imports_and_reconciliation_replays_have_one_effect() -> None:
    async def scenario() -> None:
        async with closed_fixture() as (data, batch, content):
            service = compose_esocial(data.hr.database)
            actor = ctx(data.company, data.maker)
            imports = await asyncio.wait_for(
                asyncio.gather(
                    *(
                        service.upload(actor, data.company, content, uuid4().hex, meta())
                        for _ in range(4)
                    )
                ),
                30,
            )
            assert sorted(r["inserted"] for r in imports) == [0, 0, 0, 5]
            documents = imports[0]["items"]
            key = uuid4().hex
            reports = await asyncio.wait_for(
                asyncio.gather(
                    *(
                        service.reconcile(
                            actor,
                            data.company,
                            date(2026, 10, 1),
                            (UUID(batch["id"]),),
                            tuple(UUID(r["id"]) for r in documents),
                            Decimal("0.00"),
                            key,
                            meta(),
                        )
                        for _ in range(3)
                    )
                ),
                30,
            )
            assert len({r["id"] for r in reports}) == 1
            async with data.hr.database.session() as session:
                assert (
                    await session.scalar(
                        select(func.count())
                        .select_from(EsocialReturnModel)
                        .where(EsocialReturnModel.company_id == data.company)
                    )
                    == 5
                )
                assert (
                    await session.scalar(
                        select(func.count())
                        .select_from(EsocialReconciliationModel)
                        .where(EsocialReconciliationModel.company_id == data.company)
                    )
                    == 1
                )
                assert (
                    await session.scalar(
                        select(func.count())
                        .select_from(OutboxEventModel)
                        .where(
                            OutboxEventModel.event_type == "EsocialReconciliationCompleted",
                            OutboxEventModel.payload["company_id"].astext == str(data.company),
                        )
                    )
                    == 1
                )

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "table", ["esocial_return", "esocial_reconciliation", "esocial_reconciliation_source"]
)
@pytest.mark.parametrize("operation", ["UPDATE", "DELETE", "TRUNCATE"])
def test_esocial_postgresql_evidence_is_append_only(table: str, operation: str) -> None:
    async def scenario() -> None:
        async with closed_fixture() as (data, batch, content):
            service = compose_esocial(data.hr.database)
            documents = await service.upload(
                ctx(data.company), data.company, content, uuid4().hex, meta()
            )
            await service.reconcile(
                ctx(data.company),
                data.company,
                date(2026, 10, 1),
                (UUID(batch["id"]),),
                tuple(UUID(r["id"]) for r in documents["items"]),
                Decimal("0.00"),
                uuid4().hex,
                meta(),
            )
            query = (
                f"{operation} payroll.{table} CASCADE"
                if operation == "TRUNCATE"
                else (
                    f"DELETE FROM payroll.{table} WHERE company_id=:company"
                    if operation == "DELETE"
                    else f"UPDATE payroll.{table} SET company_id=company_id WHERE company_id=:company"
                )
            )
            async with data.hr.database.session() as session, session.begin():
                with pytest.raises(IntegrityError):
                    await session.execute(text(query), {"company": data.company})

    asyncio.run(scenario())
