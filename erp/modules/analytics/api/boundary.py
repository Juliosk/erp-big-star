"""M21 Error Contract and no-store on success, denial, validation and failure."""

from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy.exc import SQLAlchemyError
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from erp.modules.analytics.application.read_models import AnalyticsNotFoundError
from erp.modules.analytics.domain.values import AnalyticsError, AnalyticsScopeError
from erp.platform.errors import ApplicationError


class AnalyticsRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()

        async def handle(request: Request) -> Response:
            try:
                return await original(request)
            except ApplicationError, HTTPException, RequestValidationError:
                raise
            except AnalyticsNotFoundError, AnalyticsScopeError:
                raise ApplicationError(
                    code="ANALYTICS_NOT_FOUND",
                    message="Analytical resource not found.",
                    status_code=404,
                ) from None
            except AnalyticsError as error:
                raise ApplicationError(
                    code=error.code, message="Invalid analytical query.", status_code=422
                ) from None
            except OSError, TimeoutError, SQLAlchemyError:
                raise ApplicationError(
                    code="ANALYTICS_UNAVAILABLE",
                    message="Analytics is temporarily unavailable; operational services remain independent.",
                    status_code=503,
                ) from None
            except Exception:
                raise ApplicationError(
                    code="ANALYTICS_QUERY_FAILED",
                    message="Analytical query failed.",
                    status_code=500,
                ) from None

        return handle


class AnalyticsNoStoreMiddleware:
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
            scope,
            receive,
            secured if scope.get("path", "").startswith("/api/v1/analytics") else send,
        )
