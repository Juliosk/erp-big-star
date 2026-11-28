"""Registered profiles enforce company/principal scope before REP access."""

import asyncio
import json
from dataclasses import asdict
from uuid import uuid4

import httpx2 as httpx
import pytest

from erp.modules.hr.domain.persistence_errors import HrScopeError
from erp.modules.hr.infrastructure.rep_gateway import RegisteredRepGateway, RepProfile
from tests.unit.modules.hr.afd_samples import afd
from tests.unit.modules.hr.test_rep_adapters import MARKS, SOURCE


def test_registered_rep_configuration_is_sanitized_and_company_bound() -> None:
    config = {"id": "trusted", **asdict(SOURCE), "login": "operator", "password": "private-secret"}
    registry = RegisteredRepGateway.from_json(json.dumps([config], default=str))
    assert registry.source(SOURCE.company_id, "trusted") == SOURCE
    assert "private-secret" not in repr(RepProfile("trusted", SOURCE, password="private-secret"))
    assert "login" not in str(registry.profiles(SOURCE.company_id))
    assert registry.profiles(uuid4()) == ()
    with pytest.raises(HrScopeError):
        registry.source(uuid4(), "trusted")
    with pytest.raises(ValueError, match="unique"):
        RegisteredRepGateway((RepProfile("same", SOURCE), RepProfile("same", SOURCE)))
    for value in ["broken", "{}", "[{}]", '[{"id":"x","password":123}]', '[{"id":""}]']:
        with pytest.raises(ValueError, match="configuration"):
            RegisteredRepGateway.from_json(value)


def test_registered_control_id_download_uses_server_credentials_and_original_afd(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = afd(SOURCE, MARKS)
    calls: list[httpx.Request] = []

    def reply(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path == "/login.fcgi":
            assert json.loads(request.content) == {
                "login": "operator",
                "password": "private-secret",
            }
            return httpx.Response(200, json={"session": "private-session"})
        return httpx.Response(200, content=original)

    monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda: httpx.MockTransport(reply))
    registry = RegisteredRepGateway(
        (
            RepProfile(
                "trusted",
                SOURCE,
                api_url="https://rep.example",
                login="operator",
                password="private-secret",
            ),
        )
    )
    batch = asyncio.run(registry.download(SOURCE.company_id, "trusted", 3))
    assert batch.original == original
    assert json.loads(calls[1].content)["initial_nsr"] == 3
    assert calls[-1].url.path == "/logout.fcgi"
