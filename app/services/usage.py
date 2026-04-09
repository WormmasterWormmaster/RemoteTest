"""Usage statistics queries."""
from datetime import datetime, timezone, timedelta
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, case
from app.models import UsageLog, ApiKey
from app.schemas import UsagePeriod, UsageStatsResponse
import uuid


async def _period_stats(
    db: AsyncSession,
    api_key_id: uuid.UUID,
    start: datetime,
    end: datetime,
) -> UsagePeriod:
    # Total requests and average latency
    total_result = await db.execute(
        select(
            func.count(UsageLog.id).label("total"),
            func.coalesce(func.avg(UsageLog.latency_ms), 0.0).label("avg_latency"),
        ).where(
            UsageLog.api_key_id == api_key_id,
            UsageLog.created_at >= start,
            UsageLog.created_at < end,
        )
    )
    row = total_result.one()
    total = row.total or 0
    avg_latency = float(row.avg_latency or 0)

    # Successful requests (status < 400)
    successful_result = await db.execute(
        select(func.count(UsageLog.id)).where(
            UsageLog.api_key_id == api_key_id,
            UsageLog.created_at >= start,
            UsageLog.created_at < end,
            UsageLog.status_code < 400,
        )
    )
    successful = successful_result.scalar() or 0

    return UsagePeriod(
        start=start,
        end=end,
        total_requests=total,
        successful_requests=successful,
        error_requests=total - successful,
        average_latency_ms=round(avg_latency, 2),
    )


async def get_usage_stats(db: AsyncSession, api_key: ApiKey) -> UsageStatsResponse:
    now = datetime.now(timezone.utc)

    last_24h = await _period_stats(db, api_key.id, now - timedelta(hours=24), now)
    last_7d = await _period_stats(db, api_key.id, now - timedelta(days=7), now)
    last_30d = await _period_stats(db, api_key.id, now - timedelta(days=30), now)

    all_time_result = await db.execute(
        select(func.count(UsageLog.id)).where(UsageLog.api_key_id == api_key.id)
    )
    all_time = all_time_result.scalar() or 0

    return UsageStatsResponse(
        key_prefix=api_key.key_prefix,
        tier=api_key.tier.value,
        last_24h=last_24h,
        last_7d=last_7d,
        last_30d=last_30d,
        all_time_requests=all_time,
    )
