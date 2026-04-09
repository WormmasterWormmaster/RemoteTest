"""
Authentication middleware.

Reads the Authorization header (Bearer <key>), validates the key against
the database, and attaches the resolved ApiKey to request.state.api_key.
Public paths (registration, webhooks, docs) bypass auth.
"""
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response
from app.database import AsyncSessionLocal
from app.services.api_key import get_key_by_hash, is_key_usable
from app.utils.errors import unauthorized

PUBLIC_PATHS = {
    "/v1/register",
    "/v1/webhooks/stripe",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/health",
}


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        if request.url.path in PUBLIC_PATHS:
            return await call_next(request)

        raw_key = _extract_bearer(request)
        if not raw_key:
            return unauthorized("Missing or malformed Authorization header", request)

        async with AsyncSessionLocal() as db:
            key_model = await get_key_by_hash(db, raw_key)

        if key_model is None or not is_key_usable(key_model):
            return unauthorized("API key is invalid or has been revoked", request)

        request.state.api_key = key_model
        return await call_next(request)


def _extract_bearer(request: Request) -> str | None:
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        token = auth[7:].strip()
        return token if token else None
    return None
