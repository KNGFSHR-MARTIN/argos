from decimal import Decimal

from django.conf import settings
from django.db import models


class RateSet(models.Model):
    """A versioned snapshot of the rating guide (e.g. ``v50``).

    Exactly one RateSet is active at a time; the engine prices against it and
    every quote records which RateSet priced it, so historic quotes remain
    reproducible after a re-rate.
    """

    version = models.CharField(max_length=32, unique=True)
    scheme_name = models.CharField(max_length=128, blank=True)
    effective_date = models.DateField(null=True, blank=True)

    ipt_rate = models.DecimalField(
        max_digits=5, decimal_places=4, default=Decimal("0.12"),
        help_text="Insurance Premium Tax rate applied on top of the net premium.",
    )
    min_premium_net = models.DecimalField(
        max_digits=8, decimal_places=2, default=Decimal("66.96"),
        help_text="Net premium floor (before IPT) for new business.",
    )
    max_monthly_premium = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True,
        help_text="Optional monthly premium cap (renewal context; not enforced for new business).",
    )

    source_file = models.CharField(max_length=255, blank=True)
    imported_at = models.DateTimeField(auto_now_add=True)
    is_active = models.BooleanField(default=False)

    class Meta:
        ordering = ["-imported_at"]

    def __str__(self):
        flag = " (active)" if self.is_active else ""
        return f"RateSet {self.version}{flag}"

    @classmethod
    def get_active(cls):
        return cls.objects.filter(is_active=True).first()

    def activate(self):
        """Make this the sole active RateSet."""
        RateSet.objects.exclude(pk=self.pk).update(is_active=False)
        if not self.is_active:
            self.is_active = True
            self.save(update_fields=["is_active"])


class RateFactor(models.Model):
    """One cell of the rating guide, normalized.

    Every relativity (and the base rate, compulsory excess amounts, etc.) is a
    row here keyed by ``(rate_set, factor, animal, cover_level)`` plus either an
    exact ``key`` or a numeric band (``band_min``/``band_max``). ``value`` is the
    multiplier (or amount, for the base rate / compulsory excess); ``is_decline``
    marks a "Decline" cell.
    """

    rate_set = models.ForeignKey(RateSet, on_delete=models.CASCADE, related_name="factors")
    factor = models.CharField(max_length=32)
    animal = models.CharField(max_length=8)
    cover_level = models.CharField(max_length=32)

    key = models.CharField(
        max_length=128, blank=True,
        help_text="Exact-match lookup key (breed name, postcode area, 'Female No', …).",
    )
    band_min = models.FloatField(
        null=True, blank=True,
        help_text="Inclusive lower bound for banded factors (months / GBP / years).",
    )
    band_max = models.FloatField(
        null=True, blank=True,
        help_text="Inclusive upper bound; null means open-ended (e.g. '241+').",
    )

    value = models.DecimalField(max_digits=18, decimal_places=10, null=True, blank=True)
    is_decline = models.BooleanField(default=False)

    class Meta:
        indexes = [
            models.Index(fields=["rate_set", "factor", "animal", "cover_level", "key"]),
            models.Index(fields=["rate_set", "factor", "animal", "cover_level", "band_min"]),
        ]

    def __str__(self):
        target = self.key or f"[{self.band_min}, {self.band_max}]"
        val = "DECLINE" if self.is_decline else self.value
        return f"{self.factor}/{self.animal}/{self.cover_level} {target} = {val}"
