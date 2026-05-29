from django.contrib import admin

from .models import JourneyMetric, Quote


class JourneyMetricInline(admin.StackedInline):
    model = JourneyMetric
    extra = 0
    can_delete = False
    readonly_fields = ("clicks", "fields_completed", "keystrokes", "friction_score",
                       "per_stage", "arrived_at", "priced_at", "bought_at")


@admin.register(Quote)
class QuoteAdmin(admin.ModelAdmin):
    list_display = ("reference", "status", "payment_status", "flow_variant", "animal",
                    "breed", "cover_level", "monthly_premium", "friction", "created_at")
    list_filter = ("status", "payment_status", "flow_variant", "animal", "cover_level", "declined")
    search_fields = ("reference", "email", "last_name", "postcode")
    readonly_fields = ("reference", "created_at", "updated_at", "priced_at",
                       "breakdown", "decline_reasons")
    list_select_related = ("cover_level", "metric")
    inlines = [JourneyMetricInline]

    @admin.display(description="Friction")
    def friction(self, obj):
        m = getattr(obj, "metric", None)
        return m.friction_score if m else "—"


@admin.register(JourneyMetric)
class JourneyMetricAdmin(admin.ModelAdmin):
    list_display = ("quote", "friction_score", "clicks", "fields_completed",
                    "keystrokes", "priced_at", "bought_at")
    list_select_related = ("quote",)
    readonly_fields = ("per_stage",)
