"""Stripe payments — monthly subscription via the embedded Payment Element.

All Stripe access is funnelled through here. Keys come from settings (env/.env);
when unset, :func:`is_configured` is False and the buy flow shows a friendly
"payments not configured yet" message instead of calling Stripe.

Flow (Payment Element + Subscription):
  create_subscription() -> Stripe Customer + incomplete Subscription whose first
  invoice has a PaymentIntent. We hand its client_secret to Stripe.js, the
  customer confirms on our page, then refresh_status() (and/or the webhook)
  marks the quote active.
"""

from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.utils import timezone

from .models import JourneyMetric, Quote

_PRODUCT_CACHE: dict[str, str] = {}


class PaymentNotConfigured(Exception):
    pass


def is_configured() -> bool:
    return bool(settings.STRIPE_ENABLED)


def _client():
    if not is_configured():
        raise PaymentNotConfigured("Stripe keys are not set (STRIPE_SECRET_KEY / STRIPE_PUBLISHABLE_KEY).")
    import stripe

    stripe.api_key = settings.STRIPE_SECRET_KEY
    return stripe


def _product_id(stripe) -> str:
    if settings.STRIPE_PRODUCT_ID:
        return settings.STRIPE_PRODUCT_ID
    if "id" not in _PRODUCT_CACHE:
        _PRODUCT_CACHE["id"] = stripe.Product.create(name="ARGOS Pet Insurance (monthly)").id
    return _PRODUCT_CACHE["id"]


def create_subscription(quote: Quote) -> dict:
    """Create (or reuse) the customer + an incomplete monthly subscription.

    Returns the data the front end needs to render the Payment Element.
    """
    stripe = _client()
    if not quote.monthly_premium:
        raise PaymentNotConfigured("Quote has no monthly premium to charge.")

    if not quote.stripe_customer_id:
        name = f"{quote.first_name} {quote.last_name}".strip()
        cust = stripe.Customer.create(
            email=quote.email or None, name=name or None,
            metadata={"quote_ref": quote.reference})
        quote.stripe_customer_id = cust.id

    amount_pence = int((quote.monthly_premium * 100).to_integral_value())
    sub = stripe.Subscription.create(
        customer=quote.stripe_customer_id,
        items=[{"price_data": {
            "currency": "gbp", "product": _product_id(stripe),
            "unit_amount": amount_pence, "recurring": {"interval": "month"}}}],
        payment_behavior="default_incomplete",
        payment_settings={"save_default_payment_method": "on_subscription"},
        # Basil (2025-03-31+) exposes the client secret on the invoice's
        # confirmation_secret; older API versions used latest_invoice.payment_intent.
        expand=["latest_invoice.confirmation_secret"],
        metadata={"quote_ref": quote.reference},
    )
    quote.stripe_subscription_id = sub.id
    quote.payment_status = Quote.PAY_PENDING
    quote.save(update_fields=["stripe_customer_id", "stripe_subscription_id", "payment_status"])

    client_secret = _invoice_client_secret(sub.latest_invoice)
    if not client_secret:
        raise PaymentNotConfigured("Could not obtain a payment client secret from Stripe.")
    return {
        "client_secret": client_secret,
        "publishable_key": settings.STRIPE_PUBLISHABLE_KEY,
        "subscription_id": sub.id,
    }


def _attr(obj, name):
    if obj is None:
        return None
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def _invoice_client_secret(invoice):
    """Client secret for the first invoice, across Stripe API versions."""
    cs = _attr(invoice, "confirmation_secret")        # Basil (2025+)
    secret = _attr(cs, "client_secret")
    if not secret:                                     # pre-Basil fallback
        secret = _attr(_attr(invoice, "payment_intent"), "client_secret")
    return secret


def refresh_status(quote: Quote) -> Quote:
    """Re-read the subscription from Stripe and update the quote (used on return)."""
    if not is_configured() or not quote.stripe_subscription_id:
        return quote
    stripe = _client()
    sub = stripe.Subscription.retrieve(quote.stripe_subscription_id)
    if sub.status in ("active", "trialing"):
        _mark_active(quote)
    elif sub.status in ("incomplete_expired", "canceled"):
        _set_status(quote, Quote.PAY_FAILED)
    return quote


def handle_webhook(payload: bytes, sig_header: str):
    """Verify and process a Stripe webhook event."""
    stripe = _client()
    event = stripe.Webhook.construct_event(payload, sig_header, settings.STRIPE_WEBHOOK_SECRET)
    etype = event["type"]
    obj = event["data"]["object"]

    if etype in ("invoice.paid", "invoice.payment_succeeded"):
        _activate_by_subscription(obj.get("subscription"))
    elif etype in ("customer.subscription.created", "customer.subscription.updated"):
        if obj.get("status") in ("active", "trialing"):
            _activate_by_subscription(obj.get("id"))
    elif etype in ("invoice.payment_failed", "customer.subscription.deleted"):
        sub_id = obj.get("subscription") or obj.get("id")
        q = Quote.objects.filter(stripe_subscription_id=sub_id).first()
        if q:
            _set_status(q, Quote.PAY_FAILED)
    return event


# -- internals --------------------------------------------------------------
def _activate_by_subscription(sub_id):
    if not sub_id:
        return
    q = Quote.objects.filter(stripe_subscription_id=sub_id).first()
    if q:
        _mark_active(q)


def _mark_active(quote: Quote):
    _set_status(quote, Quote.PAY_ACTIVE)
    _sync_address(quote)
    metric, _ = JourneyMetric.objects.get_or_create(quote=quote)
    if metric.bought_at is None:
        metric.bought_at = timezone.now()
        metric.save(update_fields=["bought_at"])


def _sync_address(quote: Quote):
    """Copy the name + billing address Stripe collected onto the quote.

    Name and address are entered once in Stripe's Address Element; we write them
    back here so the customer never types them twice.
    """
    if not is_configured() or not quote.stripe_subscription_id:
        return
    try:
        stripe = _client()
        sub = stripe.Subscription.retrieve(
            quote.stripe_subscription_id, expand=["default_payment_method"])
        billing = _attr(sub.default_payment_method, "billing_details")
        if not billing:
            return
        changed = []

        # Name -> first_name / last_name
        full_name = _attr(billing, "name")
        if isinstance(full_name, str) and full_name.strip():
            first, _, last = full_name.strip().partition(" ")
            for field, value in [("first_name", first), ("last_name", last)]:
                if value and getattr(quote, field) != value:
                    setattr(quote, field, value)
                    changed.append(field)

        # Address
        addr = _attr(billing, "address")
        for stripe_key, quote_field in [("line1", "address_line1"),
                                        ("line2", "address_line2"),
                                        ("city", "town"), ("postal_code", "postcode")]:
            value = _attr(addr, stripe_key)
            if isinstance(value, str) and value and getattr(quote, quote_field) != value:
                setattr(quote, quote_field, value)
                changed.append(quote_field)

        if changed:
            quote.save(update_fields=changed)
    except Exception:
        pass  # best-effort; never block activation


def _set_status(quote: Quote, status: str):
    if quote.payment_status != status:
        quote.payment_status = status
        quote.save(update_fields=["payment_status"])
