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

``GridHourlyAdmin`` (SNOW-1691) lists each grid point's latest run with
its hour count, and opens on the hours as a table: the time, the 850 hPa
temperature and the 700 hPa humidity, then the rest of the variables.
Read-only: only ``fetch_storm_grid`` writes the hours.

``StormCandidateAdmin`` (SNOW-1642) lists the storms ``detect_storms``
found, filterable by country (any of the storm's, SNOW-1694), pattern and
whether two runs have confirmed them. Read-only: a candidate is what a run
found, and the next run reconciles its own.

``SnowStationAdmin`` (SNOW-1725) lists SLF's stations with each one's
latest depth, filterable by network, type and country, and the weather
point each is linked to (SNOW-1726). Read-only: ``fetch_snow_depths``
writes every row and ``link_snow_station_locations`` its link.

``SnowStationDayAdmin`` (SNOW-1782) lists each station's measured new snow
and depth a day at a time, filterable by day and network. Read-only: only
``fetch_snow_depths`` writes a day and only its ``--commit`` prunes one.

``FrontAdmin`` (SNOW-1676) lists the front snapshots ``detect_fronts``
found, filterable by kind, run and the UTC day of ``valid_to``, and
searchable by country. Its "Matching storms (approximate)" column and
detail panel name the storms of the same run, day and country
(``front_detection.storms_for_front``). ``FrontRunAdmin`` lists the runs
reconciled. Both read-only: the next run reconciles its own.
"""

import datetime as dt
import json
import logging
from typing import Any

from django.contrib import admin
from django.http import HttpRequest
from django.urls import reverse
from django.utils.html import format_html, format_html_join
from django.utils.safestring import SafeString

from .models import (
    CONFIRMED_RUNS,
    ForecastRecord,
    Front,
    FrontRun,
    GridHourly,
    GridPoint,
    SnowOutlook,
    SnowStation,
    SnowStationDay,
    StormCandidate,
    Weather,
)
from .services.front_detection import LINK_LABEL, storms_for_front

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


# The hours table's columns, in order: the time, the two variables only
# these hours keep (SNOW-1691), then the eleven the daily summary reads.
_GRID_HOUR_COLUMNS = (
    "time",
    "temperature_850hpa",
    "relative_humidity_700hpa",
    "precipitation",
    "snowfall",
    "temperature_2m",
    "freezing_level_height",
    "wind_speed_10m",
    "wind_direction_10m",
    "wind_gusts_10m",
    "wind_speed_700hpa",
    "wind_direction_700hpa",
    "wind_speed_250hpa",
    "wind_direction_250hpa",
)

# The hours table scrolls within its own box: a week is 168 rows.
_TABLE_STYLE = (
    "max-height:32rem;overflow:auto;"
    "font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:0.75rem;"
)


# The detail page's fields, every one read-only.
_GRID_HOURLY_FIELDS = (
    "grid_point",
    "forecast_on",
    "hour_count",
    "created_at",
    "updated_at",
    "hours_table",
)


@admin.register(GridHourly)
class GridHourlyAdmin(admin.ModelAdmin):
    """Admin view for GridHourly, a grid point's latest run hour by hour (SNOW-1691).

    Read-only: only ``fetch_storm_grid`` writes the hours, and the next
    run replaces them.
    """

    list_display = ["grid_point", "forecast_on", "hour_count"]
    list_select_related = ["grid_point"]
    list_filter = ["forecast_on", "grid_point__country"]
    raw_id_fields = ["grid_point"]
    fields = _GRID_HOURLY_FIELDS
    readonly_fields = _GRID_HOURLY_FIELDS
    ordering = ["-forecast_on", "grid_point"]

    @admin.display(description="Hours")
    def hour_count(self, obj: GridHourly) -> int:
        """Return how many hours the row holds."""
        return obj.hour_count

    @admin.display(description="Hours (UTC)")
    def hours_table(self, obj: GridHourly) -> SafeString:
        """Render the hours as a table, one row per hour.

        Every cell is escaped by ``format_html``: the values are provider
        output, never trusted markup.

        Args:
            obj: The row.

        Returns:
            The table, or a dash when the row holds no hours.

        """
        hours = obj.hours if isinstance(obj.hours, dict) else {}
        times = hours.get("time") or []
        if not times:
            return format_html("{}", "-")
        columns = [hours.get(name) or [] for name in _GRID_HOUR_COLUMNS]

        def _cell(column: list[Any], idx: int) -> str:
            """Return one value as text, a dash when absent."""
            value = column[idx] if idx < len(column) else None
            return "-" if value is None else str(value)

        head = format_html_join("", "<th>{}</th>", ((n,) for n in _GRID_HOUR_COLUMNS))
        body = format_html_join(
            "",
            "<tr>{}</tr>",
            (
                (
                    format_html_join(
                        "",
                        "<td>{}</td>",
                        ((_cell(column, idx),) for column in columns),
                    ),
                )
                for idx in range(len(times))
            ),
        )
        return format_html(
            '<div style="{}"><table><thead><tr>{}</tr></thead>'
            "<tbody>{}</tbody></table></div>",
            _TABLE_STYLE,
            head,
            body,
        )

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Refuse hand-made hours: only fetch_storm_grid writes them."""
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """Refuse an edit: the hours are what the run said."""
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """Refuse a delete: the next run replaces the hours."""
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


class CountryFilter(admin.SimpleListFilter):
    """Filter storm candidates by one of their countries (SNOW-1694).

    ``countries`` is a JSON list, matched in Python so the filter works on
    SQLite as on Postgres; a run holds a handful of candidates.
    """

    title = "country"
    parameter_name = "country"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        """Return every country a candidate lists, sorted."""
        codes = {
            code
            for countries in StormCandidate.objects.values_list("countries", flat=True)
            for code in countries or []
        }
        return [(code, code) for code in sorted(codes)]

    def queryset(self, request: HttpRequest, queryset: Any) -> Any:
        """Return the candidates listing the chosen country, or all of them."""
        code = (self.value() or "").upper()
        if not code:
            return queryset
        wanted = [
            pk
            for pk, countries in queryset.values_list("pk", "countries")
            if code in (countries or [])
        ]
        return queryset.filter(pk__in=wanted)


@admin.register(StormCandidate)
class StormCandidateAdmin(admin.ModelAdmin):
    """Admin view for StormCandidate, one run's storm window (SNOW-1642).

    Read-only: only ``detect_storms`` writes or removes a candidate.
    """

    list_display = [
        "countries_label",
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
    list_filter = [CountryFilter, "pattern", ConfirmedFilter, "forecast_on"]
    raw_id_fields = ["continues"]
    ordering = ["-forecast_on", "first_day"]

    @admin.display(description="Countries")
    def countries_label(self, obj: StormCandidate) -> str:
        """Return the storm's countries, ``AT, CH``."""
        return obj.countries_label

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


class ValidDayFilter(admin.SimpleListFilter):
    """Filter fronts by the UTC day their snapshot ends (``valid_to``)."""

    title = "valid to (UTC day)"
    parameter_name = "valid_day"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        """Return every UTC day a front's snapshot ends on, newest first."""
        days = {
            moment.astimezone(dt.UTC).date()
            for moment in Front.objects.values_list("valid_to", flat=True)
        }
        return [
            (day.isoformat(), day.isoformat()) for day in sorted(days, reverse=True)
        ]

    def queryset(self, request: HttpRequest, queryset: Any) -> Any:
        """Return the fronts ending on the chosen UTC day, or all of them."""
        if not self.value():
            return queryset
        try:
            day = dt.date.fromisoformat(self.value() or "")
        except ValueError:
            return queryset.none()
        start = dt.datetime.combine(day, dt.time(), tzinfo=dt.UTC)
        return queryset.filter(
            valid_to__gte=start, valid_to__lt=start + dt.timedelta(days=1)
        )


def _storm_label(storm: StormCandidate) -> str:
    """Return ``AT, CH 12-19..12-20 Nordstau`` for one storm."""
    return (
        f"{storm.countries_label} {storm.first_day:%m-%d}..{storm.last_day:%m-%d} "
        f"{storm.get_pattern_display()}"
    )


@admin.register(Front)
class FrontAdmin(admin.ModelAdmin):
    """Admin view for Front, one snapshot of one front (SNOW-1676).

    Read-only: only ``detect_fronts`` writes or removes a front.
    """

    list_display = [
        "kind",
        "countries_label",
        "forecast_on",
        "valid_from",
        "valid_to",
        "point_count",
        "mean_change_c",
        "mean_direction_deg",
        "matching_storms",
    ]
    list_filter = ["kind", "forecast_on", ValidDayFilter]
    search_fields = ["countries"]
    search_help_text = "A country code, e.g. CH: the fronts crossing it."
    ordering = ["-forecast_on", "valid_to", "kind"]

    @admin.display(description="Countries")
    def countries_label(self, obj: Front) -> str:
        """Return the front's countries, ``AT, CH``."""
        return obj.countries_label

    @admin.display(description="Points")
    def point_count(self, obj: Front) -> int:
        """Return how many grid points lie on its leading edge."""
        return obj.point_count

    @admin.display(description="Matching storms (approximate)")
    def matching_storms(self, obj: Front) -> str:
        """Return the storms of the same run, day and country, or a dash."""
        storms = storms_for_front(obj)
        return "; ".join(_storm_label(storm) for storm in storms) or "-"

    @admin.display(description="Matching storms (approximate)")
    def matching_storms_panel(self, obj: Front) -> SafeString:
        """Return the matching storms as links, under the link's caveat."""
        storms = storms_for_front(obj)
        if not storms:
            return format_html("None <small>({})</small>", LINK_LABEL)
        items = format_html_join(
            "",
            '<li><a href="{}">{}</a></li>',
            (
                (
                    reverse("admin:weather_stormcandidate_change", args=[storm.pk]),
                    _storm_label(storm),
                )
                for storm in storms
            ),
        )
        return format_html("<p>{}</p><ul>{}</ul>", LINK_LABEL, items)

    def get_search_results(
        self, request: HttpRequest, queryset: Any, search_term: str
    ) -> tuple[Any, bool]:
        """Return the fronts listing the searched country code.

        ``countries`` is a JSON list, matched in Python so the search works
        on SQLite as on Postgres.
        """
        code = search_term.strip().upper()
        if not code:
            return queryset, False
        wanted = [
            pk
            for pk, countries in queryset.values_list("pk", "countries")
            if code in (countries or [])
        ]
        return queryset.filter(pk__in=wanted), False

    def get_readonly_fields(self, request: HttpRequest, obj: Any = None) -> list[str]:
        """Return every field, then the matching storms panel: never edited by hand."""
        return [field.name for field in self.model._meta.fields] + [
            "matching_storms_panel"
        ]

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Refuse a hand-made front: only detect_fronts finds one."""
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """Refuse an edit: a front is what one run found."""
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """Refuse a delete: detect_fronts reconciles its own run."""
        return False


@admin.register(FrontRun)
class FrontRunAdmin(admin.ModelAdmin):
    """Admin view for FrontRun, one run detect_fronts reconciled (SNOW-1676).

    Read-only: only ``detect_fronts --commit`` writes a marker.
    """

    list_display = ["forecast_on", "fronts_found", "updated_at"]
    ordering = ["-forecast_on"]

    def get_readonly_fields(self, request: HttpRequest, obj: Any = None) -> list[str]:
        """Return every field: a marker is never edited by hand."""
        return [field.name for field in self.model._meta.fields]

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Refuse a hand-made marker."""
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """Refuse an edit: a marker records one run."""
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """Refuse a delete: a fed copy reconciles by it."""
        return False


@admin.register(SnowStation)
class SnowStationAdmin(admin.ModelAdmin):
    """Admin view for SnowStation, one SLF station's latest depth (SNOW-1725).

    Read-only: ``fetch_snow_depths`` writes every row from SLF.
    """

    list_display = [
        "label",
        "code",
        "network",
        "station_type",
        "elevation_m",
        "country",
        "snow_depth_cm",
        "measured_at",
        "location",
    ]
    list_filter = ["network", "station_type", "country"]
    list_select_related = ["location"]
    search_fields = ["code", "label"]
    ordering = ["label"]

    def get_readonly_fields(self, request: HttpRequest, obj: Any = None) -> list[str]:
        """Return every field: a station is what SLF reported."""
        return [field.name for field in self.model._meta.fields]

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Refuse a hand-made station: only fetch_snow_depths writes one."""
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """Refuse an edit: the next fetch would overwrite it."""
        return False


@admin.register(SnowStationDay)
class SnowStationDayAdmin(admin.ModelAdmin):
    """Admin view for SnowStationDay, one station's measured day (SNOW-1782).

    Read-only: ``fetch_snow_depths`` writes every row and prunes the old.
    """

    list_display = [
        "day",
        "station",
        "new_snow_cm",
        "snow_depth_cm",
        "updated_at",
    ]
    list_filter = ["day", "station__network"]
    list_select_related = ["station"]
    search_fields = ["station__code", "station__label"]
    date_hierarchy = "day"

    def get_readonly_fields(self, request: HttpRequest, obj: Any = None) -> list[str]:
        """Return every field: a day is what SLF measured."""
        return [field.name for field in self.model._meta.fields]

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Refuse a hand-made day: only fetch_snow_depths writes one."""
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """Refuse an edit: a day is a measurement, not an opinion."""
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """Refuse a delete: fetch_snow_depths prunes by age."""
        return False
