"""Public installable-app assets: manifest, root service worker, offline page."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import FileResponse, JSONResponse

MANIFEST = {
    "name": "Beacon Institutional",
    "short_name": "Beacon",
    "id": "/",
    "start_url": "/",
    "scope": "/",
    "display": "standalone",
    "background_color": "#070b12",
    "theme_color": "#0b111b",
    "orientation": "any",
    "icons": [
        {"src": "/static/icons/beacon-192.png", "sizes": "192x192", "type": "image/png"},
        {"src": "/static/icons/beacon-512.png", "sizes": "512x512", "type": "image/png"},
        {
            "src": "/static/icons/beacon-maskable-512.png",
            "sizes": "512x512",
            "type": "image/png",
            "purpose": "maskable",
        },
    ],
    "shortcuts": [
        {"name": "Positions", "url": "/ui/positions-execution"},
        {"name": "Risk", "url": "/ui/portfolio-risk"},
    ],
}


def build_pwa_router() -> APIRouter:
    router = APIRouter(tags=["pwa"], include_in_schema=False)

    @router.get("/manifest.webmanifest")
    async def manifest() -> JSONResponse:
        return JSONResponse(
            MANIFEST,
            media_type="application/manifest+json",
            headers={"Cache-Control": "public, max-age=3600"},
        )

    @router.get("/sw.js")
    async def service_worker() -> FileResponse:
        # Served from the root so it controls the whole origin, not only /static.
        return FileResponse(
            "app/static/js/service-worker.js",
            media_type="text/javascript",
            headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
        )

    @router.get("/offline")
    async def offline() -> FileResponse:
        return FileResponse(
            "app/templates/offline.html",
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "public, max-age=300"},
        )

    return router
