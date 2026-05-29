"""Quote lifecycle services.

All quote business logic lives here as plain functions taking validated data
(dicts / model instances) — no HttpRequest. The HTMX views call these, and a
future DRF/React layer can call the exact same functions.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.utils import timezone

from rating.engine import RatingInput, extract_postcode_area, price
from rating.models import RateFactor, RateSet

from .friction import compute_score
from .models import JourneyMetric, Quote


def start_quote(flow_variant: str = Quote.PRICE_FIRST) -> Quote:
    """Create and persist a new draft quote (with its friction metric)."""
    quote = Quote.objects.create(flow_variant=flow_variant)
    JourneyMetric.objects.create(quote=quote)
    return quote


def get_quote(reference: str) -> Quote | None:
    return Quote.objects.filter(reference=reference).select_related("cover_level", "rate_set").first()


def retrieve_quote(reference: str, email: str) -> Quote | None:
    """Fetch a quote by reference + email (case-insensitive email match)."""
    return (
        Quote.objects.filter(reference=reference.strip().upper())
        .filter(email__iexact=email.strip())
        .select_related("cover_level", "rate_set")
        .first()
    )


def available_breeds(animal: str) -> list[str]:
    """Distinct breed names offered for ``animal`` in the active rate set."""
    rate_set = RateSet.get_active()
    if not rate_set or not animal:
        return []
    qs = (
        RateFactor.objects.filter(rate_set=rate_set, factor="breed", animal=animal)
        .values_list("key", flat=True).distinct()
    )
    return sorted(qs)


def update_pet_step(quote: Quote, data: dict) -> Quote:
    fields = ["animal", "pet_name", "gender", "breed", "date_of_birth",
              "purchase_price", "neutered", "microchipped", "vaccinations_uptodate",
              "aggressive", "pre_existing", "is_owner"]
    return _apply(quote, data, fields)


def update_owner_step(quote: Quote, data: dict) -> Quote:
    fields = ["first_name", "last_name", "owner_dob", "email", "phone",
              "address_line1", "address_line2", "town", "postcode",
              "uk_resident", "kept_at_address", "used_for_trade"]
    return _apply(quote, data, fields)


def update_cover_step(quote: Quote, data: dict) -> Quote:
    """Persist cover choices then (re)price the quote."""
    _apply(quote, data, ["cover_level", "voluntary_copay", "start_date"], save=False)
    return price_quote(quote)


# Price-first flow ----------------------------------------------------------
QUICK_FIELDS = [
    "animal", "gender", "breed", "pet_age_band",
    "neutered", "cover_level", "voluntary_copay", "start_date",
    "postcode", "owner_age_band",
    "is_owner", "uk_resident", "kept_at_address", "used_for_trade", "aggressive",
]
BUY_FIELDS = [
    "pet_name", "vaccinations_uptodate", "pre_existing", "email", "phone",
]


def update_quick_quote_step(quote: Quote, data: dict) -> Quote:
    """Persist the single price-first step (priced fields + defaulted gates) then price."""
    _apply(quote, data, QUICK_FIELDS, save=False)
    return price_quote(quote)


def update_buy_step(quote: Quote, data: dict) -> Quote:
    """Persist buy-stage identity/address details (payment is a later phase)."""
    _apply(quote, data, BUY_FIELDS)
    metric, _ = JourneyMetric.objects.get_or_create(quote=quote)
    if metric.bought_at is None:
        metric.bought_at = timezone.now()
        metric.save(update_fields=["bought_at"])
    return quote


# Friction telemetry --------------------------------------------------------
def record_telemetry(quote: Quote, stage: str, clicks: int = 0,
                     fields: int = 0, keystrokes: int = 0) -> JourneyMetric:
    """Record a stage's interaction counts (overwrites that stage; totals derived)."""
    metric, _ = JourneyMetric.objects.get_or_create(quote=quote)
    stages = dict(metric.per_stage or {})
    stages[stage] = {"clicks": int(clicks), "fields": int(fields),
                     "keystrokes": int(keystrokes)}
    metric.per_stage = stages
    _recompute_metric(metric)
    metric.save()
    return metric


def _recompute_metric(metric: JourneyMetric) -> None:
    c = f = k = 0
    for s in metric.per_stage.values():
        c += s.get("clicks", 0)
        f += s.get("fields", 0)
        k += s.get("keystrokes", 0)
    metric.clicks, metric.fields_completed, metric.keystrokes = c, f, k
    metric.friction_score = compute_score(c, f, k)


def _apply(quote: Quote, data: dict, fields: list[str], save: bool = True) -> Quote:
    for f in fields:
        if f in data:
            setattr(quote, f, data[f])
    if save:
        quote.save()
    return quote


def build_rating_input(quote: Quote) -> RatingInput:
    return RatingInput(
        animal=quote.animal,
        cover_level=quote.cover_level.code,
        gender=quote.gender_label,
        pet_age_months=quote.pet_age_months(),
        breed=quote.breed,
        purchase_price=None,  # pet value no longer rated (factor = 1)
        neutered=bool(quote.neutered),
        # microchip no longer asked; assume chipped (factor 1 — only cats differ,
        # and we don't grant an unearned non-chipped discount).
        microchipped=quote.microchipped if quote.microchipped is not None else True,
        aggressive=bool(quote.aggressive),
        is_owner=bool(quote.is_owner),
        postcode_area=extract_postcode_area(quote.postcode),
        uk_resident=bool(quote.uk_resident),
        kept_at_address=bool(quote.kept_at_address),
        trade_business=bool(quote.used_for_trade),
        policyholder_age_years=quote.policyholder_age_years(),
        voluntary_copay=quote.voluntary_copay or Decimal("0"),
        multipet=False,
    )


def price_quote(quote: Quote) -> Quote:
    """Price the quote against the active rate set and persist the result."""
    rate_set = RateSet.get_active()
    if rate_set is None:
        raise RuntimeError("No active RateSet — import a rate card first.")

    result = price(build_rating_input(quote), rate_set)

    quote.rate_set = rate_set
    quote.compulsory_excess = result.compulsory_excess
    quote.breakdown = _serialize_steps(result.steps)
    quote.priced_at = timezone.now()

    if result.declined:
        quote.declined = True
        quote.decline_reasons = result.decline_reasons
        quote.status = Quote.DECLINED
        quote.net_premium = quote.ipt_amount = None
        quote.annual_premium = quote.monthly_premium = None
        quote.min_applied = False
        quote.expires_at = None
    else:
        quote.declined = False
        quote.decline_reasons = []
        quote.net_premium = result.net_premium
        quote.ipt_amount = result.ipt_amount
        quote.annual_premium = result.annual_premium
        quote.monthly_premium = result.monthly_premium
        quote.min_applied = result.min_applied
        quote.status = Quote.QUOTED
        quote.expires_at = timezone.now() + timedelta(days=settings.QUOTE_VALIDITY_DAYS)

    quote.save()

    metric, _ = JourneyMetric.objects.get_or_create(quote=quote)
    if metric.priced_at is None:
        metric.priced_at = timezone.now()
        metric.save(update_fields=["priced_at"])
    return quote


def _serialize_steps(steps) -> list[dict]:
    out = []
    for s in steps:
        out.append({
            "factor": s.factor,
            "label": s.label,
            "lookup": s.lookup,
            "relativity": str(s.relativity) if s.relativity is not None else None,
            "running_total": (f"{s.running_total:.2f}" if s.running_total is not None else None),
            "declined": s.declined,
        })
    return out
