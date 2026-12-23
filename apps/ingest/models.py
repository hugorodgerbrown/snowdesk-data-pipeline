"""
apps/ingest/models.py — What ingest keeps of what the providers published.

Ten models:

* ``SourceBulletin`` (SNOW-1250): one row per bulletin a provider
  published, holding its CAAML as normalised, the link to its PDF and a
  hash of the CAAML. It is the record the data feed's ``bulletins``
  endpoint serves and the source the app's ``Bulletin`` rows are applied
  from. Since SNOW-1270 it also holds the bulletin's render model, built
  by the service whenever the row is written, so a client copies the
  service's reading of the bulletin rather than making its own.
* ``SourceLocation`` (SNOW-1253): one reference place — a resort's
  village, mid-station, peak or pin, a region centre — that the service
  fetches weather for. Its ``uuid`` is the identity every instance keys its
  own ``Location`` on (``Location.source_uuid``). A removed place is
  tombstoned (``deleted_at``), never deleted, so a client learns of it.
* ``SourceWeather`` (SNOW-1253): what was known about one source location
  on one day — the same columns and the same rule as the app's
  ``Weather``: one row per (location, day), never rewritten once that day
  is past.
* ``SourcePass`` and ``SourceResort`` (SNOW-1271): the season passes and
  resorts, each one JSON ``document`` in the shape a client applies, keyed
  by ``uuid``. Ingest stores them and never reads inside them, as it treats
  a bulletin's CAAML: what a resort is belongs to whoever curates it. Both
  share ``SourceDocument``.
* ``SourceSkiSegment`` and ``SourceSkiTour`` (SNOW-1276): swisstopo's
  ski-touring network, one segment per row, and SAC's named tours over
  it, imported weekly from swisstopo's GeoPackage. Documents too, each
  with its line as WGS84 GeoJSON, so they share ``SourceDocument``.
* ``SourceRestZone`` (SNOW-1263): FOEN's wildlife rest zones, imported
  weekly, a document like the ski tables.
* ``SourceDayRating`` (SNOW-1270): the danger range one region's governing
  bulletin gives one day, read from the service's own bulletins and
  served at ``/api/data/v2/day-ratings/``. Keyed by region code and date:
  the regions themselves are code-held fixtures every side loads.
* ``SourceTendency`` (SNOW-999): SLF's evening tendency bulletin for one
  region — the level it expects the day after next, with its subdivision,
  and the hazard text. Kept apart from ``SourceBulletin`` so it never
  counts as a day's bulletin or a day's rating
  (``docs/decisions/a-tendency-is-not-a-bulletin.md``), and served at
  ``/api/data/v2/tendencies/``.

**Not a ``BaseModel``.** ``apps/ingest`` imports no other ``apps.*`` package
(``docs/decisions/ingestion-is-a-rehostable-unit.md``), so the id, uuid and
timestamps ``BaseModel`` would give are declared here, with the same types
and defaults. The rest of the model kit is as AGENTS.md asks: an admin
class, ``to_string()``, ``Meta.ordering`` and a custom queryset.

**``updated_at`` moves only when the content does.** ``store_bulletin``
writes a row only when its hash changes, so the feed's keyset on
``(updated_at, id)`` reads as "what changed since", and a re-fetch of the
same bulletin costs a client nothing.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date
from typing import Any

from django.db import models
from django.utils import timezone


def content_hash(caaml: dict[str, Any]) -> str:
    """Return the sha256 of a bulletin's CAAML in canonical JSON.

    Keys are sorted and separators fixed, so two dicts that compare equal
    always hash equal, whatever order a provider sent their keys in.

    Args:
        caaml: The bulletin's CAAML properties.

    Returns:
        The hex digest.

    """
    canonical = json.dumps(
        caaml, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


class SourceBulletinQuerySet(models.QuerySet["SourceBulletin"]):
    """Queryset for ``SourceBulletin``."""

    def for_provider(self, provider: str) -> SourceBulletinQuerySet:
        """Return the bulletins one provider published.

        Args:
            provider: ``SLF``, ``ALBINA`` or ``METEOFRANCE``.

        Returns:
            The filtered queryset.

        """
        return self.filter(provider=provider)

    def stale_render_model(self, version: int) -> SourceBulletinQuerySet:
        """Return the bulletins whose render model predates ``version``.

        Args:
            version: The builder's current ``RENDER_MODEL_VERSION``.

        Returns:
            The filtered queryset. A failed build (version 0) counts as
            stale, so a builder fix reaches it on the next rebuild; so is a
            row never indexed (no ``target_date``), stored before
            SNOW-1270 gave the service day ratings.

        """
        return self.filter(
            models.Q(render_model_version__lt=version)
            | models.Q(target_date__isnull=True)
        )

    def pdf_derived(self, first_day: date, last_day: date) -> SourceBulletinQuerySet:
        """Return the Météo-France bulletins scraped from PDFs over a window.

        The 2025/26 French season was loaded from BRA PDFs before the XML
        archive walk existed (SNOW-1538); a PDF-scraped row is the only kind
        carrying ``customData.MF.source_file``, the name of the PDF it came
        from. ``purge_pdf_meteofrance_bulletins`` deletes them once the XML
        reload has landed (SNOW-1539).

        Args:
            first_day: The first target day, inclusive.
            last_day: The last target day, inclusive.

        Returns:
            The French rows targeting a day in the window whose CAAML names
            a source PDF.

        """
        return self.filter(
            provider=SourceBulletin.Provider.METEOFRANCE,
            target_date__gte=first_day,
            target_date__lte=last_day,
            caaml__customData__MF__has_key="source_file",
        )


class SourceBulletin(models.Model):
    """One bulletin as a provider published it, normalised to CAAML."""

    class Provider(models.TextChoices):
        """The provider a bulletin came from."""

        SLF = "SLF", "SLF (Switzerland)"
        ALBINA = "ALBINA", "ALBINA (Austria/Italy)"
        METEOFRANCE = "METEOFRANCE", "Météo-France (France)"

    id = models.BigAutoField(primary_key=True)
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    bulletin_id = models.CharField(max_length=255, unique=True)
    provider = models.CharField(max_length=16, choices=Provider.choices)
    caaml = models.JSONField(
        help_text="The bulletin's CAAML properties, as normalised at fetch time."
    )
    pdf_url = models.URLField(blank=True, default="", max_length=500)
    content_hash = models.CharField(
        max_length=64,
        help_text="sha256 of the CAAML in canonical JSON; a re-fetch that "
        "matches it writes nothing.",
    )
    fetched_at = models.DateTimeField(
        help_text="When this content was fetched — the last time it changed."
    )
    render_model = models.JSONField(
        default=dict,
        blank=True,
        help_text="The service's reading of the CAAML (SNOW-1270), rebuilt "
        "whenever the row is written; {'version': 0, 'error': …} when the "
        "build failed, {} when never built.",
    )
    render_model_version = models.PositiveSmallIntegerField(
        default=0,
        help_text="RENDER_MODEL_VERSION the render model was built at; 0 "
        "when it failed or was never built.",
    )
    valid_from = models.DateTimeField(
        null=True,
        blank=True,
        help_text="The CAAML's validTime.startTime; null until indexed.",
    )
    target_date = models.DateField(
        null=True,
        blank=True,
        db_index=True,
        help_text="The day the bulletin forecasts (target_day_for_valid_from); "
        "null until indexed.",
    )
    region_codes = models.JSONField(
        default=list,
        blank=True,
        help_text="The EAWS region codes the CAAML covers, sorted.",
    )

    objects = SourceBulletinQuerySet.as_manager()

    class Meta:
        """Model metadata."""

        ordering = ["-created_at"]
        indexes = [
            # The feed's keyset (apps/ingest/api/paging.py).
            models.Index(fields=["updated_at", "id"], name="ingest_srcb_keyset"),
        ]

    def __str__(self) -> str:
        """Return ``to_string()``."""
        return self.to_string()

    def to_string(self) -> str:
        """Return the provider and the bulletin id, e.g. ``SLF abc-123``."""
        return f"{self.provider} {self.bulletin_id}"


class ImmutableSourceWeatherError(Exception):
    """A write tried to rewrite a ``SourceWeather`` row whose day has passed.

    Ingest's own copy of the app's ``ImmutableWeatherRowError``: ingest
    imports no other ``apps.*`` package, so it cannot raise that one.
    """


class SourceLocationQuerySet(models.QuerySet["SourceLocation"]):
    """Queryset for ``SourceLocation``."""

    def live(self) -> SourceLocationQuerySet:
        """Return the places not tombstoned — the set the fetch walks.

        Returns:
            The filtered queryset.

        """
        return self.filter(deleted_at__isnull=True)

    def fetched(self) -> SourceLocationQuerySet:
        """Return the live places the fetch walks — those with weather of their own.

        SNOW-1608: a host's listed place is mirrored so a client learns of
        it, but it borrows the nearest curated forecast, so it is sent with
        ``fetched=False`` and never costs a request.

        Returns:
            The filtered queryset.

        """
        return self.live().filter(fetched=True)

    def tombstoned(self) -> SourceLocationQuerySet:
        """Return the places that were removed, kept so a client learns of it.

        Returns:
            The filtered queryset.

        """
        return self.filter(deleted_at__isnull=False)


class SourceLocation(models.Model):
    """One reference place the service fetches weather for.

    ``latitude``/``longitude`` are exact, as given: never rounded, never
    snapped to a grid. ``elevation_m`` is passed to Open-Meteo so the
    forecast is downscaled to the place's own height; null fetches the
    model cell's mean.

    SNOW-1726: a host may ask for the forecast somewhere else — at the
    measuring station the place shares (``forecast_latitude``,
    ``forecast_longitude``, ``forecast_elevation_m``). The place keeps its
    own coordinate; only the request moves (``forecast_point``).
    """

    id = models.BigAutoField(primary_key=True)
    uuid = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
        help_text="The service's id for this place — Location.source_uuid "
        "on every instance.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    name = models.CharField(
        max_length=120,
        blank=True,
        default="",
        help_text="The place's curated name; empty for an unnamed region centre.",
    )
    latitude = models.FloatField(help_text="Exact WGS-84 latitude.")
    longitude = models.FloatField(help_text="Exact WGS-84 longitude.")
    elevation_m = models.FloatField(
        null=True,
        blank=True,
        help_text="Elevation in metres, passed to the forecast request.",
    )
    document = models.JSONField(
        default=dict,
        blank=True,
        help_text="What else the host curates about the place (its kind, "
        "what3words address, the regions it is the centre of), stored as "
        "handed over and never read here (SNOW-1271).",
    )
    fetched = models.BooleanField(
        default=True,
        help_text="Whether the service fetches this place's weather. False "
        "for a host's listed place nothing curates (SNOW-1608): it is "
        "reference data a client shows, but it borrows a forecast.",
    )
    forecast_latitude = models.FloatField(
        null=True,
        blank=True,
        help_text="Where the forecast is fetched, when not at the place "
        "itself: the latitude of the measuring station it shares "
        "(SNOW-1726). Empty to fetch at the place.",
    )
    forecast_longitude = models.FloatField(
        null=True,
        blank=True,
        help_text="The forecast's longitude, with forecast_latitude "
        "(SNOW-1726). Empty to fetch at the place.",
    )
    forecast_elevation_m = models.FloatField(
        null=True,
        blank=True,
        help_text="The forecast's height in metres, with forecast_latitude "
        "(SNOW-1726). Read only when forecast_latitude is set.",
    )
    deleted_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the place was removed. A tombstone is kept, not "
        "deleted, so a client syncing since then learns of it.",
    )

    objects = SourceLocationQuerySet.as_manager()

    class Meta:
        """Model metadata."""

        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["updated_at", "id"], name="ingest_srcl_keyset"),
        ]

    def __str__(self) -> str:
        """Return ``to_string()``."""
        return self.to_string()

    def forecast_point(self) -> tuple[float, float, float | None]:
        """Return where this place's forecast is fetched (SNOW-1726).

        The override when ``forecast_latitude`` and ``forecast_longitude``
        are both set, with ``forecast_elevation_m``; otherwise the place's
        own coordinate and height.

        Returns:
            ``(latitude, longitude, elevation_m)``.

        """
        if self.forecast_latitude is not None and self.forecast_longitude is not None:
            return (
                self.forecast_latitude,
                self.forecast_longitude,
                self.forecast_elevation_m,
            )
        return self.latitude, self.longitude, self.elevation_m

    def to_string(self) -> str:
        """Return the name (or the coordinate) and the height.

        Format: ``Mont Fort 46.10361,7.29889 @3328m``.

        Returns:
            The description.

        """
        label = self.name or "Unnamed"
        height = "" if self.elevation_m is None else f" @{self.elevation_m:.0f}m"
        gone = " (deleted)" if self.deleted_at is not None else ""
        return f"{label} {self.latitude},{self.longitude}{height}{gone}"


class SourceDocumentQuerySet(models.QuerySet[Any]):
    """Queryset shared by the document tables (``SourcePass``, ``SourceResort``, …)."""

    def live(self) -> SourceDocumentQuerySet:
        """Return the documents not tombstoned.

        Returns:
            The filtered queryset.

        """
        return self.filter(deleted_at__isnull=True)

    def tombstoned(self) -> SourceDocumentQuerySet:
        """Return the documents that were removed, kept so a client learns of it.

        Returns:
            The filtered queryset.

        """
        return self.filter(deleted_at__isnull=False)


class SourceDocument(models.Model):
    """One curated record, held as the JSON document a client applies.

    Abstract: ``SourcePass`` and ``SourceResort`` are the two tables. The
    ``uuid`` is the record's identity on every instance (its
    ``source_uuid``); ``slug`` is a readable label, not a key, so it is
    indexed but not unique. ``content_hash`` is the document's
    ``content_hash()``, and a row is written only when it changes, so
    ``updated_at`` reads as "changed since" for the feed.
    """

    id = models.BigAutoField(primary_key=True)
    uuid = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
        help_text="The service's id for this record — source_uuid on every instance.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    slug = models.SlugField(
        max_length=255, help_text="The record's slug, for reading; not a key."
    )
    document = models.JSONField(help_text="The record, in the shape a client applies.")
    content_hash = models.CharField(
        max_length=64, help_text="sha256 of the document in canonical JSON."
    )
    deleted_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the record was removed. A tombstone is kept, not "
        "deleted, so a client syncing since then learns of it.",
    )

    objects = SourceDocumentQuerySet.as_manager()

    @classmethod
    def changed_document_resets(cls) -> dict[str, Any]:
        """Return the fields to reset when a row's document changes.

        None for a pass, a resort, a segment or a rest zone: the document
        is the whole row. ``SourceSkiTour`` clears what it derived from the old line.
        """
        return {}

    class Meta:
        """Model metadata."""

        abstract = True
        ordering = ["-created_at"]

    def __str__(self) -> str:
        """Return ``to_string()``."""
        return self.to_string()

    def to_string(self) -> str:
        """Return the slug, marked when tombstoned.

        Format: ``verbier`` or ``verbier (deleted)``.

        Returns:
            The description.

        """
        gone = " (deleted)" if self.deleted_at is not None else ""
        return f"{self.slug}{gone}"


class SourcePass(SourceDocument):
    """A season pass: ``{"name": …, "website": …}``."""

    class Meta(SourceDocument.Meta):
        """Model metadata."""

        indexes = [
            models.Index(fields=["updated_at", "id"], name="ingest_srcp_keyset"),
            models.Index(fields=["slug"], name="ingest_srcp_slug"),
        ]
        verbose_name_plural = "source passes"


class SourceResort(SourceDocument):
    """A resort: its fields, region, pin, passes and location roles.

    The document names its places by ``SourceLocation.uuid`` and its passes
    by ``SourcePass.uuid``, so a client resolves every relation through
    ``source_uuid`` and never needs the host's own ids.

    SNOW-1510: the document's ``fields`` carry ``curated``; a client reads
    a document without it as a curated resort, as every resort before it
    was. The service holds the flag and nothing more: which points are
    fetched travels on ``SourceLocation.fetched``.
    """

    class Meta(SourceDocument.Meta):
        """Model metadata."""

        indexes = [
            models.Index(fields=["updated_at", "id"], name="ingest_srcr_keyset"),
            models.Index(fields=["slug"], name="ingest_srcr_slug"),
        ]


class SourceSkiSegment(SourceDocument):
    """One segment of swisstopo's ski-touring network (SNOW-1276).

    The document is ``segment_document()``'s: swisstopo's segment id, its
    discipline (``ski_tour`` or ``ski_snowshoe_tour``), the undocumented
    ``direction``, ``access`` and ``route_info`` codes as published, and the
    line as a WGS84 ``MultiLineString``. Segments meet at shared ends.
    """

    class Meta(SourceDocument.Meta):
        """Model metadata."""

        indexes = [
            models.Index(fields=["updated_at", "id"], name="ingest_srcss_keyset"),
            models.Index(fields=["slug"], name="ingest_srcss_slug"),
        ]


class SourceSkiTour(SourceDocument):
    """One of SAC's named ski tours, as swisstopo publishes it (SNOW-1276).

    The document is ``tour_document()``'s: the SAC ids, the name in four
    languages, the grade, the height gain and time, the summit and the SAC
    links, and the line as a WGS84 ``MultiLineString``. The ``uuid`` is
    swisstopo's own ``route_uuid``.

    SNOW-1316: the service also walks the terrain under the line and holds
    the result beside the document, ``slope_samples`` and ``track_render``,
    so every instance copies one drawing rather than walking 2,941 tours
    itself. ``render_input_fp`` names what the walk was made from (the
    document and the terrain model), so a tour already walked from these
    inputs is never walked again. All three are cleared when the document
    changes (``changed_document_resets``).
    """

    slope_samples = models.JSONField(
        null=True,
        blank=True,
        help_text="The terrain under the line, walked in the tour's order "
        "(track.sac.walk_tour). Null until rendered.",
    )
    track_render = models.JSONField(
        null=True,
        blank=True,
        help_text="The line's drawing (track.render.build_track_render). "
        "Null until rendered, or when it could not be.",
    )
    render_input_fp = models.CharField(
        max_length=64,
        blank=True,
        default="",
        help_text="What the walk was made from: the document's hash and the "
        "terrain model's identity. Blank until rendered.",
    )

    @classmethod
    def changed_document_resets(cls) -> dict[str, Any]:
        """Return the fields a rewritten document clears: its line may have moved."""
        return {"slope_samples": None, "track_render": None, "render_input_fp": ""}

    class Meta(SourceDocument.Meta):
        """Model metadata."""

        indexes = [
            models.Index(fields=["updated_at", "id"], name="ingest_srcst_keyset"),
            models.Index(fields=["slug"], name="ingest_srcst_slug"),
        ]


class SourceRestZone(SourceDocument):
    """One of FOEN's wildlife rest zones (Wildruhezonen), SNOW-1263.

    The document is ``rest_zone_document()``'s: geo.admin's feature id, the
    zone's name, whether it is legally binding or recommended, the
    restriction and protected period as FOEN states them, the canton and its
    rules page, and the polygon as WGS84 GeoJSON. The ``uuid`` is a uuid5 of
    the feature id, so it is the same on every import.
    """

    class Meta(SourceDocument.Meta):
        """Model metadata."""

        indexes = [
            models.Index(fields=["updated_at", "id"], name="ingest_srcrz_keyset"),
            models.Index(fields=["slug"], name="ingest_srcrz_slug"),
        ]


class SourceWeatherQuerySet(models.QuerySet["SourceWeather"]):
    """Queryset for ``SourceWeather``."""

    def on_date(self, observed_on: Any) -> SourceWeatherQuerySet:
        """Return the rows recorded for one calendar day.

        Args:
            observed_on: The day.

        Returns:
            The filtered queryset.

        """
        return self.filter(observed_on=observed_on)


class SourceWeather(models.Model):
    """What was known about one source location on one day.

    The columns are the app's ``Weather`` columns, one for one
    (``WEATHER_COLUMNS``), so applying a row into an instance is a copy.
    One row per place per day (SNOW-1337): a day's row is created when it
    first enters the fetch window, six days out, and refined by every fetch
    until its day passes; ``forecast_on`` is the day of the fetch that last
    wrote it. A past day is never rewritten (``store_source_weather``), and
    ``save()`` re-checks it.
    """

    id = models.BigAutoField(primary_key=True)
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    location = models.ForeignKey(
        SourceLocation,
        on_delete=models.CASCADE,
        related_name="weather",
        help_text="The place this row describes.",
    )
    observed_on = models.DateField(
        db_index=True, help_text="The calendar day this row is OF."
    )
    fetched_at = models.DateTimeField(help_text="When this row was last written.")
    forecast_on = models.DateField(
        help_text=(
            "The day of the fetch that last wrote this row. The lead time is "
            "observed_on - forecast_on: six when the day enters the window, "
            "zero on the day itself."
        ),
    )

    weather_code = models.PositiveSmallIntegerField()
    sunrise = models.DateTimeField()
    sunset = models.DateTimeField()
    temperature_2m_max = models.FloatField(null=True, blank=True)
    temperature_2m_min = models.FloatField(null=True, blank=True)
    apparent_temperature_max = models.FloatField(null=True, blank=True)
    apparent_temperature_min = models.FloatField(null=True, blank=True)
    precipitation_sum = models.FloatField(null=True, blank=True)
    snowfall_sum = models.FloatField(null=True, blank=True)
    precipitation_probability_max = models.PositiveSmallIntegerField(
        null=True, blank=True
    )
    precipitation_hours = models.FloatField(null=True, blank=True)
    wind_speed_10m_max = models.FloatField(null=True, blank=True)
    wind_gusts_10m_max = models.FloatField(null=True, blank=True)
    wind_direction_10m_dominant = models.FloatField(null=True, blank=True)
    uv_index_max = models.FloatField(null=True, blank=True)
    daylight_duration = models.FloatField(null=True, blank=True)
    sunshine_duration = models.FloatField(null=True, blank=True)
    freezing_level_height = models.FloatField(null=True, blank=True)
    hourly = models.JSONField(null=True, blank=True)

    objects = SourceWeatherQuerySet.as_manager()

    class Meta:
        """Model metadata."""

        ordering = ["-observed_on"]
        constraints = [
            models.UniqueConstraint(
                fields=["location", "observed_on"], name="ingest_srcw_one_per_day"
            ),
        ]
        indexes = [
            models.Index(fields=["updated_at", "id"], name="ingest_srcw_keyset"),
        ]
        verbose_name_plural = "source weather"

    def __str__(self) -> str:
        """Return ``to_string()``."""
        return self.to_string()

    def to_string(self) -> str:
        """Return the place, the day and the weather code.

        Returns:
            The description.

        """
        return f"{self.location} {self.observed_on} code={self.weather_code}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Refuse to rewrite a stored row whose day has passed.

        The backstop for a write that never came through
        ``store_source_weather`` — an admin form, a shell session.

        Raises:
            ImmutableSourceWeatherError: The row exists and its day is past.

        """
        if (
            self.pk is not None
            and self.observed_on < timezone.localdate()
            and SourceWeather.objects.filter(pk=self.pk).exists()
        ):
            raise ImmutableSourceWeatherError(
                f"SourceWeather({self.location_id}, {self.observed_on}) is past "
                "and cannot be rewritten."
            )
        super().save(*args, **kwargs)


# The columns a weather row carries beyond its key — identical on
# ``SourceWeather`` and the app's ``Weather``, so an apply is a copy of these.
WEATHER_COLUMNS: tuple[str, ...] = (
    "fetched_at",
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
    "hourly",
    "forecast_on",
)


class SourceDayRatingQuerySet(models.QuerySet["SourceDayRating"]):
    """Queryset for ``SourceDayRating``."""

    def stale(self, version: int) -> SourceDayRatingQuerySet:
        """Return the rows computed under an older day-rating rule.

        Args:
            version: The current ``DAY_RATING_VERSION``.

        Returns:
            The filtered queryset.

        """
        return self.filter(version__lt=version)


class SourceDayRating(models.Model):
    """The danger range one region's governing bulletin gives one day.

    The service's ``RegionDayRating`` (SNOW-1270): the same columns, keyed by
    the region's EAWS code and naming the bulletin by its id, so nothing
    here points into an instance's tables. Written only when a value
    changes, so ``updated_at`` reads as "changed since" for the feed.
    """

    id = models.BigAutoField(primary_key=True)
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    region_code = models.CharField(max_length=32, help_text="EAWS code, e.g. CH-4115.")
    date = models.DateField()
    bulletin_id = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="The governing bulletin; empty when none rates the day.",
    )
    min_rating = models.CharField(max_length=16)
    min_subdivision = models.CharField(max_length=8, blank=True, default="")
    max_rating = models.CharField(max_length=16)
    max_subdivision = models.CharField(max_length=8, blank=True, default="")
    am_rating = models.CharField(max_length=16, null=True, blank=True)
    am_subdivision = models.CharField(max_length=8, blank=True, default="")
    pm_rating = models.CharField(max_length=16, null=True, blank=True)
    pm_subdivision = models.CharField(max_length=8, blank=True, default="")
    source = models.CharField(max_length=16, blank=True, default="")
    bands = models.JSONField(null=True, blank=True)
    version = models.PositiveSmallIntegerField(
        help_text="DAY_RATING_VERSION the row was computed under."
    )

    objects = SourceDayRatingQuerySet.as_manager()

    class Meta:
        """Model metadata."""

        ordering = ["-date", "region_code"]
        constraints = [
            models.UniqueConstraint(
                fields=["region_code", "date"], name="ingest_srcdr_region_date"
            ),
        ]
        indexes = [
            models.Index(fields=["updated_at", "id"], name="ingest_srcdr_keyset"),
        ]

    def __str__(self) -> str:
        """Return ``to_string()``."""
        return self.to_string()

    def to_string(self) -> str:
        """Return the region, the day and the range, e.g. ``CH-4115 2026-01-02 2–3``.

        Returns:
            The description.

        """
        return f"{self.region_code} {self.date} {self.min_rating}–{self.max_rating}"


class SourceTendencyQuerySet(models.QuerySet["SourceTendency"]):
    """Queryset for ``SourceTendency``."""

    def for_day(self, day: date) -> SourceTendencyQuerySet:
        """Return the tendencies that forecast one day.

        Args:
            day: The target day.

        Returns:
            The filtered queryset.

        """
        return self.filter(target_date=day)


class SourceTendency(models.Model):
    """SLF's tendency bulletin for one region: the level it expects next.

    SLF publishes it at 16:00 with the evening bulletin, valid from 16:00
    the next day, so it looks one day further ahead than any bulletin
    (SNOW-999). It is not a ``SourceBulletin``: nothing that rates a day or
    picks a day's bulletin reads it
    (``docs/decisions/a-tendency-is-not-a-bulletin.md``).

    ``rating`` and ``subdivision`` use ``SourceDayRating``'s vocabulary
    (a rating key, ``no_rating`` included; ``+``, ``=`` or ``-``).
    ``hazard_text`` is the avalanche problems' comments as published, in
    the feed's language. Written only when ``content_hash`` changes, so
    ``updated_at`` reads as "changed since" for the feed. A row pulled from
    another instance's feed carries no CAAML (``caaml`` is ``{}``) and the
    hash it was served with.
    """

    id = models.BigAutoField(primary_key=True)
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    bulletin_id = models.CharField(max_length=255, unique=True)
    caaml = models.JSONField(
        default=dict,
        blank=True,
        help_text="The tendency bulletin's CAAML as fetched; {} on a row "
        "pulled from another instance's feed, which serves none.",
    )
    content_hash = models.CharField(
        max_length=64,
        help_text="sha256 of the CAAML in canonical JSON; a re-fetch that "
        "matches it writes nothing.",
    )
    fetched_at = models.DateTimeField(
        help_text="When this content was fetched — the last time it changed."
    )
    issued_at = models.DateTimeField(help_text="The CAAML's publicationTime.")
    valid_from = models.DateTimeField(help_text="The CAAML's validTime.startTime.")
    target_date = models.DateField(
        db_index=True,
        help_text="The day the tendency forecasts (target_day_for_valid_from).",
    )
    region_codes = models.JSONField(
        default=list,
        blank=True,
        help_text="The EAWS region codes the CAAML covers, sorted.",
    )
    rating = models.CharField(
        max_length=16,
        help_text="The highest danger rating key, or no_rating.",
    )
    subdivision = models.CharField(
        max_length=8,
        blank=True,
        default="",
        help_text="+, = or -; empty when SLF gives none.",
    )
    hazard_text = models.TextField(
        blank=True,
        default="",
        help_text="The avalanche problems' comments, in feed order, joined "
        "by a blank line.",
    )

    objects = SourceTendencyQuerySet.as_manager()

    class Meta:
        """Model metadata."""

        ordering = ["-target_date", "bulletin_id"]
        indexes = [
            models.Index(fields=["updated_at", "id"], name="ingest_srct_keyset"),
        ]
        verbose_name_plural = "source tendencies"

    def __str__(self) -> str:
        """Return ``to_string()``."""
        return self.to_string()

    def level(self) -> str:
        """Return the rating with its subdivision, e.g. ``moderate +``.

        Returns:
            The rating key, followed by the subdivision when there is one.

        """
        return f"{self.rating} {self.subdivision}".strip()

    def to_string(self) -> str:
        """Return the regions, the day and the level.

        Format: ``CH-5122 2026-12-25 considerable +``.

        Returns:
            The description.

        """
        regions = ",".join(self.region_codes) or "no region"
        return f"{regions} {self.target_date} {self.level()}"
