"""
apps/regions/models.py — Region-hierarchy and resort reference-data models.

Defines four concrete reference-data models:
  - MajorRegion: L1 EAWS region (e.g. "CH-4" Valais). Hand-maintained
    reference data; geometry derived from the union of descendant L4
    polygons.
  - SubRegion: L2 EAWS region (e.g. "CH-41" Lower Valais). Hand-maintained
    reference data; FK ``major`` to its parent L1; geometry derived.
  - MicroRegion: SLF avalanche warning region — the L4 EAWS micro-region
    (e.g. "CH-4115"). FK ``subregion`` to its parent L2. Fixture-backed
    reference data; unknown region_ids seen during ingest raise rather
    than being auto-created.
  - Resort: ski resorts mapped to their SLF avalanche warning region.

Bulletin-derived models (PipelineRun, Bulletin, RegionBulletin,
RegionDayRating) live in ``apps.bulletins.models``.

Each model uses a custom Manager + QuerySet pair so that domain-specific
query methods live on the queryset and are accessible via both
``Model.objects`` and chained querysets.

Keep business logic out of models.
"""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING, Any, TypedDict

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify

from apps.core.models import BaseModel

if TYPE_CHECKING:
    from apps.locations.models import Location

# Validates a "MM-DD" month-day string, e.g. "12-01" — used for the
# hand-curated typical season open/close fields on Resort. Blank values are
# allowed: Django skips validators on empty strings.
MONTH_DAY_VALIDATOR = RegexValidator(
    r"^(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$",
    "Enter a month-day as MM-DD, e.g. 12-01.",
)

# ---------------------------------------------------------------------------
# EAWS region hierarchy
# ---------------------------------------------------------------------------
#
# EAWS (European Avalanche Warning Services) identifies avalanche warning
# regions with an N-digit code per level, with each digit narrowing the
# scope (e.g. "CH-4" → major, "CH-41" → sub, "CH-4115" → micro/warning).
#
# Snowdesk models three tiers as first-class rows:
#
#   L1  MajorRegion  prefix CH-4      ("Valais")
#   L2  SubRegion    prefix CH-41     ("Lower Valais")
#   L4  MicroRegion  region_id CH-4115 (the SLF warning region)
#
# L3 is skipped — in practice the layer is thin (often 1–2 micro-regions
# per L3 group) and can be derived from ``region_id[:6]`` if ever needed.
#
# All three models are fixture-backed and treated as static reference
# data. ``MicroRegion`` is NOT auto-created at bulletin-ingest time (see
# ``apps.bulletins.services.apply._get_region``); an unknown
# ``region_id`` in an inbound bulletin raises ``UnknownRegionError`` so a
# human can update the fixtures.
#
# L1 and L2 geometry (``centre``, ``bbox``, ``boundary``) is derived —
# pre-computed once by ``refresh_eaws_fixtures`` from the union of the
# L4 children and stored in the fixture. Never computed at request time.


class Centre(TypedDict):
    """Geographic centre point.

    Returned by ``MicroRegion.centre`` and related JSON-field reads.
    """

    lat: float
    lon: float


def region_geometry_fields(region: str = "", *, area: bool = True) -> tuple[str, ...]:
    """Return the lookups of a region's geometry, for ``QuerySet.defer``.

    A region's outline and its offline tile list are large JSON documents,
    and ``select_related`` decodes one copy per row it joins. A query that
    joins a region for its name defers these.

    Args:
        region: The lookup path from the queryset's model to its
            ``MicroRegion`` (``"region"``), or ``""`` when it is the model.
        area: Whether the query also joins ``subregion__major``, whose
            outlines are then included.

    Returns:
        The field lookups to pass to ``defer``.

    """
    prefix = f"{region}__" if region else ""
    fields = [f"{prefix}boundary", f"{prefix}basemap_download"]
    if area:
        fields += [
            f"{prefix}subregion__boundary",
            f"{prefix}subregion__major__boundary",
        ]
    return tuple(fields)


class MajorRegionQuerySet(models.QuerySet["MajorRegion"]):
    """Custom queryset for MajorRegion."""

    def get_by_natural_key(self, prefix: str) -> MajorRegion:
        """Look up a MajorRegion by its prefix for fixture deserialisation."""
        return self.get(prefix=prefix)


class MajorRegion(BaseModel):
    """
    L1 EAWS region — e.g. "CH-4" Valais.

    Hand-maintained reference data; one row per major region. Geometry
    fields are derived from the union of descendant L4 polygons by
    ``refresh_eaws_fixtures`` and stored in the fixture.
    """

    prefix = models.CharField(
        max_length=12,
        unique=True,
        db_index=True,
        help_text="EAWS L1 prefix, e.g. 'CH-4' or 'AT-02' or 'IT-32-BZ'.",
    )
    country = models.CharField(
        max_length=2,
        db_index=True,
        help_text="ISO-3166-1 alpha-2 country code, e.g. 'CH'.",
    )
    name_native = models.CharField(
        max_length=100,
        help_text=(
            "Region name in the locally dominant language "
            "(German / French / Italian for Switzerland)."
        ),
    )
    name_en = models.CharField(
        max_length=100,
        blank=True,
        help_text="English name where SLF publishes one; blank otherwise.",
    )
    centre = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            'Derived geographic centre as {"lon": float, "lat": float}. '
            "Computed by refresh_eaws_fixtures from the union of L4 children."
        ),
    )
    bbox = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            "Derived bounding box as [min_lon, min_lat, max_lon, max_lat]. "
            "Computed by refresh_eaws_fixtures from the union of L4 children."
        ),
    )
    boundary = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            "Derived outer boundary as a GeoJSON Polygon or MultiPolygon. "
            "Computed by refresh_eaws_fixtures from the union of L4 children."
        ),
    )
    display_on_map = models.BooleanField(
        default=True,
        help_text=(
            "Whether this major region appears on the public map. "
            "Set to False to hide it from the L1/L2/L4 GeoJSON endpoints "
            "while keeping bulletin pages accessible at their canonical URLs."
        ),
    )

    objects = MajorRegionQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["prefix"]
        verbose_name = "EAWS major region"
        verbose_name_plural = "EAWS major regions"

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return f"{self.prefix} — {self.name_native}"

    def to_string(self) -> str:
        """Return a concise canonical string (prefix + native name)."""
        return f"{self.prefix} {self.name_native}"

    def natural_key(self) -> tuple[str]:
        """Return the natural key for serialisation (prefix)."""
        return (self.prefix,)


class SubRegionQuerySet(models.QuerySet["SubRegion"]):
    """Custom queryset for SubRegion."""

    def get_by_natural_key(self, prefix: str) -> SubRegion:
        """Look up a SubRegion by its prefix for fixture deserialisation."""
        return self.get(prefix=prefix)


class SubRegion(BaseModel):
    """
    L2 EAWS region — e.g. "CH-41" Lower Valais.

    Hand-maintained reference data; one row per sub-region. ``major`` is
    the parent L1 major region. Geometry fields are derived from the
    union of descendant L4 polygons by ``refresh_eaws_fixtures``.
    """

    prefix = models.CharField(
        max_length=16,
        unique=True,
        db_index=True,
        help_text="EAWS L2 prefix, e.g. 'CH-41' or 'AT-02-14' or 'IT-32-BZ-15'.",
    )
    major = models.ForeignKey(
        MajorRegion,
        on_delete=models.PROTECT,
        related_name="subregions",
    )
    name_native = models.CharField(
        max_length=100,
        help_text=(
            "Region name in the locally dominant language "
            "(German / French / Italian for Switzerland)."
        ),
    )
    name_en = models.CharField(
        max_length=100,
        blank=True,
        help_text="English name where SLF publishes one; blank otherwise.",
    )
    centre = models.JSONField(null=True, blank=True)
    bbox = models.JSONField(null=True, blank=True)
    boundary = models.JSONField(null=True, blank=True)

    objects = SubRegionQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["prefix"]
        verbose_name = "EAWS sub-region"
        verbose_name_plural = "EAWS sub-regions"

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return f"{self.prefix} — {self.name_native}"

    def to_string(self) -> str:
        """Return a concise canonical string (prefix + native name)."""
        return f"{self.prefix} {self.name_native}"

    def natural_key(self) -> tuple[str]:
        """Return the natural key for serialisation (prefix)."""
        return (self.prefix,)


# ---------------------------------------------------------------------------
# MicroRegionNeighbour — explicit through model for the self-referential M2M
# ---------------------------------------------------------------------------


class MicroRegionNeighbour(models.Model):
    """Explicit through model for the MicroRegion.neighbours self-referential M2M."""

    from_microregion = models.ForeignKey(
        "MicroRegion",
        on_delete=models.CASCADE,
        related_name="+",
    )
    to_microregion = models.ForeignKey(
        "MicroRegion",
        on_delete=models.CASCADE,
        related_name="+",
    )

    class Meta:
        """Model metadata."""

        unique_together = [("from_microregion", "to_microregion")]


# ---------------------------------------------------------------------------
# MicroRegion (L4 EAWS micro-region / SLF warning region)
# ---------------------------------------------------------------------------


class MicroRegionQuerySet(models.QuerySet["MicroRegion"]):
    """Custom queryset for MicroRegion."""

    def get_by_natural_key(self, region_id: str) -> MicroRegion:
        """Look up a MicroRegion by its region_id for fixture deserialization."""
        return self.get(region_id=region_id)

    def with_area(self) -> MicroRegionQuerySet:
        """Join each region's subregion and major region, without geometry.

        For a query that names regions. Reading ``boundary`` or
        ``basemap_download`` on a row costs a query, so one that draws a
        region uses ``select_related`` instead.
        """
        return self.select_related("subregion__major").defer(*region_geometry_fields())


class MicroRegion(BaseModel):
    """
    An EAWS avalanche warning micro-region (e.g. "CH-4115" or "FR-68").

    Conceptually the **L4 EAWS micro-region** — the leaf of the EAWS
    hierarchy. For Swiss regions, the parent ``SubRegion`` happens to share
    the first five characters of ``region_id`` (e.g. ``"CH-41"``), and the
    grand-parent ``MajorRegion`` the first four (e.g. ``"CH-4"``). This
    slicing convention is **Swiss-specific and not enforced** — French rows
    use EAWS canonical IDs such as ``"FR-68"`` which deliberately break the
    pattern. The ``subregion`` FK is always authoritative; never navigate the
    hierarchy by slicing ``region_id``.

    Treated as static, fixture-backed reference data. Unknown ``region_id``
    values encountered during bulletin ingest raise ``UnknownRegionError``
    rather than being silently auto-created — the data source is
    authoritative and surprises should surface as errors so the fixtures
    can be updated deliberately.
    """

    region_id = models.CharField(
        max_length=64,
        unique=True,
        db_index=True,
        help_text="SLF region identifier, e.g. 'CH-4115'.",
    )
    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255, unique=True)
    subregion = models.ForeignKey(
        SubRegion,
        on_delete=models.PROTECT,
        related_name="micro_regions",
        help_text=(
            "Parent L2 sub-region. Set via the fixture's natural-key list. "
            "Swiss rows conventionally share a ``region_id[:5]`` prefix with "
            "this sub-region; French rows set the FK explicitly — the slicing "
            "convention is Swiss-only and not enforced."
        ),
    )
    centre = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            'Geographic centre of the region as {"lon": float, "lat": float}. '
            "Stored as JSON; uses WGS 84 coordinates."
        ),
    )
    centroid_elevation_m = models.FloatField(
        null=True,
        blank=True,
        help_text=(
            "Ground elevation in metres at this region's centroid — the "
            "point centre_from_bbox(boundary) resolves to. Fixture data "
            "(SNOW-771), resolved once against Open-Meteo by "
            "refresh_eaws_fixtures rather than per environment. It is the "
            "only part of a centroid that cannot be derived offline, which "
            "is why it is stored while the coordinate is not."
        ),
    )
    centroid_location = models.ForeignKey(
        "locations.Location",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="micro_regions",
        help_text=(
            "The Location at this region's centroid, which the bulletin "
            "page reads its forecast through (SNOW-696). Derived, and "
            "durable since PR #758: no deploy loads a fixture any more, so "
            "nothing NULLs this column. It was wiped on every deploy while "
            "build.sh reloaded the EAWS fixtures, because loaddata resets "
            "every column a fixture does not carry (SNOW-771). Null on a "
            "region an operator has not yet run "
            "link_region_centroid_locations against; that command derives "
            "it offline from ``boundary`` and ``centroid_elevation_m``."
        ),
    )
    boundary = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            "Region boundary as a GeoJSON Polygon geometry object "
            '({"type": "Polygon", "coordinates": [...]}). '
            "Stored as JSON rather than a PostGIS geometry type."
        ),
    )
    basemap_download = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            "Precomputed offline-basemap tile coverage for this region "
            "(regions.services.basemap_tiles.MICRO_BAND), populated by "
            "`manage.py compute_basemap_download --commit` via "
            "basemap_tiles.build_region_blob, which clips the bbox derived "
            "from `boundary` (MicroRegion has no stored bbox field) down to "
            "the tiles within one margin tile of the real boundary "
            "(SNOW-583). {band, count, mb, over_ceiling, centre_tile, z} — "
            '`z` is {"<z>": {"<y>": [xmin, xmax]}}, not the rectangular '
            '{"<z>": [xmin, xmax, ymin, ymax]} the custom-area download '
            "still uses — see regions/services/basemap_tiles.py for the "
            "shape. Never computed at request time; region geometry is "
            "static reference data so this never changes once computed."
        ),
    )
    neighbours: models.ManyToManyField[MicroRegion, MicroRegionNeighbour] = (
        models.ManyToManyField(
            "self",
            through="MicroRegionNeighbour",
            symmetrical=True,
            blank=True,
            help_text=(
                "Geographic neighbours — other regions whose polygons share "
                "a border with this one. Computed at fixture-build time from "
                "the boundary geometry (see build_switzerland_fixture); "
                "not maintained at runtime."
            ),
        )
    )

    objects = MicroRegionQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["region_id"]
        verbose_name = "EAWS micro-region"
        verbose_name_plural = "EAWS micro-regions"

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return f"{self.region_id} — {self.name}"

    def to_string(self) -> str:
        """Return a concise canonical string (region_id + name)."""
        return f"{self.region_id} {self.name}"

    def natural_key(self) -> tuple[str]:
        """Return the natural key for serialization (region_id)."""
        return (self.region_id,)

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Auto-generate slug from region_id if not set."""
        if not self.slug:
            self.slug = slugify(self.region_id)
        super().save(*args, **kwargs)

    def centre_point(self) -> tuple[float, float] | None:
        """Return this region's centre as a ``(latitude, longitude)`` pair.

        The single reader of a micro-region's centre. Prefers
        ``centroid_location``, which is the anchor the estate is built on
        (SNOW-696) and the thing weather hangs off, and falls back to
        parsing the ``centre`` JSON column when the FK is still null.

        **The fallback is transitional and deliberate.** ``build.sh``
        migrates on every deploy, so this code reaches an environment
        before anyone runs ``link_region_centroid_locations`` against it.
        Reading the FK alone would blank the bulletin page's JSON-LD
        geo and drop every region out of MCP nearby-search for the whole
        gap. The fallback closes it, and goes when the ``centre`` column
        does — which is its own ticket, because all 149 CH rows in
        ``fixtures/eaws_CH.json`` still carry a ``centre`` key and
        ``loaddata`` rejects an unrecognised field.

        ``centre`` is written by ``refresh_eaws_fixtures`` as
        ``{"lon": float, "lat": float}`` and is not schema-guaranteed, so a
        region whose fixture predates the field — or whose polygon could
        not be reduced — reads as ``None`` rather than raising.

        Callers that touch this in a loop should
        ``select_related("centroid_location")``, or the FK read is an N+1.

        Returns:
            The ``(latitude, longitude)`` pair, or None when the region has
            neither a centroid location nor a usable ``centre``.

        """
        location = self.centroid_location
        if location is not None:
            return (location.latitude, location.longitude)
        centre = self.centre
        if not isinstance(centre, dict):
            return None
        latitude = centre.get("lat")
        longitude = centre.get("lon")
        if not isinstance(latitude, int | float) or not isinstance(
            longitude, int | float
        ):
            return None
        return (float(latitude), float(longitude))

    @property
    def major_region(self) -> MajorRegion:
        """Return the L1 major region this region belongs to."""
        return self.subregion.major

    @property
    def canonical_region_id(self) -> str:
        """Lowercase, hyphen-normalised ``region_id`` for URL paths.

        ``region_id`` is stored case-preserved (e.g. ``"CH-4115"``) so
        the SLF identifier round-trips through the API exactly as it
        arrived. URLs always use the slugified form so callers and
        search engines see a single canonical path per region.
        """
        return slugify(self.region_id)

    @property
    def name_slug(self) -> str:
        """Slugified region name for the second URL path component.

        Re-derived from ``self.name`` on every access rather than from
        the stored ``slug`` field — that field is auto-generated from
        ``region_id`` (e.g. ``"ch-4115"``), not from the name. Computing
        from the name keeps the URL human-readable
        (``/ch-4115/brunig-lungern/``).
        """
        return slugify(self.name)

    def get_absolute_url(self, target_date: datetime.date | None = None) -> str:
        """Return the canonical bulletin URL for this region.

        Two distinct canonical forms (SNOW-99):

        * ``target_date is None`` (default) → form 2
          ``/<region_id>/<slug>/``. The "today" / evergreen URL — its
          rendered content shifts as the calendar advances, and search
          engines index it as a single live page.
        * ``target_date`` set to a date → form 3
          ``/<region_id>/<slug>/<YYYY-MM-DD>/``. The historical URL
          for that specific calendar day; once the date is past the
          rendered content is fixed.

        Both forms always use the lowercased ``region_id`` and the
        name-derived slug so callers and search engines see one
        canonical URL per (region [, day]).

        SNOW-1612: reversed against ``ROOT_URLCONF``, so the admin, served
        on its own host's URL conf, can still name the public page.
        """
        if target_date is None:
            return reverse(
                "public:bulletin",
                kwargs={
                    "region_id": self.canonical_region_id,
                    "slug": self.name_slug,
                },
                urlconf=settings.ROOT_URLCONF,
            )
        return reverse(
            "public:bulletin_date",
            kwargs={
                "region_id": self.canonical_region_id,
                "slug": self.name_slug,
                "date_str": target_date.isoformat(),
            },
            urlconf=settings.ROOT_URLCONF,
        )


# ---------------------------------------------------------------------------
# RegionAlias
# ---------------------------------------------------------------------------


class RegionAliasQuerySet(models.QuerySet["RegionAlias"]):
    """Custom queryset for RegionAlias."""

    def get_by_natural_key(self, region_id: str, alias_text: str) -> RegionAlias:
        """Look up a RegionAlias by its (region_id, alias_text) natural key."""
        return self.get(region__region_id=region_id, alias_text=alias_text)


class RegionAlias(BaseModel):
    """
    A hand-curated alternate name for a MicroRegion.

    Covers, for example, a French/German exonym pair that shares no
    letters with the canonical name ("Sitten" for "Sion", "Coire" for
    "Chur"). Fuzzy matching (``apps.mcp_server.resolvers.search_places``) already
    tolerates accents, typos, punctuation, and whitespace variance, but
    cannot bridge two names that share almost no characters. This table
    is the curated escape hatch for that narrow case — deliberately
    minimal (no ``language`` or ``source`` field; those were scoped out
    of SNOW-409) since the only consumer is the fuzzy-search candidate
    pool, which only needs a name to index.
    """

    region = models.ForeignKey(
        MicroRegion,
        on_delete=models.PROTECT,
        related_name="aliases",
        help_text="The MicroRegion this alias resolves to.",
    )
    alias_text = models.CharField(
        max_length=100,
        help_text="An alternate name for the region, e.g. a French/German exonym.",
    )

    objects = RegionAliasQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        constraints = [
            models.UniqueConstraint(
                fields=["region", "alias_text"], name="unique_region_alias"
            )
        ]
        ordering = ["alias_text"]
        verbose_name = "region alias"
        verbose_name_plural = "region aliases"

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()

    def to_string(self) -> str:
        """Return a concise canonical string (alias_text + arrow + region_id)."""
        return f"{self.alias_text} → {self.region.region_id}"

    def natural_key(self) -> tuple[str, str]:
        """Return the natural key for serialisation (region_id, alias_text)."""
        return (self.region.region_id, self.alias_text)

    natural_key.dependencies = ["regions.microregion"]  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# Pass
# ---------------------------------------------------------------------------


class PassQuerySet(models.QuerySet["Pass"]):
    """Custom queryset for Pass."""

    def by_slugs(self) -> dict[str, "Pass"]:
        """Return every pass keyed by its slug, the key the resort sheet uses."""
        return {ski_pass.slug: ski_pass for ski_pass in self}

    def reference_data(self) -> "PassQuerySet":
        """Return the passes carrying the reference-data service's uuid (SNOW-1271).

        Returns:
            Filtered queryset of passes with a ``source_uuid``.

        """
        return self.filter(source_uuid__isnull=False)


class Pass(BaseModel):
    """
    A season pass sold across several resorts, such as the Magic Pass.

    Reference data that groups resorts; it is never a gate on them. A
    group on the Magic Pass can still plan a day in Zermatt, so a pass
    only filters the map and the resort picker (SNOW-1083). Which resorts
    a pass covers is ``Resort.passes``, read from the ``passes`` column of
    ``apps/regions/data/resorts.tsv`` by the pass's ``slug``.
    """

    name = models.CharField(
        max_length=100,
        unique=True,
        help_text="The pass's own name, e.g. Magic Pass.",
    )
    slug = models.SlugField(
        max_length=50,
        unique=True,
        help_text=(
            "The key the resort sheet's passes column uses, e.g. magic-pass. "
            "Renaming it breaks every sheet row that names it."
        ),
    )
    website = models.URLField(
        blank=True,
        help_text="The pass's own site, where its resort list is published.",
    )
    source_uuid = models.UUIDField(
        null=True,
        blank=True,
        unique=True,
        help_text=(
            "The reference-data service's id for this pass (SourcePass.uuid, "
            "SNOW-1271). On production, the pass's own uuid, set by "
            "mirror_reference_data."
        ),
    )

    objects = PassQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["name"]
        verbose_name_plural = "passes"

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()

    def to_string(self) -> str:
        """Return the pass's name."""
        return self.name


# ---------------------------------------------------------------------------
# Resort
# ---------------------------------------------------------------------------


class ResortQuerySet(models.QuerySet):
    """Custom queryset for Resort."""

    def reference_data(self) -> "ResortQuerySet":
        """Return the resorts carrying the reference-data service's uuid (SNOW-1271).

        Returns:
            Filtered queryset of resorts with a ``source_uuid``.

        """
        return self.filter(source_uuid__isnull=False)

    def geocoded(self) -> "ResortQuerySet":
        """Return only resorts with a map pin (SNOW-1144).

        The pin is the resort's ``Location``. **Transitional:** a resort
        with both mirrored ``latitude``/``longitude`` set but no
        ``location`` yet also counts, so the window between the deploy and
        the operator's ``link_resort_locations --commit`` backfill drops no
        resort off the map, MCP or favouriting. Read the coordinate through
        ``Resort.pin_coordinates``, which applies the same fallback.
        SNOW-1147 removes the fallback along with the columns, leaving
        ``location__isnull=False``.
        """
        return self.filter(
            models.Q(location__isnull=False)
            | models.Q(latitude__isnull=False, longitude__isnull=False)
        )

    def with_area(self) -> "ResortQuerySet":
        """Join each resort's region, subregion and major region, without geometry.

        What naming a resort's region, area and country needs. Joining with
        a plain ``select_related`` decodes three outlines and a tile list
        per resort: 147 ms against 10 ms for 337 resorts.
        """
        return self.select_related("region__subregion__major").defer(
            *region_geometry_fields("region")
        )

    def unlinked(self) -> "ResortQuerySet":
        """Return resorts with a coordinate but no pin ``Location`` yet.

        The silent gap SNOW-885 exists to detect, redefined by SNOW-1144. A
        resort's pin is now its ``location`` FK and ``set_resort_pin`` writes
        it on every save, so the only way to have coordinates and no
        ``Location`` is a row pinned before the column existed — exactly the
        set ``link_resort_locations --commit`` backfills, and that its
        ``--check`` flag names.

        A resort with NO coordinates is deliberately not here. It cannot be
        linked at all, so it is a known backlog rather than a silent failure,
        and folding the two together would bury the one in the other.

        Returns:
            Filtered queryset of coordinate-bearing resorts with no location.

        """
        return self.filter(
            latitude__isnull=False, longitude__isnull=False, location__isnull=True
        )

    def standing_at(self, location: Location) -> "ResortQuerySet":
        """Return the resorts a location stands for, its pinned resort first.

        A location is a resort's when it is that resort's pin
        (``Resort.location``, SNOW-1144) or a curated point one links to
        through ``ResortLocation``. The pin outranks a link — it is where
        the resort *is* — and name breaks ties so the answer is stable.
        Callers take ``.first()`` to name an anonymous location by the
        resort it stands for; one query.

        Args:
            location: The ``Location`` being described.

        Returns:
            Ordered queryset of matching resorts, pinned resort first.

        """
        return (
            self.filter(
                models.Q(location=location)
                | models.Q(resort_locations__location=location)
            )
            .annotate(
                pin_rank=models.Case(
                    models.When(location=location, then=models.Value(0)),
                    default=models.Value(1),
                    output_field=models.IntegerField(),
                )
            )
            .order_by("pin_rank", "name")
        )

    def needs_geocoding(self) -> "ResortQuerySet":
        """Return resorts missing coords or flagged for review."""
        return self.filter(
            models.Q(latitude__isnull=True)
            | models.Q(longitude__isnull=True)
            | models.Q(needs_review=True)
        )

    def resorts(self) -> "ResortQuerySet":
        """Return only rows that are actually ski resorts (SNOW-544).

        Every surface that renders "a resort" — the map's resort layer,
        the region's resort list, the resort detail page — wants this,
        not the unfiltered table.
        """
        return self.filter(kind=Resort.Kind.RESORT)

    def touring(self) -> "ResortQuerySet":
        """Return only lift-less touring terrain (SNOW-544)."""
        return self.filter(kind=Resort.Kind.TOURING_TERRAIN)

    def curated(self) -> "ResortQuerySet":
        """Return the curated resorts — those with weather of their own (SNOW-1510).

        A curated resort has had its facts checked and buys its own forecast:
        its pin and its ``ResortLocation`` points are ``Location.objects.
        fetched()``. The opposite of ``listed()``.
        """
        return self.filter(curated=True)

    def listed(self) -> "ResortQuerySet":
        """Return the listed resorts nobody has curated yet (SNOW-1510).

        A listed resort is on every resort surface — search, the map, its
        page — but is promised only its pin, its region and a forecast
        borrowed from the nearest fetched point
        (``docs/decisions/a-resort-is-listed-before-it-is-curated.md``).
        """
        return self.filter(curated=False)

    def live(self) -> "ResortQuerySet":
        """Return the resorts that are not retired (SNOW-1404).

        ``Resort.objects`` already applies this; it is here for a queryset
        that starts from ``Resort.all_objects``.
        """
        return self.filter(retired_at__isnull=True)

    def retired(self) -> "ResortQuerySet":
        """Return the retired resorts (SNOW-1404).

        Only meaningful on ``Resort.all_objects`` — ``Resort.objects``
        holds no retired row, so this is always empty there.
        """
        return self.filter(retired_at__isnull=False)


_ResortManagerBase = models.Manager.from_queryset(ResortQuerySet)


class LiveResortManager(_ResortManagerBase["Resort", ResortQuerySet]):
    """``Resort.objects`` — every resort that is not retired (SNOW-1404).

    The default manager, so every surface that reads ``Resort.objects``
    or a reverse relation (``region.resorts``) leaves a retired resort out
    without being edited. ``Resort.all_objects`` is the unfiltered table,
    for the write paths, the admin and the feed; it is also the model's
    base manager, so following a foreign key (``favourite.resort``) always
    finds the row.
    """

    def get_queryset(self) -> ResortQuerySet:
        """Return the live resorts."""
        return super().get_queryset().live()


class Resort(BaseModel):
    """
    A ski resort linked to an SLF avalanche warning region.

    Curated reference data; not populated by the data pipeline. Allows
    users to look up bulletins by well-known resort names (e.g.
    "Crans-Montana") rather than official region identifiers.

    Unlike the EAWS region models, these rows are **editable data owned by
    each environment's database** — no deploy reloads them (see
    ``docs/decisions/resorts-are-editable-data.md``). Three write paths:

    * the admin, for one-off corrections;
    * the edit-resorts mode on the public map (``?edit=resorts``,
      superuser-only since SNOW-724), which populates the geocoding fields;
    * ``manage.py import_resorts --commit``, which reconciles the table
      against the curated sheet at ``apps/regions/data/resorts.tsv``.

    ``apps/regions/data/resorts.tsv`` is the only file that describes a
    resort (SNOW-817); run ``manage.py dump_resorts_sheet --commit`` to
    refresh it after a session of edits, or those edits reach no other
    worktree.

    """

    class GeocodeSource(models.TextChoices):
        """How a resort's coordinates were obtained (SNOW-582: UPPER CASE storage).

        ``MANUAL`` — an operator placed the pin via the in-map editor.
        ``AUTO`` — reserved for a future automated geocoder; not currently
        written by any code path.
        ``IMPORT`` — the coordinate arrived as sheet data via
        ``import_resorts`` and is flagged ``needs_review`` rather than
        stamped as an operator-confirmed placement.
        """

        MANUAL = "MANUAL", "Manual"
        AUTO = "AUTO", "Auto"
        IMPORT = "IMPORT", "Import"

    class Kind(models.TextChoices):
        """What a row actually is (SNOW-544).

        The sheet grew as one row per SLF micro-region with a
        representative place name typed into ``name``, so it accumulated
        entries that are real avalanche terrain but not resorts — high
        passes, side valleys, glacier basins with no lifts at all
        (Grimsel, Klausenpass, Zervreila, Val S-charl).

        They matter to a bulletin product and should not be deleted, but
        rendering them as resort pins is a lie. Before this field the
        sheet's only verdict was ``NOT_A_SKI_RESORT``, which means
        delete — there was no way to say "keep, but not as a resort".
        """

        RESORT = "RESORT", "Ski resort"
        TOURING_TERRAIN = "TOURING_TERRAIN", "Touring terrain"

    class Tier(models.TextChoices):
        """How prominently a resort draws on the map (SNOW-543).

        Every resort pin used to be the same dot, so Zermatt and a
        one-lift village hill read as equally important.

        The resort-tiering review's substantive finding is that **scale
        is the wrong axis**: plotting top lift elevation against piste km
        puts the interesting resorts in the upper-left quadrant — small
        areas high in the Alps (Avers, Bivio, Arolla) that carry far more
        avalanche decision-making per visitor than a large low resort.
        Piste km alone would rank them last.

        So the tier is **stored and curated**, not derived. A formula can
        get the big resorts right but has no way to promote a place that
        is interesting beyond what its numbers say — which, for a
        bulletin product, is most of the interesting ones.
        """

        CORE = "CORE", "Core"
        STANDARD = "STANDARD", "Standard"
        MINOR = "MINOR", "Minor"

    class RetiredReason(models.TextChoices):
        """Why a resort was retired (SNOW-1404).

        Retirement is a state, never a deletion: the row, its pin, its
        curated locations and every favourite pointing at it are kept, and
        ``restore`` brings it back. These are the sheet's ``status``
        values, so the sheet and the database speak one vocabulary.
        """

        NOT_A_SKI_RESORT = "NOT_A_SKI_RESORT", "Not a ski resort"
        DUPLICATE = "DUPLICATE", "Duplicate"
        CLOSED = "CLOSED", "Closed"
        OTHER = "OTHER", "Other"

    name = models.CharField(max_length=255)
    slug = models.SlugField(
        max_length=255,
        unique=True,
        blank=True,
        help_text=(
            "URL identifier — /resorts/<slug>/ — and the id resorts.geojson "
            "emits (SNOW-796). Minted from the name the first time the row is "
            "saved and NEVER regenerated on rename: the resort page is an "
            "indexed landing page, so a changed slug is a broken URL."
        ),
    )
    source_uuid = models.UUIDField(
        null=True,
        blank=True,
        unique=True,
        help_text=(
            "The reference-data service's id for this resort "
            "(SourceResort.uuid, SNOW-1271). On production, the resort's own "
            "uuid, set by mirror_reference_data."
        ),
    )
    kind = models.CharField(
        max_length=20,
        choices=Kind.choices,
        default=Kind.RESORT,
        help_text=(
            "RESORT for a lift-served ski area; TOURING_TERRAIN for "
            "avalanche terrain with no lifts, which is kept for its "
            "bulletin relevance but excluded from every resort surface."
        ),
    )
    tier = models.CharField(
        max_length=20,
        choices=Tier.choices,
        default=Tier.STANDARD,
        help_text=(
            "How prominently this resort draws on the map. Curated, not "
            "derived — CORE is for a resort that carries real avalanche "
            "decision-making, which is as often a small high area as a "
            "large domain. STANDARD is the default."
        ),
    )
    name_alt = models.CharField(
        max_length=255,
        blank=True,
        help_text="Alternative or marketing name for the resort.",
    )
    region = models.ForeignKey(
        MicroRegion,
        on_delete=models.CASCADE,
        related_name="resorts",
    )
    canton = models.CharField(
        max_length=5,
        blank=True,
        help_text=(
            "Swiss canton abbreviation, e.g. 'VS', 'GR'. Required for a resort "
            "in Switzerland and blank everywhere else (SNOW-1509): outside "
            "Switzerland the area is the EAWS major region's name, read from "
            "the region, not stored here."
        ),
    )
    notes = models.TextField(blank=True)

    latitude = models.FloatField(
        null=True,
        blank=True,
        help_text=(
            "Mirror of location.latitude, kept in step by set_resort_pin "
            "during the SNOW-1144 transition. Read Resort.pin_coordinates."
        ),
    )
    longitude = models.FloatField(
        null=True,
        blank=True,
        help_text=(
            "Mirror of location.longitude, kept in step by set_resort_pin "
            "during the SNOW-1144 transition. Read Resort.pin_coordinates."
        ),
    )
    location = models.ForeignKey(
        "locations.Location",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="pinned_resorts",
        help_text=(
            "The resort's map pin, as a Location (SNOW-1144) — the row its "
            "weather hangs off. Written only by "
            "apps.regions.services.resort_pin.set_resort_pin, which reuses "
            "the row and moves it in place when the pin moves, so its "
            "Weather history stays attached. Null on a resort with no pin."
        ),
    )
    geocode_source = models.CharField(
        max_length=16,
        choices=GeocodeSource.choices,
        blank=True,
        default="",
    )
    geocode_confidence = models.FloatField(null=True, blank=True)
    geocoded_at = models.DateTimeField(null=True, blank=True)
    needs_review = models.BooleanField(default=False)
    operator_name = models.CharField(
        max_length=255,
        blank=True,
        help_text="Operating company name, hand-curated (not from any feed).",
    )
    website = models.URLField(
        blank=True,
        help_text="Official resort website, hand-curated (not from any feed).",
    )
    why_it_matters = models.CharField(
        max_length=255,
        blank=True,
        help_text=(
            "One curated sentence on why a backcountry skier should care "
            "about this resort — terrain, access, reputation. Not a "
            "marketing blurb and not derivable from the numeric columns."
        ),
    )
    num_lifts = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text="Number of lifts.",
    )
    num_runs = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text="Number of piste runs.",
    )
    total_piste_km = models.FloatField(
        null=True,
        blank=True,
        help_text="Total piste length in kilometres.",
    )
    base_elevation_m = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text="Base elevation in metres.",
    )
    top_elevation_m = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text="Top elevation in metres.",
    )
    typical_season_open = models.CharField(
        max_length=5,
        blank=True,
        validators=[MONTH_DAY_VALIDATOR],
        help_text="Typical season opening as month-day, e.g. 12-01.",
    )
    typical_season_close = models.CharField(
        max_length=5,
        blank=True,
        validators=[MONTH_DAY_VALIDATOR],
        help_text="Typical season closing as month-day, e.g. 04-30.",
    )
    passes: models.ManyToManyField[Pass, Any] = models.ManyToManyField(
        Pass,
        blank=True,
        related_name="resorts",
        help_text=(
            "The season passes this resort is sold on (SNOW-1083). A pass "
            "only groups resorts — every resort is a place to plan a day "
            "whether or not it is on one. Where a pass sells one domain the "
            "sheet splits into villages, every village row carries the pass."
        ),
    )
    curated = models.BooleanField(
        default=True,
        help_text=(
            "Whether staff have curated this resort (SNOW-1510). A curated "
            "resort's pin and points fetch their own weather; an uncurated "
            "one is listed — on the map, search and its page — and borrows "
            "the nearest fetched forecast. Every resort before SNOW-1510 is "
            "curated."
        ),
    )
    retired_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "When the resort was retired (SNOW-1404). A retired resort is "
            "left out of every public surface and answers 410 Gone, but "
            "the row and everything pointing at it are kept. Null when live."
        ),
    )
    retired_reason = models.CharField(
        max_length=20,
        choices=RetiredReason.choices,
        blank=True,
        help_text="Why it was retired. Blank exactly when retired_at is null.",
    )
    retired_note = models.TextField(
        blank=True,
        help_text="Free-text detail on the retirement, e.g. the source.",
    )
    objects = LiveResortManager()
    all_objects = ResortQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["name"]
        # Following a foreign key to a retired resort must still find it:
        # a favourite keeps its resort, a ResortLocation its owner.
        base_manager_name = "all_objects"
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(retired_at__isnull=True, retired_reason="")
                    | (
                        models.Q(retired_at__isnull=False)
                        & ~models.Q(retired_reason="")
                    )
                ),
                name="resort_retired_at_and_reason_together",
            ),
        ]

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()

    def to_string(self) -> str:
        """Return a concise canonical string (name + region_id)."""
        return f"{self.name} ({self.region.region_id})"

    @property
    def is_retired(self) -> bool:
        """Return True when the resort is retired (SNOW-1404)."""
        return self.retired_at is not None

    @property
    def country(self) -> str:
        """Return the resort's ISO country code, read from its region (SNOW-1509).

        The country is the EAWS major region's, through
        ``region.subregion.major`` — callers that read it per row
        ``select_related("region__subregion__major")``.

        Returns:
            The upper-cased two-letter code, e.g. ``"CH"`` or ``"AT"``.

        """
        return self.region.subregion.major.country.upper()

    def clean(self) -> None:
        """Refuse a retirement date without a reason, or a reason without one.

        Raises:
            ValidationError: When only one of the pair is set.

        """
        super().clean()
        if (self.retired_at is None) != (not self.retired_reason):
            raise ValidationError(
                {
                    "retired_reason": (
                        "A retired resort needs both a retirement date and a "
                        "reason; a live one has neither."
                    )
                }
            )

    @property
    def pin_coordinates(self) -> tuple[float, float] | None:
        """Return the resort's pin as ``(latitude, longitude)``, or None.

        The one accessor every reader uses (SNOW-1144). The pin
        ``Location``'s coordinate when ``location`` is set — callers
        ``select_related("location")`` to keep this query-free — and
        otherwise, **transitionally**, the mirrored ``latitude`` /
        ``longitude`` of a resort pinned before the column existed and not
        yet backfilled. ``Resort.objects.geocoded()`` applies the same
        rule. SNOW-1147 removes the fallback along with the columns.

        Returns:
            The coordinate pair, or None when the resort has no pin.

        """
        if self.location is not None:
            return (self.location.latitude, self.location.longitude)
        if self.latitude is not None and self.longitude is not None:
            return (self.latitude, self.longitude)
        return None

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Persist the row, minting ``slug`` from ``name`` on first save.

        Only an EMPTY slug is filled in — a rename never regenerates it
        (``docs/decisions/no-integer-pks-in-urls.md``: the page is indexed,
        and a changed slug is a broken URL). Every creation path — the
        admin, the ``?edit=resorts`` panel, ``import_resorts`` — comes
        through here, so none can mint a row with no slug. Rows that
        pre-date the column were filled by a one-time backfill (SNOW-796).
        """
        if not self.slug:
            self.slug = unique_resort_slug(self.name)
        super().save(*args, **kwargs)

    def get_absolute_url(self, target_date: datetime.date | None = None) -> str:
        """Return the resort-page URL — ``/resorts/<slug>/``, or a day's.

        The slug is the resort's whole identity in the URL (SNOW-796): no
        primary key, no name-derived suffix to keep in step with the name.
        A day other than today is ``/resorts/<slug>/<YYYY-MM-DD>/``
        (SNOW-1164); today, or no day, is the bare URL.

        Args:
            target_date: The day the page should show, or None for today.

        Returns:
            The URL path, reversed against ``ROOT_URLCONF`` (SNOW-1612) so
            the admin's own host can still name it.

        """
        if target_date is None or target_date == timezone.localdate():
            return reverse(
                "public:resort",
                kwargs={"slug": self.slug},
                urlconf=settings.ROOT_URLCONF,
            )
        return reverse(
            "public:resort_date",
            kwargs={"slug": self.slug, "date_str": target_date.isoformat()},
            urlconf=settings.ROOT_URLCONF,
        )


def unique_resort_slug(name: str) -> str:
    """Return the slug a resort called ``name`` should take.

    ``slugify(name)`` when no row holds it; otherwise the first free
    ``-2``, ``-3``… suffix. All curated resorts slugify distinctly today,
    so the suffix is for a future import or a hand-created duplicate, and
    it is applied at creation only — an existing slug is never rewritten.

    Args:
        name: The resort's display name.

    Returns:
        A slug no other resort row currently holds.

    """
    base = slugify(name) or "resort"
    taken = set(
        Resort.all_objects.filter(slug__startswith=base).values_list("slug", flat=True)
    )
    candidate = base
    suffix = 2
    while candidate in taken:
        candidate = f"{base}-{suffix}"
        suffix += 1
    return candidate
