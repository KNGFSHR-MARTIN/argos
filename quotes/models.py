from datetime import date
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.crypto import get_random_string

from products import constants as pc
from products.models import CoverLevel


def _generate_reference():
    # Unambiguous alphabet (no 0/O/1/I) — easy to read out over the phone.
    return "PET-" + get_random_string(8, "ABCDEFGHJKLMNPQRSTUVWXYZ23456789")


def months_between(start: date, end: date) -> int:
    """Whole months from ``start`` to ``end`` (e.g. an age in months)."""
    months = (end.year - start.year) * 12 + (end.month - start.month)
    if end.day < start.day:
        months -= 1
    return max(months, 0)


class Quote(models.Model):
    DRAFT, QUOTED, DECLINED, EXPIRED = "draft", "quoted", "declined", "expired"
    STATUS_CHOICES = [
        (DRAFT, "Draft"), (QUOTED, "Quoted"),
        (DECLINED, "Declined"), (EXPIRED, "Expired"),
    ]
    GENDER_CHOICES = [("female", "Female"), ("male", "Male")]
    COPAY_CHOICES = [(Decimal("0"), "No co-payment (0%)"),
                     (Decimal("0.20"), "20% co-payment")]
    PRICE_FIRST, CURRENT = "price_first", "current"
    FLOW_CHOICES = [(PRICE_FIRST, "Price-first"), (CURRENT, "Current (3-step)")]
    PAY_NONE, PAY_PENDING, PAY_ACTIVE, PAY_FAILED = "none", "pending", "active", "failed"
    PAYMENT_STATUS_CHOICES = [
        (PAY_NONE, "Not started"), (PAY_PENDING, "Pending"),
        (PAY_ACTIVE, "Active"), (PAY_FAILED, "Failed"),
    ]

    reference = models.CharField(max_length=16, unique=True, default=_generate_reference,
                                 editable=False)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=DRAFT)
    flow_variant = models.CharField(max_length=16, choices=FLOW_CHOICES, default=PRICE_FIRST)

    # --- Pet -------------------------------------------------------------
    animal = models.CharField(max_length=8, choices=pc.ANIMAL_CHOICES, blank=True)
    pet_name = models.CharField(max_length=64, blank=True)
    gender = models.CharField(max_length=8, choices=GENDER_CHOICES, blank=True)
    breed = models.CharField(max_length=128, blank=True)
    # Age captured as a chip band (price-first); date_of_birth kept for legacy flow.
    pet_age_band = models.CharField(max_length=8, choices=pc.PET_AGE_CHIP_CHOICES, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    purchase_price = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    neutered = models.BooleanField(null=True, blank=True)
    microchipped = models.BooleanField(null=True, blank=True)
    vaccinations_uptodate = models.BooleanField(null=True, blank=True)  # non-rating
    aggressive = models.BooleanField(null=True, blank=True)
    pre_existing = models.BooleanField(null=True, blank=True)            # non-rating (warning)
    is_owner = models.BooleanField(null=True, blank=True)

    # --- Owner -----------------------------------------------------------
    first_name = models.CharField(max_length=64, blank=True)
    last_name = models.CharField(max_length=64, blank=True)
    owner_dob = models.DateField(null=True, blank=True)  # legacy 3-step flow
    owner_age_band = models.CharField(max_length=12, choices=pc.OWNER_AGE_BAND_CHOICES, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=32, blank=True)
    address_line1 = models.CharField(max_length=128, blank=True)
    address_line2 = models.CharField(max_length=128, blank=True)
    town = models.CharField(max_length=64, blank=True)
    postcode = models.CharField(max_length=10, blank=True)
    uk_resident = models.BooleanField(null=True, blank=True)
    kept_at_address = models.BooleanField(null=True, blank=True)
    used_for_trade = models.BooleanField(null=True, blank=True)

    # --- Cover -----------------------------------------------------------
    cover_level = models.ForeignKey(CoverLevel, null=True, blank=True,
                                    on_delete=models.PROTECT, related_name="quotes")
    voluntary_copay = models.DecimalField(max_digits=3, decimal_places=2,
                                          default=Decimal("0"))
    start_date = models.DateField(null=True, blank=True)

    # --- Pricing result (snapshot) --------------------------------------
    rate_set = models.ForeignKey("rating.RateSet", null=True, blank=True,
                                 on_delete=models.PROTECT, related_name="quotes")
    net_premium = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    ipt_amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    annual_premium = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    monthly_premium = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    compulsory_excess = models.PositiveIntegerField(null=True, blank=True)
    min_applied = models.BooleanField(default=False)
    declined = models.BooleanField(default=False)
    decline_reasons = models.JSONField(default=list, blank=True)
    breakdown = models.JSONField(default=list, blank=True)

    # --- Payment (Stripe subscription) -----------------------------------
    stripe_customer_id = models.CharField(max_length=64, blank=True)
    stripe_subscription_id = models.CharField(max_length=64, blank=True)
    payment_status = models.CharField(max_length=12, choices=PAYMENT_STATUS_CHOICES,
                                      default=PAY_NONE)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    priced_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.reference} ({self.get_status_display()})"

    # -- derived ----------------------------------------------------------
    def pet_age_months(self, as_of: date | None = None) -> int | None:
        if self.pet_age_band:
            return pc.PET_AGE_CHIP_TO_MONTHS.get(self.pet_age_band)
        if self.date_of_birth:  # legacy 3-step flow
            as_of = as_of or self.start_date or timezone.localdate()
            return months_between(self.date_of_birth, as_of)
        return None

    def policyholder_age_years(self, as_of: date | None = None) -> float | None:
        if self.owner_age_band:
            return pc.OWNER_AGE_BAND_TO_YEARS.get(self.owner_age_band)
        if self.owner_dob:  # legacy 3-step flow
            as_of = as_of or self.start_date or timezone.localdate()
            return (as_of - self.owner_dob).days / 365.25
        return None

    @property
    def gender_label(self) -> str:
        return "Female" if self.gender == "female" else "Male"

    @property
    def is_expired(self) -> bool:
        return bool(self.expires_at and timezone.now() > self.expires_at)

    # -- completeness gates ----------------------------------------------
    def pet_complete(self) -> bool:
        return all(v is not None and v != "" for v in [
            self.animal, self.gender, self.breed, self.date_of_birth,
            self.purchase_price, self.neutered, self.microchipped, self.is_owner,
        ])

    def owner_complete(self) -> bool:
        return all(v not in (None, "") for v in [
            self.first_name, self.last_name, self.owner_dob, self.email,
            self.postcode, self.uk_resident, self.kept_at_address, self.used_for_trade,
        ])

    def cover_complete(self) -> bool:
        return self.cover_level_id is not None and self.start_date is not None

    def quick_complete(self) -> bool:
        """Everything the price-first quick step needs to produce a price."""
        return all(v not in (None, "") for v in [
            self.animal, self.gender, self.breed, self.pet_age_band,
            self.neutered, self.postcode, self.owner_age_band, self.cover_level_id,
        ])

    def buy_complete(self) -> bool:
        # Name + address are collected by Stripe at the pay step and written back,
        # so only the email (needed up front for the customer + retrieval) is required.
        return bool(self.email)


class JourneyMetric(models.Model):
    """Per-quote friction telemetry (counts only — no PII / no keystroke content).

    Friction = clicks + fields + keystrokes / 10 (see :mod:`quotes.friction`).
    Totals are derived from ``per_stage`` so re-submitting a step overwrites rather
    than double-counts.
    """

    quote = models.OneToOneField(Quote, on_delete=models.CASCADE, related_name="metric")
    clicks = models.PositiveIntegerField(default=0)
    fields_completed = models.PositiveIntegerField(default=0)
    keystrokes = models.PositiveIntegerField(default=0)
    friction_score = models.FloatField(default=0)
    per_stage = models.JSONField(default=dict, blank=True)

    arrived_at = models.DateTimeField(auto_now_add=True)
    priced_at = models.DateTimeField(null=True, blank=True)
    bought_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.quote.reference} friction={self.friction_score}"
