from django.db import models

from . import constants


class CoverLevel(models.Model):
    """One of the product's cover tiers (Bronze … Premier Plus).

    Seeded from :data:`products.constants.COVER_LEVELS`. The ``code`` is the
    stable key referenced by rate data and quotes.
    """

    code = models.SlugField(max_length=32, unique=True)
    name = models.CharField(max_length=64)
    cover_type = models.CharField(max_length=32, choices=constants.COVER_TYPE_CHOICES)
    vet_fee_limit = models.PositiveIntegerField(help_text="Annual vet-fee limit in GBP.")
    is_lifetime = models.BooleanField(default=False)
    display_order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["display_order"]

    def __str__(self):
        return f"{self.name} ({self.get_cover_type_display()} £{self.vet_fee_limit:,})"

    @property
    def offered_in_journey(self):
        return self.code in constants.JOURNEY_COVER_LEVEL_CODES
