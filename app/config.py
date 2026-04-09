from pydantic_settings import BaseSettings
from pydantic import Field
from typing import Literal


class Settings(BaseSettings):
    # Database
    database_url: str = "postgresql+asyncpg://agentgate:agentgate@postgres:5432/agentgate"

    # Redis
    redis_url: str = "redis://redis:6379/0"

    # Stripe
    stripe_secret_key: str = "sk_test_placeholder"
    stripe_webhook_secret: str = "whsec_placeholder"
    stripe_metered_price_id: str = "price_placeholder"

    # Application
    secret_key: str = "change-me-to-a-random-32-char-string"
    api_key_prefix: str = "agk_"
    environment: Literal["development", "staging", "production"] = "development"
    log_level: str = "INFO"

    # Key rotation grace period in seconds
    key_rotation_grace_period: int = 3600

    # Rate limit tiers (requests per minute)
    rate_limit_free: int = 10
    rate_limit_starter: int = 100
    rate_limit_growth: int = 500
    rate_limit_enterprise: int = 2000

    # Burst: 2x limit for 10 seconds
    burst_multiplier: int = 2
    burst_window_seconds: int = 10

    model_config = {"env_file": ".env", "case_sensitive": False}


settings = Settings()

TIER_RATE_LIMITS: dict[str, int] = {
    "free": settings.rate_limit_free,
    "starter": settings.rate_limit_starter,
    "growth": settings.rate_limit_growth,
    "enterprise": settings.rate_limit_enterprise,
}
