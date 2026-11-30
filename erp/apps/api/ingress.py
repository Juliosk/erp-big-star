"""Global ingress guards also cover unhandled-error responses without changing API contracts."""

from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp

from erp.platform.config import Settings


class CentralApi(FastAPI):
    def build_middleware_stack(self) -> ASGIApp:
        stack = super().build_middleware_stack()
        settings: Settings = self.state.settings
        if settings.api_cors_origins:
            stack = CORSMiddleware(
                stack,
                allow_origins=list(settings.api_cors_origins),
                allow_credentials=False,
                allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
                allow_headers=[
                    "Authorization",
                    "Content-Type",
                    "If-Match",
                    "Idempotency-Key",
                    "X-Request-ID",
                    "X-Correlation-ID",
                ],
                expose_headers=["ETag", "X-Request-ID", "X-Correlation-ID"],
                max_age=600,
            )
        if settings.api_allowed_hosts:
            stack = TrustedHostMiddleware(
                stack, allowed_hosts=list(settings.api_allowed_hosts), www_redirect=False
            )
        return stack
