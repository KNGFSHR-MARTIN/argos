"""Print design-time friction (baseline vs target) and live averages."""

from django.core.management.base import BaseCommand
from django.db.models import Avg

from quotes.friction import FLOWS, estimate
from quotes.models import JourneyMetric, Quote


class Command(BaseCommand):
    help = "Report design-time friction (baseline vs target) and live averages."

    def handle(self, *args, **opts):
        self.stdout.write(self.style.MIGRATE_HEADING(
            "Design-time friction  (Clicks + Fields + Keystrokes/10)"))
        for name, flow in FLOWS.items():
            r = estimate(flow)
            p, b = r["to_price"], r["to_buy"]
            self.stdout.write(
                f"  {name:12s} arrive->price {p['score']:>6}  "
                f"(C{p['clicks']} F{p['fields']} K{p['keystrokes']})"
                f"   arrive->buy {b['score']:>6}")
        cur = estimate(FLOWS["current"])["to_price"]["score"]
        new = estimate(FLOWS["price_first"])["to_price"]["score"]
        if cur:
            self.stdout.write(self.style.SUCCESS(
                f"  price-first cuts arrive->price friction {cur} -> {new} "
                f"({(cur - new) / cur * 100:.0f}% lower)"))

        self.stdout.write(self.style.MIGRATE_HEADING("\nLive friction (recorded journeys)"))
        qs = JourneyMetric.objects.all()
        if not qs.exists():
            self.stdout.write("  (no telemetry recorded yet)")
            return
        for variant, label in Quote.FLOW_CHOICES:
            sub = qs.filter(quote__flow_variant=variant)
            n = sub.count()
            if not n:
                continue
            a = sub.aggregate(s=Avg("friction_score"), c=Avg("clicks"),
                              f=Avg("fields_completed"), k=Avg("keystrokes"))
            self.stdout.write(
                f"  {label:18s} n={n:<4} avg score {a['s']:.1f}  "
                f"(C{a['c']:.1f} F{a['f']:.1f} K{a['k']:.1f})")
        overall = qs.aggregate(s=Avg("friction_score"))["s"]
        self.stdout.write(f"  overall avg score {overall:.1f} across {qs.count()} journeys")
