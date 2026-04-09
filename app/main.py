"""AgentGate — agent-to-agent API gateway."""
import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from app.config import settings
from app.database import init_db
from app.middleware.auth import AuthMiddleware
from app.middleware.rate_limit import RateLimitMiddleware
from app.middleware.logging import LoggingMiddleware
from app.routers import keys, webhooks
from app.utils.errors import internal_error

logging.basicConfig(level=settings.log_level)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting AgentGate — initialising database…")
    await init_db()
    logger.info("Database ready.")
    yield
    logger.info("AgentGate shutting down.")


app = FastAPI(
    title="AgentGate",
    description="Agent-to-agent API gateway with key management, rate limiting, and billing.",
    version="1.0.0",
    lifespan=lifespan,
)

# Middleware order matters: outermost runs first on request, last on response.
# LoggingMiddleware → RateLimitMiddleware → AuthMiddleware → route handler
app.add_middleware(LoggingMiddleware)
app.add_middleware(RateLimitMiddleware)
app.add_middleware(AuthMiddleware)

app.include_router(keys.router)
app.include_router(webhooks.router)


@app.get("/health", include_in_schema=False)
async def health():
    return {"status": "ok"}


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled exception: %s", exc)
    return internal_error(str(exc), request)
