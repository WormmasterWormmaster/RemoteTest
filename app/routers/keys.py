"""
API key management endpoints.

POST   /v1/register        – create key + Stripe customer
POST   /v1/keys/rotate     – issue new key, grace period on old
DELETE /v1/keys            – revoke authenticated key
GET    /v1/keys/usage      – usage stats for key owner
"""
from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.database import get_db
from app.schemas import (
    RegisterRequest, RegisterResponse,
    RotateResponse, RevokeResponse, UsageStatsResponse,
)
from app.services import api_key as key_svc
from app.services import stripe_service
from app.services.usage import get_usage_stats
from app.utils.errors import unauthorized, bad_request
from app.models import ApiKey

router = APIRouter()


async def _get_api_key(request: Request, db: AsyncSession) -> ApiKey:
    """
    Re-fetch the authenticated API key from the *current* session so that
    subsequent writes (rotate, revoke) happen within the same transaction.
    """
    key = getattr(request.state, "api_key", None)
    if key is None:
        raise ValueError("No authenticated key on request")
    # Re-query within this session to avoid cross-session StaleDataError
    result = await db.execute(select(ApiKey).where(ApiKey.id == key.id))
    return result.scalar_one()


@router.post("/v1/register", response_model=RegisterResponse, status_code=201)
async def register(
    body: RegisterRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Create a new API key and associated Stripe customer."""
    stripe_customer_id = await stripe_service.create_customer(body.email, body.name)
    stripe_subscription_id: str | None = None
    if stripe_customer_id:
        stripe_subscription_id = await stripe_service.create_metered_subscription(
            stripe_customer_id
        )

    model, raw_key = await key_svc.create_api_key(
        db,
        email=body.email,
        name=body.name,
        tier=body.tier,
        stripe_customer_id=stripe_customer_id,
        stripe_subscription_id=stripe_subscription_id,
    )

    return RegisterResponse(
        api_key=raw_key,
        key_prefix=model.key_prefix,
        owner_email=model.owner_email,
        tier=model.tier.value,
        stripe_customer_id=model.stripe_customer_id,
        created_at=model.created_at,
    )


@router.post("/v1/keys/rotate", response_model=RotateResponse)
async def rotate_key(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Issue a new key; old key remains valid for the grace period."""
    api_key = await _get_api_key(request, db)

    if api_key.status.value == "rotating":
        return bad_request(
            "This key is already in a rotation grace period. "
            "Authenticate with the new key to rotate again.",
            request,
        )

    new_model, raw_new = await key_svc.rotate_key(db, api_key)

    return RotateResponse(
        new_api_key=raw_new,
        new_key_prefix=new_model.key_prefix,
        old_key_prefix=api_key.key_prefix,
        grace_expires_at=api_key.grace_expires_at,
    )


@router.delete("/v1/keys", response_model=RevokeResponse)
async def revoke_key(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Immediately revoke the authenticated key."""
    api_key = await _get_api_key(request, db)
    await key_svc.revoke_key(db, api_key)

    return RevokeResponse(
        revoked=True,
        key_prefix=api_key.key_prefix,
    )


@router.get("/v1/keys/usage", response_model=UsageStatsResponse)
async def get_usage(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Return usage statistics for the authenticated key."""
    api_key = await _get_api_key(request, db)
    return await get_usage_stats(db, api_key)
