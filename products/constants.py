"""Canonical product definitions shared by the importer, seeds and engine.

The six cover levels mirror the columns of the rating guide workbook (in order
Bronze, Silver, Gold, Prime, Premier, Premier Plus for both Dog and Cat). The
``code`` values are the stable keys used as ``RateFactor.cover_level`` and must
never change once rate data has been imported against them.
"""

# Cover type buckets used in the rating guide.
ACCIDENT_ONLY = "accident_only"
TIME_LIMITED = "time_limited"
MAX_BENEFIT = "max_benefit"
REINSTATEMENT = "reinstatement"

COVER_TYPE_CHOICES = [
    (ACCIDENT_ONLY, "Accident Only"),
    (TIME_LIMITED, "Time Limited"),
    (MAX_BENEFIT, "Max Benefit"),
    (REINSTATEMENT, "Reinstatement (Lifetime)"),
]

# Ordered to match the workbook column order. ``column`` is the 0-based offset
# of this cover level within a Dog (or Cat) block, used by the importer.
COVER_LEVELS = [
    {"code": "bronze", "name": "Bronze", "cover_type": ACCIDENT_ONLY, "vet_fee_limit": 2250, "is_lifetime": False, "column": 0},
    {"code": "silver", "name": "Silver", "cover_type": TIME_LIMITED, "vet_fee_limit": 3000, "is_lifetime": False, "column": 1},
    {"code": "gold", "name": "Gold", "cover_type": MAX_BENEFIT, "vet_fee_limit": 4000, "is_lifetime": False, "column": 2},
    {"code": "prime", "name": "Prime", "cover_type": REINSTATEMENT, "vet_fee_limit": 2500, "is_lifetime": True, "column": 3},
    {"code": "premier", "name": "Premier", "cover_type": REINSTATEMENT, "vet_fee_limit": 4000, "is_lifetime": True, "column": 4},
    {"code": "premier_plus", "name": "Premier Plus", "cover_type": REINSTATEMENT, "vet_fee_limit": 8000, "is_lifetime": True, "column": 5},
]

COVER_LEVEL_CODES = [c["code"] for c in COVER_LEVELS]

# Cover levels offered in the quote journey (lifetime tiers only for v1).
JOURNEY_COVER_LEVEL_CODES = ["prime", "premier", "premier_plus"]

# Animals.
DOG = "dog"
CAT = "cat"
ANIMAL_CHOICES = [(DOG, "Dog"), (CAT, "Cat")]

# Voluntary excess is a co-payment percentage (0% or 20%).
VOLUNTARY_COPAY_CHOICES = [
    ("0", "No co-payment (0%)"),
    ("0.2", "20% co-payment (cheaper premium)"),
]

# Policyholder age captured as three buttons. Each maps to a representative age
# (years) used to resolve the rating guide's Policyholder Age relativity.
OWNER_AGE_BAND_CHOICES = [
    ("under30", "Under 30"), ("30to59", "30–59"), ("60plus", "60 or over"),
]
OWNER_AGE_BAND_TO_YEARS = {"under30": 25, "30to59": 45, "60plus": 65}

# Pet age captured as chips (years), first bucket "Under 1" up to "15+".
# Each maps to a representative age in months for rating.
PET_AGE_CHIP_CHOICES = (
    [("u1", "Under 1")]
    + [(str(y), str(y)) for y in range(1, 15)]
    + [("15plus", "15+")]
)
PET_AGE_CHIP_TO_MONTHS = {"u1": 6, "15plus": 180}
PET_AGE_CHIP_TO_MONTHS.update({str(y): y * 12 for y in range(1, 15)})
