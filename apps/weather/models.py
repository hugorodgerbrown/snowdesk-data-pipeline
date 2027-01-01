"""
apps/weather/models.py — Database models for the weather application.

Defines the two models the Open-Meteo domain needs:

* ``Weather`` — what is known about one ``Location`` on one day. One row
  per ``(location, observed_on)``, never rewritten once that day is past.
* ``SnowOutlook`` — what one live fetch said about the next 48 hours of
  snow at one ``Location`` (SNOW-1575). One row per location per fetch,
  kept for ``OUTLOOK_RETENTION``, so the powder alert can ask whether two
  forecast updates in a row agree: ``Weather`` is refined in place and
  keeps only the latest.
* ``ForecastRecord`` — a slim daily summary of what one day's fetch
  forecast for one ``Location`` on one day ahead (SNOW-1640). One row per
  ``(location, forecast_on, observed_on)``, kept a year, so a storm's lead
  time and persistence can be measured after the fact. Since SNOW-1641 a
  record is for either a ``Location`` or a ``GridPoint``, never both.
* ``GridPoint`` — one point of the storm grid (SNOW-1641): a sampling
  point on mountain terrain, about one per 10 km square, forecast once a
  day. Not a ``Location``: nobody visits, names or saves it, so it reaches
  none (``docs/decisions/the-storm-grid-is-not-a-location.md``).
* ``GridHourly`` — one grid point's latest usable run, hour by hour
  (SNOW-1691): seven days of the hours ``fetch_storm_grid`` asked for,
  replaced by the next run. Read by the staff weather page's timeline;
  copied to staging on the v2 data feed (SNOW-1702).
* ``StormCandidate`` — one storm window ``detect_storms`` found in one
  country's grid forecast for one run (SNOW-1642): its days, a pattern
  label, the share of the grid it covers and how many resorts it brings
  20 cm to. Confirmed once two daily runs in a row have found it. Staff
  only; nothing is sent from it
  (``docs/decisions/storm-candidates-are-detected-on-the-grid-and-linked-through-resorts.md``).
* ``Front`` — one warm, cold or occluded front ``detect_fronts`` found in
  one 6-hour snapshot of the grid's latest run (SNOW-1676): the hours it
  covers, the countries it crosses, the way it moves and the grid points
  on its leading edge. ``FrontRun`` marks each run it reconciled, a run
  with no front included. Staff only
  (``docs/decisions/fronts-are-stored-snapshots-of-the-latest-grid-run.md``).
* ``SnowStation`` — one SLF measuring station and the latest snow depth it
  reported (SNOW-1725), refreshed hourly by ``fetch_snow_depths``. Not a
  ``Location``: the resort page shows the depth at up to two near a resort
  (``docs/decisions/snow-depth-matches-at-render.md``).
* ``SnowStationDay`` — what one Swiss depth station measured on one day
  (SNOW-1782): the new snow in 24 hours and the depth. One row per
  ``(station, day)``, refined while the day is open, frozen after it, and
  kept for ``FORECAST_RECORD_RETENTION_DAYS``, so a forecast can be checked
  against the snow that fell (the ops tool ``forecast_check``).

**One row per day, created ahead and refined** (SNOW-1337). Each fetch
covers today and the six days after it and writes one row for each: a day's
row is created when it first enters the window, six days out, refined by
every fetch until its day arrives, and frozen once it has passed — its last
write the one made on the day itself. ``forecast_on`` is the day of the
fetch that last wrote the row, so its lead time is
``observed_on - forecast_on``: six on creation, zero on the day, and zero
on every past row. No row holds a list of later days: the outlook from any
day is simply the next rows for that place. What the forecast for a day
said at six days out is not kept on the row; ``ForecastRecord`` keeps a
slim daily summary of it instead (SNOW-1640, Hugo 2026-12-09).

**A past row is immutable.** Rewriting it would silently replace what we
said on the day with something else. The rule is enforced in
``apps.weather.services.upsert`` and backstopped by ``save()`` below.

A row is **updated in place**, not appended, so a read path is
``.filter(location=…, observed_on=…).first()`` on the unique constraint —
never ``.order_by("-fetched_at").first()``.

Business logic stays out of this module: the fetch lives in
``services/fetch.py`` and the write rule in ``services/upsert.py``. The
``save()`` override below is the one exception, and it is a data-integrity
guard rather than a save-time side effect — it rejects a write, it does not
cause one. See ``docs/decisions/no-signals-for-side-effects.md``.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel
from apps.weather.exceptions import ImmutableWeatherRowError

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import date

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# QuerySet / Manager
# ---------------------------------------------------------------------------


class WeatherQuerySet(models.QuerySet["Weather"]):
    """Custom queryset for Weather."""

    def for_location(self, location: Any) -> "WeatherQuerySet":
        """Return every row recorded for one location.

        Args:
            location: The ``locations.Location`` to filter by.

        Returns:
            Filtered queryset, newest day first.

        """
        return self.filter(location=location)

    def on_date(self, observed_on: "date") -> "WeatherQuerySet":
        """Return the rows recorded for one calendar day.

        Args:
            observed_on: The day to filter by.

        Returns:
            Filtered queryset.

        """
        return self.filter(observed_on=observed_on)

    def past(self) -> "WeatherQuerySet":
        """Return the rows whose day has passed — the immutable ones.

        The boundary is ``timezone.localdate()``, matching the rule
        ``upsert_weather`` and ``save()`` enforce, so "what this returns"
        and "what cannot be rewritten" are the same set by construction.

        Returns:
            Filtered queryset of rows with ``observed_on`` before today.

        """
        return self.filter(observed_on__lt=timezone.localdate())

    def current(self) -> "WeatherQuerySet":
        """Return today's and the forward-dated rows — the writable ones.

        The complement of ``past()``.

        Returns:
            Filtered queryset of rows with ``observed_on`` today or later.

        """
        return self.filter(observed_on__gte=timezone.localdate())

    def window(self, first_day: "date", days: int) -> "WeatherQuerySet":
        """Return the rows for ``days`` consecutive days from ``first_day``.

        The outlook from a day is the rows that follow it (SNOW-1337), so
        this is the one query behind every multi-day surface.

        Args:
            first_day: The first day of the window.
            days: How many days the window spans, ``first_day`` included.

        Returns:
            Filtered queryset, oldest day first.

        """
        return self.filter(
            observed_on__gte=first_day,
            observed_on__lt=first_day + timedelta(days=days),
        ).order_by("observed_on")


# ---------------------------------------------------------------------------
# Weather
# ---------------------------------------------------------------------------


class Weather(BaseModel):
    """What is known about one location on one day.

    The daily scalars describe ``observed_on`` itself and ``hourly`` breaks
    that same day down hour by hour. ``forecast_on`` is the day of the fetch
    that last wrote it; once ``observed_on`` has passed the row is final.

    Every scalar except ``weather_code``, ``sunrise`` and ``sunset`` is
    nullable: Open-Meteo drops variables depending on which model backs the
    coordinates, and a missing variable must degrade to ``None`` rather
    than reject the day.

    ``location`` cascades — weather is dependent data with no meaning once
    the place it describes is gone.
    """

    location = models.ForeignKey(
        "locations.Location",
        on_delete=models.CASCADE,
        related_name="weather",
        help_text="The location this row describes.",
    )
    observed_on = models.DateField(
        db_index=True,
        help_text=(
            "The calendar day this row is OF. Immutable once past — see "
            "apps.weather.services.upsert."
        ),
    )
    fetched_at = models.DateTimeField(
        help_text="When this row was last written (updated on every write).",
    )
    forecast_on = models.DateField(
        help_text=(
            "The day of the fetch that last wrote this row. The lead time is "
            "observed_on - forecast_on: six when the day enters the window, "
            "zero on the day itself."
        ),
    )

    # --- Daily scalars, describing ``observed_on`` -------------------------

    weather_code = models.PositiveSmallIntegerField(
        help_text="WMO weather interpretation code (0–99).",
    )
    sunrise = models.DateTimeField(
        help_text=(
            "Sunrise, in the location's own local time — the offset the "
            "provider returned is preserved rather than normalised to UTC."
        ),
    )
    sunset = models.DateTimeField(
        help_text=(
            "Sunset, in the location's own local time — the offset the "
            "provider returned is preserved rather than normalised to UTC."
        ),
    )
    temperature_2m_max = models.FloatField(
        null=True,
        blank=True,
        help_text="Maximum daily air temperature at 2m, in °C.",
    )
    temperature_2m_min = models.FloatField(
        null=True,
        blank=True,
        help_text="Minimum daily air temperature at 2m, in °C.",
    )
    apparent_temperature_max = models.FloatField(
        null=True,
        blank=True,
        help_text="Maximum daily apparent (feels-like) temperature, in °C.",
    )
    apparent_temperature_min = models.FloatField(
        null=True,
        blank=True,
        help_text="Minimum daily apparent (feels-like) temperature, in °C.",
    )
    precipitation_sum = models.FloatField(
        null=True,
        blank=True,
        help_text="Total daily precipitation (rain + showers + snow), in mm.",
    )
    snowfall_sum = models.FloatField(
        null=True,
        blank=True,
        help_text="Total daily snowfall, in cm.",
    )
    precipitation_probability_max = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text="Maximum daily precipitation probability, as a percentage.",
    )
    precipitation_hours = models.FloatField(
        null=True,
        blank=True,
        help_text="Number of hours with measurable precipitation, in hours.",
    )
    wind_speed_10m_max = models.FloatField(
        null=True,
        blank=True,
        help_text="Maximum daily wind speed at 10m, in km/h.",
    )
    wind_gusts_10m_max = models.FloatField(
        null=True,
        blank=True,
        help_text="Maximum daily wind gust speed at 10m, in km/h.",
    )
    wind_direction_10m_dominant = models.FloatField(
        null=True,
        blank=True,
        help_text="Dominant daily wind direction at 10m, in degrees (0–360).",
    )
    uv_index_max = models.FloatField(
        null=True,
        blank=True,
        help_text="Maximum daily UV index (dimensionless).",
    )
    daylight_duration = models.FloatField(
        null=True,
        blank=True,
        help_text="Total daylight duration, in seconds.",
    )
    sunshine_duration = models.FloatField(
        null=True,
        blank=True,
        help_text="Total sunshine duration, in seconds.",
    )
    freezing_level_height = models.FloatField(
        null=True,
        blank=True,
        help_text=(
            "Freezing level height in metres, derived as the day's maximum "
            "hourly value — Open-Meteo publishes no daily aggregate."
        ),
    )

    # --- JSON column -------------------------------------------------------

    hourly = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            "This day, hour by hour: a list of HourlyRow dicts. Null when "
            "the response carried no hourly block. See apps.weather.types."
        ),
    )

    objects = WeatherQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["-observed_on"]
        unique_together = [("location", "observed_on")]
        indexes = [
            # The data feed's keyset (SNOW-1197) — see Bulletin.Meta.
            models.Index(fields=["updated_at", "id"], name="weather_feed_keyset"),
        ]
        verbose_name_plural = "weather"

    def to_string(self) -> str:
        """Return a concise human-readable description of this row.

        Format: ``Mont Fort (Peak) 46.10361,7.29889 @3328m 2026-08-30 code=3``

        The location renders through its own ``__str__``, so the line
        carries whatever identity the location has — a name when curated, a
        bare coordinate when not.

        Returns:
            The description.

        """
        return f"{self.location} {self.observed_on} code={self.weather_code}"

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()

    @property
    def lead_days(self) -> int:
        """How many days ahead of its day this row was last written.

        Returns:
            ``observed_on - forecast_on`` in days: zero on the day itself
            and on every past row.

        """
        return (self.observed_on - self.forecast_on).days

    @property
    def is_immutable(self) -> bool:
        """Whether this row's day has passed, making it read-only.

        Returns:
            True when ``observed_on`` is before today.

        """
        return self.observed_on < timezone.localdate()

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Persist the row, refusing to rewrite one whose day has passed.

        The backstop behind ``apps.weather.services.upsert.upsert_weather``.
        The service is the path every caller should take; this catches the
        ones that do not — an admin edit, a shell session, a data-migration
        script — so the rule holds at the model rather than only at the one
        function that remembers it.

        **Creating a past-dated row stays legal.** The guard fires only when
        a row already exists for this ``(location, observed_on)`` and its day
        is past, so backfilling a day that was never recorded (SNOW-731) is
        unaffected. It is *rewriting* an existing account that is refused.

        Args:
            *args: Forwarded to ``models.Model.save``.
            **kwargs: Forwarded to ``models.Model.save``.

        Raises:
            ImmutableWeatherRowError: The row exists and its day has passed.

        """
        if self.pk is not None and self.is_immutable:
            # Re-read rather than trusting the in-memory instance: an admin
            # form or a shell session may have already mutated observed_on,
            # and the question is whether the row AS STORED is past.
            stored = (
                type(self)
                .objects.filter(pk=self.pk)
                .values_list("observed_on", flat=True)
                .first()
            )
            if stored is not None and stored < timezone.localdate():
                raise ImmutableWeatherRowError(
                    f"Weather(location={self.location_id}, observed_on={stored}) "
                    f"is past and cannot be rewritten. A row records what was "
                    f"known on its day; write today's row instead."
                )
        super().save(*args, **kwargs)


# ---------------------------------------------------------------------------
# SnowOutlook (SNOW-1575)
# ---------------------------------------------------------------------------


class SnowOutlookQuerySet(models.QuerySet["SnowOutlook"]):
    """Custom queryset for SnowOutlook."""

    def for_location(self, location_id: int) -> "SnowOutlookQuerySet":
        """Return one location's outlooks, newest fetch first.

        Args:
            location_id: The ``locations.Location`` primary key.

        Returns:
            Filtered queryset, ordered by ``-fetched_at``.

        """
        return self.filter(location_id=location_id).order_by("-fetched_at", "-id")

    def latest_two_by_location(
        self, location_ids: "Iterable[int]"
    ) -> dict[int, list["SnowOutlook"]]:
        """Return each location's two newest outlooks, newest first, in one query.

        At most ``OUTLOOK_RETENTION``'s worth of rows per location exist, so
        reading them all and keeping two is cheap.

        Args:
            location_ids: ``locations.Location`` primary keys.

        Returns:
            ``{location pk: up to two outlooks}``; a location with none is
            absent.

        """
        out: dict[int, list[SnowOutlook]] = {}
        rows = self.filter(location_id__in=list(location_ids)).order_by(
            "location_id", "-fetched_at", "-id"
        )
        for row in rows:
            kept = out.setdefault(row.location_id, [])
            if len(kept) < 2:
                kept.append(row)
        return out


class SnowOutlook(BaseModel):
    """What one live fetch said about the next 48 hours of snow at a place.

    Written by ``apps.weather.services.snow_outlook.record_outlook`` at the
    end of ``fetch_station_task``, in the fetch's own transaction. The data
    feed writes none, so an instance fed by it never sends a powder alert.

    ``total_48h_cm`` is the sum of ``hourly[].snowfall`` over the hours in
    ``[fetched_at, fetched_at + 48 h)``, null hours counted as none; it is
    None when every hour in the window is null. ``onset_at`` is the first
    hour in that window with at least ``ONSET_MIN_CM``, or None.
    """

    location = models.ForeignKey(
        "locations.Location",
        on_delete=models.CASCADE,
        related_name="snow_outlooks",
        help_text="The forecast point this outlook is for.",
    )
    fetched_at = models.DateTimeField(
        db_index=True,
        help_text="The fetch instant the 48-hour window starts at.",
    )
    total_48h_cm = models.FloatField(
        null=True,
        blank=True,
        help_text=(
            "Forecast snowfall in the 48 hours from fetched_at, in cm. Null "
            "when no hour in the window had a figure."
        ),
    )
    onset_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="The first hour in the window with 0.5 cm or more of snow.",
    )

    objects = SnowOutlookQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["location", "fetched_at"], name="snow_outlook_location"
            ),
        ]

    def to_string(self) -> str:
        """Return ``SnowOutlook(<location pk>, <fetched_at>, <total> cm)``."""
        total = "-" if self.total_48h_cm is None else f"{self.total_48h_cm:g}"
        when = f"{self.fetched_at:%Y-%m-%d %H:%M}"
        return f"SnowOutlook({self.location_id}, {when}, {total} cm)"

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()


# ---------------------------------------------------------------------------
# GridPoint (SNOW-1641)
# ---------------------------------------------------------------------------


class GridPointQuerySet(models.QuerySet["GridPoint"]):
    """Custom queryset for GridPoint."""

    def in_country(self, country: str) -> "GridPointQuerySet":
        """Return the points in one country; ``""`` for those outside every region.

        Args:
            country: An ISO-3166-1 alpha-2 code, upper case, or ``""``.

        Returns:
            Filtered queryset.

        """
        return self.filter(country=country)


class GridPoint(BaseModel):
    """One point of the storm grid: mountain terrain sampled for weather (SNOW-1641).

    About one per 10 km square across France, Switzerland, Austria and
    Italy, chosen by ``generate_storm_grid`` as the square's sample nearest
    2,250 m within 2,000–2,500 m. Forecast once a day by
    ``fetch_storm_grid``, which writes ``ForecastRecord`` rows and the
    point's ``GridHourly`` row and nothing else. Not a ``Location``: on no
    public page, map or download. Its points, records and storms reach
    staging on the v2 data feed (SNOW-1657) for the staff storm page.

    Since SNOW-1691 the fetch also keeps the point's latest run hour by
    hour, as its one ``GridHourly`` row (``hourly_forecast``), which
    reaches staging on the same feed since SNOW-1702.
    """

    latitude = models.FloatField(
        help_text="Latitude in degrees, rounded to 4 decimal places.",
    )
    longitude = models.FloatField(
        help_text="Longitude in degrees, rounded to 4 decimal places.",
    )
    elevation_m = models.FloatField(
        help_text="The terrain height at the point, in metres (Open-Meteo).",
    )
    country = models.CharField(
        max_length=2,
        blank=True,
        db_index=True,
        help_text=(
            "ISO-3166-1 alpha-2 code of the avalanche region holding the "
            "point; blank when it is outside every region we hold."
        ),
    )

    objects = GridPointQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["latitude", "longitude"], name="grid_point_coordinate"
            ),
        ]

    def to_string(self) -> str:
        """Return ``GridPoint(<lat>,<lon> @<elevation>m <country>)``."""
        country = self.country or "-"
        return (
            f"GridPoint({self.latitude:.4f},{self.longitude:.4f} "
            f"@{self.elevation_m:.0f}m {country})"
        )

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()


# ---------------------------------------------------------------------------
# GridHourly (SNOW-1691)
# ---------------------------------------------------------------------------


class GridHourlyQuerySet(models.QuerySet["GridHourly"]):
    """Custom queryset for GridHourly."""

    def in_country(self, country: str) -> "GridHourlyQuerySet":
        """Return the rows of the points in one country.

        Args:
            country: An ISO-3166-1 alpha-2 code, upper case, or ``""``.

        Returns:
            Filtered queryset.

        """
        return self.filter(grid_point__country=country)


class GridHourly(BaseModel):
    """One storm-grid point's latest usable run, hour by hour (SNOW-1691).

    One row per ``GridPoint``, written by ``apps.weather.services
    .forecast_record.record_grid_hours`` in ``fetch_grid_point_task``'s
    transaction, beside that run's ``ForecastRecord`` rows. A newer run
    replaces the row's hours; an older one never does, and a partial reply
    never replaces a complete week, so a point keeps its last full week
    when Open-Meteo sends less. Older runs keep only their daily
    summaries.

    ``hours`` is column-oriented, like a response's ``hourly`` block:
    ``{"time": [ISO-8601 UTC, ...], "temperature_850hpa": [...], ...}``,
    one list per ``GridHour`` field, each aligned to ``time``. Since
    SNOW-1708 a fetch also asks for the day before the run
    (``open_meteo.GRID_PAST_DAYS``), so a new row holds 192 hours from
    00:00 UTC the day before; "complete week" still counts only the run's
    own 168. The weather map's air-change wash compares each hour with
    that day.

    **Fed to staging** (SNOW-1702). The staff weather page's timeline and
    wind read these hours, so ``pull_reference_data`` copies them through
    the v2 ``grid-hourly`` feed, trimmed to the series the page reads
    (``apps/data_feed/contract.py``, ``GRID_HOURLY_COLUMNS``). A copied
    row follows the same rule: the newer run wins, an older one never
    replaces it.
    """

    grid_point = models.OneToOneField(
        GridPoint,
        on_delete=models.CASCADE,
        related_name="hourly_forecast",
        help_text="The storm-grid point whose hours these are.",
    )
    forecast_on = models.DateField(
        help_text="The UTC day of the run these hours are from.",
    )
    hours = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "The run's hours, column-oriented: a 'time' list of ISO-8601 UTC "
            "times and one list per variable, aligned to it."
        ),
    )

    objects = GridHourlyQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["-created_at"]
        verbose_name = "grid hourly forecast"
        verbose_name_plural = "grid hourly forecasts"

    @property
    def hour_count(self) -> int:
        """Return how many hours the row holds."""
        times = self.hours.get("time") if isinstance(self.hours, dict) else None
        return len(times) if isinstance(times, list) else 0

    def to_string(self) -> str:
        """Return ``GridHourly(grid <pk>, run <day>, <n> h)``."""
        return (
            f"GridHourly(grid {self.grid_point_id}, run {self.forecast_on}, "
            f"{self.hour_count} h)"
        )

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()


# ---------------------------------------------------------------------------
# ForecastRecord (SNOW-1640)
# ---------------------------------------------------------------------------


class ForecastRecordQuerySet(models.QuerySet["ForecastRecord"]):
    """Custom queryset for ForecastRecord."""

    def expired(self, today: date | None = None) -> "ForecastRecordQuerySet":
        """Return the records whose run is older than the retention window.

        A record's age is its run date, ``forecast_on``: a live run is kept
        ``FORECAST_RECORD_RETENTION_DAYS`` days, then pruned. A backfilled
        record (SNOW-1646) never expires.

        Args:
            today: The day to measure from. Defaults to the local date.

        Returns:
            The expired records.

        """
        today = today or timezone.localdate()
        cutoff = today - timedelta(days=FORECAST_RECORD_RETENTION_DAYS)
        # SNOW-1646: a backfilled record is history bought once; only a
        # live run's records age out.
        return self.filter(source=ForecastRecord.Source.LIVE, forecast_on__lt=cutoff)

    def for_days(self, days: "Iterable[date]") -> "ForecastRecordQuerySet":
        """Return the records forecasting any of ``days``.

        Args:
            days: The forecast days (``observed_on``) to keep.

        Returns:
            Filtered queryset.

        """
        return self.filter(observed_on__in=list(days))


# How long a run's records are kept, in days: one season (Hugo, 2026-12-09).
FORECAST_RECORD_RETENTION_DAYS = 365


class ForecastRecord(BaseModel):
    """What one day's fetch forecast for one place on one day ahead (SNOW-1640).

    ``Weather`` keeps only the latest forecast for a day, refined in place,
    so what the forecast said four days out is gone by the day itself. This
    keeps a slim daily summary of every run: one row per ``(location,
    forecast_on, observed_on)``, refined by later fetches on the same
    ``forecast_on`` and frozen once that day has passed. No hourly data.

    **For a location or a grid point, never both** (SNOW-1641). A resort's
    record is written by ``apps.weather.services.forecast_record
    .record_forecast`` in ``fetch_station_task``'s transaction; a storm-grid
    point's by ``record_grid_forecast`` in ``fetch_grid_point_task``'s, one
    row per ``(grid_point, forecast_on, observed_on)``. Only a grid record
    carries the 700 and 250 hPa winds. Every live record is pruned a year
    after its run by ``fetch_weather --commit``. Every scalar is nullable:
    it is null when the forecast carried nothing to derive it from.

    **Live or backfilled** (SNOW-1646). ``source`` says which wrote it:
    a fetch (``LIVE``) or ``backfill_forecast_history`` from Open-Meteo's
    Previous Runs API (``BACKFILL``). A backfilled record's ``forecast_on``
    is ``observed_on`` less its lead, not a fetch day; it never overwrites
    a live one and is never pruned.
    """

    class Source(models.TextChoices):
        """What wrote a record (SNOW-1646)."""

        LIVE = "LIVE", "Live"
        BACKFILL = "BACKFILL", "Backfill"

    location = models.ForeignKey(
        "locations.Location",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="forecast_records",
        help_text="The forecast point this record is for, when it is a location.",
    )
    grid_point = models.ForeignKey(
        GridPoint,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="forecast_records",
        help_text="The storm-grid point this record is for, when it is one.",
    )
    forecast_on = models.DateField(
        help_text="The local day of the fetch that wrote this record (the run).",
    )
    observed_on = models.DateField(
        help_text="The day this record forecasts.",
    )
    lead_days = models.SmallIntegerField(
        help_text="observed_on - forecast_on, in days: 0 on the day, 6 a week out.",
    )
    source = models.CharField(
        max_length=8,
        choices=Source.choices,
        default=Source.LIVE,
        help_text=(
            "What wrote this record: a live fetch, or the forecast history "
            "backfill from Open-Meteo's past runs, which is kept for good."
        ),
    )
    snowfall_cm = models.FloatField(
        null=True,
        blank=True,
        help_text="Forecast new snow for the day, in cm.",
    )
    rain_mm = models.FloatField(
        null=True,
        blank=True,
        help_text=(
            "Forecast rain for the day, in mm: each hour's precipitation less "
            "the water its snowfall accounts for."
        ),
    )
    freezing_level_min_m = models.FloatField(
        null=True,
        blank=True,
        help_text="The day's lowest hourly freezing level, in metres.",
    )
    temperature_min_c = models.FloatField(
        null=True,
        blank=True,
        help_text="The day's minimum air temperature at 2 m, in °C.",
    )
    temperature_max_c = models.FloatField(
        null=True,
        blank=True,
        help_text="The day's maximum air temperature at 2 m, in °C.",
    )
    freezing_level_max_m = models.FloatField(
        null=True,
        blank=True,
        help_text="The day's highest hourly freezing level, in metres.",
    )
    gust_max_kmh = models.FloatField(
        null=True,
        blank=True,
        help_text="The day's strongest gust at 10 m, in km/h.",
    )
    wind_direction_deg = models.FloatField(
        null=True,
        blank=True,
        help_text=(
            "The day's main wind direction (from), in degrees: the "
            "speed-weighted vector mean of the hourly directions."
        ),
    )
    wind_speed_700_kmh = models.FloatField(
        null=True,
        blank=True,
        help_text=(
            "The day's strongest wind at 700 hPa (about 3,000 m), in km/h. "
            "Grid records only."
        ),
    )
    wind_direction_700_deg = models.FloatField(
        null=True,
        blank=True,
        help_text=(
            "The day's main wind direction (from) at 700 hPa, in degrees: the "
            "speed-weighted vector mean. Grid records only."
        ),
    )
    wind_speed_250_kmh = models.FloatField(
        null=True,
        blank=True,
        help_text=(
            "The day's strongest wind at 250 hPa (about 9,000 m), in km/h. "
            "Grid records only."
        ),
    )
    wind_direction_250_deg = models.FloatField(
        null=True,
        blank=True,
        help_text=(
            "The day's main wind direction (from) at 250 hPa, in degrees: the "
            "speed-weighted vector mean. Grid records only."
        ),
    )

    objects = ForecastRecordQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["-created_at"]
        unique_together = [("location", "forecast_on", "observed_on")]
        constraints = [
            # SNOW-1641: a grid point's run has one record per day, as a
            # location's does (unique_together above). A null owner never
            # collides, so each constraint binds only its own kind.
            models.UniqueConstraint(
                fields=["grid_point", "forecast_on", "observed_on"],
                name="forecast_record_grid_run_day",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(location__isnull=False, grid_point__isnull=True)
                    | models.Q(location__isnull=True, grid_point__isnull=False)
                ),
                name="forecast_record_one_owner",
            ),
        ]
        indexes = [
            models.Index(
                fields=["observed_on", "lead_days"], name="forecast_record_day_lead"
            ),
            models.Index(fields=["forecast_on"], name="forecast_record_run"),
        ]

    def to_string(self) -> str:
        """Return ``ForecastRecord(<owner>, <day> at D-<lead>, <snow> cm)``.

        The owner is the location's pk, or ``grid <pk>`` for a grid point.
        """
        snow = "-" if self.snowfall_cm is None else f"{self.snowfall_cm:g}"
        owner = (
            self.location_id
            if self.location_id is not None
            else f"grid {self.grid_point_id}"
        )
        return (
            f"ForecastRecord({owner}, {self.observed_on} at "
            f"D-{self.lead_days}, {snow} cm)"
        )

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()


# ---------------------------------------------------------------------------
# StormCandidate (SNOW-1642)
# ---------------------------------------------------------------------------

# How many daily runs in a row must find a storm before it is confirmed.
CONFIRMED_RUNS = 2


class StormCandidateQuerySet(models.QuerySet["StormCandidate"]):
    """Custom queryset for StormCandidate."""

    def confirmed(self) -> "StormCandidateQuerySet":
        """Return the candidates at least two daily runs in a row have found.

        Returns:
            Filtered queryset.

        """
        return self.filter(runs_seen__gte=CONFIRMED_RUNS)


class StormCandidate(BaseModel):
    """One storm window found on the whole grid forecast by one run (SNOW-1642).

    Written by ``apps.weather.services.storm_detection.detect_storms``
    (``detect_storms --commit``), never by hand. A run's day is
    ``forecast_on``: the UTC day of the grid fetch it reads. A day of the
    window is stormy when at least one connected area of
    ``STORM_AREA_POINTS`` neighbouring grid points is forecast
    ``STORM_POINT_SNOW_CM`` or more (SNOW-1694); consecutive stormy days one
    to four days ahead make one window. A storm that crosses a border is
    one candidate, listing every country it covers.

    Each run reconciles its own candidates as a whole, so a window the
    forecast later moved or split leaves no stale row. ``continues``
    points at the previous day's candidate whose window overlaps this one;
    ``runs_seen`` counts the runs in that chain, and a candidate is
    confirmed once it reaches ``CONFIRMED_RUNS``.

    Staff only; never sent to a user. Staging copies production's through
    the v2 ``storm-candidates`` feed (SNOW-1657), ``continues`` left null.
    """

    class Pattern(models.TextChoices):
        """The weather pattern a storm is labelled with, from its steering wind."""

        NORDSTAU = "NORDSTAU", "Nordstau"
        SUEDSTAU = "SUEDSTAU", "Südstau"
        WESTLAGE = "WESTLAGE", "Westlage"
        OTHER = "OTHER", "Other"

    countries = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            "ISO-3166-1 alpha-2 codes of the countries the storm's areas "
            "cover, sorted; a point outside every country adds none."
        ),
    )
    forecast_on = models.DateField(
        help_text="The run: the UTC day of the grid forecast this was found in.",
    )
    first_day = models.DateField(
        help_text="The window's first stormy day.",
    )
    last_day = models.DateField(
        help_text="The window's last stormy day, inclusive.",
    )
    pattern = models.CharField(
        max_length=10,
        choices=Pattern.choices,
        help_text="Named from the steering wind's direction.",
    )
    grid_share = models.FloatField(
        help_text=(
            "The largest connected area forecast significant snow on any day "
            "of the window, as a share (0–1) of all grid points."
        ),
    )
    points_total = models.PositiveIntegerField(
        help_text="All the grid's points, the share's base.",
    )
    steering_direction_deg = models.FloatField(
        null=True,
        blank=True,
        help_text=(
            "The steering wind (from), in degrees: the speed-weighted vector "
            "mean of the 700 hPa wind over the significant points."
        ),
    )
    freezing_level_drop_m = models.FloatField(
        null=True,
        blank=True,
        help_text=(
            "The day before's median freezing level less the window's lowest "
            "daily median, in metres. Null when the day before has none. "
            "Stored, not used to label the storm (fronts: SNOW-1676)."
        ),
    )
    resorts_hit = models.PositiveIntegerField(
        help_text="Resorts forecast at least threshold_cm on a day of the window.",
    )
    resorts_total = models.PositiveIntegerField(
        help_text="Resorts in every country the grid covers with a forecast point.",
    )
    threshold_cm = models.FloatField(
        help_text="The new snow in cm a resort had to reach to count.",
    )
    regions = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            "The avalanche regions the counted resorts lie in: a list of "
            "{region_id, name, count}, most resorts first."
        ),
    )
    runs_seen = models.PositiveSmallIntegerField(
        default=1,
        help_text="How many daily runs in a row have found this storm.",
    )
    continues = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="continued_by",
        help_text="The previous run's candidate this one carries on.",
    )

    objects = StormCandidateQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["forecast_on", "first_day"],
                name="storm_candidate_run_first_day",
            ),
        ]

    @property
    def confirmed(self) -> bool:
        """Whether at least two daily runs in a row have found this storm."""
        return self.runs_seen >= CONFIRMED_RUNS

    @property
    def countries_label(self) -> str:
        """Return the countries as ``"AT, CH"``, or ``"no country"`` when none."""
        return ", ".join(self.countries or []) or "no country"

    def to_string(self) -> str:
        """Return ``StormCandidate(AT, CH 2026-12-10: 12-11..12-12 Nordstau, 9 of 41)``.

        The countries read ``no country`` when the storm covers none.
        """
        return (
            f"StormCandidate({self.countries_label} {self.forecast_on}: "
            f"{self.first_day:%m-%d}..{self.last_day:%m-%d} "
            f"{self.get_pattern_display()}, "
            f"{self.resorts_hit} of {self.resorts_total})"
        )

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()


# ---------------------------------------------------------------------------
# Front and FrontRun (SNOW-1676)
# ---------------------------------------------------------------------------


class FrontQuerySet(models.QuerySet["Front"]):
    """Custom queryset for Front."""

    def for_run(self, forecast_on: "date") -> "FrontQuerySet":
        """Return the fronts one run of the grid forecast found.

        Args:
            forecast_on: The run: the UTC day of the grid's hours.

        Returns:
            Filtered queryset.

        """
        return self.filter(forecast_on=forecast_on)

    def of_kind(self, kind: str) -> "FrontQuerySet":
        """Return the fronts of one kind.

        Args:
            kind: A ``Front.Kind`` value.

        Returns:
            Filtered queryset.

        """
        return self.filter(kind=kind)


class Front(BaseModel):
    """One front ``detect_fronts`` found in one 6-hour snapshot of a run (SNOW-1676).

    Written by ``apps.weather.services.front_detection.detect_fronts``
    (``detect_fronts --commit``), never by hand. A snapshot compares each
    grid point's 850 hPa temperature at ``valid_to`` with
    ``FRONT_STEP_HOURS`` before, smoothed over its neighbours; the points
    that warm or cool by ``FRONT_DELTA_C`` or more and lead the way the
    700 hPa wind moves them, in a connected area of ``FRONT_AREA_POINTS``
    or more, are one front. A front across a border is one row, listing
    every country it crosses.

    ``GridHourly`` keeps only the latest run's hours, so each snapshot is
    its own row: a front is not tracked from one snapshot to the next, and
    a past run cannot be rebuilt
    (``docs/decisions/fronts-are-stored-snapshots-of-the-latest-grid-run.md``).
    A snapshot is keyed by its run, ``valid_to``, kind and anchor (its
    smallest ``[lat, lon]``); its points travel as coordinates, never as
    grid point pks.

    Staff only; never sent to a user. Staging copies production's through
    the v2 ``fronts`` feed.
    """

    class Kind(models.TextChoices):
        """What a front brings: warmer or colder air, or an occlusion."""

        WARM = "WARM", "Warm"
        COLD = "COLD", "Cold"
        OCCLUDED = "OCCLUDED", "Occluded"

    forecast_on = models.DateField(
        help_text="The run: the UTC day of the grid forecast this was found in.",
    )
    valid_from = models.DateTimeField(
        help_text="The start of the hours the snapshot covers, in UTC.",
    )
    valid_to = models.DateTimeField(
        help_text=(
            "The end of the hours the snapshot covers, in UTC: valid_from "
            "plus FRONT_STEP_HOURS."
        ),
    )
    kind = models.CharField(
        max_length=8,
        choices=Kind.choices,
        help_text="Warm when the 850 hPa air warms, cold when it cools.",
    )
    countries = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            "ISO-3166-1 alpha-2 codes of the countries its points lie in, "
            "sorted; a point outside every country adds none."
        ),
    )
    points = models.JSONField(
        default=list,
        blank=True,
        help_text="The grid points along its leading edge: sorted [lat, lon] pairs.",
    )
    mean_direction_deg = models.FloatField(
        null=True,
        blank=True,
        help_text=(
            "The direction it moves towards, in degrees: the speed-weighted "
            "mean 700 hPa wind over its points, plus 180°. Null when the "
            "winds are missing or cancel."
        ),
    )
    mean_change_c = models.FloatField(
        help_text=(
            "The mean smoothed 850 hPa temperature change over its points "
            "across the snapshot, in °C."
        ),
    )
    anchor_latitude = models.FloatField(
        help_text="The latitude of its smallest [lat, lon] point: part of its key.",
    )
    anchor_longitude = models.FloatField(
        help_text="The longitude of its smallest [lat, lon] point: part of its key.",
    )

    objects = FrontQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["-valid_to"]
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "forecast_on",
                    "valid_to",
                    "kind",
                    "anchor_latitude",
                    "anchor_longitude",
                ],
                name="front_snapshot_key",
            ),
        ]

    @property
    def countries_label(self) -> str:
        """Return the countries as ``"AT, CH"``, or ``"no country"`` when none."""
        return ", ".join(self.countries or []) or "no country"

    @property
    def point_count(self) -> int:
        """Return how many grid points lie on its leading edge."""
        return len(self.points or [])

    def to_string(self) -> str:
        """Return a line naming the front, its run, hours and size.

        ``Front(Cold AT, CH run 2026-12-18: 12-19 06:00..12:00, 9 points)``.

        The countries read ``no country`` when the front crosses none.
        """
        return (
            f"Front({self.get_kind_display()} {self.countries_label} run "
            f"{self.forecast_on}: {self.valid_from:%m-%d %H:%M}.."
            f"{self.valid_to:%H:%M}, {self.point_count} points)"
        )

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()


class FrontRunQuerySet(models.QuerySet["FrontRun"]):
    """Custom queryset for FrontRun."""

    def for_runs(self, days: "Iterable[date]") -> "FrontRunQuerySet":
        """Return the markers of the given runs.

        Args:
            days: The runs' UTC days.

        Returns:
            Filtered queryset.

        """
        return self.filter(forecast_on__in=list(days))


class FrontRun(BaseModel):
    """One run ``detect_fronts --commit`` has reconciled (SNOW-1676).

    Written for every committed run, a run with no front included, so a
    copy fed from it can tell a run that found nothing from one it has not
    heard of: ``pull_reference_data`` reconciles a run's fronts only when
    the v2 ``front-runs`` feed lists its marker.
    """

    forecast_on = models.DateField(
        unique=True,
        help_text="The run: the UTC day of the grid forecast.",
    )
    fronts_found = models.PositiveIntegerField(
        default=0,
        help_text="How many front snapshots the run holds.",
    )

    objects = FrontRunQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["-forecast_on"]

    def to_string(self) -> str:
        """Return ``FrontRun(2026-12-18: 12 fronts)``."""
        return f"FrontRun({self.forecast_on}: {self.fronts_found} fronts)"

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()


# ---------------------------------------------------------------------------
# SnowStation (SNOW-1725)
# ---------------------------------------------------------------------------


class SnowStationQuerySet(models.QuerySet["SnowStation"]):
    """Custom queryset for SnowStation."""

    def depth_capable(self) -> "SnowStationQuerySet":
        """Return the stations whose depth measures the snow on the ground.

        Flat and slope IMIS stations and the observer study plots. Ridge
        wind (``WIND``) and snow-drift (``FLOWCAPT``) stations are left out:
        the wind strips the snow where they stand.

        Returns:
            Filtered queryset.

        """
        return self.filter(
            models.Q(network=SnowStation.Network.STUDY_PLOT)
            | models.Q(station_type__in=SnowStation.DEPTH_STATION_TYPES)
        )

    def reporting_since(self, since: Any) -> "SnowStationQuerySet":
        """Return the stations with a depth measured at or after ``since``.

        Args:
            since: An aware datetime.

        Returns:
            Filtered queryset.

        """
        return self.filter(snow_depth_cm__isnull=False, measured_at__gte=since)

    def within_box(
        self, south: float, west: float, north: float, east: float
    ) -> "SnowStationQuerySet":
        """Return the stations inside a latitude/longitude box.

        Args:
            south: The box's least latitude.
            west: The box's least longitude.
            north: The box's greatest latitude.
            east: The box's greatest longitude.

        Returns:
            Filtered queryset.

        """
        return self.filter(
            latitude__gte=south,
            latitude__lte=north,
            longitude__gte=west,
            longitude__lte=east,
        )


class SnowStation(BaseModel):
    """One SLF measuring station and the latest snow depth it reported (SNOW-1725).

    One row per ``(network, code)``: SLF's automatic IMIS stations and its
    observer study plots. Written by ``fetch_snow_depths`` from
    ``apps.ingest.public.fetch_snow_stations``, hourly; a station that
    reports no new depth keeps its last one, and one SLF stops listing is
    kept, never deleted. Either goes stale, and a reader asks for a recent
    reading (``reporting_since``).

    Not a ``Location`` itself: a place where snow is measured. The resort
    page shows the depth at up to two stations near a resort
    (``apps.weather.services.snow_depth``). Every station is kept with its
    type, the ridge ones included; ``depth_capable`` is the filter for snow
    on the ground. Reaches staging on the v2 ``snow-stations`` feed.

    SNOW-1726: every Swiss depth station reporting in the last fortnight is
    also a weather point, through ``location`` — a curated resort point
    within 1 km and 100 m of it, or a named point of its own
    (``apps.weather.services.snow_station_links``). ``owns_location`` says
    the point is the station's own; ``location_active`` is False while a
    station with its own point is not eligible, so the point is kept but
    is no weather point.
    """

    class Network(models.TextChoices):
        """SLF's two station networks."""

        IMIS = "IMIS", "IMIS (automatic)"
        STUDY_PLOT = "STUDY_PLOT", "Study plot (observer)"

    # The IMIS types whose depth is the snow on the ground.
    DEPTH_STATION_TYPES = ("SNOW_FLAT", "SNOW_SLOPE")

    network = models.CharField(
        max_length=16,
        choices=Network.choices,
        help_text="The SLF network the station belongs to.",
    )
    code = models.CharField(
        max_length=16,
        help_text="SLF's station code, unique within its network (e.g. DAV2).",
    )
    label = models.CharField(
        max_length=128,
        help_text="SLF's name for the station.",
    )
    latitude = models.FloatField(help_text="Latitude in degrees.")
    longitude = models.FloatField(help_text="Longitude in degrees.")
    elevation_m = models.FloatField(help_text="The station's height, in metres.")
    country = models.CharField(
        max_length=2,
        blank=True,
        db_index=True,
        help_text="ISO-3166-1 alpha-2 code, as SLF gives it.",
    )
    station_type = models.CharField(
        max_length=16,
        blank=True,
        help_text=(
            "The IMIS type: SNOW_FLAT, SNOW_SLOPE, WIND or FLOWCAPT; blank "
            "for a study plot."
        ),
    )
    snow_depth_cm = models.FloatField(
        null=True,
        blank=True,
        help_text="The latest snow depth reported, in cm; empty if none yet.",
    )
    measured_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the latest snow depth was measured.",
    )
    location = models.ForeignKey(
        "locations.Location",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="snow_stations",
        help_text=(
            "The weather point at this station (SNOW-1726): a curated resort "
            "point within 1 km and 100 m, or the station's own named point. "
            "Its forecast is fetched at the station. Set by "
            "link_snow_station_locations; empty for a station that is not a "
            "weather point (a ridge station, a foreign or silent one)."
        ),
    )
    owns_location = models.BooleanField(
        default=False,
        help_text=(
            "Whether link_snow_station_locations made ``location`` for this "
            "station (SNOW-1726). Only an owned point is ever renamed, moved "
            "or re-heighted to follow the station, and never while a resort "
            "link, a resort pin or a region reaches it. False for a resort "
            "point the station shares."
        ),
    )
    location_active = models.BooleanField(
        default=True,
        help_text=(
            "Whether ``location`` is a weather point now (SNOW-1726). False "
            "while a station with an owned point is not eligible (silent for "
            "a fortnight, reclassified, out of Switzerland): the point is "
            "kept for when it reports again, but is not public, fetched or "
            "forecast at the station."
        ),
    )

    objects = SnowStationQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["network", "code"], name="snow_station_network_code"
            ),
        ]

    def to_string(self) -> str:
        """Return ``SnowStation(IMIS DAV2 Bärentälli @2558m: 65 cm)``."""
        depth = "-" if self.snow_depth_cm is None else f"{self.snow_depth_cm:.0f} cm"
        return (
            f"SnowStation({self.network} {self.code} {self.label} "
            f"@{self.elevation_m:.0f}m: {depth})"
        )

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()


# ---------------------------------------------------------------------------
# SnowStationDay (SNOW-1782)
# ---------------------------------------------------------------------------


class SnowStationDayQuerySet(models.QuerySet["SnowStationDay"]):
    """Custom queryset for SnowStationDay."""

    def expired(self, today: date | None = None) -> "SnowStationDayQuerySet":
        """Return the days older than the retention window.

        Kept as long as a run's forecast records, one season
        (``FORECAST_RECORD_RETENTION_DAYS``), so every record has the
        measured snow to be checked against.

        Args:
            today: The day to measure from. Defaults to the local date.

        Returns:
            The expired days.

        """
        today = today or timezone.localdate()
        cutoff = today - timedelta(days=FORECAST_RECORD_RETENTION_DAYS)
        return self.filter(day__lt=cutoff)

    def for_day(self, day: "date") -> "SnowStationDayQuerySet":
        """Return every station's record for one day.

        Args:
            day: The day the snow fell.

        Returns:
            Filtered queryset.

        """
        return self.filter(day=day)


class SnowStationDay(BaseModel):
    """What one SLF station measured on one day (SNOW-1782).

    ``SnowStation`` keeps only the latest depth, and SLF's API forgets after
    seven days, so this keeps one row per ``(station, day)`` for a season:
    the new snow in the last 24 hours (``HN_1D``) and the depth (``HS``).
    Only Swiss depth stations get rows.

    Written by ``fetch_snow_depths`` through
    ``apps.weather.services.snow_depth.store_station_day``: today's and
    yesterday's rows (Europe/Zurich) are refined in place; an older row may
    be created if missing but is never rewritten. Pruned after
    ``FORECAST_RECORD_RETENTION_DAYS`` by ``fetch_snow_depths --commit``.

    The station's network says what the figure is: an IMIS station's new
    snow is modelled by SNOWPACK from its measured depth; a study plot's
    is an observer's morning reading, stored as the day before it was read.
    """

    station = models.ForeignKey(
        SnowStation,
        on_delete=models.CASCADE,
        related_name="days",
        help_text="The SLF station that measured it.",
    )
    day = models.DateField(
        help_text=(
            "The day the snow fell: IMIS's date as given, a study plot's "
            "morning reading less one day."
        ),
    )
    new_snow_cm = models.FloatField(
        null=True,
        blank=True,
        help_text="New snow in the 24 hours (HN_1D), in cm; empty if none reported.",
    )
    snow_depth_cm = models.FloatField(
        null=True,
        blank=True,
        help_text="Snow depth (HS), in cm; empty if none reported.",
    )

    objects = SnowStationDayQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["-day", "station"]
        constraints = [
            models.UniqueConstraint(
                fields=["station", "day"], name="snow_station_day_station_day"
            ),
        ]
        # expired() runs hourly and for_day() reads one day across stations.
        indexes = [models.Index(fields=["day"], name="snow_station_day_day")]

    def to_string(self) -> str:
        """Return ``SnowStationDay(IMIS DAV2, 2026-12-25: +12 cm new, 80 cm)``."""
        new = "-" if self.new_snow_cm is None else f"+{self.new_snow_cm:g} cm new"
        depth = "-" if self.snow_depth_cm is None else f"{self.snow_depth_cm:g} cm"
        return (
            f"SnowStationDay({self.station.network} {self.station.code}, "
            f"{self.day}: {new}, {depth})"
        )

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()
