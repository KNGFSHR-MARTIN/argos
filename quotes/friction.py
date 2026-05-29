"""Friction scoring.

Friction = Clicks + Fields + Keystrokes / 10  (lower is better), counting only
*required interactions* (a best-case user who makes no mistakes):

- Clicks      taps on controls that advance/change state (radio, select, button…).
- Fields      required fields the user actively completes (prefilled-and-left = 0).
- Keystrokes  printable characters typed into text/number/typeahead inputs.

This module is the single source of truth for the formula. It is used two ways:

1. **Design-time estimator** — `estimate(flow_spec)` scores a flow *configuration* so we
   can compare variants on paper (see CURRENT_FLOW vs PRICE_FIRST_FLOW below).
2. **Live scoring** — `compute_score()` turns measured (clicks, fields, keystrokes) from
   real journeys into the same number (see quotes.services).
"""

from __future__ import annotations

from dataclasses import dataclass, field as dc_field

# Clicks attributed to interacting with one control of each type.
CLICKS_BY_TYPE = {
    "radio": 1, "select": 1, "typeahead": 1, "text": 1,
    "number": 1, "date": 2, "confirm": 1,
}
TYPED_TYPES = {"text", "number", "typeahead"}

PRICE = "price"
BUY = "buy"


def compute_score(clicks: float, fields: float, keystrokes: float) -> float:
    """The friction formula. Shared by the estimator and live telemetry."""
    return round(clicks + fields + keystrokes / 10, 1)


@dataclass
class Field:
    key: str
    type: str                 # radio|select|typeahead|text|number|date|confirm
    required: bool = True
    prefilled: bool = False    # accepted default supplied; best-case user leaves it
    chars: int = 0             # expected keystrokes when typed


@dataclass
class Step:
    name: str
    stage: str                 # PRICE | BUY
    fields: list = dc_field(default_factory=list)
    nav_clicks: int = 1        # the continue/submit/landing click


def _tally(steps):
    clicks = fields = keystrokes = 0
    for step in steps:
        clicks += step.nav_clicks
        for f in step.fields:
            if f.prefilled:
                continue  # default accepted -> no interaction in the best case
            if not f.required:
                continue  # optional, not filled in the best case
            clicks += CLICKS_BY_TYPE.get(f.type, 1)
            fields += 1
            if f.type in TYPED_TYPES:
                keystrokes += f.chars
    return clicks, fields, keystrokes


def estimate(flow_spec: list) -> dict:
    """Score a flow, split into arrive→price and arrive→buy (cumulative)."""
    price_steps = [s for s in flow_spec if s.stage == PRICE]
    pc, pf, pk = _tally(price_steps)
    ac, af, ak = _tally(flow_spec)  # all steps = arrive→buy
    return {
        "to_price": {"clicks": pc, "fields": pf, "keystrokes": pk,
                     "score": compute_score(pc, pf, pk)},
        "to_buy": {"clicks": ac, "fields": af, "keystrokes": ak,
                   "score": compute_score(ac, af, ak)},
    }


# ---------------------------------------------------------------------------
# Flow specifications
# ---------------------------------------------------------------------------

CURRENT_FLOW = [
    Step("Landing", PRICE, [], nav_clicks=1),
    Step("Pet", PRICE, [
        Field("animal", "radio"), Field("gender", "radio"),
        Field("breed", "select"), Field("date_of_birth", "date"),
        Field("purchase_price", "number", chars=4),
        Field("neutered", "radio"), Field("microchipped", "radio"),
        Field("vaccinations_uptodate", "radio"), Field("pre_existing", "radio"),
        Field("is_owner", "radio"), Field("aggressive", "radio"),
    ]),
    Step("Owner", PRICE, [
        Field("first_name", "text", chars=5), Field("last_name", "text", chars=6),
        Field("owner_dob", "date"), Field("email", "text", chars=18),
        Field("address_line1", "text", chars=12), Field("town", "text", chars=8),
        Field("postcode", "text", chars=7),
        Field("uk_resident", "radio"), Field("kept_at_address", "radio"),
        Field("used_for_trade", "radio"),
    ]),
    Step("Cover", PRICE, [
        Field("cover_level", "select"), Field("voluntary_copay", "radio"),
        Field("start_date", "date"),
    ]),
]

PRICE_FIRST_FLOW = [
    Step("Landing", PRICE, [], nav_clicks=1),
    Step("Quick quote", PRICE, [
        Field("animal", "radio"),
        Field("breed", "typeahead", chars=6),
        Field("gender", "radio"),
        Field("pet_age_band", "radio"),       # age chips — one tap
        Field("postcode", "text", chars=7),
        Field("owner_age_band", "radio"),      # three buttons — one tap
        # priced fields with accepted defaults — best-case user leaves them
        Field("neutered", "radio", prefilled=True),
        Field("cover_level", "select", prefilled=True),
        Field("voluntary_copay", "radio", prefilled=True),
        Field("start_date", "date", prefilled=True),
        # eligibility gates shown as one defaulted confirmation
        Field("eligibility", "confirm", prefilled=True),
    ]),
    Step("Buy", BUY, [
        Field("pet_name", "text", required=False, chars=4),
        Field("vaccinations_uptodate", "radio"), Field("pre_existing", "radio"),
        Field("email", "text", chars=18),
        # name + address are collected once in Stripe at pay (postcode prefilled),
        # so they aren't typed in our forms.
    ]),
]

FLOWS = {"current": CURRENT_FLOW, "price_first": PRICE_FIRST_FLOW}
