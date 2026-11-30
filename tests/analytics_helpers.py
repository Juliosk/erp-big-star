"""Synthetic M21 test authorities and fixtures; no operator data or external calls."""

from dataclasses import replace
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from fastapi import FastAPI

from erp.apps.api.app import create_app
from erp.modules.admin.contracts import (
    AuthenticationLevel,
    CompanyAccessService,
    PermissionCode,
    SecurityContext,
)
from erp.modules.analytics.application.aggregation import aggregate
from erp.modules.analytics.application.ingestion import RefreshSpec
from erp.modules.analytics.application.permissions import AnalyticsAuthorization
from erp.modules.analytics.application.queries import AnalyticsQueryService
from erp.modules.analytics.application.read_models import AnalyticalEvidence, AnalyticalProjection
from erp.modules.analytics.infrastructure.database import (
    AnalyticsDatabase,
    AnalyticsDatabaseSettings,
)
from erp.platform.config import Settings
from tests.unit.modules.analytics.evidence_samples import evidence
from tests.unit.modules.analytics.samples import SCOPE
from tests.unit.modules.analytics.test_permissions import context
from tests.unit.modules.payroll.test_permissions import COMPANY, Directory


class InertOperationalDatabase:
    async def ping(self) -> None:
        return None

    async def dispose(self) -> None:
        return None


class Resolver:
    def __init__(self) -> None:
        self.contexts = {
            "bi-admin": context(),
            "bi-denied": context(permissions=frozenset()),
            "bi-level-one": context(level=AuthenticationLevel.LEVEL_1),
            "bi-commercial": context(
                permissions=frozenset(
                    PermissionCode(c)
                    for c in ("analytics.dashboard.read", "analytics.commercial.read")
                )
            ),
        }

    async def resolve(self, access_token: str) -> SecurityContext | None:
        return self.contexts.get(access_token)


def normalized(
    *, company_id: UUID = COMPANY.id, cutoff: datetime = SCOPE.as_of
) -> AnalyticalEvidence:
    original = evidence()

    def scope_rows(rows: Any) -> Any:
        return (
            None
            if rows is None
            else replace(
                rows,
                facts=tuple(
                    replace(f, key=replace(f.key, company_id=company_id, observed_at=cutoff))
                    for f in rows.facts
                ),
            )
        )

    result = replace(
        original,
        scope=replace(SCOPE, company_id=company_id, as_of=cutoff),
        **{
            name: scope_rows(getattr(original, name))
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
    return replace(
        result,
        production_yields=replace(
            result.production_yields,
            facts=tuple(replace(f, uom="EA") for f in result.production_yields.facts),
        ),
    )


class SyntheticSource:
    async def capture(self, spec: RefreshSpec, cutoff: datetime) -> AnalyticalEvidence:
        result = normalized(company_id=spec.company_id, cutoff=cutoff)
        assert result.scope == spec.scope(cutoff)
        return result


async def seed(database: AnalyticsDatabase) -> tuple[AnalyticalEvidence, AnalyticalProjection]:
    source = normalized()
    saved = AnalyticalProjection(
        uuid4(), source.id, 1, "EA", aggregate(source, source.scope, uom="EA")
    )
    async with database.transaction(source.scope.company_id) as repository:
        await repository.add_evidence(source, actor_id=uuid4())
        await repository.save_projection(saved, expected_version=0, actor_id=uuid4())
    return source, saved


def application(config: AnalyticsDatabaseSettings) -> FastAPI:
    analytical = AnalyticsDatabase(config)
    queries = AnalyticsQueryService(
        analytical.transaction, AnalyticsAuthorization(CompanyAccessService(Directory()))
    )
    return create_app(
        Settings.model_validate({"environment": "test"}),
        database=InertOperationalDatabase(),
        security_context_resolver=Resolver(),
        analytics_queries=queries,
        analytics_database=analytical,
    )
