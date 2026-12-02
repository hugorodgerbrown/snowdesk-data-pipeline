"""
apps/regions/admin.py — Django admin registrations for the regions app.

Covers the geographic hierarchy (MajorRegion, SubRegion, MicroRegion),
Resort, Pass and RegionAlias. Bulletin-related admins live in
``apps/bulletins/admin.py``.
"""

import logging
from typing import Any

from django import forms
from django.contrib import admin
from django.core.exceptions import ValidationError
from django.http import HttpRequest

from apps.core.admin_urls import site_link
from apps.locations.admin import ResortLocationInline
from apps.regions.services.resort_edit import validate_canton
from apps.regions.services.resort_pin import set_resort_pin

from .models import (
    MajorRegion,
    MicroRegion,
    Pass,
    RegionAlias,
    Resort,
    SubRegion,
)

logger = logging.getLogger(__name__)


@admin.register(MajorRegion)
class MajorRegionAdmin(admin.ModelAdmin):
    """Admin view for MajorRegion (L1)."""

    list_display = [
        "prefix",
        "name_native",
        "name_en",
        "country",
        "display_on_map",
        "updated_at",
    ]
    list_filter = ["country", "display_on_map"]
    search_fields = ["prefix", "name_native", "name_en"]
    ordering = ["prefix"]
    readonly_fields = [
        "id",
        "uuid",
        "centre",
        "bbox",
        "boundary",
        "created_at",
        "updated_at",
    ]


@admin.register(SubRegion)
class SubRegionAdmin(admin.ModelAdmin):
    """Admin view for SubRegion (L2)."""

    list_display = ["prefix", "name_native", "name_en", "major", "updated_at"]
    list_filter = ["major"]
    search_fields = ["prefix", "name_native", "name_en"]
    ordering = ["prefix"]
    readonly_fields = [
        "id",
        "uuid",
        "centre",
        "bbox",
        "boundary",
        "created_at",
        "updated_at",
    ]


@admin.register(MicroRegion)
class MicroRegionAdmin(admin.ModelAdmin):
    """Admin view for MicroRegion (L4 EAWS micro-region)."""

    list_display = ["region_id", "name", "subregion", "slug", "updated_at"]
    list_filter = ["subregion__major", "subregion"]
    search_fields = ["region_id", "name"]
    ordering = ["region_id"]
    readonly_fields = [
        "id",
        "slug",
        "centre",
        "boundary",
        "basemap_download",
        "created_at",
        "updated_at",
    ]

    def view_on_site(self, obj: MicroRegion) -> str | None:
        """Return the region's bulletin page, for the admin's View on site.

        SNOW-1612: the stock link reverses ``get_absolute_url`` into a bare
        path, which on ``ADMIN_HOST`` would resolve against the admin's own
        URL conf, so this one is on ``SITE_BASE_URL``.

        Args:
            obj: The region being edited.

        Returns:
            The absolute URL, or None for a region with no name, whose URL
            would have no slug.

        """
        if not obj.name_slug:
            return None
        return site_link(obj.get_absolute_url())


@admin.register(RegionAlias)
class RegionAliasAdmin(admin.ModelAdmin):
    """Admin view for RegionAlias."""

    list_display = ["alias_text", "region", "updated_at"]
    list_filter = ["region__subregion__major"]
    search_fields = ["alias_text", "region__region_id", "region__name"]
    ordering = ["alias_text"]
    readonly_fields = ["id", "uuid", "created_at", "updated_at"]


@admin.register(Pass)
class PassAdmin(admin.ModelAdmin):
    """Admin view for Pass (SNOW-1083).

    A pass's resorts are edited from the resort side (``ResortAdmin``'s
    ``passes`` field) or the sheet's ``passes`` column, so this page only
    names the pass. Keep ``slug`` stable: the sheet keys on it.
    """

    list_display = ["name", "slug", "website", "updated_at"]
    search_fields = ["name", "slug"]
    prepopulated_fields = {"slug": ("name",)}
    ordering = ["name"]
    readonly_fields = ["id", "uuid", "created_at", "updated_at"]


class ResortAdminForm(forms.ModelForm):
    """Resort change form that refuses half a coordinate pair (SNOW-1144).

    ``set_resort_pin`` needs both halves or neither — a latitude alone is
    not a place — so the form says so on the field rather than the save
    raising. It also applies ``validate_canton`` (SNOW-1509): a Swiss
    resort needs a canton and any other resort must leave it blank, the
    error shown on the ``canton`` field.
    """

    class Meta:
        """Form metadata."""

        model = Resort
        fields = "__all__"

    def clean(self) -> dict[str, Any]:
        """Reject half a coordinate pair, or a canton wrong for the country."""
        cleaned = super().clean() or {}
        region = cleaned.get("region")
        # A canton that failed its own field check is already reported.
        if region is not None and "canton" in cleaned:
            try:
                validate_canton(region, cleaned["canton"] or "")
            except ValidationError as exc:
                self.add_error("canton", exc)
        if (cleaned.get("latitude") is None) != (cleaned.get("longitude") is None):
            raise forms.ValidationError(
                "Set both latitude and longitude, or clear both."
            )
        return cleaned


class RetiredListFilter(admin.SimpleListFilter):
    """Filter resorts by retirement (SNOW-1404); unfiltered shows every row."""

    title = "retired"
    parameter_name = "retired"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        """Return the two states; no choice is "all"."""
        return [("live", "Live"), ("retired", "Retired")]

    def queryset(self, request: HttpRequest, queryset: Any) -> Any:
        """Narrow to live or retired rows when one is chosen."""
        if self.value() == "live":
            return queryset.live()
        if self.value() == "retired":
            return queryset.retired()
        return queryset


@admin.register(Resort)
class ResortAdmin(admin.ModelAdmin):
    """Admin view for Resort.

    Carries ``ResortLocationInline`` so a curator opens Verbier and adds its
    village and its top without leaving the page — the surface SNOW-701's
    data work is done through. The inline is defined in
    ``apps/locations/admin.py``, beside the model it edits.
    """

    form = ResortAdminForm
    inlines = [ResortLocationInline]

    list_display = [
        "name",
        "kind",
        "tier",
        "curated",
        "name_alt",
        "region",
        "canton",
        "num_lifts",
        "latitude",
        "longitude",
        "geocode_source",
        "needs_review",
        "retired_reason",
    ]
    list_filter = [
        RetiredListFilter,
        "kind",
        "tier",
        "curated",
        "passes",
        "canton",
        "geocode_source",
        "needs_review",
    ]
    search_fields = ["name", "slug", "name_alt", "region__region_id"]
    filter_horizontal = ["passes"]
    ordering = ["name"]
    readonly_fields = [
        "id",
        "uuid",
        "geocoded_at",
        "location",
        "created_at",
        "updated_at",
    ]
    fieldsets = (
        # ``slug`` is shown and editable, but leave it alone on a rename:
        # it is the resort's indexed URL (SNOW-796). Blank on a new row
        # and ``Resort.save()`` mints it from the name.
        (None, {"fields": ("name", "slug", "name_alt", "region", "canton", "notes")}),
        (
            "Resort details",
            {
                "fields": (
                    "curated",
                    "tier",
                    "passes",
                    "operator_name",
                    "website",
                    "why_it_matters",
                    "num_lifts",
                    "num_runs",
                    "total_piste_km",
                    "base_elevation_m",
                    "top_elevation_m",
                    "typical_season_open",
                    "typical_season_close",
                ),
                "description": (
                    "Manually-curated descriptive fields — not sourced from "
                    "any bulletin feed. Edit here directly."
                ),
            },
        ),
        (
            "Geocoding",
            {
                "fields": (
                    "latitude",
                    "longitude",
                    "location",
                    "geocode_source",
                    "geocode_confidence",
                    "geocoded_at",
                    "needs_review",
                ),
                "description": (
                    "Edit coordinates here as a fallback. The preferred way to "
                    "set lat/lon is the in-map editor at /?edit=resorts, "
                    "which is open to superusers only (SNOW-724 — previously "
                    "the ``edit_map`` waffle flag, seeded superusers=True). "
                    "Saving moves the resort's pin Location with them "
                    "(SNOW-1144)."
                ),
            },
        ),
        (
            "Retirement",
            {
                "fields": ("retired_at", "retired_reason", "retired_note"),
                "description": (
                    "A retired resort is a soft delete (SNOW-1404): off every "
                    "public surface, its page 410 Gone, the row and its "
                    "favourites kept. Set a date and a reason together, or "
                    "clear both to restore."
                ),
            },
        ),
        (
            "Audit",
            {
                "classes": ("collapse",),
                "fields": ("id", "uuid", "created_at", "updated_at"),
            },
        ),
    )

    def view_on_site(self, obj: Resort) -> str | None:
        """Return the resort's page, for the admin's View on site.

        SNOW-1612: the stock link reverses ``get_absolute_url`` into a bare
        path, which on ``ADMIN_HOST`` would resolve against the admin's own
        URL conf, so this one is on ``SITE_BASE_URL``.

        Args:
            obj: The resort being edited.

        Returns:
            The absolute URL, or None for a resort with no slug, which has no page.

        """
        if not obj.slug:
            return None
        return site_link(obj.get_absolute_url())

    def get_queryset(self, request: HttpRequest) -> Any:
        """Return every resort, retired ones included (SNOW-1404)."""
        queryset = Resort.all_objects.get_queryset()
        ordering = self.get_ordering(request)
        return queryset.order_by(*ordering) if ordering else queryset

    def save_model(
        self, request: HttpRequest, obj: Resort, form: Any, change: bool
    ) -> None:
        """Save the row, then route its coordinate through ``set_resort_pin``.

        The admin edits ``latitude``/``longitude`` directly, so the pin
        ``Location`` is brought into step afterwards by the one writer
        (SNOW-1144) — moved in place, created, or cleared.

        Args:
            request: The admin request.
            obj: The resort being saved.
            form: The bound change form.
            change: Whether this is an edit rather than an add.

        """
        super().save_model(request, obj, form, change)
        set_resort_pin(obj, obj.latitude, obj.longitude)
