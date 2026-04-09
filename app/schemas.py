from pydantic import BaseModel, EmailStr, Field, field_validator
from datetime import datetime
from typing import Any
import uuid


# ---------------------------------------------------------------------------
# RFC 7807 Problem Details
# ---------------------------------------------------------------------------

class ProblemDetail(BaseModel):
    type: str = "about:blank"
    title: str
    status: int
    detail: str
    instance: str | None = None
    extensions: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

class RegisterRequest(BaseModel):
    email: EmailStr
    name: str = Field(..., min_length=1, max_length=255)
    tier: str = Field(default="free", pattern="^(free|starter|growth|enterprise)$")


class RegisterResponse(BaseModel):
    api_key: str          # full plaintext key — shown ONCE
    key_prefix: str
    owner_email: str
    tier: str
    stripe_customer_id: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


# ---------------------------------------------------------------------------
# Key rotation
# ---------------------------------------------------------------------------

class RotateRequest(BaseModel):
    pass  # authenticated via header; no body needed


class RotateResponse(BaseModel):
    new_api_key: str      # new plaintext key — shown ONCE
    new_key_prefix: str
    old_key_prefix: str
    grace_expires_at: datetime


# ---------------------------------------------------------------------------
# Usage stats
# ---------------------------------------------------------------------------

class UsagePeriod(BaseModel):
    start: datetime
    end: datetime
    total_requests: int
    successful_requests: int
    error_requests: int
    average_latency_ms: float


class UsageStatsResponse(BaseModel):
    key_prefix: str
    tier: str
    last_24h: UsagePeriod
    last_7d: UsagePeriod
    last_30d: UsagePeriod
    all_time_requests: int


# ---------------------------------------------------------------------------
# Revoke
# ---------------------------------------------------------------------------

class RevokeResponse(BaseModel):
    revoked: bool
    key_prefix: str


# ---------------------------------------------------------------------------
# Rate limit headers (internal helper)
# ---------------------------------------------------------------------------

class RateLimitState(BaseModel):
    limit: int
    remaining: int
    reset_at: int   # unix timestamp
    retry_after: int | None = None
