"""API-key authentication for every route (REST and the mounted MCP app) except health checks."""

import hmac
import json

from starlette.types import ASGIApp, Receive, Scope, Send

PUBLIC_PATHS = frozenset({"/health"})


def _extract_key(headers: dict[bytes, bytes]) -> str:
    key = headers.get(b"x-api-key", b"").decode("latin-1").strip()
    if key:
        return key
    auth = headers.get(b"authorization", b"").decode("latin-1").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


class APIKeyMiddleware:
    """Pure ASGI middleware (so it also guards streaming MCP responses) requiring a valid API key.

    Accepts `X-API-Key: <key>` or `Authorization: Bearer <key>`. With no keys configured, every
    protected request is refused rather than silently left open.
    """

    def __init__(self, app: ASGIApp, api_keys: list[str], public_paths: frozenset[str] = PUBLIC_PATHS):
        self.app = app
        self.api_keys = [key.encode() for key in api_keys if key]
        self.public_paths = public_paths

    def _authorized(self, scope: Scope) -> bool:
        provided = _extract_key(dict(scope.get("headers") or [])).encode()
        if not provided:
            return False
        # Compare against every key so timing doesn't reveal which one matched.
        matches = [hmac.compare_digest(provided, key) for key in self.api_keys]
        return any(matches)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in self.public_paths or scope["method"] == "OPTIONS":
            await self.app(scope, receive, send)
            return
        if not self._authorized(scope):
            body = json.dumps({"detail": "Missing or invalid API key."}).encode()
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                        (b"www-authenticate", b'Bearer realm="broiest-chat-api"'),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        await self.app(scope, receive, send)
