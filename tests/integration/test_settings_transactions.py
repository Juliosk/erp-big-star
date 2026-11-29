"""Revision contention, duplicate concurrent commands and infrastructure error contracts."""

import asyncio
from uuid import uuid4

import httpx2 as httpx
import pytest
from sqlalchemy import func, select

from erp.modules.system_settings.application.ports import Metadata
from erp.modules.system_settings.domain.catalog import Group, SettingsError
from erp.modules.system_settings.domain.configuration import Configuration
from erp.modules.system_settings.infrastructure.models import SettingsRevisionModel
from erp.modules.system_settings.infrastructure.repository import SettingsRepository
from tests.integration.test_hr_repository import hr_fixture
from tests.integration.test_system_settings_api import BASE, application, body, context, headers
from tests.unit.modules.system_settings.test_cipher import cipher

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("replay", [False, True])
def test_settings_existing_revision_concurrent_commands(replay: bool) -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            app, _ = application(data)
            params = {"company_id": str(data.employee.company_id)}
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://test", headers=headers()
            ) as client:
                path = BASE + "/groups/general"
                assert (
                    await client.patch(path, params=params, json=body(), headers=headers(0))
                ).status_code == 200
                barrier = asyncio.Barrier(2)
                key = str(uuid4())

                async def write(name: str) -> httpx.Response:
                    await barrier.wait()
                    return await client.patch(
                        path,
                        params=params,
                        json=body({"display_name": "same" if replay else name}),
                        headers=headers(1, key if replay else None),
                    )

                results = await asyncio.wait_for(
                    asyncio.gather(write("first"), write("second")), 20
                )
                assert sorted(r.status_code for r in results) == (
                    [200, 200] if replay else [200, 409]
                )
                if replay:
                    assert results[0].json() == results[1].json()
                assert (await client.get(path, params=params)).headers["etag"] == '"2"'
            async with data.database.session() as session:
                assert (
                    await session.scalar(
                        select(func.count())
                        .select_from(SettingsRevisionModel)
                        .where(SettingsRevisionModel.company_id == data.employee.company_id)
                    )
                    == 2
                )

    asyncio.run(scenario())


def test_settings_infrastructure_failure_and_missing_resolver_do_not_reflect_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            app, resolver = application(data)
            params = {"company_id": str(data.employee.company_id)}
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://test", headers=headers()
            ) as client:
                app.state.security_context_resolver = None
                assert (await client.get(BASE + "/groups", params=params)).status_code == 503
                app.state.security_context_resolver = resolver
                client.headers["Authorization"] = "Bearer invalid"
                assert (await client.get(BASE + "/groups", params=params)).status_code == 401
                client.headers.update(headers())

                async def fail(*args: object, **kwargs: object) -> object:
                    raise RuntimeError("never-reflect-database-secret")

                monkeypatch.setattr(app.state.system_settings, "get", fail)
                response = await client.get(BASE + "/groups/general", params=params)
                assert response.status_code == 503
                assert "never-reflect" not in response.text
                assert response.headers["cache-control"] == "no-store"
                with pytest.raises(SettingsError):
                    await app.state.system_settings.history(
                        context(data.employee.company_id),
                        data.employee.company_id,
                        Group.GENERAL,
                        limit=0,
                        offset=0,
                    )
                with pytest.raises(SettingsError):
                    await app.state.system_settings.update(
                        context(data.employee.company_id),
                        data.employee.company_id,
                        Group.GENERAL,
                        values={"page_size": 25},
                        secrets=(),
                        expected=0,
                        reason="short",
                        key=str(uuid4()),
                        metadata=Metadata(uuid4(), uuid4()),
                    )
            # Real foreign-key failure is translated without owning transaction control.
            async with data.database.session() as session, session.begin():
                company = uuid4()
                with pytest.raises(SettingsError, match="integrity"):
                    await SettingsRepository(session, company, cipher()).save(
                        Configuration(company, Group.GENERAL).change({"page_size": 25}, (), 0),
                        expected=0,
                        actor_id=uuid4(),
                        secrets=(),
                    )

    asyncio.run(scenario())
