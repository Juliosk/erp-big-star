"""Stable MDM Error Contract and no-store, including invalid/denied requests."""

import re
from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import Header, Request, Response
from fastapi.routing import APIRoute
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from erp.modules.master_data.domain import (
    MasterDataConflictError,
    MasterDataError,
    MasterDataNotFoundError,
    MasterDataScopeError,
    MasterDataVersionConflictError,
)
from erp.platform.errors import ApplicationError


def require_version(if_match: Annotated[str | None, Header(alias="If-Match")] = None) -> int:
    if if_match is None:
        raise ApplicationError(
            code="PRECONDITION_REQUIRED", message="If-Match is required.", status_code=428
        )
    match = re.fullmatch(r'"([1-9][0-9]{0,9})"', if_match)
    if match is None or int(match[1]) > 2_147_483_647:
        raise ApplicationError(
            code="INVALID_IF_MATCH", message='Use a strong ETag such as "1".', status_code=400
        )
    return int(match[1])


class MdmRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()

        async def handle(request: Request) -> Response:
            try:
                return await original(request)
            except MasterDataNotFoundError, MasterDataScopeError:
                raise ApplicationError(
                    code="MDM_RESOURCE_NOT_FOUND",
                    message="MDM resource not found.",
                    status_code=404,
                ) from None
            except MasterDataVersionConflictError:
                raise ApplicationError(
                    code="VERSION_CONFLICT",
                    message="The MDM revision changed. Reload before retrying.",
                    status_code=409,
                ) from None
            except MasterDataConflictError:
                raise ApplicationError(
                    code="MDM_CONFLICT",
                    message="MDM uniqueness or referential conflict.",
                    status_code=409,
                ) from None
            except MasterDataError as error:
                raise ApplicationError(
                    code=error.code,
                    message="Invalid MDM data or state transition.",
                    status_code=422,
                ) from None

        return handle


class MdmNoStoreMiddleware:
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
            secured
            if path == "/api/v1/master-data" or path.startswith("/api/v1/master-data/")
            else send,
        )


__all__ = ["MdmNoStoreMiddleware", "MdmRoute", "require_version"]
