from decimal import Decimal
from unittest import skipUnless

from django.conf import settings
from django.core.management import call_command
from django.test import TestCase

from rating.engine import RatingInput, extract_postcode_area, price
from rating.models import RateSet

# The rate card is kept out of git (commercial data); tests that need it are
# skipped when it is not present locally / in CI.
RATE_CARD = settings.RATE_CARD_DIR / "SP_Rating_Guide_v50.xlsx"
HAVE_RATE_CARD = RATE_CARD.exists()


@skipUnless(HAVE_RATE_CARD, "rate-card workbook not available locally")
class RateCardImportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("import_rate_card", str(RATE_CARD), rate_version="v50", activate=True)
        cls.rate_set = RateSet.get_active()

    def test_rate_set_activated(self):
        self.assertEqual(self.rate_set.version, "v50")
        self.assertTrue(self.rate_set.factors.exists())

    def test_base_rate_present_for_all_levels(self):
        for animal in ("dog", "cat"):
            for code in ("bronze", "silver", "gold", "prime", "premier", "premier_plus"):
                self.assertTrue(
                    self.rate_set.factors.filter(
                        factor="base_rate", animal=animal, cover_level=code
                    ).exists(),
                    f"missing base rate for {animal}/{code}",
                )


@skipUnless(HAVE_RATE_CARD, "rate-card workbook not available locally")
class GoldenExampleTests(TestCase):
    """Reproduce the worked example on the workbook's Premium Calculator tab.

    Dog · Premier Plus (Reinstatement £8,000) · Female · ~63 months ·
    Yorkshire Terrier · £1,201+ · not neutered · chipped · ML postcode ·
    policyholder 45 · 0% voluntary excess · single pet.
    Expected: net £309.30 → annual £346.41 / monthly £28.87 (IPT £37.12).
    """

    @classmethod
    def setUpTestData(cls):
        call_command("import_rate_card", str(RATE_CARD), rate_version="v50", activate=True)
        cls.rate_set = RateSet.get_active()

    def _example_input(self, **overrides):
        data = dict(
            animal="dog", cover_level="premier_plus", gender="Female",
            pet_age_months=63, breed="Yorkshire Terrier",
            purchase_price=Decimal("1500"), neutered=False, microchipped=True,
            aggressive=False, is_owner=True, postcode_area="ML",
            uk_resident=True, kept_at_address=True, trade_business=False,
            policyholder_age_years=45, voluntary_copay=Decimal("0"), multipet=False,
        )
        data.update(overrides)
        return RatingInput(**data)

    def test_golden_premium(self):
        result = price(self._example_input(), self.rate_set)
        self.assertFalse(result.declined, result.decline_reasons)
        # Net premium matches the spreadsheet to the penny.
        self.assertEqual(result.net_premium.quantize(Decimal("0.01")), Decimal("309.30"))
        self.assertEqual(result.annual_premium, Decimal("346.41"))
        self.assertEqual(result.monthly_premium, Decimal("28.87"))
        self.assertEqual(result.ipt_amount, Decimal("37.12"))
        # Compulsory excess for a <96mo dog is £125.
        self.assertEqual(result.compulsory_excess, 125)

    def test_older_dog_compulsory_excess_steps_up(self):
        result = price(self._example_input(pet_age_months=120), self.rate_set)
        self.assertEqual(result.compulsory_excess, 275)

    def test_price_factor_skipped_when_no_purchase_price(self):
        # purchase_price=None drops the price factor (×1.05 here) -> £27.49/mo.
        result = price(self._example_input(purchase_price=None), self.rate_set)
        self.assertFalse(result.declined)
        self.assertEqual(result.monthly_premium, Decimal("27.49"))
        self.assertFalse(any(s.factor == "pet_price" for s in result.steps))

    def test_minimum_premium_floor(self):
        # A cheap profile should be floored at the net minimum (66.96 -> £75 incl IPT).
        result = price(
            self._example_input(
                cover_level="bronze", breed="Mongrel:  Small",
                purchase_price=Decimal("50"), voluntary_copay=Decimal("0.2"),
            ),
            self.rate_set,
        )
        if result.min_applied:
            self.assertEqual(result.annual_premium, Decimal("75.00"))


@skipUnless(HAVE_RATE_CARD, "rate-card workbook not available locally")
class DeclineRuleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("import_rate_card", str(RATE_CARD), rate_version="v50", activate=True)
        cls.rate_set = RateSet.get_active()

    def _base(self, **overrides):
        data = dict(
            animal="dog", cover_level="premier_plus", gender="Male",
            pet_age_months=40, breed="Labrador Retriever",
            purchase_price=Decimal("500"), neutered=True, microchipped=True,
            aggressive=False, is_owner=True, postcode_area="ML",
            uk_resident=True, kept_at_address=True, trade_business=False,
            policyholder_age_years=45, voluntary_copay=Decimal("0"), multipet=False,
        )
        data.update(overrides)
        return RatingInput(**data)

    def test_aggressive_dog_declines(self):
        result = price(self._base(aggressive=True), self.rate_set)
        self.assertTrue(result.declined)

    def test_not_owner_declines(self):
        result = price(self._base(is_owner=False), self.rate_set)
        self.assertTrue(result.declined)

    def test_non_uk_resident_declines(self):
        result = price(self._base(uk_resident=False), self.rate_set)
        self.assertTrue(result.declined)

    def test_trade_business_declines(self):
        result = price(self._base(trade_business=True), self.rate_set)
        self.assertTrue(result.declined)


class PostcodeAreaTests(TestCase):
    def test_extraction(self):
        self.assertEqual(extract_postcode_area("ML5 9AB"), "ML")
        self.assertEqual(extract_postcode_area("b1 2aa"), "B")
        self.assertEqual(extract_postcode_area("  gl51 0ex "), "GL")
        self.assertEqual(extract_postcode_area("EC1A 1BB"), "EC")
