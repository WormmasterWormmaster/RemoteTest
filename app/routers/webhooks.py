"""
Stripe webhook handler.

Events handled:
  - invoice.payment_succeeded
  - invoice.payment_failed
  - customer.subscription.deleted  (subscription_cancelled)
"""
import logging
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select, update
from app.database import AsyncSessionLocal
from app.models import ApiKey, BillingEvent, KeyStatusEnum
from app.services.stripe_service import construct_webhook_event
from app.utils.errors import bad_request, internal_error

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post("/v1/webhooks/stripe", status_code=200)
async def stripe_webhook(request: Request):
    payload = await request.body()
    sig_header = request.headers.get("Stripe-Signature", "")

    event = construct_webhook_event(payload, sig_header)
    if event is None:
        return bad_request("Invalid Stripe webhook signature", request)

    event_type: str = event["type"]
    data_obj = event["data"]["object"]

    async with AsyncSessionLocal() as db:
        # Idempotency: skip duplicate events
        existing = await db.execute(
            select(BillingEvent).where(BillingEvent.stripe_event_id == event["id"])
        )
        if existing.scalar_one_or_none():
            return JSONResponse({"status": "duplicate"})

        billing_evt = BillingEvent(
            stripe_event_id=event["id"],
            event_type=event_type,
            stripe_customer_id=data_obj.get("customer"),
            stripe_subscription_id=data_obj.get("subscription"),
            amount_cents=data_obj.get("amount_paid"),
            currency=data_obj.get("currency"),
            payload=dict(event),
        )
        db.add(billing_evt)

        if event_type == "invoice.payment_succeeded":
            logger.info(
                "Payment succeeded for customer %s", data_obj.get("customer")
            )

        elif event_type == "invoice.payment_failed":
            logger.warning(
                "Payment FAILED for customer %s", data_obj.get("customer")
            )
            # Optionally downgrade / notify — for now just log

        elif event_type == "customer.subscription.deleted":
            subscription_id = data_obj.get("id")
            logger.warning("Subscription cancelled: %s", subscription_id)
            # Revoke all active keys tied to this subscription
            await db.execute(
                update(ApiKey)
                .where(
                    ApiKey.stripe_subscription_id == subscription_id,
                    ApiKey.status != KeyStatusEnum.revoked,
                )
                .values(status=KeyStatusEnum.revoked)
            )

        await db.commit()

    return JSONResponse({"status": "ok", "event_type": event_type})
