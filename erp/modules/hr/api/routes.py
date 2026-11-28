"""Official tenant-bound HR routes. All mutations delegate to authorized use cases."""

from dataclasses import asdict, replace
from datetime import date, datetime
from typing import Annotated, Any, NoReturn, cast
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from erp.modules.admin.contracts import SecurityContext, SecurityContextResolver
from erp.modules.hr.api.boundary import HrRoute, optional_version, require_version
from erp.modules.hr.api.schemas import (
    BindingInput,
    EmployeeInput,
    EmployeePatch,
    PolicyInput,
    ScheduleInput,
    SyncInput,
)
from erp.modules.hr.application.ingestion import HrIngestionService
from erp.modules.hr.application.permissions import HR_CONTRACT_MANAGE
from erp.modules.hr.application.ports import HrCommandMetadata
from erp.modules.hr.application.queries import HrQueryService
from erp.modules.hr.application.service import HrApplicationService
from erp.platform.errors import ApplicationError

router = APIRouter(prefix="/api/v1/hr", tags=["hr"], route_class=HrRoute)
bearer = HTTPBearer(auto_error=False)


async def security(
    request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]
) -> SecurityContext:
    if credentials is None:
        raise ApplicationError(
            code="AUTHENTICATION_REQUIRED",
            message="A Bearer access token is required.",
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


def commands(request: Request) -> HrApplicationService:
    service = getattr(request.app.state, "hr_commands", None)
    if not isinstance(service, HrApplicationService):
        raise ApplicationError(
            code="HR_UNAVAILABLE", message="HR service unavailable.", status_code=503
        )
    return service


def queries(request: Request) -> HrQueryService:
    service = getattr(request.app.state, "hr_queries", None)
    if not isinstance(service, HrQueryService):
        raise ApplicationError(
            code="HR_UNAVAILABLE", message="HR queries unavailable.", status_code=503
        )
    return service


def ingestion(request: Request) -> HrIngestionService:
    service = getattr(request.app.state, "hr_ingestion", None)
    if not isinstance(service, HrIngestionService):
        raise ApplicationError(
            code="HR_UNAVAILABLE", message="HR ingestion unavailable.", status_code=503
        )
    return service


Context = Annotated[SecurityContext, Depends(security)]
Commands = Annotated[HrApplicationService, Depends(commands)]
Queries = Annotated[HrQueryService, Depends(queries)]
Ingestion = Annotated[HrIngestionService, Depends(ingestion)]
Version = Annotated[int, Depends(require_version)]
OptionalVersion = Annotated[int | None, Depends(optional_version)]


def metadata(request: Request) -> HrCommandMetadata:
    return HrCommandMetadata(
        UUID(request.state.request_id),
        UUID(request.state.correlation_id),
        request.client.host if request.client else None,
    )


def etag(response: Response, version: int) -> None:
    response.headers["ETag"] = f'"{version}"'


def not_found() -> NoReturn:
    raise ApplicationError(
        code="HR_RESOURCE_NOT_FOUND", message="HR resource not found.", status_code=404
    )


@router.get("/employees")
async def employees(
    company_id: UUID,
    context: Context,
    service: Queries,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
    search: Annotated[str, Query(max_length=200)] = "",
) -> dict[str, Any]:
    return await service.employees(
        context, company_id, page=page, page_size=page_size, search=search
    )


@router.post("/employees", status_code=201)
async def create_employee(
    company_id: UUID,
    body: EmployeeInput,
    request: Request,
    response: Response,
    context: Context,
    service: Commands,
) -> dict[str, Any]:
    result = await service.save_employee(context, body.domain(company_id), metadata(request))
    etag(response, result.version)
    return {**asdict(result.value), "version": result.version}


@router.get("/employees/{employee_id}")
async def employee(
    company_id: UUID, employee_id: UUID, response: Response, context: Context, service: Commands
) -> dict[str, Any]:
    result = await service.employee(context, company_id, employee_id)
    if result is None:
        not_found()
    etag(response, result.version)
    return {**asdict(result.value), "version": result.version}


@router.patch("/employees/{employee_id}")
async def patch_employee(
    company_id: UUID,
    employee_id: UUID,
    body: EmployeePatch,
    request: Request,
    response: Response,
    context: Context,
    service: Commands,
    imports: Ingestion,
    version: Version,
) -> dict[str, Any]:
    await imports.authorization.require(context, company_id, HR_CONTRACT_MANAGE)
    # Read access is intentionally also required for editing personal master data.
    current = await service.employee(context, company_id, employee_id)
    if current is None:
        not_found()
    changes = body.model_dump(exclude_unset=True)
    if "legal_name" in changes and changes["legal_name"] is None:
        raise ValueError("A name cannot be null.")
    result = await service.save_employee(
        context, replace(current.value, **changes), metadata(request), expected_version=version
    )
    etag(response, result.version)
    return {**asdict(result.value), "version": result.version}


@router.get("/employees/{employee_id}/schedules")
async def schedules(
    company_id: UUID, employee_id: UUID, start: date, end: date, context: Context, service: Queries
) -> dict[str, Any]:
    return await service.schedules(context, company_id, employee_id, start, end)


@router.post("/employees/{employee_id}/schedules", status_code=201)
@router.patch("/employees/{employee_id}/schedules")
async def save_schedule(
    company_id: UUID,
    employee_id: UUID,
    body: ScheduleInput,
    request: Request,
    response: Response,
    context: Context,
    service: Commands,
    version: OptionalVersion,
) -> dict[str, Any]:
    if request.method == "PATCH" and version is None:
        require_version()
    result = await service.save_schedule(
        context, body.domain(company_id, employee_id), metadata(request), expected_version=version
    )
    etag(response, result.version)
    return {"work_date": result.value.work_date, "version": result.version}


@router.post("/employees/{employee_id}/rep-bindings")
async def bind(
    company_id: UUID,
    employee_id: UUID,
    body: BindingInput,
    request: Request,
    context: Context,
    service: Commands,
    imports: Ingestion,
) -> dict[str, bool]:
    await imports.authorization.require(context, company_id, HR_CONTRACT_MANAGE)
    source = imports.gateway.source(company_id, body.profile_id)
    changed = await service.bind_rep_employee(
        context,
        source,
        employee_id,
        body.worker_id,
        body.valid_from,
        body.valid_until,
        metadata(request),
    )
    return {"created": changed}


@router.get("/rep-profiles")
async def profiles(company_id: UUID, context: Context, service: Ingestion) -> dict[str, Any]:
    return {"items": await service.profiles(context, company_id)}


@router.post("/punches/afd")
@router.post("/punches/control-id/push")
async def upload(
    company_id: UUID,
    request: Request,
    context: Context,
    service: Ingestion,
    profile_id: Annotated[str, Form(min_length=1, max_length=100)],
    file: Annotated[UploadFile, File()],
) -> dict[str, Any]:
    # Authenticate/authorize before reading the uploaded evidence into memory.
    await service.profiles(context, company_id)
    try:
        original = await file.read(16 * 1024 * 1024 + 1)
    finally:
        await file.close()
    if len(original) > 16 * 1024 * 1024:
        raise ApplicationError(
            code="REP_FILE_TOO_LARGE", message="AFD is limited to 16 MiB.", status_code=413
        )
    return await service.ingest(
        context,
        company_id,
        profile_id,
        original,
        metadata(request),
        push=request.url.path.endswith("/push"),
    )


@router.post("/punches/control-id/sync")
async def sync(
    company_id: UUID, body: SyncInput, request: Request, context: Context, service: Ingestion
) -> dict[str, Any]:
    return await service.sync(
        context, company_id, body.profile_id, body.initial_nsr, metadata(request)
    )


@router.get("/punches")
async def punches(
    company_id: UUID,
    employee_id: UUID,
    start: datetime,
    end: datetime,
    context: Context,
    service: Queries,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dict[str, Any]:
    return await service.punches(
        context, company_id, employee_id, start, end, page=page, page_size=page_size
    )


@router.get("/employees/{employee_id}/periods/{competence}")
async def period(
    company_id: UUID,
    employee_id: UUID,
    competence: date,
    response: Response,
    context: Context,
    service: Queries,
) -> dict[str, Any]:
    result = await service.period(context, company_id, employee_id, competence)
    if result is None:
        not_found()
    etag(response, result["version"])
    return result


@router.post("/employees/{employee_id}/periods/{competence}/assess")
async def assess(
    company_id: UUID,
    employee_id: UUID,
    competence: date,
    body: PolicyInput,
    request: Request,
    response: Response,
    context: Context,
    service: Commands,
    version: OptionalVersion,
) -> dict[str, Any]:
    result = await service.assess_month(
        context,
        company_id,
        employee_id,
        competence,
        body.domain(),
        metadata(request),
        expected_version=version,
    )
    etag(response, result["sheet_version"])
    return result


@router.post("/employees/{employee_id}/periods/{competence}/close")
async def close(
    company_id: UUID,
    employee_id: UUID,
    competence: date,
    request: Request,
    response: Response,
    context: Context,
    service: Commands,
    version: Version,
) -> dict[str, Any]:
    result = await service.close_month(
        context, company_id, employee_id, competence, version, metadata(request)
    )
    etag(response, result.version)
    return {
        "employee_id": employee_id,
        "competence": competence,
        "closed_by": result.value.closed_by,
        "version": result.version,
    }


@router.get("/employees/{employee_id}/time-bank")
async def bank(
    company_id: UUID, employee_id: UUID, context: Context, service: Commands
) -> dict[str, Any]:
    return {"items": await service.time_bank(context, company_id, employee_id)}


@router.get("/cockpit")
async def cockpit(
    company_id: UUID, competence: date, context: Context, service: Queries
) -> dict[str, Any]:
    return await service.cockpit(context, company_id, competence)
