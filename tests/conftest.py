"""
Test fixtures.

Uses an in-memory SQLite database so tests run without live PostgreSQL/Redis.
The app models use SQLAlchemy generic types (Uuid, JSON) that work with both
PostgreSQL and SQLite.
"""
import pytest_asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    create_async_engine,
    async_sessionmaker,
)
from sqlalchemy.pool import StaticPool
from app.database import Base, get_db
from app.main import app
from app.services.api_key import generate_raw_key, hash_key, key_prefix
from app.models import ApiKey, TierEnum, KeyStatusEnum

# ---------------------------------------------------------------------------
# In-memory SQLite engine.
# StaticPool ensures all connections share the same single in-memory DB so
# data written by one session is visible to another (critical for middleware
# that opens its own session to look up API keys).
# ---------------------------------------------------------------------------
TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"

test_engine = create_async_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
    echo=False,
)
TestAsyncSession = async_sessionmaker(
    test_engine, class_=AsyncSession, expire_on_commit=False
)


@pytest_asyncio.fixture(scope="session", autouse=True)
async def create_tables():
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


@pytest_asyncio.fixture
async def db_session():
    async with TestAsyncSession() as session:
        try:
            yield session
        finally:
            await session.rollback()


@pytest_asyncio.fixture
async def client(db_session):
    """Async HTTP test client with DB and Redis mocked."""

    async def override_get_db():
        yield db_session
        await db_session.commit()  # make data visible to other sessions

    app.dependency_overrides[get_db] = override_get_db

    mock_redis = _make_mock_redis()

    patches = [
        # Redirect ALL AsyncSessionLocal usages to our test SQLite engine
        patch("app.middleware.auth.AsyncSessionLocal", TestAsyncSession),
        patch("app.routers.webhooks.AsyncSessionLocal", TestAsyncSession),
        patch("app.middleware.logging.AsyncSessionLocal", TestAsyncSession),
        # Redis mocks
        patch("app.services.rate_limiter._redis_client", mock_redis),
        patch("app.services.rate_limiter.get_redis", new=AsyncMock(return_value=mock_redis)),
        # Logging / Stripe no-ops
        patch("app.middleware.logging._persist_log", new_callable=AsyncMock),
        patch("app.middleware.logging._report_stripe_usage", new_callable=AsyncMock),
        patch("app.services.stripe_service.create_customer", new_callable=AsyncMock, return_value=None),
        patch(
            "app.services.stripe_service.create_metered_subscription",
            new_callable=AsyncMock,
            return_value=None,
        ),
    ]
    for p in patches:
        p.start()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac

    for p in patches:
        p.stop()

    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def registered_key(client, db_session):
    """Register a key and return (raw_key, key_prefix)."""
    resp = await client.post(
        "/v1/register",
        json={"email": "test@example.com", "name": "Test User", "tier": "starter"},
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    return data["api_key"], data["key_prefix"]


# ---------------------------------------------------------------------------
# Redis mock helpers
# ---------------------------------------------------------------------------

def _make_pipe(execute_return):
    """Build a Redis pipeline mock. pipeline() is sync; execute() is async."""
    pipe = MagicMock()                          # sync object
    pipe.eval = MagicMock()                     # sync call — result discarded
    pipe.execute = AsyncMock(return_value=execute_return)
    pipe.zremrangebyscore = MagicMock()
    pipe.__aenter__ = AsyncMock(return_value=pipe)
    pipe.__aexit__ = AsyncMock(return_value=False)
    return pipe


def _make_mock_redis():
    """Return a mock Redis where every request is within rate limits."""
    redis = AsyncMock()
    pipe = _make_pipe([[1, 0], [1, 0]])         # count=1 → within any limit
    redis.pipeline = MagicMock(return_value=pipe)
    redis.zcard = AsyncMock(return_value=1)
    redis.zremrangebyscore = AsyncMock()
    return redis


def _make_rate_limited_redis(rpm: int = 10):
    """Return a mock Redis that simulates the rate limit being exceeded."""
    redis = AsyncMock()
    over = rpm + 1
    pipe = _make_pipe([[over, 1_700_000_000_000], [over, 1_700_000_000_000]])
    redis.pipeline = MagicMock(return_value=pipe)
    redis.zcard = AsyncMock(return_value=over)
    redis.zremrangebyscore = AsyncMock()
    return redis
