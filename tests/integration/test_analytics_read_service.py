"""M21 application service against PostgreSQL, real M1 authorization and rollback faults."""

import asyncio
from dataclasses import replace
from functools import partial
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Connection, event, func, select, text
from sqlalchemy.exc import DBAPIError

from erp.modules.admin.contracts import CompanyAccessService
from erp.modules.analytics.application.aggregation import AnalyticsReadService
from erp.modules.analytics.application.permissions import AnalyticsAuthorization
from erp.modules.analytics.application.read_models import AnalyticsNotFoundError
from erp.modules.analytics.domain.facts import Channel
from erp.modules.analytics.domain.metrics import KPIReport, MetricCode
from erp.modules.analytics.domain.values import AnalyticsError
from erp.modules.analytics.infrastructure.database import bind_tenant
from erp.modules.analytics.infrastructure.models import (
    AnalyticsAuditModel,
    EvidenceModel,
    SnapshotModel,
)
from erp.modules.analytics.infrastructure.repository import AnalyticsRepository
from erp.platform.errors import ApplicationError
from tests.analytics_database import analytical_database
from tests.unit.modules.analytics.evidence_samples import evidence
from tests.unit.modules.analytics.samples import COMPANY, SCOPE
from tests.unit.modules.analytics.test_permissions import context
from tests.unit.modules.payroll.test_permissions import COMPANY as AUTH_COMPANY
from tests.unit.modules.payroll.test_permissions import Directory

pytestmark = pytest.mark.integration


async def allowed(report: KPIReport) -> None:
    assert report.scope.company_id == COMPANY


def test_application_queries_all_kpis_filters_versions_and_authorizes_every_return() -> None:
    async def scenario() -> None:
        async with analytical_database() as fixture:
            db, source, actor, id_ = fixture.database, evidence(), uuid4(), uuid4()
            async with db.transaction(COMPANY) as repo:
                await repo.add_evidence(source, actor_id=actor)
            calls: list[KPIReport] = []

            async def authorize(report: KPIReport) -> None:
                calls.append(report)

            service = AnalyticsReadService(partial(db.transaction, COMPANY), authorize)
            calculated = await service.calculate(source.id, SCOPE, uom="PC")
            assert {m.code for m in calculated.metrics} == set(MetricCode)
            assert (
                len(
                    (
                        await service.calculate(source.id, SCOPE, uom="PC", channel=Channel.SHOPEE)
                    ).metrics
                )
                == 6
            )
            first = await service.project(
                source.id, SCOPE, projection_id=id_, expected_version=0, actor_id=actor, uom="PC"
            )
            second = await service.project(
                source.id, SCOPE, projection_id=id_, expected_version=1, actor_id=actor, uom="PC"
            )
            assert second.version == 2
            assert await service.get(id_) == second
            assert await service.get(id_, version=1) == first
            assert len((await service.get(id_, channel=Channel.B2B)).report.metrics) == 6
            assert await service.list(SCOPE, limit=1) == (second,)
            assert await service.list(SCOPE, offset=1) == ()
            assert len(calls) == 8
            for action in (
                service.get(uuid4()),
                service.calculate(uuid4(), SCOPE, uom="PC"),
                service.project(
                    uuid4(),
                    SCOPE,
                    projection_id=uuid4(),
                    expected_version=0,
                    actor_id=actor,
                    uom="PC",
                ),
            ):
                with pytest.raises(AnalyticsNotFoundError):
                    await action
            foreign = AnalyticsReadService(partial(db.transaction, uuid4()), authorize)
            with pytest.raises(AnalyticsNotFoundError):
                await foreign.get(id_)

    asyncio.run(scenario())


def test_real_authorization_is_required_before_persistence_or_return() -> None:
    async def scenario() -> None:
        async with analytical_database() as fixture:
            db, source, actor = fixture.database, evidence(), uuid4()

            # Domain evidence is re-keyed to the synthetic company directory.
            def scoped(facts: Any) -> Any:
                if facts is None:
                    return None
                return replace(
                    facts,
                    facts=tuple(
                        replace(f, key=replace(f.key, company_id=AUTH_COMPANY.id))
                        for f in facts.facts
                    ),
                )

            source = replace(
                source,
                scope=replace(SCOPE, company_id=AUTH_COMPANY.id),
                **{
                    name: scoped(getattr(source, name))
                    for name in (
                        "revenue",
                        "orders",
                        "production_orders",
                        "production_yields",
                        "payables",
                        "receivables",
                        "bank",
                        "payroll",
                        "attendance",
                    )
                },
            )
            async with db.transaction(AUTH_COMPANY.id) as repo:
                await repo.add_evidence(source, actor_id=actor)
            gate = AnalyticsAuthorization(CompanyAccessService(Directory()))
            denied = AnalyticsReadService(
                partial(db.transaction, AUTH_COMPANY.id),
                partial(gate.require_report, context(permissions=frozenset())),
            )
            id_ = uuid4()
            with pytest.raises(ApplicationError):
                await denied.project(
                    source.id,
                    source.scope,
                    projection_id=id_,
                    expected_version=0,
                    actor_id=actor,
                    uom="PC",
                )
            async with db.transaction(AUTH_COMPANY.id) as repo:
                assert await repo.get_projection(id_) is None
            service = AnalyticsReadService(
                partial(db.transaction, AUTH_COMPANY.id), partial(gate.require_report, context())
            )
            await service.project(
                source.id,
                source.scope,
                projection_id=id_,
                expected_version=0,
                actor_id=actor,
                uom="PC",
            )
            for action in (
                denied.get(id_),
                denied.list(source.scope),
                denied.calculate(source.id, source.scope, uom="PC"),
            ):
                with pytest.raises(ApplicationError):
                    await action

    asyncio.run(scenario())


@pytest.mark.parametrize("resource", ["evidence", "projection"])
def test_audit_failure_rolls_back_all_business_state(resource: str) -> None:
    async def scenario() -> None:
        async with analytical_database() as fixture:
            db, source, actor = fixture.database, evidence(), uuid4()
            if resource == "projection":
                async with db.transaction(COMPANY) as repo:
                    await repo.add_evidence(source, actor_id=actor)

            def fail_audit(
                conn: Connection,
                cursor: object,
                statement: str,
                parameters: object,
                ctx: object,
                many: bool,
            ) -> None:
                if statement.startswith("INSERT INTO analytics_admin.audit_log"):
                    raise RuntimeError("injected audit failure")

            async def mutation() -> None:
                if resource == "evidence":
                    async with db.transaction(COMPANY) as repo:
                        await repo.add_evidence(source, actor_id=actor)
                else:
                    service = AnalyticsReadService(partial(db.transaction, COMPANY), allowed)
                    await service.project(
                        source.id,
                        SCOPE,
                        projection_id=uuid4(),
                        expected_version=0,
                        actor_id=actor,
                        uom="PC",
                    )

            event.listen(db.engine.sync_engine, "before_cursor_execute", fail_audit)
            try:
                with pytest.raises(RuntimeError, match="audit failure"):
                    await mutation()
            finally:
                event.remove(db.engine.sync_engine, "before_cursor_execute", fail_audit)
            async with db.sessions() as session, session.begin():
                await bind_tenant(session, COMPANY)
                assert await session.scalar(select(func.count()).select_from(EvidenceModel)) == (
                    1 if resource == "projection" else 0
                )
                assert await session.scalar(select(func.count()).select_from(SnapshotModel)) == 0
                assert await session.scalar(
                    select(func.count()).select_from(AnalyticsAuditModel)
                ) == (1 if resource == "projection" else 0)

    asyncio.run(scenario())


def test_rls_enforces_tenant_without_superuser_or_bypass_and_context_is_local() -> None:
    async def scenario() -> None:
        async with analytical_database() as fixture:
            db, source, actor = fixture.database, evidence(), uuid4()
            role = "m21_test_" + uuid4().hex
            async with db.transaction(COMPANY) as repo:
                await repo.add_evidence(source, actor_id=actor)
            async with db.engine.begin() as conn:
                await conn.execute(text(f"CREATE ROLE {role} NOLOGIN NOSUPERUSER NOBYPASSRLS"))
                await conn.execute(text(f"GRANT USAGE ON SCHEMA fact TO {role}"))
                await conn.execute(
                    text(f"GRANT SELECT, INSERT ON fact.evidence_snapshot TO {role}")
                )
            try:
                async with db.sessions() as session, session.begin():
                    await session.execute(text(f"SET LOCAL ROLE {role}"))
                    assert (
                        await session.scalar(select(func.count()).select_from(EvidenceModel)) == 0
                    )
                    await bind_tenant(session, COMPANY)
                    assert (
                        await session.scalar(select(func.count()).select_from(EvidenceModel)) == 1
                    )
                    with pytest.raises(DBAPIError, match="row-level security"):
                        await session.execute(
                            text(
                                "INSERT INTO fact.evidence_snapshot (company_id, id, period_start, period_end, as_of, currency, timezone, payload, payload_hash, created_by) SELECT :other, id, period_start, period_end, as_of, currency, timezone, payload, payload_hash, created_by FROM fact.evidence_snapshot"
                            ),
                            {"other": uuid4()},
                        )
                async with db.sessions() as session, session.begin():
                    await session.execute(text(f"SET LOCAL ROLE {role}"))
                    assert (
                        await session.scalar(select(func.count()).select_from(EvidenceModel)) == 0
                    )
                    await bind_tenant(session, uuid4())
                    assert (
                        await session.scalar(select(func.count()).select_from(EvidenceModel)) == 0
                    )
            finally:
                async with db.engine.begin() as conn:
                    await conn.execute(text(f"DROP OWNED BY {role}"))
                    await conn.execute(text(f"DROP ROLE {role}"))

    asyncio.run(scenario())


def test_service_and_repository_validation_fail_closed() -> None:
    async def scenario() -> None:
        async with analytical_database() as fixture:
            db, source, actor = fixture.database, evidence(), uuid4()
            service = AnalyticsReadService(partial(db.transaction, COMPANY), allowed)
            for version in (-1, True):
                with pytest.raises(AnalyticsError):
                    await service.project(
                        source.id,
                        SCOPE,
                        projection_id=uuid4(),
                        expected_version=version,
                        actor_id=actor,
                        uom="PC",
                    )
            for offset, limit in ((-1, 1), (0, 0), (0, 101), (False, 1)):
                with pytest.raises(AnalyticsError):
                    await service.list(SCOPE, offset=offset, limit=limit)
            async with db.sessions() as session:
                with pytest.raises(ValueError, match="open"):
                    await bind_tenant(session, COMPANY)
                with pytest.raises(AnalyticsError):
                    AnalyticsRepository(session, company_id=UUID(int=0))
            async with db.transaction(COMPANY) as repo:
                for version in (0, -1, True):
                    with pytest.raises(AnalyticsError):
                        await repo.get_projection(uuid4(), version=version)
                for offset, limit in ((-1, 1), (0, 0)):
                    with pytest.raises(AnalyticsError):
                        await repo.list_projections(SCOPE, offset=offset, limit=limit)

    asyncio.run(scenario())
