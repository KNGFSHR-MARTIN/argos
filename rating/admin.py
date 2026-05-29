from django.contrib import admin

from .models import RateFactor, RateSet


@admin.register(RateSet)
class RateSetAdmin(admin.ModelAdmin):
    list_display = ("version", "scheme_name", "effective_date", "is_active",
                    "ipt_rate", "min_premium_net", "imported_at")
    list_filter = ("is_active",)


@admin.register(RateFactor)
class RateFactorAdmin(admin.ModelAdmin):
    list_display = ("rate_set", "factor", "animal", "cover_level", "key",
                    "band_min", "band_max", "value", "is_decline")
    list_filter = ("rate_set", "factor", "animal", "cover_level", "is_decline")
    search_fields = ("key",)
    list_select_related = ("rate_set",)
