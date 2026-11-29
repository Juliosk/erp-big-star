"""Payroll Error Contract, exact strong ETags and no-store on every HTTP outcome."""

import re
from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from erp.modules.hr.contracts import PayrollAllocationError
from erp.modules.payroll.domain import PayrollError, PayrollScopeError, PayrollSodError
from erp.modules.payroll.domain.errors import (
    ImmutablePayrollError,
    PayrollConflictError,
    PayrollNotFoundError,
    PayrollVersionConflictError,
)
from erp.platform.errors import ApplicationError


def require_version(if_match: Annotated[str | None, Header(alias="If-Match")] = None) -> int:
    if if_match is None:
        raise ApplicationError(
            code="PRECONDITION_REQUIRED", message="If-Match is required.", status_code=428
        )
    match = re.fullmatch(r'"(0|[1-9][0-9]{0,9})"', if_match)
    if match is None or int(match[1]) > 2_147_483_647:
        raise ApplicationError(
            code="INVALID_IF_MATCH", message="A strong ETag is required.", status_code=400
        )
    return int(match[1])


class PayrollRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()

        async def handle(request: Request) -> Response:
            try:
                return await original(request)
            except ApplicationError, RequestValidationError, HTTPException:
                raise
            except PayrollNotFoundError, PayrollScopeError:
                raise ApplicationError(
                    code="PAYROLL_RESOURCE_NOT_FOUND",
                    message="Payroll resource not found.",
                    status_code=404,
                ) from None
            except PayrollVersionConflictError:
                raise ApplicationError(
                    code="VERSION_CONFLICT",
                    message="Payroll revision changed. Reload before retrying.",
                    status_code=409,
                ) from None
            except PayrollSodError:
                raise ApplicationError(
                    code="SOD_VIOLATION",
                    message="Preparation and approval must be independent.",
                    status_code=403,
                ) from None
            except (PayrollConflictError, ImmutablePayrollError) as error:
                raise ApplicationError(
                    code=error.code,
                    message="Payroll evidence conflicts with the requested operation.",
                    status_code=409,
                ) from None
            except (PayrollError, PayrollAllocationError) as error:
                raise ApplicationError(
                    code=error.code,
                    message="Invalid payroll data or state. Review the operation inputs.",
                    status_code=422,
                ) from None
            except Exception:
                raise ApplicationError(
                    code="PAYROLL_UNAVAILABLE",
                    message="Payroll operation failed. No partial changes were committed.",
                    status_code=500,
                ) from None

        return handle


class PayrollNoStoreMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def secured(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [
                    (k, v) for k, v in message.get("headers", []) if k.lower() != b"cache-control"
                ]
                message = {**message, "headers": [*headers, (b"cache-control", b"no-store")]}
            await send(message)

        await self.app(
            scope, receive, secured if scope.get("path", "").startswith("/api/v1/payroll") else send
        )


__all__ = ["PayrollNoStoreMiddleware", "PayrollRoute", "require_version"]
