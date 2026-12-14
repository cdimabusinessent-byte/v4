"""Host checking with one exception for the hosting platform's health probe.

Fly.io runs the HTTP health check from inside the private network. That request
carries the Machine's own address as the `Host` header, so the normal
TrustedHostMiddleware answers 400 and every deploy fails its health check with
`timeout reached waiting for health checks to pass`.

The probe only asks for `/health`, which returns a fixed JSON body and reads no
tenant data, so it is safe to answer without a host match. Every other path
keeps the strict check.
"""

from starlette.middleware.trustedhost import TrustedHostMiddleware

PROBE_PATH = "/health"


class PlatformProbeTrustedHostMiddleware(TrustedHostMiddleware):
    """TrustedHostMiddleware that lets the platform's `/health` probe through."""

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") == "http" and scope.get("path") == PROBE_PATH:
            await self.app(scope, receive, send)
            return
        await super().__call__(scope, receive, send)
