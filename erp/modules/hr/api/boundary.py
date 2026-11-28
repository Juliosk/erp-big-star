"""M20 HTTP errors and no-store policy, including denied and invalid requests."""

import re
from collections.abc import Callable, Coroutine
from typing import Annotated, Any
from zoneinfo import ZoneInfoNotFoundError

from fastapi import Header, Request, Response
from fastapi.routing import APIRoute
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from erp.modules.hr.application.rep import RepImportError
from erp.modules.hr.domain.persistence_errors import (
    HrConflictError,
    HrScopeError,
    HrVersionConflictError,
    ImmutableTimesheetError,
)
from erp.modules.hr.domain.time_attendance import PunchConflictError
from erp.modules.hr.domain.timesheet_closure import TimesheetClosureError, TimesheetSegregationError
from erp.platform.errors import ApplicationError


def optional_version(
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> int | None:
    if if_match is None:
        return None
    match = re.fullmatch(r'"([1-9][0-9]{0,9})"', if_match)
    if match is None or int(match[1]) > 2_147_483_647:
        raise ApplicationError(
            code="INVALID_IF_MATCH", message='Use a strong ETag such as "1".', status_code=400
        )
    return int(match[1])


def require_version(if_match: Annotated[str | None, Header(alias="If-Match")] = None) -> int:
    version = optional_version(if_match)
    if version is None:
        raise ApplicationError(
            code="PRECONDITION_REQUIRED", message="If-Match is required.", status_code=428
        )
    return version


class HrRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()

        async def handle(request: Request) -> Response:
            try:
                return await original(request)
            except HrScopeError:
                raise ApplicationError(
                    code="HR_RESOURCE_NOT_FOUND", message="HR resource not found.", status_code=404
                ) from None
            except HrVersionConflictError:
                raise ApplicationError(
                    code="VERSION_CONFLICT",
                    message="The HR revision changed. Reload before retrying.",
                    status_code=409,
                ) from None
            except TimesheetSegregationError:
                raise ApplicationError(
                    code="SOD_VIOLATION",
                    message="A preparer or adjustment author cannot close this period.",
                    status_code=403,
                ) from None
            except PunchConflictError:
                raise ApplicationError(
                    code="PUNCH_CONFLICT",
                    message="This REP/NSR identifies different original facts.",
                    status_code=409,
                ) from None
            except ImmutableTimesheetError:
                raise ApplicationError(
                    code="TIMESHEET_IMMUTABLE",
                    message="The closed competence is immutable.",
                    status_code=409,
                ) from None
            except HrConflictError, TimesheetClosureError:
                raise ApplicationError(
                    code="HR_CONFLICT",
                    message="The HR operation conflicts with current records or unresolved occurrences.",
                    status_code=409,
                ) from None
            except RepImportError:
                raise ApplicationError(
                    code="REP_IMPORT_INVALID",
                    message="REP evidence or equipment response is invalid. Check the registered profile and original AFD.",
                    status_code=422,
                ) from None
            except ValueError, ZoneInfoNotFoundError:
                raise ApplicationError(
                    code="HR_VALIDATION_ERROR",
                    message="Invalid HR data, date range or attendance policy.",
                    status_code=422,
                ) from None

        return handle


class HrNoStoreMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def secured(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [
                    (key, value)
                    for key, value in message.get("headers", [])
                    if key.lower() != b"cache-control"
                ]
                message = {**message, "headers": [*headers, (b"cache-control", b"no-store")]}
            await send(message)

        path = scope.get("path", "")
        await self.app(
            scope,
            receive,
            secured if path == "/api/v1/hr" or path.startswith("/api/v1/hr/") else send,
        )
