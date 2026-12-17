"""
apps/weather/admin.py — Django admin registration for the weather app.

One registration, ``WeatherAdmin``, and the only thing about it that is not
boilerplate is that **a past row renders read-only**.

The immutability rule lives in ``apps.weather.services.upsert`` and is
backstopped by ``Weather.save()``, which raises. Raising is right for a
shell session or a script — it is a bug being reported — but wrong for a
form: a curator who opens a row from last week and presses Save would get a
500 rather than a page that told them, before they typed anything, that
there was nothing to edit. Making the fields read-only turns the guard into
something the interface says rather than something it does.

Today's and forward rows stay editable, because a live row is legitimately
rewritten four times a day and a manual correction to one is a normal thing
to want. Deletion is off everywhere: a row is the record that we said
something, and removing it is not a correction.

**The hourly series is read-only on every row, and pretty-printed.**
``hourly`` is 24 objects of seven variables; in a ``Textarea`` it renders as
one unbroken line thousands of characters long, which is unreadable and — since
the only way to edit it is to hand-write valid JSON into that line — not
usefully editable either. It is provider output, written by
``services/fetch.py`` and ``services/backfill.py``; correcting it by hand
is not a workflow the surface should offer. So it is shown as indented
JSON instead, on every row rather than only past ones.

``SnowOutlookAdmin`` (SNOW-1575) lists the powder alert's forecast history.
Every field is read-only: a row records what one fetch said, and the alert
compares the last two, so a hand edit would forge a forecast.

``ForecastRecordAdmin`` (SNOW-1640) lists each run's slim forecast. It
refuses add, change and delete: only a fetch writes a record and only
``fetch_weather`` prunes one. A record is a location's or, since SNOW-1641,
a storm-grid point's; the list shows both.

``GridPointAdmin`` (SNOW-1641) lists the storm grid with each point's
country, filterable by it. Read-only: ``generate_storm_grid`` makes the
grid, and a hand-edited point would no longer be the one it chose.

``StormCandidateAdmin`` (SNOW-1642) lists the storms ``detect_storms``
found, filterable by country, pattern and whether two runs have confirmed
them. Read-only: a candidate is what a run found, and the next run
reconciles its own.
"""

import json
import logging
from typing import Any

from django.contrib import admin
from django.http import HttpRequest
from django.utils.html import format_html
from django.utils.safestring import SafeString

from .models import (
    CONFIRMED_RUNS,
    ForecastRecord,
    GridPoint,
    SnowOutlook,
    StormCandidate,
    Weather,
)

logger = logging.getLogger(__name__)

# Columns describing the day itself, in the order the API returns them.
_DAILY_FIELDS = [
    "weather_code",
    "sunrise",
    "sunset",
    "temperature_2m_max",
    "temperature_2m_min",
    "apparent_temperature_max",
    "apparent_temperature_min",
    "precipitation_sum",
    "snowfall_sum",
    "precipitation_probability_max",
    "precipitation_hours",
    "wind_speed_10m_max",
    "wind_gusts_10m_max",
    "wind_direction_10m_dominant",
    "uv_index_max",
    "daylight_duration",
    "sunshine_duration",
    "freezing_level_height",
]

# Never editable, on any row: identity, the two audit timestamps, the
# lead time, and the hourly series (see the module docstring — they are rendered by the
# display methods below rather than by a Textarea).
_ALWAYS_READONLY = [
    "id",
    "uuid",
    "created_at",
    "updated_at",
    "hourly_json",
    "lead_days",
]

# Bounded height with its own scrollbar: a day's ``hourly`` runs to
# hundreds of lines, and letting it push the Metadata fieldset off the
# bottom of the page would trade one readability problem for another.
_JSON_STYLE = (
    "max-height:24rem;overflow:auto;white-space:pre;"
    "font-family:ui-monospace,SFMono-Regular,Menlo,monospace;"
    "font-size:0.75rem;line-height:1.5;margin:0;"
)


@admin.register(Weather)
class WeatherAdmin(admin.ModelAdmin):
    """Admin view for Weather. Past rows are read-only; see the module docstring."""

    list_display = [
        "location",
        "observed_on",
        "forecast_on",
        "lead_days",
        "weather_code",
        "temperature_2m_max",
        "temperature_2m_min",
        "snowfall_sum",
        "fetched_at",
    ]
    list_filter = ["observed_on"]
    date_hierarchy = "observed_on"
    search_fields = ["location__name"]
    autocomplete_fields = ["location"]
    list_select_related = ["location"]
    ordering = ["-observed_on"]

    fieldsets = (
        (
            None,
            {
                "fields": (
                    "location",
                    "observed_on",
                    "forecast_on",
                    "lead_days",
                    "fetched_at",
                )
            },
        ),
        ("Conditions", {"fields": tuple(_DAILY_FIELDS)}),
        (
            "Series",
            {
                "fields": ("hourly_json",),
                "description": (
                    "Provider output, shown as formatted JSON. Not editable "
                    "here on any row — see apps/weather/services/fetch.py and "
                    "services/backfill.py, which write them."
                ),
            },
        ),
        (
            "Metadata",
            {"fields": ("id", "uuid", "created_at", "updated_at")},
        ),
    )

    def get_readonly_fields(
        self, request: HttpRequest, obj: Weather | None = None
    ) -> list[str]:
        """Return every editable field as read-only when the row's day has passed.

        Args:
            request: The admin request.
            obj: The row being viewed, or None on the add form.

        Returns:
            The read-only field names for this row.

        """
        if obj is not None and obj.is_immutable:
            return _ALWAYS_READONLY + [
                "location",
                "observed_on",
                "fetched_at",
                *_DAILY_FIELDS,
            ]
        return list(_ALWAYS_READONLY)

    @admin.display(description="Hourly")
    def hourly_json(self, obj: Weather) -> SafeString | str:
        """Render this day's hourly series as indented JSON.

        Args:
            obj: The row being viewed.

        Returns:
            A scrollable ``<pre>`` block, or an em dash when the column is
            null — which is what a response carrying no hourly block leaves.

        """
        return self._as_json(obj.hourly)

    @admin.display(description="Lead time (days)")
    def lead_days(self, obj: Weather) -> int:
        """Return ``observed_on - forecast_on`` in days (SNOW-1337).

        Args:
            obj: The row being viewed.

        Returns:
            The lead time: zero on the day itself and on every past row.

        """
        return obj.lead_days

    @staticmethod
    def _as_json(value: Any) -> SafeString | str:
        """Return ``value`` as an indented, scrollable ``<pre>`` block.

        ``format_html`` escapes the payload, so provider strings cannot
        reach the page as markup.

        Args:
            value: The decoded JSON column, or None.

        Returns:
            The rendered block, or an em dash for a null or empty column.

        """
        if not value:
            return "—"
        return format_html(
            '<pre style="{}">{}</pre>',
            _JSON_STYLE,
            json.dumps(value, indent=2, sort_keys=False),
        )

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """Refuse deletion — a row is the record that we said something.

        Args:
            request: The admin request.
            obj: The row, or None for the changelist's bulk action.

        Returns:
            Always False.

        """
        return False


@admin.register(SnowOutlook)
class SnowOutlookAdmin(admin.ModelAdmin):
    """Admin view for SnowOutlook, one fetch's next 48 hours of snow (SNOW-1575)."""

    list_display = ["location", "fetched_at", "total_48h_cm", "onset_at"]
    list_select_related = ["location"]
    list_filter = ["fetched_at"]
    search_fields = ["location__name", "location__short_id"]
    raw_id_fields = ["location"]
    readonly_fields = [
        "uuid",
        "created_at",
        "updated_at",
        "location",
        "fetched_at",
        "total_48h_cm",
        "onset_at",
    ]
    ordering = ["-fetched_at"]

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Refuse a hand-made outlook: only a fetch writes one."""
        return False


@admin.register(ForecastRecord)
class ForecastRecordAdmin(admin.ModelAdmin):
    """Admin view for ForecastRecord, one run's slim forecast for one day (SNOW-1640).

    Read-only: only a fetch or the forecast history backfill writes a
    record, and only ``fetch_weather`` prunes one. ``source`` tells the
    two apart (SNOW-1646).
    """

    list_display = [
        "location",
        "grid_point",
        "observed_on",
        "lead_days",
        "forecast_on",
        "source",
        "snowfall_cm",
        "rain_mm",
        "freezing_level_min_m",
        "freezing_level_max_m",
        "temperature_max_c",
    ]
    list_select_related = ["location", "grid_point"]
    list_filter = ["source", "observed_on", "lead_days", "grid_point__country"]
    search_fields = ["location__name", "location__short_id"]
    raw_id_fields = ["location", "grid_point"]
    ordering = ["-observed_on", "lead_days"]

    def get_readonly_fields(self, request: HttpRequest, obj: Any = None) -> list[str]:
        """Return every field: a record is never edited by hand."""
        return [field.name for field in self.model._meta.fields]

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Refuse a hand-made record: only a fetch writes one."""
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """Refuse an edit: a record is what the forecast said, as it said it."""
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """Refuse a delete: only fetch_weather prunes records."""
        return False


@admin.register(GridPoint)
class GridPointAdmin(admin.ModelAdmin):
    """Admin view for GridPoint, one point of the storm grid (SNOW-1641).

    Read-only: ``generate_storm_grid`` chooses every point.
    """

    list_display = ["__str__", "latitude", "longitude", "elevation_m", "country"]
    list_filter = ["country"]
    search_fields = ["uuid"]
    ordering = ["-latitude", "longitude"]

    def get_readonly_fields(self, request: HttpRequest, obj: Any = None) -> list[str]:
        """Return every field: a point is never edited by hand."""
        return [field.name for field in self.model._meta.fields]

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Refuse a hand-made point: only generate_storm_grid makes one."""
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """Refuse an edit: a point is the one the grid chose."""
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """Refuse a delete: fetch_storm_grid fetches only the points that exist."""
        return False


class ConfirmedFilter(admin.SimpleListFilter):
    """Filter storm candidates by whether two runs in a row have found them."""

    title = "confirmed"
    parameter_name = "confirmed"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        """Return the two choices."""
        return [("yes", "Yes"), ("no", "No")]

    def queryset(self, request: HttpRequest, queryset: Any) -> Any:
        """Return the confirmed or unconfirmed candidates, or all of them."""
        if self.value() == "yes":
            return queryset.confirmed()
        if self.value() == "no":
            return queryset.filter(runs_seen__lt=CONFIRMED_RUNS)
        return queryset


@admin.register(StormCandidate)
class StormCandidateAdmin(admin.ModelAdmin):
    """Admin view for StormCandidate, one run's storm window (SNOW-1642).

    Read-only: only ``detect_storms`` writes or removes a candidate.
    """

    list_display = [
        "country",
        "forecast_on",
        "first_day",
        "last_day",
        "pattern",
        "resorts",
        "grid_share",
        "steering_direction_deg",
        "freezing_level_drop_m",
        "runs_seen",
        "is_confirmed",
    ]
    list_filter = ["country", "pattern", ConfirmedFilter, "forecast_on"]
    raw_id_fields = ["continues"]
    ordering = ["-forecast_on", "country", "first_day"]

    @admin.display(description="Resorts")
    def resorts(self, obj: StormCandidate) -> str:
        """Return ``N of M`` resorts."""
        return f"{obj.resorts_hit} of {obj.resorts_total}"

    @admin.display(description="Confirmed", boolean=True)
    def is_confirmed(self, obj: StormCandidate) -> bool:
        """Return whether two runs in a row have found it."""
        return obj.confirmed

    def get_readonly_fields(self, request: HttpRequest, obj: Any = None) -> list[str]:
        """Return every field: a candidate is never edited by hand."""
        return [field.name for field in self.model._meta.fields]

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Refuse a hand-made candidate: only detect_storms finds one."""
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """Refuse an edit: a candidate is what one run found."""
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """Refuse a delete: detect_storms reconciles its own run."""
        return False
