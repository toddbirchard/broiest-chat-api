"""FastAPI application factory: REST routes plus the MCP endpoint at `/mcp`, all behind an API key."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from loguru import logger
from mcp.server.transport_security import TransportSecuritySettings

from api.auth import APIKeyMiddleware
from api.mcp_server import mcp
from api.routes import router
from config import settings
from database import close_db


def create_app() -> FastAPI:
    # Stateless JSON responses: each MCP request is independent, so this scales across uvicorn workers.
    # DNS-rebinding protection is off because every request must carry an API key, which a hostile
    # web page can't supply, and the public hostname isn't known in advance.
    mcp_app = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if settings.is_development:
            logger.warning(f"ENVIRONMENT={settings.ENVIRONMENT}: API-key auth is OFF. Never expose this publicly.")
        elif not settings.API_KEYS:
            logger.warning("API_KEYS is empty: every request except /health will be refused.")
        async with mcp.session_manager.run():
            yield
        await close_db()

    app = FastAPI(
        title=settings.APP_NAME,
        description=settings.DESCRIPTION,
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/",  # Swagger UI at the root
        redoc_url=None,
        openapi_url="/openapi.json",
        swagger_ui_parameters={
            "persistAuthorization": True,  # keep the API key across page reloads
            "displayRequestDuration": True,
            "tryItOutEnabled": True,
            "defaultModelsExpandDepth": 0,
        },
    )
    app.include_router(router)
    # Mounted last at the root so FastAPI's routes match first and the MCP endpoint is exactly `/mcp`.
    app.mount("/", mcp_app)
    # In development (ENVIRONMENT=development or dev) no key is required, so local tools can connect freely.
    # Elsewhere, the docs and schema stay public so Swagger UI can load; every data request still needs a key.
    if not settings.is_development:
        public = frozenset({"/", "/docs", "/openapi.json", "/info", "/health"})
        app.add_middleware(APIKeyMiddleware, api_keys=settings.API_KEYS, public_paths=public)
    return app
