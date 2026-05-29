from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from products.models import CoverLevel

from . import payments, services
from .models import JourneyMetric, Quote, months_between

RATE_CARD = settings.RATE_CARD_DIR / "SP_Rating_Guide_v50.xlsx"
HAVE_RATE_CARD = RATE_CARD.exists()


class MonthsBetweenTests(TestCase):
    def test_basic(self):
        self.assertEqual(months_between(date(2021, 3, 1), date(2026, 6, 1)), 63)
        self.assertEqual(months_between(date(2026, 1, 15), date(2026, 1, 10)), 0)


@skipUnless(HAVE_RATE_CARD, "rate-card workbook not available locally")
class QuoteJourneyServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("import_rate_card", str(RATE_CARD), rate_version="v50", activate=True)

    def _golden_quote(self, **owner_over):
        q = services.start_quote()
        services.update_pet_step(q, dict(
            animal="dog", pet_name="Rex", gender="female", breed="Yorkshire Terrier",
            date_of_birth=date(2021, 3, 1), purchase_price=Decimal("1500"),
            neutered=False, microchipped=True, vaccinations_uptodate=True,
            aggressive=False, pre_existing=False, is_owner=True,
        ))
        services.update_owner_step(q, dict(
            first_name="Sam", last_name="Lee", owner_dob=date(1981, 6, 1),
            email="sam@example.com", phone="", address_line1="1 High St",
            address_line2="", town="Glasgow", postcode="ML5 9AB",
            uk_resident=True, kept_at_address=True,
            used_for_trade=owner_over.get("used_for_trade", False),
        ))
        services.update_cover_step(q, dict(
            cover_level=CoverLevel.objects.get(code="premier_plus"),
            voluntary_copay=Decimal("0"), start_date=date(2026, 6, 1),
        ))
        return q

    def test_golden_journey_prices_correctly(self):
        q = self._golden_quote()
        self.assertEqual(q.status, Quote.QUOTED)
        self.assertFalse(q.declined)
        # pet value no longer rated (price factor 1) -> £27.49/mo
        self.assertEqual(q.monthly_premium, Decimal("27.49"))
        self.assertEqual(q.annual_premium, Decimal("329.92"))
        self.assertEqual(q.compulsory_excess, 125)
        self.assertIsNotNone(q.expires_at)
        self.assertTrue(q.breakdown)

    def test_trade_use_declines(self):
        q = self._golden_quote(used_for_trade=True)
        self.assertTrue(q.declined)
        self.assertEqual(q.status, Quote.DECLINED)
        self.assertIsNone(q.monthly_premium)

    def test_retrieve_by_reference_and_email(self):
        q = self._golden_quote()
        found = services.retrieve_quote(q.reference, "SAM@example.com")
        self.assertEqual(found, q)
        self.assertIsNone(services.retrieve_quote(q.reference, "nope@example.com"))


@skipUnless(HAVE_RATE_CARD, "rate-card workbook not available locally")
class QuoteViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("import_rate_card", str(RATE_CARD), rate_version="v50", activate=True)

    def test_home_ok(self):
        self.assertEqual(self.client.get(reverse("quotes:home")).status_code, 200)

    def test_start_creates_quote_and_redirects(self):
        resp = self.client.get(reverse("quotes:start"))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Quote.objects.count(), 1)

    def test_breed_options_endpoint(self):
        resp = self.client.get(reverse("quotes:breed_options"), {"animal": "dog"})
        self.assertContains(resp, "Yorkshire Terrier")

    def test_incomplete_pricefirst_quote_redirected_to_quick(self):
        q = services.start_quote()  # defaults to price-first
        resp = self.client.get(reverse("quotes:result", args=[q.reference]))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/quick/", resp.url)

    def test_incomplete_current_quote_redirected_to_pet(self):
        q = services.start_quote(flow_variant=Quote.CURRENT)
        resp = self.client.get(reverse("quotes:result", args=[q.reference]))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/pet/", resp.url)


class FrictionEstimatorTests(TestCase):
    def test_formula(self):
        from quotes.friction import compute_score
        self.assertEqual(compute_score(10, 7, 17), 18.7)  # 10 + 7 + 1.7

    def test_price_first_beats_current(self):
        from quotes.friction import FLOWS, estimate
        cur = estimate(FLOWS["current"])["to_price"]["score"]
        new = estimate(FLOWS["price_first"])["to_price"]["score"]
        self.assertEqual(cur, 61.0)
        self.assertEqual(new, 15.3)
        self.assertLess(new, cur)


class TelemetryTests(TestCase):
    def test_accumulates_and_overwrites_per_stage(self):
        from quotes.models import JourneyMetric
        q = services.start_quote()
        services.record_telemetry(q, "quick", clicks=10, fields=7, keystrokes=17)
        services.record_telemetry(q, "buy", clicks=8, fields=6, keystrokes=29)
        m = JourneyMetric.objects.get(quote=q)
        self.assertEqual((m.clicks, m.fields_completed, m.keystrokes), (18, 13, 46))
        self.assertEqual(m.friction_score, 35.6)  # 18 + 13 + 4.6
        # re-recording a stage overwrites (no double count)
        services.record_telemetry(q, "quick", clicks=5, fields=4, keystrokes=10)
        m.refresh_from_db()
        self.assertEqual((m.clicks, m.fields_completed), (13, 10))

    def test_telemetry_endpoint(self):
        import json
        from quotes.models import JourneyMetric
        q = services.start_quote()
        resp = self.client.post(
            reverse("quotes:telemetry", args=[q.reference]),
            data=json.dumps({"stage": "quick", "clicks": 9, "fields": 7, "keystrokes": 17}),
            content_type="application/json")
        self.assertEqual(resp.status_code, 204)
        self.assertEqual(JourneyMetric.objects.get(quote=q).friction_score, 17.7)


@skipUnless(HAVE_RATE_CARD, "rate-card workbook not available locally")
class PriceFirstJourneyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("import_rate_card", str(RATE_CARD), rate_version="v50", activate=True)

    def _quick_data(self, **over):
        data = dict(
            animal="dog", gender="female", breed="Yorkshire Terrier",
            pet_age_band="5",  # 60 months
            neutered=False,
            cover_level=CoverLevel.objects.get(code="premier_plus"),
            voluntary_copay=Decimal("0"), start_date=date(2026, 6, 1),
            postcode="ML5 9AB", owner_age_band="30to59",
            is_owner=True, uk_resident=True, kept_at_address=True,
            used_for_trade=False, aggressive=False,
        )
        data.update(over)
        return data

    def test_quick_step_prices_golden(self):
        q = services.start_quote()
        services.update_quick_quote_step(q, self._quick_data())
        self.assertEqual(q.status, Quote.QUOTED)
        # Pet value not rated, and age chip '5' = 60 months (lower band than the
        # engine example's 63mo) -> £24.73/mo, £296.71/yr.
        self.assertEqual(q.monthly_premium, Decimal("24.73"))
        self.assertEqual(q.annual_premium, Decimal("296.71"))

    def test_gate_flip_declines(self):
        q = services.start_quote()
        services.update_quick_quote_step(q, self._quick_data(used_for_trade=True))
        self.assertTrue(q.declined)

    def test_buy_step_records_bought(self):
        from quotes.models import JourneyMetric
        q = services.start_quote()
        services.update_quick_quote_step(q, self._quick_data())
        services.update_buy_step(q, dict(
            pet_name="Rex", vaccinations_uptodate=True, pre_existing=False,
            first_name="Sam", last_name="Lee", email="sam@example.com", phone="",
            address_line1="1 High St", address_line2="", town="Glasgow"))
        self.assertTrue(q.buy_complete())
        self.assertIsNotNone(JourneyMetric.objects.get(quote=q).bought_at)

    def test_pay_view_unconfigured_is_graceful(self):
        q = services.start_quote()
        services.update_quick_quote_step(q, self._quick_data())
        services.update_buy_step(q, dict(
            pet_name="Rex", vaccinations_uptodate=True, pre_existing=False,
            first_name="Sam", last_name="Lee", email="sam@example.com", phone="",
            address_line1="1 High St", address_line2="", town="Glasgow"))
        with override_settings(STRIPE_ENABLED=False):
            resp = self.client.get(reverse("quotes:pay", args=[q.reference]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "aren't connected")
        q.refresh_from_db()
        self.assertEqual(q.payment_status, Quote.PAY_NONE)


    def test_quick_form_defaults_prefilled(self):
        from quotes.forms import QuickQuoteForm
        f = QuickQuoteForm()
        self.assertEqual(f.initial.get("voluntary_copay"), "0")  # radio must pre-check
        self.assertTrue(f.initial.get("neutered"))
        self.assertFalse(f.initial.get("used_for_trade"))
        self.assertIn("cover_level", f.initial)

    def test_quick_view_posts_and_prices(self):
        """Browser-realistic POST (defaults pre-selected) reaches the price."""
        q = services.start_quote()
        data = {
            "animal": "dog", "gender": "female", "breed": "Yorkshire Terrier",
            "pet_age_band": "5", "neutered": "False",
            "cover_level": str(CoverLevel.objects.get(code="premier_plus").pk),
            "voluntary_copay": "0", "start_date": "2026-06-01",
            "postcode": "ML5 9AB", "owner_age_band": "30to59",
            "is_owner": "True", "uk_resident": "True", "kept_at_address": "True",
            "used_for_trade": "False", "aggressive": "False",
        }
        resp = self.client.post(reverse("quotes:quick", args=[q.reference]), data)
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/result/", resp.url)
        q.refresh_from_db()
        self.assertEqual(q.monthly_premium, Decimal("24.73"))


class StripePaymentTests(TestCase):
    """Stripe layer tested with the SDK mocked — no network, no keys needed."""

    def test_not_configured_by_default(self):
        with override_settings(STRIPE_ENABLED=False):
            self.assertFalse(payments.is_configured())

    @patch("quotes.payments._product_id", return_value="prod_x")
    @patch("quotes.payments._client")
    @override_settings(STRIPE_PUBLISHABLE_KEY="pk_test_x")
    def test_create_subscription_returns_client_secret(self, mock_client, _prod):
        fake = mock_client.return_value
        fake.Customer.create.return_value = SimpleNamespace(id="cus_1")
        fake.Subscription.create.return_value = SimpleNamespace(
            id="sub_1",
            latest_invoice=SimpleNamespace(
                payment_intent=SimpleNamespace(client_secret="cs_123")))
        q = Quote.objects.create(monthly_premium=Decimal("28.87"),
                                 email="a@b.com", first_name="A", last_name="B")
        data = payments.create_subscription(q)
        self.assertEqual(data["client_secret"], "cs_123")
        q.refresh_from_db()
        self.assertEqual(q.stripe_subscription_id, "sub_1")
        self.assertEqual(q.stripe_customer_id, "cus_1")
        self.assertEqual(q.payment_status, Quote.PAY_PENDING)
        _, kwargs = fake.Subscription.create.call_args
        self.assertEqual(kwargs["items"][0]["price_data"]["unit_amount"], 2887)

    @patch("quotes.payments._client")
    def test_webhook_invoice_paid_activates(self, mock_client):
        fake = mock_client.return_value
        fake.Webhook.construct_event.return_value = {
            "type": "invoice.paid", "data": {"object": {"subscription": "sub_9"}}}
        q = Quote.objects.create(stripe_subscription_id="sub_9",
                                 monthly_premium=Decimal("10"))
        payments.handle_webhook(b"{}", "sig")
        q.refresh_from_db()
        self.assertEqual(q.payment_status, Quote.PAY_ACTIVE)
        self.assertIsNotNone(JourneyMetric.objects.get(quote=q).bought_at)

    @override_settings(STRIPE_ENABLED=True)
    @patch("quotes.payments._client")
    def test_billing_address_synced_on_activation(self, mock_client):
        fake = mock_client.return_value
        fake.Webhook.construct_event.return_value = {
            "type": "invoice.paid", "data": {"object": {"subscription": "sub_a"}}}
        addr = SimpleNamespace(line1="10 Downing St", line2="",
                               city="London", postal_code="SW1A 2AA")
        fake.Subscription.retrieve.return_value = SimpleNamespace(
            default_payment_method=SimpleNamespace(
                billing_details=SimpleNamespace(name="Sam Lee", address=addr)))
        q = Quote.objects.create(stripe_subscription_id="sub_a",
                                 monthly_premium=Decimal("10"))
        payments.handle_webhook(b"{}", "sig")
        q.refresh_from_db()
        self.assertEqual(q.first_name, "Sam")
        self.assertEqual(q.last_name, "Lee")
        self.assertEqual(q.address_line1, "10 Downing St")
        self.assertEqual(q.town, "London")
        self.assertEqual(q.payment_status, Quote.PAY_ACTIVE)
