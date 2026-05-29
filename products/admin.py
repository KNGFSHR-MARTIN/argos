from django.contrib import admin

from .models import CoverLevel


@admin.register(CoverLevel)
class CoverLevelAdmin(admin.ModelAdmin):
    list_display = ("display_order", "name", "code", "cover_type",
                    "vet_fee_limit", "is_lifetime", "is_active")
    list_filter = ("cover_type", "is_lifetime", "is_active")
