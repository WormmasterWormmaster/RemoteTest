"""
Request logging middleware.

Logs every request (method, path, status, latency) to PostgreSQL.
Also fires async Stripe usage reports for authenticated requests.
"""
import time
import uuid
import asyncio
import logging
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response
from app.database import AsyncSessionLocal
from app.models import UsageLog
from app.middleware.auth import PUBLIC_PATHS

logger = logging.getLogger(__name__)


class LoggingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        request_id = str(uuid.uuid4())
        request.state.request_id = request_id
        start = time.monotonic()

        response: Response = await call_next(request)

        latency_ms = int((time.monotonic() - start) * 1000)
        api_key = getattr(request.state, "api_key", None)

        if api_key is not None:
            asyncio.create_task(
                _persist_log(
                    api_key_id=str(api_key.id),
                    request_id=request_id,
                    method=request.method,
                    path=request.url.path,
                    status_code=response.status_code,
                    latency_ms=latency_ms,
                    ip_address=_client_ip(request),
                    user_agent=request.headers.get("User-Agent"),
                )
            )

            # Stripe metered usage reporting (fire-and-forget)
            if api_key.stripe_subscription_id:
                asyncio.create_task(
                    _report_stripe_usage(api_key.stripe_subscription_id)
                )

        response.headers["X-Request-ID"] = request_id
        return response


async def _persist_log(
    api_key_id: str,
    request_id: str,
    method: str,
    path: str,
    status_code: int,
    latency_ms: int,
    ip_address: str | None,
    user_agent: str | None,
) -> None:
    try:
        async with AsyncSessionLocal() as db:
            log = UsageLog(
                api_key_id=api_key_id,
                request_id=request_id,
                method=method,
                path=path,
                status_code=status_code,
                latency_ms=latency_ms,
                ip_address=ip_address,
                user_agent=user_agent,
            )
            db.add(log)
            await db.commit()
    except Exception as exc:
        logger.error("Failed to persist request log: %s", exc)


async def _report_stripe_usage(subscription_id: str) -> None:
    try:
        from app.services.stripe_service import report_usage
        await report_usage(subscription_id, quantity=1)
    except Exception as exc:
        logger.error("Stripe usage report error: %s", exc)


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client:
        return request.client.host
    return None
