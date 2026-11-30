"""Real PostgreSQL read-model isolation, immutability, CAS and schema reversibility."""

import asyncio
from dataclasses import replace
from importlib import import_module
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import Connection, func, inspect, select, text
from sqlalchemy.exc import DBAPIError

from erp.modules.analytics.application.aggregation import aggregate
from erp.modules.analytics.application.read_models import (
    AnalyticalProjection,
    AnalyticsConflictError,
    AnalyticsVersionConflictError,
)
from erp.modules.analytics.domain.values import AnalyticsError, AnalyticsScopeError
from erp.modules.analytics.infrastructure.database import bind_tenant
from erp.modules.analytics.infrastructure.models import (
    AnalyticsAuditModel,
    AnalyticsBase,
    SnapshotModel,
)
from erp.platform.config import get_settings
from erp.platform.database import Base, Database
from tests.analytics_database import analytical_database, operational_migration_database
from tests.unit.modules.analytics.evidence_samples import evidence
from tests.unit.modules.analytics.samples import COMPANY, SCOPE

pytestmark = pytest.mark.integration


def projection(source_id: UUID) -> AnalyticalProjection:
    source = replace(evidence(), id=source_id)
    return AnalyticalProjection(uuid4(), source.id, 1, "PC", aggregate(source, SCOPE, uom="PC"))


def test_round_trip_replay_versions_audit_and_rollback() -> None:
    async def scenario() -> None:
        async with analytical_database() as fixture:
            database, source, actor = fixture.database, evidence(), uuid4()
            async with database.transaction(COMPANY) as repo:
                await repo.add_evidence(source, actor_id=actor)
                await repo.add_evidence(source, actor_id=actor)
                assert await repo.get_evidence(source.id) == source
                saved = projection(source.id)
                await repo.save_projection(saved, expected_version=0, actor_id=actor)
                second = replace(saved, version=2)
                await repo.save_projection(second, expected_version=1, actor_id=actor)
                assert await repo.get_projection(saved.id) == second
                assert await repo.get_projection(saved.id, version=1) == saved
                assert await repo.get_projection(uuid4()) is None
                assert await repo.get_evidence(uuid4()) is None
                assert await repo.list_projections(SCOPE, offset=0, limit=10) == (second,)
            async with database.sessions() as session, session.begin():
                await bind_tenant(session, COMPANY)
                assert (
                    await session.scalar(select(func.count()).select_from(AnalyticsAuditModel)) == 3
                )
            transient = evidence()

            async def aborted() -> None:
                async with database.transaction(COMPANY) as repo:
                    await repo.add_evidence(transient, actor_id=actor)
                    raise RuntimeError("rollback")

            with pytest.raises(RuntimeError, match="rollback"):
                await aborted()
            async with database.transaction(COMPANY) as repo:
                assert await repo.get_evidence(transient.id) is None
                with pytest.raises(AnalyticsConflictError):
                    await repo.add_evidence(replace(source, bank=None), actor_id=actor)
                with pytest.raises(AnalyticsVersionConflictError):
                    await repo.save_projection(saved, expected_version=0, actor_id=actor)
                with pytest.raises(AnalyticsVersionConflictError):
                    await repo.save_projection(second, expected_version=1, actor_id=actor)

    asyncio.run(scenario())


def test_strict_cross_tenant_reads_writes_session_binding_and_composite_foreign_keys() -> None:
    async def scenario() -> None:
        async with analytical_database() as fixture:
            db, source, actor, other = fixture.database, evidence(), uuid4(), uuid4()
            async with db.transaction(COMPANY) as repo:
                await repo.add_evidence(source, actor_id=actor)
                saved = projection(source.id)
                await repo.save_projection(saved, expected_version=0, actor_id=actor)
            async with db.transaction(other) as foreign:
                assert await foreign.get_evidence(source.id) is None
                assert await foreign.get_projection(saved.id) is None
                assert (
                    await foreign.list_projections(
                        replace(SCOPE, company_id=other), offset=0, limit=1
                    )
                    == ()
                )
                with pytest.raises(AnalyticsScopeError):
                    await foreign.add_evidence(source, actor_id=actor)
                with pytest.raises(AnalyticsScopeError):
                    await foreign.save_projection(saved, expected_version=0, actor_id=actor)
                with pytest.raises(AnalyticsScopeError):
                    await foreign.list_projections(SCOPE, offset=0, limit=1)
                with pytest.raises(AnalyticsConflictError):
                    await foreign.save_projection(
                        replace(
                            saved,
                            report=replace(
                                saved.report,
                                scope=replace(SCOPE, company_id=other),
                                metrics=tuple(
                                    replace(m, scope=replace(SCOPE, company_id=other))
                                    for m in saved.report.metrics
                                ),
                            ),
                        ),
                        expected_version=0,
                        actor_id=actor,
                    )
            async with db.sessions() as session, session.begin():
                await bind_tenant(session, COMPANY)
                with pytest.raises(ValueError, match="switch"):
                    await bind_tenant(session, other)
                nested = await session.begin_nested()
                with pytest.raises(DBAPIError):
                    await session.execute(
                        text(
                            "INSERT INTO semantic.kpi_snapshot (company_id, projection_id, version, evidence_id, period_start, period_end, as_of, currency, timezone, payload, payload_hash, created_by) SELECT :other, projection_id, 1, evidence_id, period_start, period_end, as_of, currency, timezone, payload, payload_hash, created_by FROM semantic.kpi_snapshot LIMIT 1"
                        ),
                        {"other": other},
                    )
                await nested.rollback()

    asyncio.run(scenario())


def test_database_rejects_mutation_of_evidence_snapshots_and_audit() -> None:
    async def scenario() -> None:
        async with analytical_database() as fixture:
            db, source, actor = fixture.database, evidence(), uuid4()
            async with db.transaction(COMPANY) as repo:
                await repo.add_evidence(source, actor_id=actor)
                await repo.save_projection(
                    projection(source.id), expected_version=0, actor_id=actor
                )
            for table in (
                "fact.evidence_snapshot",
                "semantic.kpi_snapshot",
                "analytics_admin.audit_log",
            ):
                for sql in (
                    f"UPDATE {table} SET company_id = company_id",
                    f"DELETE FROM {table}",
                    f"TRUNCATE {table} CASCADE",
                ):
                    async with db.sessions() as session, session.begin():
                        with pytest.raises(DBAPIError, match="append-only"):
                            await session.execute(text(sql))

    asyncio.run(scenario())


def test_real_parallel_projection_writers_allow_only_one_version_and_audit() -> None:
    async def scenario() -> None:
        async with analytical_database() as fixture:
            db, source, actor = fixture.database, evidence(), uuid4()
            saved = projection(source.id)
            async with db.transaction(COMPANY) as repo:
                await repo.add_evidence(source, actor_id=actor)
                await repo.save_projection(saved, expected_version=0, actor_id=actor)
            ready = asyncio.Event()
            started = 0

            async def writer() -> str:
                nonlocal started
                async with db.transaction(COMPANY) as repo:
                    assert await repo.get_projection(saved.id) == saved
                    started += 1
                    if started == 4:
                        ready.set()
                    await asyncio.wait_for(ready.wait(), 10)
                    try:
                        await repo.save_projection(
                            replace(saved, version=2), expected_version=1, actor_id=actor
                        )
                        return "saved"
                    except AnalyticsVersionConflictError:
                        return "conflict"

            results = await asyncio.wait_for(asyncio.gather(*(writer() for _ in range(4))), 20)
            assert results.count("saved") == 1
            assert results.count("conflict") == 3
            async with db.sessions() as session, session.begin():
                await bind_tenant(session, COMPANY)
                assert await session.scalar(select(func.count()).select_from(SnapshotModel)) == 2
                assert (
                    await session.scalar(select(func.count()).select_from(AnalyticsAuditModel)) == 3
                )

    asyncio.run(scenario())


def test_migration_0069_reversible_and_complete_analytical_metadata_has_no_drift() -> None:
    async def scenario() -> None:
        async with analytical_database() as fixture:
            for action, revision in (
                (command.downgrade, "0068"),
                (command.upgrade, "0069"),
                (command.upgrade, "0070"),
                (command.downgrade, "0069"),
                (command.upgrade, "0070"),
            ):
                await asyncio.to_thread(action, fixture.configuration, revision)
                async with fixture.database.engine.connect() as connection:

                    def verify(sync: Connection, revision: str = revision) -> None:
                        assert MigrationContext.configure(sync).get_current_heads() == (revision,)
                        if revision == "0068":
                            assert "fact" not in inspect(sync).get_schema_names()
                        else:
                            assert (
                                compare_metadata(
                                    MigrationContext.configure(
                                        sync,
                                        opts={
                                            "include_schemas": True,
                                            "compare_type": True,
                                            "compare_server_default": True,
                                            "include_object": lambda obj, name, kind, reflected, target: (
                                                not (
                                                    revision == "0069"
                                                    and kind == "table"
                                                    and name
                                                    in {
                                                        "inbox_event",
                                                        "source_cursor",
                                                        "refresh_job",
                                                    }
                                                )
                                            ),
                                        },
                                    ),
                                    AnalyticsBase.metadata,
                                )
                                == []
                            )
                            assert set(inspect(sync).get_schema_names()).isdisjoint(
                                {"admin", "payroll", "finance"}
                            )
                            count = sync.scalar(
                                text(
                                    "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname IN ('fact','semantic','analytics_admin') AND c.relkind='r' AND c.relrowsecurity AND c.relforcerowsecurity"
                                )
                            )
                            assert count == (4 if revision == "0069" else 7)

                    await connection.run_sync(verify)

    asyncio.run(scenario())


def test_operational_0069_marker_is_reversible_without_analytical_tables_or_drift() -> None:
    with operational_migration_database():
        verify_operational_reversal()


def verify_operational_reversal() -> None:
    import_module("erp.apps.api.app")
    config = Config("alembic.ini")

    async def verify(expected: str) -> None:
        db = Database(get_settings())
        try:
            async with db.engine.connect() as connection:

                def check(sync: Connection) -> None:
                    assert MigrationContext.configure(sync).get_current_heads() == (expected,)
                    assert set(inspect(sync).get_schema_names()).isdisjoint(
                        {"dim", "fact", "semantic", "analytics_admin"}
                    )
                    assert (
                        compare_metadata(
                            MigrationContext.configure(
                                sync,
                                opts={
                                    "include_schemas": True,
                                    "compare_type": True,
                                    "compare_server_default": True,
                                },
                            ),
                            Base.metadata,
                        )
                        == []
                    )

                await connection.run_sync(check)
        finally:
            await db.dispose()

    try:
        command.upgrade(config, "0069")
        asyncio.run(verify("0069"))
        command.downgrade(config, "0068")
        asyncio.run(verify("0068"))
        command.upgrade(config, "0069")
        asyncio.run(verify("0069"))
    finally:
        command.upgrade(config, "head")


def test_repository_detects_index_payload_disagreement_and_invalid_version_advance() -> None:
    async def scenario() -> None:
        async with analytical_database() as fixture:
            db, source, actor = fixture.database, evidence(), uuid4()
            saved = projection(source.id)
            async with db.transaction(COMPANY) as repo:
                await repo.add_evidence(source, actor_id=actor)
                await repo.save_projection(saved, expected_version=0, actor_id=actor)
                with pytest.raises(AnalyticsError, match="exactly one"):
                    await repo.save_projection(saved, expected_version=1, actor_id=actor)
            bad_evidence_id, bad_projection_id = uuid4(), uuid4()
            async with db.sessions() as session, session.begin():
                await session.execute(
                    text(
                        "INSERT INTO fact.evidence_snapshot (company_id, id, period_start, period_end, as_of, currency, timezone, payload, payload_hash, created_by) SELECT company_id, :bad, period_start, period_end, as_of, currency, timezone, payload, payload_hash, created_by FROM fact.evidence_snapshot"
                    ),
                    {"bad": bad_evidence_id},
                )
                await session.execute(
                    text("INSERT INTO semantic.projection VALUES (:company, :id, 1)"),
                    {"company": COMPANY, "id": bad_projection_id},
                )
                await session.execute(
                    text(
                        "INSERT INTO semantic.kpi_snapshot (company_id, projection_id, version, evidence_id, period_start, period_end, as_of, currency, timezone, payload, payload_hash, created_by) SELECT company_id, :bad, version, evidence_id, period_start, period_end, as_of, currency, timezone, payload, payload_hash, created_by FROM semantic.kpi_snapshot"
                    ),
                    {"bad": bad_projection_id},
                )
            async with db.transaction(COMPANY) as repo:
                with pytest.raises(AnalyticsError, match="index and payload"):
                    await repo.get_evidence(bad_evidence_id)
                with pytest.raises(AnalyticsError, match="index and snapshot"):
                    await repo.get_projection(bad_projection_id)
                assert (
                    await repo.list_projections(replace(SCOPE, timezone="UTC"), offset=0, limit=10)
                    == ()
                )

    asyncio.run(scenario())
