"""Stripe integration: customers, metered subscriptions, usage reporting."""
import stripe
from stripe import StripeError
from app.config import settings
import logging

logger = logging.getLogger(__name__)

stripe.api_key = settings.stripe_secret_key


async def create_customer(email: str, name: str) -> str | None:
    """Create a Stripe customer and return the customer ID."""
    if settings.stripe_secret_key.startswith("sk_test_placeholder"):
        logger.warning("Stripe not configured; skipping customer creation")
        return None
    try:
        customer = stripe.Customer.create(email=email, name=name)
        return customer.id
    except StripeError as e:
        logger.error("Stripe customer creation failed: %s", e)
        return None


async def create_metered_subscription(customer_id: str) -> str | None:
    """Create a metered subscription for the customer, return subscription ID."""
    if settings.stripe_secret_key.startswith("sk_test_placeholder"):
        return None
    try:
        subscription = stripe.Subscription.create(
            customer=customer_id,
            items=[{"price": settings.stripe_metered_price_id}],
            expand=["latest_invoice.payment_intent"],
        )
        return subscription.id
    except StripeError as e:
        logger.error("Stripe subscription creation failed: %s", e)
        return None


async def report_usage(subscription_id: str, quantity: int = 1) -> bool:
    """Report metered usage to Stripe."""
    if settings.stripe_secret_key.startswith("sk_test_placeholder"):
        return True
    try:
        # Retrieve the subscription item ID
        subscription = stripe.Subscription.retrieve(subscription_id)
        subscription_item_id = subscription["items"]["data"][0]["id"]
        stripe.SubscriptionItem.create_usage_record(
            subscription_item_id,
            quantity=quantity,
            action="increment",
        )
        return True
    except StripeError as e:
        logger.error("Stripe usage report failed: %s", e)
        return False


async def cancel_subscription(subscription_id: str) -> bool:
    """Cancel a Stripe subscription immediately."""
    if settings.stripe_secret_key.startswith("sk_test_placeholder"):
        return True
    try:
        stripe.Subscription.cancel(subscription_id)
        return True
    except StripeError as e:
        logger.error("Stripe subscription cancel failed: %s", e)
        return False


def construct_webhook_event(payload: bytes, sig_header: str) -> stripe.Event | None:
    """Validate and parse a Stripe webhook payload."""
    try:
        return stripe.Webhook.construct_event(
            payload, sig_header, settings.stripe_webhook_secret
        )
    except (stripe.SignatureVerificationError, ValueError) as e:
        logger.warning("Stripe webhook validation failed: %s", e)
        return None
