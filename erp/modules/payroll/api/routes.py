"""Official tenant-bound payroll endpoints; all state changes delegate to application services."""

from typing import Annotated, Any, cast
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from erp.modules.admin.contracts import SecurityContext, SecurityContextResolver
from erp.modules.payroll.api.boundary import PayrollRoute, require_version
from erp.modules.payroll.api.schemas import (
    BatchInput,
    BeneficiarySearch,
    CalculationInput,
    CatalogInput,
    ClassificationInput,
    EnrollmentInput,
    IngestInput,
    ReviewInput,
    RulesInput,
    VariableInput,
)
from erp.modules.payroll.application.batches import PayrollBatchService
from erp.modules.payroll.application.configuration import PayrollConfigurationService
from erp.modules.payroll.application.enrollments import PayrollEnrollmentService
from erp.modules.payroll.application.operations import PayrollMetadata
from erp.modules.payroll.application.periods import PayrollPeriodService
from erp.modules.payroll.application.permissions import PAYROLL_BATCH_READ
from erp.modules.payroll.application.queries import PayrollQueries
from erp.modules.payroll.application.views import public_data
from erp.modules.payroll.domain import VariablePayrollEvent, brazil_2026
from erp.platform.errors import ApplicationError, ErrorEnvelope
from erp.platform.idempotency.http import require_idempotency_key

router = APIRouter(
    prefix="/api/v1/payroll",
    tags=["payroll"],
    route_class=PayrollRoute,
    responses={s: {"model": ErrorEnvelope} for s in (400, 401, 403, 404, 409, 422, 428, 500, 503)},
)
bearer = HTTPBearer(auto_error=False)


async def security(
    request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]
) -> SecurityContext:
    if credentials is None:
        raise ApplicationError(
            code="AUTHENTICATION_REQUIRED",
            message="Bearer authentication required.",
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
            code="AUTHENTICATION_REQUIRED", message="Invalid access token.", status_code=401
        )
    return context


def service(request: Request, name: str, cls: type[Any]) -> Any:
    instance = getattr(request.app.state, name, None)
    if not isinstance(instance, cls):
        raise ApplicationError(
            code="PAYROLL_UNAVAILABLE", message="Payroll unavailable.", status_code=503
        )
    return instance


def queries(request: Request) -> PayrollQueries:
    return cast(PayrollQueries, service(request, "payroll_queries", PayrollQueries))


def config(request: Request) -> PayrollConfigurationService:
    return cast(
        PayrollConfigurationService,
        service(request, "payroll_configuration", PayrollConfigurationService),
    )


def enrollments(request: Request) -> PayrollEnrollmentService:
    return cast(
        PayrollEnrollmentService, service(request, "payroll_enrollments", PayrollEnrollmentService)
    )


def periods(request: Request) -> PayrollPeriodService:
    return cast(PayrollPeriodService, service(request, "payroll_periods", PayrollPeriodService))


def batches(request: Request) -> PayrollBatchService:
    return cast(PayrollBatchService, service(request, "payroll_batches", PayrollBatchService))


Context = Annotated[SecurityContext, Depends(security)]
Queries = Annotated[PayrollQueries, Depends(queries)]
Config = Annotated[PayrollConfigurationService, Depends(config)]
Enrollments = Annotated[PayrollEnrollmentService, Depends(enrollments)]
Periods = Annotated[PayrollPeriodService, Depends(periods)]
Batches = Annotated[PayrollBatchService, Depends(batches)]
Version = Annotated[int, Depends(require_version)]
Key = Annotated[str, Depends(require_idempotency_key)]


def metadata(request: Request) -> PayrollMetadata:
    return PayrollMetadata(
        UUID(request.state.request_id),
        UUID(request.state.correlation_id),
        request.client.host if request.client else None,
    )


def output(response: Response, body: dict[str, Any]) -> dict[str, Any]:
    response.headers["ETag"] = f'"{body["version"]}"'
    return body


@router.get("/cockpit")
async def cockpit(company_id: UUID, context: Context, service: Queries) -> dict[str, Any]:
    return {
        "company_id": str(company_id),
        "batches": await service.list(context, company_id, "batches"),
        "periods": await service.list(context, company_id, "periods"),
    }


@router.get("/employees")
async def employees(company_id: UUID, context: Context, service: Queries) -> dict[str, Any]:
    return {"items": await service.employees(context, company_id)}


@router.post("/beneficiaries/search")
async def beneficiaries(
    company_id: UUID,
    body: BeneficiarySearch,
    context: Context,
    service: Queries,
) -> dict[str, Any]:
    return {"items": await service.beneficiaries(context, company_id, body.cpf)}


@router.get("/reference/2026")
async def reference(company_id: UUID, context: Context, service: Queries) -> dict[str, Any]:
    await service.commands.authorization.require(context, company_id, PAYROLL_BATCH_READ)
    return cast(dict[str, Any], public_data(brazil_2026()))


async def listing(
    kind: str,
    company_id: UUID,
    context: Context,
    service: Queries,
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dict[str, Any]:
    if kind == "rh-periods":
        return {
            "items": await service.events(context, company_id, page_size, (page - 1) * page_size)
        }
    items = await service.list(
        context, company_id, kind, limit=page_size, offset=(page - 1) * page_size
    )
    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "has_more": len(items) == page_size,
    }


async def detail(
    kind: str,
    id: UUID,
    company_id: UUID,
    context: Context,
    service: Queries,
    response: Response,
    sensitive: bool = False,
) -> dict[str, Any]:
    return output(response, await service.get(context, company_id, kind, id, sensitive=sensitive))


@router.post("/tables", status_code=201)
async def create_table(
    company_id: UUID,
    body: RulesInput,
    context: Context,
    service: Config,
    request: Request,
    response: Response,
    key: Key,
) -> dict[str, Any]:
    return output(
        response,
        await service.table(context, company_id, body.domain(), None, None, key, metadata(request)),
    )


@router.post("/tables/{id}/versions")
async def revise_table(
    id: UUID,
    company_id: UUID,
    body: RulesInput,
    context: Context,
    service: Config,
    request: Request,
    response: Response,
    key: Key,
    version: Version,
) -> dict[str, Any]:
    return output(
        response,
        await service.table(
            context, company_id, body.domain(), id, version, key, metadata(request)
        ),
    )


@router.post("/rubrics", status_code=201)
async def create_catalog(
    company_id: UUID,
    body: CatalogInput,
    context: Context,
    service: Config,
    request: Request,
    response: Response,
    key: Key,
) -> dict[str, Any]:
    return output(
        response,
        await service.catalog(
            context, company_id, body.domain(company_id, 1), None, None, key, metadata(request)
        ),
    )


@router.post("/rubrics/{id}/versions")
async def revise_catalog(
    id: UUID,
    company_id: UUID,
    body: CatalogInput,
    context: Context,
    service: Config,
    request: Request,
    response: Response,
    key: Key,
    version: Version,
) -> dict[str, Any]:
    return output(
        response,
        await service.catalog(
            context,
            company_id,
            body.domain(company_id, version + 1),
            id,
            version,
            key,
            metadata(request),
        ),
    )


@router.post("/enrollments", status_code=201)
async def create_enrollment(
    company_id: UUID,
    body: EnrollmentInput,
    context: Context,
    service: Enrollments,
    request: Request,
    response: Response,
    key: Key,
) -> dict[str, Any]:
    data = body.model_dump(exclude={"policy"})
    return output(
        response,
        await service.prepare(
            context,
            company_id,
            policy=body.policy.domain(),
            expected=None,
            key=key,
            metadata=metadata(request),
            **data,
        ),
    )


@router.put("/enrollments/{id}")
async def revise_enrollment(
    id: UUID,
    company_id: UUID,
    body: EnrollmentInput,
    context: Context,
    service: Enrollments,
    request: Request,
    response: Response,
    key: Key,
    version: Version,
) -> dict[str, Any]:
    if id != body.employee_id:
        raise ApplicationError(
            code="PAYROLL_RESOURCE_NOT_FOUND",
            message="Payroll resource not found.",
            status_code=404,
        )
    return output(
        response,
        await service.prepare(
            context,
            company_id,
            policy=body.policy.domain(),
            expected=version,
            key=key,
            metadata=metadata(request),
            **body.model_dump(exclude={"policy"}),
        ),
    )


@router.post("/enrollments/{id}/approve")
async def approve_enrollment(
    id: UUID,
    company_id: UUID,
    context: Context,
    service: Enrollments,
    request: Request,
    response: Response,
    key: Key,
    version: Version,
) -> dict[str, Any]:
    return output(
        response, await service.approve(context, company_id, id, version, key, metadata(request))
    )


@router.post("/periods/ingest")
async def ingest(
    company_id: UUID,
    body: IngestInput,
    context: Context,
    service: Periods,
    request: Request,
    response: Response,
    key: Key,
) -> dict[str, Any]:
    return output(
        response, await service.ingest(context, company_id, body.event_id, key, metadata(request))
    )


@router.post("/periods/{id}/classify")
async def classify(
    id: UUID,
    company_id: UUID,
    body: ClassificationInput,
    context: Context,
    service: Periods,
    request: Request,
    response: Response,
    key: Key,
    version: Version,
) -> dict[str, Any]:
    return output(
        response,
        await service.classify(
            context,
            company_id,
            id,
            body.allocation.domain(),
            body.justification,
            version,
            key,
            metadata(request),
        ),
    )


@router.post("/classifications/{id}/approve")
async def approve_classification(
    id: UUID,
    company_id: UUID,
    context: Context,
    service: Periods,
    request: Request,
    response: Response,
    key: Key,
    version: Version,
) -> dict[str, Any]:
    return output(
        response, await service.approve(context, company_id, id, version, key, metadata(request))
    )


@router.post("/variables", status_code=201)
async def create_variable(
    company_id: UUID,
    body: VariableInput,
    context: Context,
    service: Config,
    request: Request,
    response: Response,
    key: Key,
) -> dict[str, Any]:
    id = uuid5(NAMESPACE_URL, f"payroll-variable:{company_id}:{context.principal.user_id}:{key}")
    value = VariablePayrollEvent(
        id,
        company_id,
        body.employee_id,
        body.competence,
        body.rubric_code,
        body.value,
        context.principal.user_id,
    )
    return output(
        response,
        await service.variable(
            context,
            company_id,
            value,
            body.catalog_id,
            body.catalog_version,
            None,
            key,
            metadata(request),
        ),
    )


@router.patch("/variables/{id}")
async def revise_variable(
    id: UUID,
    company_id: UUID,
    body: VariableInput,
    context: Context,
    service: Config,
    request: Request,
    response: Response,
    key: Key,
    version: Version,
) -> dict[str, Any]:
    value = VariablePayrollEvent(
        id,
        company_id,
        body.employee_id,
        body.competence,
        body.rubric_code,
        body.value,
        context.principal.user_id,
    )
    return output(
        response,
        await service.variable(
            context,
            company_id,
            value,
            body.catalog_id,
            body.catalog_version,
            version,
            key,
            metadata(request),
        ),
    )


@router.delete("/variables/{id}")
async def delete_variable(
    id: UUID,
    company_id: UUID,
    context: Context,
    service: Config,
    request: Request,
    response: Response,
    key: Key,
    version: Version,
) -> dict[str, Any]:
    return output(
        response,
        await service.delete_variable(context, company_id, id, version, key, metadata(request)),
    )


@router.post("/batches", status_code=201)
async def create_batch(
    company_id: UUID,
    body: BatchInput,
    context: Context,
    service: Batches,
    request: Request,
    response: Response,
    key: Key,
) -> dict[str, Any]:
    return output(
        response, await service.create(context, company_id, body.competence, key, metadata(request))
    )


@router.post("/batches/{id}/calculate")
async def calculate(
    id: UUID,
    company_id: UUID,
    body: CalculationInput,
    context: Context,
    service: Batches,
    request: Request,
    response: Response,
    key: Key,
    version: Version,
) -> dict[str, Any]:
    return output(
        response,
        await service.calculate(
            context,
            company_id,
            id,
            version,
            tuple(p.domain() for p in body.periods),
            body.rules_id,
            body.rules_version,
            body.catalog_id,
            body.catalog_version,
            body.payment_date,
            key,
            metadata(request),
        ),
    )


@router.post("/batches/{id}/submit")
async def submit(
    id: UUID,
    company_id: UUID,
    context: Context,
    service: Batches,
    request: Request,
    response: Response,
    key: Key,
    version: Version,
) -> dict[str, Any]:
    return output(
        response, await service.submit(context, company_id, id, version, key, metadata(request))
    )


@router.post("/batches/{id}/close")
async def close(
    id: UUID,
    company_id: UUID,
    context: Context,
    service: Batches,
    request: Request,
    response: Response,
    key: Key,
    version: Version,
) -> dict[str, Any]:
    return output(
        response, await service.close(context, company_id, id, version, key, metadata(request))
    )


@router.post("/batches/{id}/review")
async def review(
    id: UUID,
    company_id: UUID,
    body: ReviewInput,
    context: Context,
    service: Batches,
    request: Request,
    response: Response,
    key: Key,
    version: Version,
) -> dict[str, Any]:
    return output(
        response,
        await service.review(context, company_id, id, version, body.reason, key, metadata(request)),
    )


@router.get("/batches/{id}/treasury-requests")
async def receipts(
    id: UUID, company_id: UUID, context: Context, service: Queries
) -> dict[str, Any]:
    return {"items": await service.receipts(context, company_id, id)}


def register_reads(kind: str) -> None:
    async def page(
        company_id: UUID,
        context: Context,
        service: Queries,
        page: Annotated[int, Query(ge=1, le=100000)] = 1,
        page_size: Annotated[int, Query(ge=1, le=100)] = 25,
    ) -> dict[str, Any]:
        return await listing(kind, company_id, context, service, page, page_size)

    async def item(
        id: UUID,
        company_id: UUID,
        context: Context,
        service: Queries,
        response: Response,
        sensitive: bool = False,
    ) -> dict[str, Any]:
        return await detail(kind, id, company_id, context, service, response, sensitive)

    router.add_api_route(f"/{kind}", page, methods=["GET"], name=f"list_payroll_{kind}")
    if kind != "rh-periods":
        router.add_api_route(f"/{kind}/{{id}}", item, methods=["GET"], name=f"get_payroll_{kind}")


for kind in (
    "tables",
    "rubrics",
    "variables",
    "enrollments",
    "classifications",
    "periods",
    "batches",
    "stubs",
    "rh-periods",
):
    register_reads(kind)


__all__ = ["router"]
