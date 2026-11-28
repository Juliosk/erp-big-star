"""Server-owned REP profiles. Browser input cannot select a host or credentials."""

import json
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import httpx2

from erp.modules.hr.application.rep import CrcAlgorithm, RepBatch, RepKind, RepSource
from erp.modules.hr.domain.persistence_errors import HrScopeError
from erp.modules.hr.infrastructure.afd import AfdParser
from erp.modules.hr.infrastructure.control_id import ControlIdApiAdapter, ControlIdPushAdapter


@dataclass(frozen=True)
class RepProfile:
    id: str
    source: RepSource
    previous_hash: str = ""
    api_url: str = ""
    login: str = field(default="", repr=False)
    password: str = field(default="", repr=False)
    push_actor_id: UUID | None = None


class RegisteredRepGateway:
    def __init__(self, profiles: tuple[RepProfile, ...] = ()) -> None:
        self._profiles = {(profile.source.company_id, profile.id): profile for profile in profiles}
        if len(self._profiles) != len(profiles):
            raise ValueError("REP profile ids must be unique within a company.")

    @classmethod
    def from_json(cls, original: str) -> RegisteredRepGateway:
        try:
            values = json.loads(original)
            if not isinstance(values, list):
                raise ValueError
            return cls(tuple(_profile(value) for value in values))
        except ValueError, KeyError, TypeError:
            raise ValueError("Invalid server HR REP profile configuration.") from None

    def _get(self, company_id: UUID, profile_id: str) -> RepProfile:
        profile = self._profiles.get((company_id, profile_id))
        if profile is None:
            raise HrScopeError("Registered REP profile not found.")
        return profile

    def profiles(self, company_id: UUID) -> tuple[dict[str, str], ...]:
        return tuple(
            {
                "id": profile.id,
                "rep_serial": profile.source.rep_serial,
                "kind": profile.source.kind.value,
                "api_enabled": str(bool(profile.api_url)).lower(),
            }
            for profile in self._profiles.values()
            if profile.source.company_id == company_id
        )

    def source(self, company_id: UUID, profile_id: str) -> RepSource:
        return self._get(company_id, profile_id).source

    def parse(
        self, company_id: UUID, profile_id: str, original: bytes, *, push_actor: UUID | None = None
    ) -> RepBatch:
        profile = self._get(company_id, profile_id)
        parser = AfdParser(previous_hash=profile.previous_hash)
        if push_actor is not None:
            if profile.push_actor_id != push_actor:
                raise HrScopeError("Push principal is not registered for this REP.")
            return ControlIdPushAdapter().parse(
                original,
                profile.source,
                authenticated_rep_serial=profile.source.rep_serial,
                parser=parser,
            )
        return parser.parse(original, profile.source)

    async def download(self, company_id: UUID, profile_id: str, initial_nsr: int) -> RepBatch:
        profile = self._get(company_id, profile_id)
        if not profile.api_url or not profile.login or not profile.password:
            raise ValueError("Control iD API is not configured for this REP profile.")
        async with httpx2.AsyncHTTPTransport() as transport:
            adapter = ControlIdApiAdapter(profile.api_url, transport)
            return await adapter.download(
                login=profile.login,
                password=profile.password,
                source=profile.source,
                initial_nsr=initial_nsr,
                parser=AfdParser(previous_hash=profile.previous_hash),
            )


def _profile(value: dict[str, Any]) -> RepProfile:
    if not isinstance(value, dict) or any(not isinstance(item, str) for item in value.values()):
        raise ValueError("REP profile fields must be strings.")
    if not value.get("id", "").strip() or len(value["id"]) > 100:
        raise ValueError("A bounded REP profile id is required.")
    source = RepSource(
        UUID(value["company_id"]),
        value["rep_serial"],
        value["factory_identifier"],
        value["employer_tax_id"],
        RepKind(value["kind"]),
        CrcAlgorithm(value["crc_algorithm"]),
    )
    return RepProfile(
        value["id"],
        source,
        value.get("previous_hash", ""),
        value.get("api_url", ""),
        value.get("login", ""),
        value.get("password", ""),
        UUID(value["push_actor_id"]) if value.get("push_actor_id") else None,
    )
