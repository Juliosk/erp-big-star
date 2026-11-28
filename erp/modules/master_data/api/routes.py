"""Official MDM REST API; HTTP DTOs delegate all mutations to authorized services."""

from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from erp.modules.admin.contracts import SecurityContext, SecurityContextResolver
from erp.modules.master_data.api.boundary import MdmRoute, require_version
from erp.modules.master_data.api.schemas import (
    AddressesInput,
    BankInput,
    BankOutput,
    BankPage,
    BankPatch,
    PartnerInput,
    PartnerOutput,
    PartnerPage,
    PartnerPatch,
    PixInput,
    PixKeysInput,
    RolesInput,
    StatusInput,
)
from erp.modules.master_data.application.banking import BankingService
from erp.modules.master_data.application.partners import BusinessPartnerService
from erp.modules.master_data.application.ports import MdmCommandMetadata
from erp.modules.master_data.domain import (
    BankAccountStatus,
    MasterDataError,
    PartnerRole,
    PartnerStatus,
    TaxIdentity,
    TaxIdentityKind,
)
from erp.platform.errors import ApplicationError, ErrorEnvelope

router = APIRouter(
    prefix="/api/v1/master-data",
    tags=["master-data"],
    route_class=MdmRoute,
    responses={
        status: {"model": ErrorEnvelope} for status in (400, 401, 403, 404, 409, 422, 428, 500, 503)
    },
)
bearer = HTTPBearer(auto_error=False)


async def security(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> SecurityContext:
    resolver = cast(
        SecurityContextResolver | None,
        getattr(request.app.state, "security_context_resolver", None),
    )
    if credentials is None:
        raise ApplicationError(
            code="AUTHENTICATION_REQUIRED",
            message="A Bearer token is required.",
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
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


def partners(request: Request) -> BusinessPartnerService:
    value = getattr(request.app.state, "mdm_partners", None)
    if not isinstance(value, BusinessPartnerService):
        raise ApplicationError(code="MDM_UNAVAILABLE", message="MDM unavailable.", status_code=503)
    return value


def banking(request: Request) -> BankingService:
    value = getattr(request.app.state, "mdm_banking", None)
    if not isinstance(value, BankingService):
        raise ApplicationError(code="MDM_UNAVAILABLE", message="MDM unavailable.", status_code=503)
    return value


Context = Annotated[SecurityContext, Depends(security)]
Partners = Annotated[BusinessPartnerService, Depends(partners)]
Banking = Annotated[BankingService, Depends(banking)]
Version = Annotated[int, Depends(require_version)]


def metadata(request: Request) -> MdmCommandMetadata:
    return MdmCommandMetadata(
        UUID(request.state.request_id),
        UUID(request.state.correlation_id),
        request.client.host if request.client else None,
    )


def etag(response: Response, version: int) -> None:
    response.headers["ETag"] = f'"{version}"'


@router.get("/cockpit")
@router.get("/partners")
async def list_partners(
    company_id: UUID,
    context: Context,
    service: Partners,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
    role: PartnerRole | None = None,
    status: PartnerStatus | None = None,
    document: Annotated[str | None, Query(min_length=1, max_length=60)] = None,
    identity_kind: TaxIdentityKind | None = None,
    country_code: Annotated[str, Query(min_length=2, max_length=2)] = "BR",
) -> PartnerPage:
    tax = None
    if document is not None:
        if identity_kind is None:
            raise MasterDataError("Document searches require identity_kind.")
        tax = TaxIdentity(identity_kind, document, country_code)
    elif identity_kind is not None:
        raise MasterDataError("identity_kind requires a document.")
    items = await service.list(
        context,
        company_id,
        role=role,
        status=status,
        tax_identity=tax,
        limit=page_size,
        offset=(page - 1) * page_size,
    )
    return PartnerPage(
        items=[PartnerOutput.of(value) for value in items],
        page=page,
        page_size=page_size,
        has_more=len(items) == page_size,
    )


@router.post("/partners", status_code=201)
async def create_partner(
    company_id: UUID,
    body: PartnerInput,
    request: Request,
    response: Response,
    context: Context,
    service: Partners,
) -> PartnerOutput:
    saved = await service.create(context, body.domain(company_id), metadata(request))
    etag(response, saved.version)
    response.headers["Location"] = (
        f"/api/v1/master-data/partners/{saved.id}?company_id={company_id}"
    )
    return PartnerOutput.of(saved)


@router.get("/partners/{partner_id}")
async def get_partner(
    company_id: UUID,
    partner_id: UUID,
    response: Response,
    context: Context,
    service: Partners,
) -> PartnerOutput:
    value = await service.get(context, company_id, partner_id)
    etag(response, value.version)
    return PartnerOutput.of(value)


@router.patch("/partners/{partner_id}")
async def update_partner(
    company_id: UUID,
    partner_id: UUID,
    body: PartnerPatch,
    request: Request,
    response: Response,
    context: Context,
    service: Partners,
    version: Version,
) -> PartnerOutput:
    value = await service.update(
        context, company_id, partner_id, body.changes(), version, metadata(request)
    )
    etag(response, value.version)
    return PartnerOutput.of(value)


@router.put("/partners/{partner_id}/roles")
async def set_roles(
    company_id: UUID,
    partner_id: UUID,
    body: RolesInput,
    request: Request,
    response: Response,
    context: Context,
    service: Partners,
    version: Version,
) -> PartnerOutput:
    value = await service.set_roles(
        context, company_id, partner_id, frozenset(body.roles), version, metadata(request)
    )
    etag(response, value.version)
    return PartnerOutput.of(value)


@router.put("/partners/{partner_id}/addresses")
async def set_addresses(
    company_id: UUID,
    partner_id: UUID,
    body: AddressesInput,
    request: Request,
    response: Response,
    context: Context,
    service: Partners,
    version: Version,
) -> PartnerOutput:
    value = await service.set_addresses(
        context,
        company_id,
        partner_id,
        tuple(item.domain(company_id, partner_id) for item in body.addresses),
        version,
        metadata(request),
    )
    etag(response, value.version)
    return PartnerOutput.of(value)


@router.post("/partners/{partner_id}/status")
async def transition_partner(
    company_id: UUID,
    partner_id: UUID,
    body: StatusInput,
    request: Request,
    response: Response,
    context: Context,
    service: Partners,
    version: Version,
) -> PartnerOutput:
    value = await service.transition(
        context, company_id, partner_id, body.status, version, metadata(request)
    )
    etag(response, value.version)
    return PartnerOutput.of(value)


@router.get("/bank-accounts")
async def list_accounts(
    company_id: UUID,
    context: Context,
    service: Banking,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
    partner_id: UUID | None = None,
    status: BankAccountStatus | None = None,
) -> BankPage:
    items = await service.list(
        context,
        company_id,
        partner_id=partner_id,
        status=status,
        limit=page_size,
        offset=(page - 1) * page_size,
    )
    return BankPage(
        items=[BankOutput.of(value) for value in items],
        page=page,
        page_size=page_size,
        has_more=len(items) == page_size,
    )


@router.post("/bank-accounts", status_code=201)
async def create_account(
    company_id: UUID,
    body: BankInput,
    request: Request,
    response: Response,
    context: Context,
    service: Banking,
) -> BankOutput:
    value = await service.create(
        context,
        company_id,
        body.partner_id,
        body.coordinates.domain(),
        body.account_type,
        tuple(key.domain() for key in body.pix_keys),
        metadata(request),
    )
    etag(response, value.version)
    response.headers["Location"] = (
        f"/api/v1/master-data/bank-accounts/{value.id}?company_id={company_id}"
    )
    return BankOutput.of(value)


@router.get("/bank-accounts/{account_id}")
async def get_account(
    company_id: UUID,
    account_id: UUID,
    response: Response,
    context: Context,
    service: Banking,
    sensitive: bool = False,
) -> BankOutput:
    value = await service.get(context, company_id, account_id, sensitive=sensitive)
    etag(response, value.version)
    return BankOutput.of(value, sensitive=sensitive)


@router.patch("/bank-accounts/{account_id}")
async def update_account(
    company_id: UUID,
    account_id: UUID,
    body: BankPatch,
    request: Request,
    response: Response,
    context: Context,
    service: Banking,
    version: Version,
) -> BankOutput:
    value = await service.update(
        context,
        company_id,
        account_id,
        body.coordinates.domain(),
        body.account_type,
        version,
        metadata(request),
    )
    etag(response, value.version)
    return BankOutput.of(value)


@router.put("/bank-accounts/{account_id}/pix-keys")
async def set_pix_keys(
    company_id: UUID,
    account_id: UUID,
    body: PixKeysInput,
    request: Request,
    response: Response,
    context: Context,
    service: Banking,
    version: Version,
) -> BankOutput:
    value = await service.set_pix_keys(
        context,
        company_id,
        account_id,
        tuple(key.domain() for key in body.pix_keys),
        version,
        metadata(request),
    )
    etag(response, value.version)
    return BankOutput.of(value)


@router.post("/bank-accounts/{account_id}/pix-keys")
async def add_pix_key(
    company_id: UUID,
    account_id: UUID,
    body: PixInput,
    request: Request,
    response: Response,
    context: Context,
    service: Banking,
    version: Version,
) -> BankOutput:
    value = await service.add_pix_key(
        context, company_id, account_id, body.domain(), version, metadata(request)
    )
    etag(response, value.version)
    return BankOutput.of(value)


@router.post("/bank-accounts/{account_id}/deactivate")
async def deactivate_account(
    company_id: UUID,
    account_id: UUID,
    request: Request,
    response: Response,
    context: Context,
    service: Banking,
    version: Version,
) -> BankOutput:
    value = await service.deactivate(context, company_id, account_id, version, metadata(request))
    etag(response, value.version)
    return BankOutput.of(value)


__all__ = ["router"]
