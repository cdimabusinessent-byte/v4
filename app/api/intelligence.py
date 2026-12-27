"""Data endpoints for the Market Intelligence Engine.

The professional-analysis endpoints stay in ``app.api.market_intelligence``.
This router serves stored intelligence data and the admin refresh pass. No
endpoint here trades, changes a risk limit, or waits on a provider. The
refresh is for platform administrators only.

The refresh pass gets its own database session from a session factory. It
never closes the session that the request itself uses.
"""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, Request

from app.api.dependencies import require_platform_write
from app.services.bot_runtime import build_intelligence_candle_reader


def build_intelligence_router(
    *,
    session_factory: Callable[[], Any],
    refresh_runner: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(prefix="/api/intelligence", tags=["intelligence"])

    @router.post("/refresh")
    async def refresh_intelligence(
        request: Request,
        _platform_scope: Any = Depends(require_platform_write),
    ) -> dict[str, Any]:
        """Run one collection pass now. Returns the same counts as the loop."""
        settings = request.app.state.settings
        result = await refresh_runner(
            settings,
            session_factory,
            read_candles=build_intelligence_candle_reader(request.app),
        )
        return {"refresh": result}

    return router
