from datetime import timedelta
from decimal import Decimal

from django import forms
from django.conf import settings
from django.utils import timezone

from products import constants as pc
from products.models import CoverLevel

from .models import Quote
from .services import available_breeds


class YesNoField(forms.TypedChoiceField):
    """A required boolean rendered as explicit Yes/No radios (no silent default)."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("choices", [("True", "Yes"), ("False", "No")])
        kwargs.setdefault("coerce", lambda v: v == "True")
        kwargs.setdefault("widget", forms.RadioSelect)
        kwargs.setdefault("empty_value", None)
        super().__init__(*args, **kwargs)


class DateInput(forms.DateInput):
    input_type = "date"


class PetForm(forms.ModelForm):
    gender = forms.ChoiceField(choices=Quote.GENDER_CHOICES, widget=forms.RadioSelect)
    neutered = YesNoField(label="Has your pet been neutered or spayed?")
    microchipped = YesNoField(label="Is your pet microchipped?")
    vaccinations_uptodate = YesNoField(label="Are your pet's vaccinations up to date?")
    pre_existing = YesNoField(
        label="Has your pet ever seen a vet for any illness, disease or injury?")
    is_owner = YesNoField(label="Are you the pet's owner?")
    aggressive = YesNoField(
        label="Has your pet ever attacked, bitten or shown aggressive tendencies?",
        required=False)

    class Meta:
        model = Quote
        fields = ["animal", "pet_name", "gender", "breed", "date_of_birth",
                  "purchase_price", "neutered", "microchipped",
                  "vaccinations_uptodate", "aggressive", "pre_existing", "is_owner"]
        widgets = {
            "animal": forms.RadioSelect,
            "date_of_birth": DateInput,
        }
        labels = {
            "pet_name": "Pet's name (optional)",
            "purchase_price": "How much did you pay or donate for your pet? (£)",
            "date_of_birth": "Pet's date of birth",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["animal"].required = True
        self.fields["animal"].choices = pc.ANIMAL_CHOICES  # drop the blank option
        self.fields["breed"].required = True
        # Populate the breed dropdown from the chosen animal (data > instance).
        animal = (self.data.get("animal") or getattr(self.instance, "animal", "") or "")
        breeds = available_breeds(animal)
        choices = [("", "— Select a breed —")] + [(b, b) for b in breeds]
        self.fields["breed"] = forms.ChoiceField(
            choices=choices, required=True,
            widget=forms.Select(attrs={"id": "id_breed"}))

    def clean_date_of_birth(self):
        dob = self.cleaned_data["date_of_birth"]
        today = timezone.localdate()
        if dob > today:
            raise forms.ValidationError("Date of birth can't be in the future.")
        if dob > today - timedelta(weeks=5):
            raise forms.ValidationError("Your pet must be at least 5 weeks old to be insured.")
        return dob

    def clean(self):
        cleaned = super().clean()
        animal, breed = cleaned.get("animal"), cleaned.get("breed")
        if animal and breed and breed not in available_breeds(animal):
            self.add_error("breed", "Please choose a breed for the selected animal.")
        # Aggressive question only applies to dogs; default cats to False.
        if animal == pc.CAT:
            cleaned["aggressive"] = False
        elif cleaned.get("aggressive") is None:
            self.add_error("aggressive", "Please answer this question.")
        return cleaned


class OwnerForm(forms.ModelForm):
    uk_resident = YesNoField(label="Are you a full-time UK resident?")
    kept_at_address = YesNoField(label="Is your pet kept at your home address?")
    used_for_trade = YesNoField(
        label="Is your pet used for breeding, racing, guarding, or any trade or business?")

    class Meta:
        model = Quote
        fields = ["first_name", "last_name", "owner_dob", "email", "phone",
                  "address_line1", "address_line2", "town", "postcode",
                  "uk_resident", "kept_at_address", "used_for_trade"]
        widgets = {"owner_dob": DateInput}
        labels = {
            "owner_dob": "Your date of birth",
            "address_line1": "Address line 1",
            "address_line2": "Address line 2 (optional)",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for f in ["first_name", "last_name", "owner_dob", "email",
                  "address_line1", "town", "postcode"]:
            self.fields[f].required = True
        self.fields["address_line2"].required = False
        self.fields["phone"].required = False

    def clean_owner_dob(self):
        dob = self.cleaned_data["owner_dob"]
        age = (timezone.localdate() - dob).days / 365.25
        if age < 18:
            raise forms.ValidationError("You must be at least 18 to buy a policy.")
        return dob


class CoverForm(forms.ModelForm):
    voluntary_copay = forms.TypedChoiceField(
        choices=pc.VOLUNTARY_COPAY_CHOICES, coerce=Decimal,
        widget=forms.RadioSelect, label="Voluntary excess (co-payment)")

    class Meta:
        model = Quote
        fields = ["cover_level", "voluntary_copay", "start_date"]
        widgets = {"start_date": DateInput}
        labels = {"start_date": "When would you like cover to start?"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["cover_level"].queryset = CoverLevel.objects.filter(
            code__in=pc.JOURNEY_COVER_LEVEL_CODES, is_active=True)
        self.fields["cover_level"].empty_label = None
        self.fields["cover_level"].label = "Choose your cover level"

    def clean_start_date(self):
        start = self.cleaned_data["start_date"]
        today = timezone.localdate()
        max_date = today + timedelta(days=settings.QUOTE_MAX_START_DATE_DAYS)
        if start < today:
            raise forms.ValidationError("Start date can't be in the past.")
        if start > max_date:
            raise forms.ValidationError(
                f"Start date can be at most {settings.QUOTE_MAX_START_DATE_DAYS} days ahead.")
        return start


class QuickQuoteForm(forms.ModelForm):
    """Price-first step: only what's needed to price, with smart defaults.

    Eligibility gates default to the accepted answer so the customer only changes
    exceptions; flipping any to the declining answer still triggers decline at pricing.
    """

    gender = forms.ChoiceField(choices=Quote.GENDER_CHOICES, widget=forms.RadioSelect)
    pet_age_band = forms.ChoiceField(
        choices=pc.PET_AGE_CHIP_CHOICES, widget=forms.RadioSelect, label="Your pet's age")
    neutered = YesNoField(label="Neutered or spayed?")
    voluntary_copay = forms.TypedChoiceField(
        choices=pc.VOLUNTARY_COPAY_CHOICES, coerce=Decimal,
        widget=forms.RadioSelect, label="Voluntary excess (co-payment)")
    # eligibility gates (defaulted)
    is_owner = YesNoField(label="You're the pet's owner")
    uk_resident = YesNoField(label="You're a full-time UK resident")
    kept_at_address = YesNoField(label="Pet is kept at your home address")
    used_for_trade = YesNoField(label="Used for breeding/trade/business")
    aggressive = YesNoField(label="History of aggression", required=False)

    DEFAULTS = {
        "neutered": True,
        "is_owner": True, "uk_resident": True, "kept_at_address": True,
        "used_for_trade": False, "aggressive": False,
    }

    class Meta:
        model = Quote
        fields = ["animal", "gender", "breed", "pet_age_band",
                  "neutered", "cover_level", "voluntary_copay",
                  "start_date", "postcode", "owner_age_band",
                  "is_owner", "uk_resident", "kept_at_address", "used_for_trade",
                  "aggressive"]
        widgets = {
            "animal": forms.RadioSelect,
            "owner_age_band": forms.RadioSelect,
            "start_date": DateInput,
            "breed": forms.TextInput(attrs={"list": "breedlist", "autocomplete": "off",
                                            "placeholder": "Start typing a breed…"}),
        }
        labels = {
            "owner_age_band": "Your age",
            "postcode": "Your postcode",
            "start_date": "Cover start date",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["animal"].required = True
        self.fields["animal"].choices = pc.ANIMAL_CHOICES
        self.fields["pet_age_band"].required = True
        self.fields["owner_age_band"].required = True
        self.fields["owner_age_band"].choices = list(pc.OWNER_AGE_BAND_CHOICES)
        self.fields["cover_level"].queryset = CoverLevel.objects.filter(
            code__in=pc.JOURNEY_COVER_LEVEL_CODES, is_active=True)
        self.fields["cover_level"].empty_label = None
        self.fields["cover_level"].label = "Cover level"
        # apply smart defaults on a fresh (unbound) form
        if not self.is_bound:
            for key, val in self.DEFAULTS.items():
                if getattr(self.instance, key, None) in (None, ""):
                    self.initial[key] = val
            self.initial.setdefault("start_date", timezone.localdate())
            premier = self.fields["cover_level"].queryset.filter(code="premier").first()
            if premier and not getattr(self.instance, "cover_level_id", None):
                self.initial["cover_level"] = premier.pk
            # map the Decimal copay to its exact choice string ('0' / '0.2')
            copay = self.instance.voluntary_copay or Decimal("0")
            self.initial["voluntary_copay"] = "0" if copay == 0 else "0.2"

    def clean_start_date(self):
        start = self.cleaned_data.get("start_date") or timezone.localdate()
        today = timezone.localdate()
        if start < today:
            raise forms.ValidationError("Start date can't be in the past.")
        if start > today + timedelta(days=settings.QUOTE_MAX_START_DATE_DAYS):
            raise forms.ValidationError(
                f"Start date can be at most {settings.QUOTE_MAX_START_DATE_DAYS} days ahead.")
        return start

    def clean(self):
        cleaned = super().clean()
        animal, breed = cleaned.get("animal"), cleaned.get("breed")
        if animal and breed and breed not in available_breeds(animal):
            self.add_error("breed", "Please choose a breed for the selected animal.")
        if animal == pc.CAT:
            cleaned["aggressive"] = False
        return cleaned


class BuyDetailsForm(forms.ModelForm):
    """Buy-stage details deferred from the quick step (identity + address)."""

    vaccinations_uptodate = YesNoField(label="Are your pet's vaccinations up to date?")
    pre_existing = YesNoField(
        label="Has your pet ever seen a vet for any illness, disease or injury?")

    class Meta:
        model = Quote
        # Name + address are collected once by Stripe at the pay step and written
        # back, so they're not asked here (no double entry).
        fields = ["pet_name", "vaccinations_uptodate", "pre_existing",
                  "email", "phone"]
        labels = {"pet_name": "Pet's name (optional)"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].required = True
        self.fields["pet_name"].required = False
        self.fields["phone"].required = False


class RetrieveForm(forms.Form):
    reference = forms.CharField(label="Quote reference", max_length=16)
    email = forms.EmailField(label="Email address")
