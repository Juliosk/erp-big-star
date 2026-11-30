"""Typed company configuration and safe station bootstrap REST contracts."""

import hashlib
import json
from typing import Annotated, Any, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr

from erp.modules.admin.contracts import SecurityContext, SecurityContextResolver
from erp.modules.system_settings.api.boundary import SettingsRoute, require_version
from erp.modules.system_settings.application.diagnostics import SettingsDiagnosticsService
from erp.modules.system_settings.application.ports import Metadata
from erp.modules.system_settings.application.service import SettingsService
from erp.modules.system_settings.domain.catalog import Group
from erp.modules.system_settings.domain.configuration import SecretChange
from erp.platform.errors import ApplicationError, ErrorEnvelope
from erp.platform.idempotency.http import require_idempotency_key

router = APIRouter(
    prefix="/api/v1/settings",
    tags=["settings"],
    route_class=SettingsRoute,
    responses={s: {"model": ErrorEnvelope} for s in (400, 401, 403, 404, 409, 422, 428, 503)},
)
bearer = HTTPBearer(auto_error=False)


class SecretInput(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    key: str = Field(min_length=1, max_length=64)
    action: Literal["replace", "clear"]
    value: StrictStr | None = Field(default=None, max_length=8192, repr=False)


class PatchInput(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    values: dict[str, StrictStr | StrictInt | StrictBool | None] = Field(
        default_factory=dict, max_length=32
    )
    secrets: list[SecretInput] = Field(default_factory=list, max_length=4, repr=False)
    reason: str = Field(min_length=8, max_length=500)


async def security(
    request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]
) -> SecurityContext:
    if credentials is None:
        raise ApplicationError(
            code="AUTHENTICATION_REQUIRED",
            message="A Bearer token is required.",
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )
    resolver = cast(
        SecurityContextResolver | None,
        getattr(request.app.state, "security_context_resolver", None),
    )
    if resolver is None:
        raise ApplicationError(
            code="AUTHENTICATION_UNAVAILABLE",
            message="Authentication unavailable.",
            status_code=503,
        )
    context = await resolver.resolve(credentials.credentials)
    if context is None:
        raise ApplicationError(
            code="AUTHENTICATION_REQUIRED",
            message="Invalid access token.",
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )
    return context


def service(request: Request) -> SettingsService:
    value = getattr(request.app.state, "system_settings", None)
    if not isinstance(value, SettingsService):
        raise ApplicationError(
            code="SETTINGS_UNAVAILABLE", message="Settings unavailable.", status_code=503
        )
    return value


Context = Annotated[SecurityContext, Depends(security)]
Service = Annotated[SettingsService, Depends(service)]
Version = Annotated[int, Depends(require_version)]
Key = Annotated[str, Depends(require_idempotency_key)]


@router.get("/catalog")
async def catalog(company_id: UUID, context: Context, service: Service) -> dict[str, Any]:
    return await service.catalog(context, company_id)


@router.get("/diagnostics")
async def diagnostics(company_id: UUID, context: Context, request: Request) -> dict[str, Any]:
    value = getattr(request.app.state, "settings_diagnostics", None)
    if not isinstance(value, SettingsDiagnosticsService):
        raise ApplicationError(code="DIAGNOSTICS_UNAVAILABLE",
                               message="Operational diagnostics unavailable.", status_code=503)
    return await value.get(context, company_id)


@router.get("/groups")
@router.get("/cockpit")
async def groups(company_id: UUID, context: Context, service: Service) -> dict[str, Any]:
    return await service.list(context, company_id)


@router.get("/bootstrap")
async def bootstrap(
    company_id: UUID, context: Context, service: Service, response: Response
) -> dict[str, Any]:
    value = await service.bootstrap(context, company_id)
    response.headers["ETag"] = (
        '"boot-' + hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:32] + '"'
    )
    return value


@router.get("/groups/{group}")
async def detail(
    company_id: UUID, group: Group, context: Context, service: Service, response: Response
) -> dict[str, Any]:
    value = await service.get(context, company_id, group)
    response.headers["ETag"] = f'"{value["version"]}"'
    return value


@router.get("/groups/{group}/history")
async def history(
    company_id: UUID,
    group: Group,
    context: Context,
    service: Service,
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dict[str, Any]:
    return {
        **await service.history(
            context, company_id, group, limit=page_size, offset=(page - 1) * page_size
        ),
        "page": page,
        "page_size": page_size,
    }


@router.patch("/groups/{group}")
async def update(
    company_id: UUID,
    group: Group,
    body: PatchInput,
    context: Context,
    service: Service,
    version: Version,
    key: Key,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    value = await service.update(
        context,
        company_id,
        group,
        values=body.values,
        secrets=tuple(SecretChange(s.key, s.action, s.value) for s in body.secrets),
        expected=version,
        reason=body.reason,
        key=key,
        metadata=Metadata(
            UUID(request.state.request_id),
            UUID(request.state.correlation_id),
            request.client.host if request.client else None,
        ),
    )
    response.headers["ETag"] = f'"{value["version"]}"'
    return value
