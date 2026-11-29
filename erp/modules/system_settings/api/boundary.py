"""Safe errors, strong revision preconditions and no-store on every settings response."""

import re
from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from erp.modules.system_settings.domain.catalog import (
    SettingsError,
    SettingsSecretUnavailable,
    SettingsVersionConflict,
)
from erp.platform.errors import ApplicationError


def require_version(if_match: Annotated[str | None, Header(alias="If-Match")] = None) -> int:
    if if_match is None:
        raise ApplicationError(
            code="PRECONDITION_REQUIRED", message="If-Match is required.", status_code=428
        )
    match = re.fullmatch(r'"(0|[1-9][0-9]{0,9})"', if_match)
    if match is None or int(match[1]) >= 2_147_483_647:
        raise ApplicationError(
            code="INVALID_IF_MATCH",
            message='Use a strong revision ETag such as "0".',
            status_code=400,
        )
    return int(match[1])


class SettingsRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()

        async def handle(request: Request) -> Response:
            try:
                return await original(request)
            except ApplicationError, RequestValidationError, HTTPException:
                raise
            except SettingsVersionConflict:
                raise ApplicationError(
                    code="VERSION_CONFLICT",
                    message="Reload the configuration before retrying.",
                    status_code=409,
                ) from None
            except SettingsSecretUnavailable:
                raise ApplicationError(
                    code="SETTINGS_SECRET_SERVICE_UNAVAILABLE",
                    message="Server secret management is unavailable.",
                    status_code=503,
                ) from None
            except SettingsError:
                raise ApplicationError(
                    code="SETTINGS_VALIDATION_ERROR",
                    message="Invalid configuration field or operation.",
                    status_code=422,
                ) from None
            except Exception:
                # Driver/cryptography exceptions must never reflect submitted secret material.
                raise ApplicationError(
                    code="SETTINGS_UNAVAILABLE",
                    message="Settings operation failed.",
                    status_code=503,
                ) from None

        return handle


class SettingsNoStoreMiddleware:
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

        path = scope.get("path", "")
        await self.app(
            scope,
            receive,
            secured if path == "/api/v1/settings" or path.startswith("/api/v1/settings/") else send,
        )
