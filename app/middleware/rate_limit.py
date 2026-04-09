"""
Rate-limiting middleware.

Runs after auth (so request.state.api_key is set).
Adds X-RateLimit-* headers to every authenticated response.
Returns 429 with RFC 7807 body when limits are exceeded.
"""
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response
from app.services.rate_limiter import check_rate_limit
from app.utils.errors import rate_limited
from app.middleware.auth import PUBLIC_PATHS


class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        if request.url.path in PUBLIC_PATHS:
            return await call_next(request)

        api_key = getattr(request.state, "api_key", None)
        if api_key is None:
            # Auth middleware already rejected; let that response pass through
            return await call_next(request)

        allowed, state = await check_rate_limit(
            key_id=str(api_key.id),
            tier=api_key.tier.value,
        )

        if not allowed:
            return rate_limited(
                detail=f"Rate limit of {state.limit} req/min exceeded.",
                retry_after=state.retry_after or 1,
                request=request,
            )

        response: Response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(state.limit)
        response.headers["X-RateLimit-Remaining"] = str(state.remaining)
        response.headers["X-RateLimit-Reset"] = str(state.reset_at)
        return response
