"""The pricing engine.

A pure, multiplicative relativity model that mirrors the rating guide workbook:
a base rate (by animal + cover level) multiplied by a fixed, ordered chain of
factor relativities, then floored at the minimum premium and grossed up for IPT.

The engine is deliberately free of Django request/response objects — it takes a
:class:`RatingInput` and a :class:`~rating.models.RateSet` and returns a
:class:`RatingResult`. The HTMX views and any future DRF/React layer call the
same ``price()`` function.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP


class RateLookupError(Exception):
    """Raised when a required relativity is missing from the rate set."""


def extract_postcode_area(postcode: str) -> str:
    """Return the UK postcode *area* (leading letters) e.g. 'ML5 9AB' -> 'ML'."""
    cleaned = (postcode or "").strip().upper()
    match = re.match(r"^([A-Z]{1,2})", cleaned)
    return match.group(1) if match else ""


@dataclass
class RatingInput:
    animal: str               # 'dog' | 'cat'
    cover_level: str          # CoverLevel.code
    gender: str               # 'Female' | 'Male'
    pet_age_months: int
    breed: str
    purchase_price: Decimal | None   # None = price not rated (factor 1)
    neutered: bool
    microchipped: bool
    aggressive: bool
    is_owner: bool
    postcode_area: str
    uk_resident: bool
    kept_at_address: bool
    trade_business: bool
    policyholder_age_years: float
    voluntary_copay: Decimal   # Decimal('0') or Decimal('0.2')
    multipet: bool


@dataclass
class StepResult:
    factor: str
    label: str
    lookup: str
    relativity: Decimal | None
    running_total: Decimal | None
    declined: bool = False


@dataclass
class RatingResult:
    declined: bool
    decline_reasons: list[str]
    steps: list[StepResult]
    net_premium: Decimal | None
    min_applied: bool
    ipt_rate: Decimal
    ipt_amount: Decimal | None
    annual_premium: Decimal | None
    monthly_premium: Decimal | None
    compulsory_excess: int | None
    rate_set_version: str


def _yn(value: bool) -> str:
    return "Yes" if value else "No"


def _q2(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------------------
# Factor chain. Each step yields (factor, human label, lookup string, kind).
#   kind 'exact' -> match RateFactor.key == lookup
#   kind 'band'  -> match band_min <= number <= band_max, optionally keyed
# Order matters and mirrors the Premium Calculator tab.
# ---------------------------------------------------------------------------


def _build_steps(inp: RatingInput):
    """Return the ordered list of (factor, label, kind, key, number).

    The purchase-price factor is only applied when a price is supplied; passing
    ``purchase_price=None`` skips it (relativity 1) — used since the journey no
    longer collects pet value.
    """
    steps = [
        ("gender_age", "Gender & age band", "band", inp.gender, inp.pet_age_months),
        ("age_months", "Pet age (months)", "band", None, inp.pet_age_months),
        ("breed", "Breed", "exact", inp.breed, None),
    ]
    if inp.purchase_price is not None:
        steps.append(("pet_price", "Purchase price", "band", None, float(inp.purchase_price)))
    steps += [
        ("neutered", "Neutered / spayed", "exact", f"{inp.gender} {_yn(inp.neutered)}", None),
        ("chipped", "Microchipped", "exact", _yn(inp.microchipped), None),
        ("aggressive", "Aggressive tendencies", "exact", _yn(inp.aggressive), None),
        ("is_owner", "Is the animal your pet", "exact", _yn(inp.is_owner), None),
        ("postcode", "Postcode area", "exact", inp.postcode_area, None),
        ("uk_resident", "UK resident", "exact", _yn(inp.uk_resident), None),
        ("kept_at_address", "Kept at address", "exact", _yn(inp.kept_at_address), None),
        ("trade_business", "Trade or business use", "exact", _yn(inp.trade_business), None),
        ("policyholder_age", "Policyholder age", "band", None, float(inp.policyholder_age_years)),
        ("vol_excess", "Voluntary excess (co-pay)", "exact", _copay_key(inp.voluntary_copay), None),
        ("multipet", "Multipet policy", "exact", _yn(inp.multipet), None),
    ]
    return steps


def _copay_key(copay: Decimal) -> str:
    return "0" if copay == 0 else str(copay.normalize())


def _load_lookups(rate_set, animal: str, cover_level: str):
    """Preload every RateFactor relevant to this animal + cover into memory."""
    from .models import RateFactor

    rows = RateFactor.objects.filter(
        rate_set=rate_set, animal=animal, cover_level__in=[cover_level, "all"]
    )
    exact: dict[tuple[str, str], RateFactor] = {}
    banded: dict[str, list] = {}
    for r in rows:
        if r.band_min is not None:
            banded.setdefault(r.factor, []).append(r)
        else:
            exact[(r.factor, r.key)] = r
    return exact, banded


def _resolve_band(banded, factor, number, key=None):
    for r in banded.get(factor, []):
        if key is not None and r.key != key:
            continue
        lo = r.band_min
        hi = r.band_max
        if number >= lo and (hi is None or number <= hi):
            return r
    return None


def price(inp: RatingInput, rate_set) -> RatingResult:
    """Price ``inp`` against ``rate_set`` and return a full breakdown."""
    exact, banded = _load_lookups(rate_set, inp.animal, inp.cover_level)
    steps: list[StepResult] = []
    decline_reasons: list[str] = []

    # Base rate -------------------------------------------------------------
    base_row = exact.get(("base_rate", "base"))
    if base_row is None or base_row.value is None:
        raise RateLookupError(
            f"No base rate for animal={inp.animal} cover={inp.cover_level} in {rate_set.version}"
        )
    running = base_row.value
    steps.append(StepResult("base_rate", "Base rate", inp.cover_level, None, running))

    # Factor chain ----------------------------------------------------------
    for factor, label, kind, key, number in _build_steps(inp):
        if kind == "exact":
            row = exact.get((factor, key))
        else:
            row = _resolve_band(banded, factor, number, key=key)

        if row is None:
            raise RateLookupError(
                f"Missing relativity: factor={factor} key={key!r} number={number!r} "
                f"animal={inp.animal} cover={inp.cover_level}"
            )

        if row.is_decline:
            decline_reasons.append(label)
            steps.append(StepResult(factor, label, str(key), None, None, declined=True))
            continue

        running = running * row.value
        steps.append(StepResult(factor, label, str(key if key is not None else number),
                                row.value, running))

    ipt_rate = rate_set.ipt_rate
    compulsory = _compulsory_excess(banded, inp.pet_age_months)

    if decline_reasons:
        return RatingResult(
            declined=True, decline_reasons=decline_reasons, steps=steps,
            net_premium=None, min_applied=False, ipt_rate=ipt_rate,
            ipt_amount=None, annual_premium=None, monthly_premium=None,
            compulsory_excess=compulsory, rate_set_version=rate_set.version,
        )

    # Minimum premium floor (on net, before IPT) ----------------------------
    net = running
    min_applied = False
    if net < rate_set.min_premium_net:
        net = rate_set.min_premium_net
        min_applied = True

    annual_raw = net * (Decimal("1") + ipt_rate)
    ipt_amount = net * ipt_rate
    annual = _q2(annual_raw)
    monthly = _q2(annual_raw / Decimal("12"))

    return RatingResult(
        declined=False, decline_reasons=[], steps=steps,
        net_premium=net, min_applied=min_applied, ipt_rate=ipt_rate,
        ipt_amount=_q2(ipt_amount), annual_premium=annual, monthly_premium=monthly,
        compulsory_excess=compulsory, rate_set_version=rate_set.version,
    )


def _compulsory_excess(banded, age_months: int) -> int | None:
    row = _resolve_band(banded, "compulsory_excess", age_months)
    return int(row.value) if row and row.value is not None else None
