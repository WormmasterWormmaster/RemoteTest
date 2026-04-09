"""API key generation, hashing, and lookup."""
import hashlib
import secrets
import string
from datetime import datetime, timezone, timedelta
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update
from app.models import ApiKey, KeyStatusEnum, TierEnum
from app.config import settings


_ALPHABET = string.ascii_letters + string.digits


def generate_raw_key() -> str:
    """Return a new plaintext API key like agk_<48 random chars>."""
    random_part = "".join(secrets.choice(_ALPHABET) for _ in range(48))
    return f"{settings.api_key_prefix}{random_part}"


def hash_key(raw_key: str) -> str:
    """SHA-256 hash of the raw key (stored in DB)."""
    return hashlib.sha256(raw_key.encode()).hexdigest()


def key_prefix(raw_key: str) -> str:
    """First 12 chars for display / logging."""
    return raw_key[:12]


async def create_api_key(
    db: AsyncSession,
    email: str,
    name: str,
    tier: str,
    stripe_customer_id: str | None = None,
    stripe_subscription_id: str | None = None,
) -> tuple[ApiKey, str]:
    """Create and persist a new API key. Returns (model, plaintext_key)."""
    raw = generate_raw_key()
    model = ApiKey(
        key_hash=hash_key(raw),
        key_prefix=key_prefix(raw),
        owner_email=email,
        owner_name=name,
        tier=TierEnum(tier),
        status=KeyStatusEnum.active,
        stripe_customer_id=stripe_customer_id,
        stripe_subscription_id=stripe_subscription_id,
    )
    db.add(model)
    await db.flush()
    return model, raw


async def get_key_by_hash(db: AsyncSession, raw_key: str) -> ApiKey | None:
    """Look up an API key by its plaintext value."""
    h = hash_key(raw_key)
    result = await db.execute(
        select(ApiKey).where(ApiKey.key_hash == h)
    )
    return result.scalar_one_or_none()


async def rotate_key(
    db: AsyncSession,
    old_key: ApiKey,
) -> tuple[ApiKey, str]:
    """
    Issue a new key, mark old as `rotating` with a grace period expiry.
    Returns (new_model, plaintext_new_key).
    """
    new_model, raw = await create_api_key(
        db,
        email=old_key.owner_email,
        name=old_key.owner_name,
        tier=old_key.tier.value,
        stripe_customer_id=old_key.stripe_customer_id,
        stripe_subscription_id=old_key.stripe_subscription_id,
    )
    grace_expires = datetime.now(timezone.utc) + timedelta(
        seconds=settings.key_rotation_grace_period
    )
    old_key.status = KeyStatusEnum.rotating
    old_key.grace_expires_at = grace_expires
    old_key.successor_id = new_model.id
    db.add(old_key)
    await db.flush()
    return new_model, raw


async def revoke_key(db: AsyncSession, key: ApiKey) -> None:
    """Mark a key as revoked."""
    key.status = KeyStatusEnum.revoked
    db.add(key)
    await db.flush()


def is_key_usable(key: ApiKey) -> bool:
    """Return True if this key may authenticate requests."""
    if key.status == KeyStatusEnum.active:
        return True
    if key.status == KeyStatusEnum.rotating:
        if key.grace_expires_at:
            expires = key.grace_expires_at
            # SQLite returns naive datetimes; treat them as UTC
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) < expires:
                return True
    return False
