import json

from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt

from . import payments, services
from .forms import (BuyDetailsForm, CoverForm, OwnerForm, PetForm,
                    QuickQuoteForm, RetrieveForm)
from .models import Quote


def _get_quote_or_404(reference: str) -> Quote:
    quote = services.get_quote(reference)
    if quote is None:
        raise Http404("Quote not found")
    return quote


def home(request):
    return render(request, "quotes/home.html")


def start(request):
    variant = request.GET.get("variant", Quote.PRICE_FIRST)
    if variant not in (Quote.PRICE_FIRST, Quote.CURRENT):
        variant = Quote.PRICE_FIRST
    quote = services.start_quote(flow_variant=variant)
    if variant == Quote.CURRENT:
        return redirect("quotes:pet", reference=quote.reference)
    return redirect("quotes:quick", reference=quote.reference)


def quick_step(request, reference):
    """Price-first: a single step that collects only what's needed to price."""
    quote = _get_quote_or_404(reference)
    if request.method == "POST":
        form = QuickQuoteForm(request.POST, instance=quote)
        if form.is_valid():
            services.update_quick_quote_step(quote, form.cleaned_data)
            if quote.declined:
                return redirect("quotes:declined", reference=quote.reference)
            return redirect("quotes:result", reference=quote.reference)
    else:
        form = QuickQuoteForm(instance=quote)
    return render(request, "quotes/quick.html", {
        "form": form, "quote": quote, "stage": "quick"})


def buy_step(request, reference):
    """Buy stage: identity + address details deferred from the quick step."""
    quote = _get_quote_or_404(reference)
    if not quote.quick_complete() or quote.declined:
        return redirect("quotes:result", reference=quote.reference)
    if request.method == "POST":
        form = BuyDetailsForm(request.POST, instance=quote)
        if form.is_valid():
            services.update_buy_step(quote, form.cleaned_data)
            return redirect("quotes:pay", reference=quote.reference)
    else:
        form = BuyDetailsForm(instance=quote)
    return render(request, "quotes/buy.html", {
        "form": form, "quote": quote, "stage": "buy"})


def pay(request, reference):
    """Render the embedded Payment Element for a monthly subscription."""
    quote = _get_quote_or_404(reference)
    if quote.declined or not quote.quick_complete():
        return redirect("quotes:result", reference=quote.reference)
    if not quote.buy_complete():
        return redirect("quotes:buy", reference=quote.reference)
    if quote.payment_status == Quote.PAY_ACTIVE:
        return render(request, "quotes/bought.html", {"quote": quote})

    ctx = {"quote": quote, "stage": "pay", "configured": payments.is_configured()}
    if payments.is_configured():
        try:
            data = payments.create_subscription(quote)
            ctx.update(
                client_secret=data["client_secret"],
                publishable_key=data["publishable_key"],
                return_url=request.build_absolute_uri(
                    reverse("quotes:pay_complete", args=[quote.reference])))
        except Exception as exc:  # surface Stripe/config errors without 500ing
            ctx["error"] = str(exc)
    return render(request, "quotes/pay.html", ctx)


def pay_complete(request, reference):
    """Return URL after the customer confirms payment; reconcile the status."""
    quote = _get_quote_or_404(reference)
    if payments.is_configured():
        try:
            payments.refresh_status(quote)
        except Exception:
            pass
    if quote.payment_status == Quote.PAY_ACTIVE:
        return render(request, "quotes/bought.html", {"quote": quote})
    return render(request, "quotes/pay.html", {
        "quote": quote, "stage": "pay", "configured": payments.is_configured(),
        "pending": True})


@csrf_exempt
def stripe_webhook(request):
    if request.method != "POST":
        return HttpResponse(status=405)
    if not payments.is_configured():
        return HttpResponse(status=503)
    try:
        payments.handle_webhook(request.body, request.META.get("HTTP_STRIPE_SIGNATURE", ""))
    except Exception:
        return HttpResponse(status=400)
    return HttpResponse(status=200)


@csrf_exempt
def telemetry(request, reference):
    """Accept friction counts (clicks/fields/keystrokes) for a journey stage."""
    if request.method != "POST":
        return HttpResponse(status=405)
    quote = services.get_quote(reference)
    if quote is None:
        return HttpResponse(status=404)
    try:
        payload = json.loads(request.body or "{}")
    except ValueError:
        return HttpResponse(status=400)
    services.record_telemetry(
        quote, stage=str(payload.get("stage", "unknown")),
        clicks=payload.get("clicks", 0), fields=payload.get("fields", 0),
        keystrokes=payload.get("keystrokes", 0))
    return HttpResponse(status=204)


def pet_step(request, reference):
    quote = _get_quote_or_404(reference)
    if request.method == "POST":
        form = PetForm(request.POST, instance=quote)
        if form.is_valid():
            services.update_pet_step(quote, form.cleaned_data)
            return redirect("quotes:owner", reference=quote.reference)
    else:
        form = PetForm(instance=quote)
    return render(request, "quotes/pet.html", {
        "form": form, "quote": quote, "step": 1, "step_name": "About your pet"})


def owner_step(request, reference):
    quote = _get_quote_or_404(reference)
    if not quote.pet_complete():
        return redirect("quotes:pet", reference=quote.reference)
    if request.method == "POST":
        form = OwnerForm(request.POST, instance=quote)
        if form.is_valid():
            services.update_owner_step(quote, form.cleaned_data)
            return redirect("quotes:cover", reference=quote.reference)
    else:
        form = OwnerForm(instance=quote)
    return render(request, "quotes/owner.html", {
        "form": form, "quote": quote, "step": 2, "step_name": "About you"})


def cover_step(request, reference):
    quote = _get_quote_or_404(reference)
    if not quote.owner_complete():
        return redirect("quotes:owner", reference=quote.reference)
    if request.method == "POST":
        form = CoverForm(request.POST, instance=quote)
        if form.is_valid():
            services.update_cover_step(quote, form.cleaned_data)
            if quote.declined:
                return redirect("quotes:declined", reference=quote.reference)
            return redirect("quotes:result", reference=quote.reference)
    else:
        form = CoverForm(instance=quote)
    return render(request, "quotes/cover.html", {
        "form": form, "quote": quote, "step": 3, "step_name": "Your cover"})


def result(request, reference):
    quote = _get_quote_or_404(reference)
    if quote.flow_variant == Quote.PRICE_FIRST:
        if not quote.quick_complete():
            return redirect("quotes:quick", reference=quote.reference)
    elif not quote.cover_complete():
        if not quote.pet_complete():
            return redirect("quotes:pet", reference=quote.reference)
        if not quote.owner_complete():
            return redirect("quotes:owner", reference=quote.reference)
        return redirect("quotes:cover", reference=quote.reference)

    # Price (or refresh an expired/unpriced quote) against the active rate set.
    if quote.status == Quote.DRAFT or quote.is_expired:
        services.price_quote(quote)
    if quote.declined:
        return redirect("quotes:declined", reference=quote.reference)
    return render(request, "quotes/result.html", {"quote": quote, "step": 4})


def declined(request, reference):
    quote = _get_quote_or_404(reference)
    return render(request, "quotes/declined.html", {"quote": quote})


def retrieve(request):
    error = None
    if request.method == "POST":
        form = RetrieveForm(request.POST)
        if form.is_valid():
            quote = services.retrieve_quote(
                form.cleaned_data["reference"], form.cleaned_data["email"])
            if quote:
                return redirect("quotes:result", reference=quote.reference)
            error = "We couldn't find a quote matching that reference and email."
    else:
        form = RetrieveForm()
    return render(request, "quotes/retrieve.html", {"form": form, "error": error})


def breed_options(request):
    """HTMX endpoint: <option>s for the breed dropdown given the chosen animal."""
    animal = request.GET.get("animal", "")
    return render(request, "quotes/_breed_options.html",
                  {"breeds": services.available_breeds(animal)})
