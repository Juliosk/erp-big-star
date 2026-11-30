"""Authorized company settings use cases, independent of HTTP and persistence."""

from typing import Any
from uuid import UUID

from erp.modules.admin.contracts import SecurityContext
from erp.modules.system_settings.application.permissions import (
    BOOTSTRAP,
    CONNECTIVITY,
    MANAGE,
    READ,
    SECRETS,
    SettingsAuthorization,
)
from erp.modules.system_settings.application.ports import Metadata, SettingsUnitOfWork
from erp.modules.system_settings.domain.catalog import (
    DEFINITIONS,
    Group,
    Kind,
    Scalar,
    SettingsError,
    fields,
)
from erp.modules.system_settings.domain.configuration import Configuration, SecretChange


def view(value: Configuration) -> dict[str, Any]:
    return {
        "company_id": str(value.company_id),
        "group": value.group.value,
        "version": value.version,
        "values": value.resolved,
        "secrets": {
            d.key: {
                "configured": d.key in value.configured_secrets,
                "value": "***MASKED***" if d.key in value.configured_secrets else None,
            }
            for d in fields(value.group)
            if d.kind == Kind.SECRET
        },
    }


class SettingsService:
    def __init__(
        self, authorization: SettingsAuthorization, unit_of_work: SettingsUnitOfWork
    ) -> None:
        self.authorization, self.unit_of_work = authorization, unit_of_work

    async def catalog(self, context: SecurityContext, company_id: UUID) -> dict[str, Any]:
        await self.authorization.require(context, company_id, READ)
        return {
            "groups": [
                {
                    "group": group.value,
                    "fields": [
                        {
                            "key": d.key,
                            "label": d.label,
                            "kind": d.kind.value,
                            "default": d.default,
                            "minimum": d.minimum,
                            "maximum": d.maximum,
                            "choices": list(d.choices),
                            "editable": d.editable,
                            "station": d.station,
                            "description": d.description,
                        }
                        for d in fields(group)
                    ],
                }
                for group in Group
            ]
        }

    async def get(self, context: SecurityContext, company_id: UUID, group: Group) -> dict[str, Any]:
        await self.authorization.require(context, company_id, READ)
        async with self.unit_of_work.open(company_id) as tx:
            return view(await tx.repository.get(group))

    async def list(self, context: SecurityContext, company_id: UUID) -> dict[str, Any]:
        await self.authorization.require(context, company_id, READ)
        async with self.unit_of_work.open(company_id) as tx:
            return {
                "company_id": str(company_id),
                "items": [
                    {
                        "group": v.group.value,
                        "version": v.version,
                        "configured_secrets": len(v.configured_secrets),
                    }
                    for v in await tx.repository.all()
                ],
                "permissions": {
                    str(key): key in context.permissions for key in (MANAGE, SECRETS, CONNECTIVITY)
                },
            }

    async def bootstrap(self, context: SecurityContext, company_id: UUID) -> dict[str, Any]:
        await self.authorization.require(context, company_id, BOOTSTRAP)
        async with self.unit_of_work.open(company_id) as tx:
            values = await tx.repository.all()
        return {
            "company_id": str(company_id),
            "api_base": "/api/v1",
            "ui_base": "/ui/",
            "contract_version": 1,
            "connection": {"mode": "server_api", "direct_database_access": False,
                           "infrastructure_secrets": False},
            "groups": {
                v.group.value: {
                    "version": v.version,
                    "values": {
                        d.key: v.resolved[d.key]
                        for d in DEFINITIONS
                        if d.group == v.group and d.station
                    },
                }
                for v in values
                if any(d.station for d in fields(v.group))
            },
        }

    async def history(
        self, context: SecurityContext, company_id: UUID, group: Group, *, limit: int, offset: int
    ) -> dict[str, Any]:
        await self.authorization.require(context, company_id, READ)
        if not 1 <= limit <= 100 or offset < 0:
            raise SettingsError("Invalid history pagination.")
        async with self.unit_of_work.open(company_id) as tx:
            rows = await tx.repository.history(group, limit=limit + 1, offset=offset)
        return {
            "items": [
                {
                    "id": str(r.id),
                    "version": r.version,
                    "actor_id": str(r.actor_id),
                    "reason": r.reason,
                    "snapshot": r.snapshot,
                    "changed_keys": list(r.changed_keys),
                    "created_at": r.created_at.isoformat(),
                }
                for r in rows[:limit]
            ],
            "has_more": len(rows) > limit,
        }

    async def update(
        self,
        context: SecurityContext,
        company_id: UUID,
        group: Group,
        *,
        values: dict[str, Scalar],
        secrets: tuple[SecretChange, ...],
        expected: int,
        reason: str,
        key: str,
        metadata: Metadata,
    ) -> dict[str, Any]:
        await self.authorization.require(context, company_id, MANAGE)
        if group == Group.CONNECTIVITY:
            await self.authorization.require(context, company_id, CONNECTIVITY)
        if secrets:
            await self.authorization.require(context, company_id, SECRETS)
        if not isinstance(reason, str) or not 8 <= len(reason.strip()) <= 500:
            raise SettingsError("An operational reason of 8 to 500 characters is required.")
        reason = reason.strip()
        # Validate the public catalog and secret command before claiming a retry key.
        Configuration(company_id, group).change(values, secrets, expected=0)
        actor = context.principal.user_id
        async with self.unit_of_work.open(company_id) as tx:
            claim, replay = await tx.effects.claim(
                actor_id=actor,
                group=group,
                key=key,
                expected=expected,
                values=values,
                secrets=secrets,
                reason=reason,
            )
            if replay is not None:
                return replay
            before = await tx.repository.get(group)
            after = before.change(values, secrets, expected=expected)
            changed = tuple(sorted([*values, *(s.key for s in secrets)]))
            await tx.repository.save(after, expected=expected, actor_id=actor, secrets=secrets)
            await tx.effects.record(
                before=before,
                after=after,
                actor_id=actor,
                changed=changed,
                reason=reason,
                metadata=metadata,
            )
            result = view(after)
            await tx.effects.complete(claim, result)
            return result
