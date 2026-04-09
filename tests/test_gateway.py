"""
15 pytest tests for AgentGate.

Tests cover:
  1.  Registration creates a key with correct shape
  2.  Registration with invalid email returns 422
  3.  Unauthenticated request returns 401 RFC 7807
  4.  Invalid bearer token returns 401
  5.  Authenticated request to /health passes through
  6.  Key rotation returns new key and grace info
  7.  Old key still works during grace period
  8.  Key revocation returns 200 and makes key unusable
  9.  Usage stats endpoint returns expected structure
  10. Rate limit headers present on authenticated response
  11. Rate limit exceeded returns 429 with RFC 7807 body
  12. Stripe webhook — payment_succeeded stored as BillingEvent
  13. Stripe webhook — subscription_cancelled revokes keys
  14. Stripe webhook — invalid signature returns 400
  15. Duplicate Stripe webhook event is idempotent
"""
import hashlib
import json
import time
import uuid
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from httpx import AsyncClient

from app.models import ApiKey, BillingEvent, KeyStatusEnum, TierEnum
from app.services.api_key import generate_raw_key, hash_key, key_prefix
from tests.conftest import _make_rate_limited_redis


pytestmark = pytest.mark.asyncio


# ---------------------------------------------------------------------------
# 1. Registration creates a key with correct shape
# ---------------------------------------------------------------------------
async def test_register_returns_api_key(client):
    resp = await client.post("/v1/register", json={
        "email": "alice@example.com",
        "name": "Alice",
        "tier": "free",
    })
    assert resp.status_code == 201
    data = resp.json()
    assert data["api_key"].startswith("agk_")
    assert len(data["api_key"]) > 10
    assert data["owner_email"] == "alice@example.com"
    assert data["tier"] == "free"
    assert "key_prefix" in data
    assert "created_at" in data


# ---------------------------------------------------------------------------
# 2. Registration with invalid email returns 422
# ---------------------------------------------------------------------------
async def test_register_invalid_email(client):
    resp = await client.post("/v1/register", json={
        "email": "not-an-email",
        "name": "Bob",
        "tier": "free",
    })
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# 3. Unauthenticated request returns 401 RFC 7807
# ---------------------------------------------------------------------------
async def test_unauthenticated_returns_401(client):
    resp = await client.get("/v1/keys/usage")
    assert resp.status_code == 401
    body = resp.json()
    assert body["status"] == 401
    assert "type" in body
    assert "title" in body
    assert "detail" in body
    assert resp.headers["content-type"].startswith("application/problem+json")


# ---------------------------------------------------------------------------
# 4. Invalid bearer token returns 401
# ---------------------------------------------------------------------------
async def test_invalid_bearer_returns_401(client):
    resp = await client.get(
        "/v1/keys/usage",
        headers={"Authorization": "Bearer agk_totallyinvalidkey123456"},
    )
    assert resp.status_code == 401
    assert resp.json()["status"] == 401


# ---------------------------------------------------------------------------
# 5. Authenticated request passes through and returns 200
# ---------------------------------------------------------------------------
async def test_authenticated_usage_returns_200(client, registered_key):
    raw_key, _ = registered_key
    resp = await client.get(
        "/v1/keys/usage",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "last_24h" in data
    assert "last_7d" in data
    assert "last_30d" in data
    assert "all_time_requests" in data


# ---------------------------------------------------------------------------
# 6. Key rotation returns new key and grace info
# ---------------------------------------------------------------------------
async def test_key_rotation(client, registered_key):
    raw_key, old_prefix = registered_key
    resp = await client.post(
        "/v1/keys/rotate",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["new_api_key"].startswith("agk_")
    assert data["new_api_key"] != raw_key
    assert data["old_key_prefix"] == old_prefix
    assert "grace_expires_at" in data


# ---------------------------------------------------------------------------
# 7. Old key still works during grace period
# ---------------------------------------------------------------------------
async def test_old_key_usable_during_grace(client, registered_key):
    raw_key, _ = registered_key
    # Rotate
    rot_resp = await client.post(
        "/v1/keys/rotate",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert rot_resp.status_code == 200

    # Old key should still work (grace period not yet expired)
    usage_resp = await client.get(
        "/v1/keys/usage",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert usage_resp.status_code == 200


# ---------------------------------------------------------------------------
# 8. Key revocation makes key unusable
# ---------------------------------------------------------------------------
async def test_revoke_key(client, registered_key):
    raw_key, _ = registered_key
    del_resp = await client.delete(
        "/v1/keys",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert del_resp.status_code == 200
    data = del_resp.json()
    assert data["revoked"] is True

    # Now the key should be rejected
    usage_resp = await client.get(
        "/v1/keys/usage",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert usage_resp.status_code == 401


# ---------------------------------------------------------------------------
# 9. Usage stats endpoint returns expected structure
# ---------------------------------------------------------------------------
async def test_usage_stats_structure(client, registered_key):
    raw_key, _ = registered_key
    resp = await client.get(
        "/v1/keys/usage",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert resp.status_code == 200
    data = resp.json()
    for period_key in ("last_24h", "last_7d", "last_30d"):
        period = data[period_key]
        assert "total_requests" in period
        assert "successful_requests" in period
        assert "error_requests" in period
        assert "average_latency_ms" in period
        assert "start" in period
        assert "end" in period
    assert isinstance(data["all_time_requests"], int)
    assert data["tier"] in ("free", "starter", "growth", "enterprise")


# ---------------------------------------------------------------------------
# 10. Rate limit headers present on authenticated response
# ---------------------------------------------------------------------------
async def test_rate_limit_headers_present(client, registered_key):
    raw_key, _ = registered_key
    resp = await client.get(
        "/v1/keys/usage",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert resp.status_code == 200
    assert "x-ratelimit-limit" in resp.headers
    assert "x-ratelimit-remaining" in resp.headers
    assert "x-ratelimit-reset" in resp.headers


# ---------------------------------------------------------------------------
# 11. Rate limit exceeded returns 429 with RFC 7807 body
# ---------------------------------------------------------------------------
async def test_rate_limit_exceeded_returns_429(client, registered_key, db_session):
    import time
    from app.schemas import RateLimitState

    raw_key, _ = registered_key
    limited_state = RateLimitState(
        limit=10,
        remaining=0,
        reset_at=int(time.time()) + 60,
        retry_after=60,
    )

    with patch(
        "app.middleware.rate_limit.check_rate_limit",
        new=AsyncMock(return_value=(False, limited_state)),
    ):
        resp = await client.get(
            "/v1/keys/usage",
            headers={"Authorization": f"Bearer {raw_key}"},
        )

    assert resp.status_code == 429
    body = resp.json()
    assert body["status"] == 429
    assert "retry_after" in body.get("extensions", {})
    assert "Retry-After" in resp.headers
    assert resp.headers["content-type"].startswith("application/problem+json")


# ---------------------------------------------------------------------------
# 12. Stripe webhook — payment_succeeded stored as BillingEvent
# ---------------------------------------------------------------------------
async def test_stripe_webhook_payment_succeeded(client, db_session):
    event_id = f"evt_{uuid.uuid4().hex}"
    payload = {
        "id": event_id,
        "type": "invoice.payment_succeeded",
        "data": {
            "object": {
                "customer": "cus_test123",
                "subscription": "sub_test123",
                "amount_paid": 2000,
                "currency": "usd",
            }
        },
    }
    with patch("app.routers.webhooks.construct_webhook_event") as mock_event:
        mock_event.return_value = payload
        resp = await client.post(
            "/v1/webhooks/stripe",
            content=json.dumps(payload).encode(),
            headers={"Stripe-Signature": "t=fake,v1=fake", "Content-Type": "application/json"},
        )

    assert resp.status_code == 200
    assert resp.json()["event_type"] == "invoice.payment_succeeded"

    from sqlalchemy import select
    result = await db_session.execute(
        select(BillingEvent).where(BillingEvent.stripe_event_id == event_id)
    )
    event_row = result.scalar_one_or_none()
    assert event_row is not None
    assert event_row.stripe_customer_id == "cus_test123"


# ---------------------------------------------------------------------------
# 13. Stripe webhook — subscription_cancelled revokes associated keys
# ---------------------------------------------------------------------------
async def test_stripe_webhook_subscription_cancelled_revokes_keys(client, db_session):
    # Create a key tied to a subscription
    raw = generate_raw_key()
    key_model = ApiKey(
        key_hash=hash_key(raw),
        key_prefix=key_prefix(raw),
        owner_email="cancel@example.com",
        owner_name="Cancel User",
        tier=TierEnum.starter,
        status=KeyStatusEnum.active,
        stripe_subscription_id="sub_to_cancel",
    )
    db_session.add(key_model)
    await db_session.flush()

    event_id = f"evt_{uuid.uuid4().hex}"
    payload = {
        "id": event_id,
        "type": "customer.subscription.deleted",
        "data": {
            "object": {
                "id": "sub_to_cancel",
                "customer": "cus_cancel",
            }
        },
    }
    with patch("app.routers.webhooks.construct_webhook_event") as mock_event:
        mock_event.return_value = payload
        resp = await client.post(
            "/v1/webhooks/stripe",
            content=json.dumps(payload).encode(),
            headers={"Stripe-Signature": "t=fake,v1=fake", "Content-Type": "application/json"},
        )

    assert resp.status_code == 200

    await db_session.refresh(key_model)
    assert key_model.status == KeyStatusEnum.revoked


# ---------------------------------------------------------------------------
# 14. Stripe webhook — invalid signature returns 400
# ---------------------------------------------------------------------------
async def test_stripe_webhook_invalid_signature(client):
    with patch("app.routers.webhooks.construct_webhook_event", return_value=None):
        resp = await client.post(
            "/v1/webhooks/stripe",
            content=b'{"id":"evt_fake"}',
            headers={"Stripe-Signature": "invalid", "Content-Type": "application/json"},
        )
    assert resp.status_code == 400
    body = resp.json()
    assert body["status"] == 400


# ---------------------------------------------------------------------------
# 15. Duplicate Stripe webhook event is idempotent
# ---------------------------------------------------------------------------
async def test_stripe_webhook_idempotent(client, db_session):
    event_id = f"evt_{uuid.uuid4().hex}"
    payload = {
        "id": event_id,
        "type": "invoice.payment_succeeded",
        "data": {
            "object": {
                "customer": "cus_dupe",
                "subscription": "sub_dupe",
                "amount_paid": 500,
                "currency": "usd",
            }
        },
    }

    with patch("app.routers.webhooks.construct_webhook_event") as mock_event:
        mock_event.return_value = payload

        # First call
        resp1 = await client.post(
            "/v1/webhooks/stripe",
            content=json.dumps(payload).encode(),
            headers={"Stripe-Signature": "t=1,v1=sig", "Content-Type": "application/json"},
        )
        assert resp1.status_code == 200

        # Second call — same event ID
        resp2 = await client.post(
            "/v1/webhooks/stripe",
            content=json.dumps(payload).encode(),
            headers={"Stripe-Signature": "t=1,v1=sig", "Content-Type": "application/json"},
        )
        assert resp2.status_code == 200
        assert resp2.json()["status"] == "duplicate"

    # Exactly one row in DB
    from sqlalchemy import select, func
    result = await db_session.execute(
        select(func.count(BillingEvent.id)).where(BillingEvent.stripe_event_id == event_id)
    )
    count = result.scalar()
    assert count == 1
