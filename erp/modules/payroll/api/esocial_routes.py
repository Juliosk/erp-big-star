"""Sensitive return upload/query and immutable reconciliation REST boundary."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from erp.modules.payroll.api.boundary import PayrollRoute, require_version
from erp.modules.payroll.api.routes import Context, Key, metadata
from erp.modules.payroll.application.esocial_service import EsocialReconciliationService
from erp.platform.errors import ApplicationError, ErrorEnvelope

router = APIRouter(
    prefix="/api/v1/payroll/esocial",
    tags=["payroll-esocial"],
    route_class=PayrollRoute,
    responses={
        s: {"model": ErrorEnvelope} for s in (400, 401, 403, 404, 409, 413, 422, 428, 500, 503)
    },
)


class ReconcileInput(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    competence: date
    batch_ids: list[UUID] = Field(min_length=1, max_length=100)
    return_ids: list[UUID] = Field(min_length=1, max_length=1000)
    tolerance: Literal["0.00", "0.01"] = "0.00"


def service(request: Request) -> EsocialReconciliationService:
    value = getattr(request.app.state, "payroll_esocial", None)
    if not isinstance(value, EsocialReconciliationService):
        raise ApplicationError(
            code="ESOCIAL_UNAVAILABLE",
            message="Reconciliation service unavailable.",
            status_code=503,
        )
    return value


Service = Annotated[EsocialReconciliationService, Depends(service)]
Version = Annotated[int, Depends(require_version)]


@router.post("/returns/upload", status_code=201)
async def upload(
    company_id: UUID,
    context: Context,
    service: Service,
    key: Key,
    request: Request,
    file: Annotated[UploadFile, File()],
) -> dict[str, Any]:
    try:
        content = await file.read(8 * 1024 * 1024 + 1)
    finally:
        await file.close()
    if len(content) > 8 * 1024 * 1024:
        raise ApplicationError(
            code="ESOCIAL_FILE_TOO_LARGE", message="Maximum XML size is 8 MiB.", status_code=413
        )
    return await service.upload(context, company_id, content, key, metadata(request))


@router.get("/returns")
async def returns(
    company_id: UUID,
    context: Context,
    service: Service,
    period: str | None = None,
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dict[str, Any]:
    return await service.list(
        context,
        company_id,
        "returns",
        period=period,
        limit=page_size,
        offset=(page - 1) * page_size,
    )


@router.get("/batches")
async def batches(
    company_id: UUID,
    context: Context,
    service: Service,
    period: str | None = None,
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dict[str, Any]:
    return await service.list(
        context,
        company_id,
        "batches",
        period=period,
        limit=page_size,
        offset=(page - 1) * page_size,
    )


@router.get("/cockpit")
@router.get("/reconciliations")
async def reports(
    company_id: UUID,
    context: Context,
    service: Service,
    period: str | None = None,
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dict[str, Any]:
    return await service.list(
        context,
        company_id,
        "reconciliations",
        period=period,
        limit=page_size,
        offset=(page - 1) * page_size,
    )


@router.get("/returns/{id}")
async def document(
    company_id: UUID, id: UUID, context: Context, service: Service, response: Response
) -> dict[str, Any]:
    value = await service.get(context, company_id, "returns", id)
    response.headers["ETag"] = '"1"'
    return value


@router.post("/reconciliations", status_code=201)
async def reconcile(
    company_id: UUID,
    body: ReconcileInput,
    context: Context,
    service: Service,
    key: Key,
    version: Version,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    if version != 0:
        raise ApplicationError(
            code="VERSION_CONFLICT",
            message="A new immutable reconciliation requires If-Match zero.",
            status_code=409,
        )
    value = await service.reconcile(
        context,
        company_id,
        body.competence,
        tuple(body.batch_ids),
        tuple(body.return_ids),
        Decimal(body.tolerance),
        key,
        metadata(request),
    )
    response.headers["ETag"] = '"1"'
    return value


@router.get("/reconciliations/{id}")
async def report(
    company_id: UUID, id: UUID, context: Context, service: Service, response: Response
) -> dict[str, Any]:
    value = await service.get(context, company_id, "reconciliations", id)
    response.headers["ETag"] = '"1"'
    return value
