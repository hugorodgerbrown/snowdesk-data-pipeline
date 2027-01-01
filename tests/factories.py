"""
tests/factories.py — FactoryBoy factories for all Snowdesk models.

Each model has a corresponding factory that produces valid instances with
sensible defaults. Use these in tests to avoid brittle fixture data.

Factories are parameterised with their model type
(e.g. ``DjangoModelFactory[MicroRegion]``) so that mypy infers the correct
return type when calling ``MicroRegionFactory.create(...)`` — no casts needed at
call sites.
"""

import datetime
import gzip
import secrets
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC
from typing import Any

import factory
from django.contrib.auth.models import User
from django.utils import timezone as django_timezone
from oauth2_provider.models import (
    AccessToken,
    Application,
    RefreshToken,
    set_token_value,
)

from apps.accounts.models import Account, PasskeyCredential, PushSubscription
from apps.bulletins.models import (
    Bulletin,
    BulletinAlert,
    BulletinGrouping,
    BulletinShare,
    BulletinShareClick,
    PipelineRun,
    PowderAlert,
    PowderSendDay,
    RegionBulletin,
    RegionDayRating,
)
from apps.bulletins.services.day_rating import (
    DAY_RATING_VERSION,
    target_day_for_valid_from,
)
from apps.bulletins.services.render_model import (
    RENDER_MODEL_VERSION,
    build_render_model,
    danger_levels_column,
)
from apps.core.models import CommandRun, Lease, RequestLog, TunableValue
from apps.downloads.models import DownloadArea
from apps.favourites.models import Favourite
from apps.feedback.models import FeedbackMessage
from apps.ingest.models import (
    SourceBulletin,
    SourceDayRating,
    SourceLocation,
    SourcePass,
    SourceResort,
    SourceRestZone,
    SourceSkiSegment,
    SourceSkiTour,
    SourceTendency,
    SourceWeather,
    content_hash,
)
from apps.locations.models import (
    Location,
    PlaceCandidate,
    PlaceSuggestion,
    ResortLocation,
)
from apps.map.models import FeedBody, Map3dDeviceTest
from apps.observations.models import FieldObservation
from apps.regions.models import (
    MajorRegion,
    MicroRegion,
    Pass,
    RegionAlias,
    Resort,
    SubRegion,
)
from apps.regions.services.basemap_tiles import MICRO_BAND, build_blob
from apps.routes.models import RestZone, Route, RouteShare, SkiSegment, SkiTour
from apps.social.models import SocialPost
from apps.trips.models import TrackShare, Trip, TripParticipant
from apps.weather.models import (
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
from track.lifts import ride_ranges_m
from track.render import build_track_render
from track.slope_samples import stride_coordinates
from track.timing import strip_time
from track.trim import line_length_m

# A small representative Alpine bbox (roughly Valais) used as
# MicroRegionFactory's ``basemap_download`` default — SNOW-521's rework
# needs a valid blob on every factory-built MicroRegion so pytest/API
# tests exercise the ``download`` property without each test
# hand-building one. Not derived from the factory's own
# ``bbox``/``boundary`` (those default to None/unset and are set
# explicitly per test where geometry matters) — this is a canned,
# schema-valid placeholder, independent of the actual geometry.
_FACTORY_BASEMAP_BBOX = [7.0, 46.0, 8.0, 47.5]


class PipelineRunFactory(factory.django.DjangoModelFactory[PipelineRun]):
    """Factory for PipelineRun instances."""

    class Meta:
        """Factory metadata."""

        model = PipelineRun

    triggered_by = "test"
    status = PipelineRun.Status.PENDING


class MajorRegionFactory(factory.django.DjangoModelFactory[MajorRegion]):
    """Factory for MajorRegion (L1) instances."""

    class Meta:
        """Factory metadata."""

        model = MajorRegion
        django_get_or_create = ("prefix",)

    prefix = factory.Sequence(lambda n: f"CH-{n % 9 + 1}")
    country = "CH"
    name_native = factory.LazyAttribute(lambda obj: f"Major {obj.prefix}")
    name_en = factory.LazyAttribute(lambda obj: f"Major {obj.prefix}")
    display_on_map = True


class SubRegionFactory(factory.django.DjangoModelFactory[SubRegion]):
    """Factory for SubRegion (L2) instances."""

    class Meta:
        """Factory metadata."""

        model = SubRegion
        django_get_or_create = ("prefix",)

    prefix = factory.Sequence(lambda n: f"CH-{n % 9 + 1}{n % 3 + 1}")
    major = factory.SubFactory(
        MajorRegionFactory,
        prefix=factory.LazyAttribute(lambda obj: obj.factory_parent.prefix[:4]),
    )
    name_native = factory.LazyAttribute(lambda obj: f"Sub {obj.prefix}")
    name_en = factory.LazyAttribute(lambda obj: f"Sub {obj.prefix}")


class MicroRegionFactory(factory.django.DjangoModelFactory[MicroRegion]):
    """Factory for MicroRegion (L4 EAWS micro-region) instances."""

    class Meta:
        """Factory metadata."""

        model = MicroRegion

    region_id = factory.Sequence(lambda n: f"CH-{1000 + n}")
    name = factory.LazyAttribute(lambda obj: f"Region {obj.region_id}")
    slug = factory.LazyAttribute(lambda obj: obj.region_id.lower().replace("-", "-"))
    subregion = factory.SubFactory(
        SubRegionFactory,
        prefix=factory.LazyAttribute(lambda obj: obj.factory_parent.region_id[:5]),
    )
    centre = factory.LazyFunction(lambda: {"lon": 7.5, "lat": 46.8})
    boundary = None
    basemap_download = factory.LazyFunction(
        lambda: build_blob(_FACTORY_BASEMAP_BBOX, *MICRO_BAND)
    )


# SNOW-1509: the region factories above build a Swiss chain (their prefixes
# slice ``region_id`` into ``CH-…``), so a resort outside Switzerland needs
# the chain built explicitly. A counter keeps each micro-region id unique.
_NON_SWISS_REGION_SEQUENCE = iter(range(1, 1_000_000))


def non_swiss_micro_region(
    country: str = "AT",
    major_prefix: str = "AT-07",
    name_en: str = "Tyrol",
    **kwargs: Any,
) -> MicroRegion:
    """Create a MicroRegion under a non-Swiss major and sub-region (SNOW-1509).

    The major region is got or created on ``major_prefix`` (the factory's
    ``django_get_or_create``), so two calls with the same prefix share it,
    and with it the area a resort there is grouped under.

    Args:
        country: The major region's ISO country code, e.g. ``"AT"``.
        major_prefix: Its EAWS L1 prefix, e.g. ``"AT-07"`` or ``"FR-1"``.
        name_en: Its English name — the resort's area, e.g. ``"Tyrol"``.
        **kwargs: Passed to ``MicroRegionFactory.create`` (``boundary`` …).

    Returns:
        The new micro-region.

    """
    major = MajorRegionFactory.create(
        prefix=major_prefix, country=country, name_en=name_en, name_native=name_en
    )
    subregion = SubRegionFactory.create(prefix=f"{major_prefix}-S", major=major)
    n = next(_NON_SWISS_REGION_SEQUENCE)
    kwargs.setdefault("region_id", f"{major_prefix}-{n:04d}")
    return MicroRegionFactory.create(subregion=subregion, **kwargs)


class PassFactory(factory.django.DjangoModelFactory[Pass]):
    """
    Factory for Pass instances (SNOW-1083).

    Gets or creates on ``slug``, so a test that also runs ``import_resorts``
    (which creates ``magic-pass`` from ``passes.tsv``) reuses the row rather
    than colliding with it.
    """

    class Meta:
        """Factory metadata."""

        model = Pass
        django_get_or_create = ("slug",)

    name = factory.Sequence(lambda n: f"Pass {n}")
    slug = factory.Sequence(lambda n: f"pass-{n}")
    website = ""


def _resort_pin_location(resort: Any) -> Location | None:
    """Return an anonymous Location at a factory resort's pin, if it has one.

    Mirrors the invariant ``set_resort_pin`` maintains (SNOW-1144): a full
    coordinate pair means a ``Location`` at exactly that point.

    Args:
        resort: The factory's resolver for the resort being built.

    Returns:
        The new Location, or ``None`` when the pair is incomplete.

    """
    if resort.latitude is None or resort.longitude is None:
        return None
    return LocationFactory.create(
        anonymous=True, latitude=resort.latitude, longitude=resort.longitude
    )


class ResortFactory(factory.django.DjangoModelFactory[Resort]):
    """
    Factory for Resort instances.

    The ``geocoded`` trait sets ``latitude``/``longitude`` to representative
    coordinates (46.1, 7.4) plus ``geocode_source="MANUAL"``, so
    ``ResortFactory.create(geocoded=True)`` builds a resort that
    ``Resort.objects.geocoded()`` can pick up.

    ``slug`` is deliberately not declared here: ``Resort.save()`` mints it
    from ``name`` (SNOW-796), and a test that creates two resorts with the
    same name gets ``-2`` suffixed rather than an IntegrityError.

    ``location`` (SNOW-1144) follows the coordinate, as ``set_resort_pin``
    keeps it in production: a resort created with both ``latitude`` and
    ``longitude`` gets an anonymous ``Location`` at that point, and one
    without a full pair gets none. Pass ``location=`` explicitly to override.

    The ``retired`` trait (SNOW-1404) retires the resort as ``CLOSED``, now.
    """

    class Meta:
        """Factory metadata."""

        model = Resort

    class Params:
        """Traits for common variations."""

        geocoded = factory.Trait(
            latitude=46.1,
            longitude=7.4,
            geocode_source=Resort.GeocodeSource.MANUAL,
        )
        # SNOW-1404: a soft-deleted resort — kept, off every public surface.
        retired = factory.Trait(
            retired_at=factory.LazyFunction(django_timezone.now),
            retired_reason=Resort.RetiredReason.CLOSED,
        )

    name = factory.Sequence(lambda n: f"Resort {n}")
    name_alt = ""
    region = factory.SubFactory(MicroRegionFactory)
    canton = "VS"
    notes = ""
    latitude = None
    longitude = None
    location = factory.LazyAttribute(_resort_pin_location)
    geocode_source = ""
    geocode_confidence = None
    geocoded_at = None
    needs_review = False
    operator_name = ""
    website = ""
    why_it_matters = ""
    tier = Resort.Tier.STANDARD
    # SNOW-1510: every resort before it was curated; pass curated=False
    # for a listed one.
    curated = True
    num_lifts = None
    num_runs = None
    total_piste_km = None
    base_elevation_m = None
    top_elevation_m = None
    typical_season_open = ""
    typical_season_close = ""


class RegionAliasFactory(factory.django.DjangoModelFactory[RegionAlias]):
    """Factory for RegionAlias instances."""

    class Meta:
        """Factory metadata."""

        model = RegionAlias

    region = factory.SubFactory(MicroRegionFactory)
    alias_text = factory.Sequence(lambda n: f"Alias {n}")


class BulletinFactory(factory.django.DjangoModelFactory[Bulletin]):
    """Factory for Bulletin instances."""

    class Meta:
        """Factory metadata."""

        model = Bulletin
        skip_postgeneration_save = True

    class Params:
        """Factory traits.

        ``raw_data`` is the CAAML Feature envelope a test describes the
        bulletin by. It is not a column (SNOW-1337: a ``Bulletin`` keeps no
        CAAML); ``built=True`` stores the render model ``build_render_model``
        makes from it, at the current version — what ingest serves. A read
        path never rebuilds a stale model (SNOW-1342), so a test that hands
        over CAAML and expects it rendered asks for this. A test that needs
        the CAAML itself (a raw surface) creates the ``SourceBulletin`` too.
        """

        raw_data = factory.LazyFunction(dict)
        built = factory.Trait(
            render_model=factory.LazyAttribute(
                lambda obj: build_render_model(
                    (obj.raw_data or {}).get("properties", {})
                )
            ),
            render_model_version=RENDER_MODEL_VERSION,
        )

    bulletin_id = factory.Sequence(lambda n: f"bulletin-{n:04d}")
    source = Bulletin.Source.SLF
    render_model = factory.LazyFunction(lambda: {"version": 0, "traits": []})
    render_model_version = 0
    issued_at = factory.Faker("date_time_this_year", tzinfo=UTC)
    valid_from = factory.LazyAttribute(lambda obj: obj.issued_at)
    valid_to = factory.LazyAttribute(lambda obj: obj.issued_at)
    target_date = factory.LazyAttribute(
        lambda obj: target_day_for_valid_from(obj.valid_from)
    )
    # Read off the render model, as upsert_bulletin writes it (SNOW-1341).
    danger_levels = factory.LazyAttribute(
        lambda obj: danger_levels_column(obj.render_model)
    )
    lang = "en"
    unscheduled = False
    pipeline_run = factory.SubFactory(PipelineRunFactory)

    @factory.post_generation
    def held(
        obj: Bulletin,
        create: bool,
        extracted: Mapping[str, Any] | None,
        **kwargs: Any,
    ) -> None:
        """Hold ``held`` (CAAML properties) as the bulletin's SourceBulletin.

        A ``Bulletin`` keeps no CAAML (SNOW-1337): the raw surfaces and the
        instance rebuild read it from ingest's ``SourceBulletin`` by
        ``bulletin_id``. ``BulletinFactory.create(held={...})`` writes that
        row, so a test reads as one bulletin with its CAAML.
        """
        if create and extracted is not None:
            SourceBulletinFactory.create(
                bulletin_id=obj.bulletin_id, caaml=dict(extracted)
            )


class SourceBulletinFactory(factory.django.DjangoModelFactory[SourceBulletin]):
    """Factory for ingest's SourceBulletin (SNOW-1250).

    The hash is computed from the CAAML, as ``store_bulletin`` computes it,
    so a factory row and a fetched one compare alike.
    """

    class Meta:
        """Factory metadata."""

        model = SourceBulletin

    bulletin_id = factory.Sequence(lambda n: f"source-bulletin-{n:04d}")
    provider = SourceBulletin.Provider.SLF
    caaml = factory.LazyAttribute(lambda obj: {"bulletinID": obj.bulletin_id})
    pdf_url = ""
    content_hash = factory.LazyAttribute(lambda obj: content_hash(obj.caaml))
    fetched_at = factory.LazyFunction(django_timezone.now)


class SourceLocationFactory(factory.django.DjangoModelFactory[SourceLocation]):
    """Factory for ingest's SourceLocation — a reference place (SNOW-1253)."""

    class Meta:
        """Factory metadata."""

        model = SourceLocation

    name = factory.Sequence(lambda n: f"Station {n}")
    latitude = factory.Sequence(lambda n: 46.0 + n * 0.001)
    longitude = factory.Sequence(lambda n: 7.0 + n * 0.001)
    elevation_m = 2000.0


class SourceDayRatingFactory(factory.django.DjangoModelFactory[SourceDayRating]):
    """Factory for ingest's SourceDayRating — the service's day rating (SNOW-1270)."""

    class Meta:
        """Factory metadata."""

        model = SourceDayRating

    region_code = "CH-4115"
    date = factory.LazyFunction(lambda: datetime.date(2026, 1, 2))
    min_rating = "considerable"
    max_rating = "considerable"
    source = "SLF"
    version = DAY_RATING_VERSION


class SourceTendencyFactory(factory.django.DjangoModelFactory[SourceTendency]):
    """Factory for ingest's SourceTendency — SLF's tendency bulletin (SNOW-999)."""

    class Meta:
        """Factory metadata."""

        model = SourceTendency

    bulletin_id = factory.Sequence(lambda n: f"slf-tendency-{n:04d}")
    content_hash = factory.Sequence(lambda n: f"{n:064x}")
    fetched_at = factory.LazyFunction(
        lambda: datetime.datetime(2026, 12, 23, 16, 5, tzinfo=UTC)
    )
    issued_at = factory.LazyFunction(
        lambda: datetime.datetime(2026, 12, 23, 16, 0, tzinfo=UTC)
    )
    valid_from = factory.LazyFunction(
        lambda: datetime.datetime(2026, 12, 24, 16, 0, tzinfo=UTC)
    )
    target_date = factory.LazyFunction(lambda: datetime.date(2026, 12, 25))
    region_codes = factory.LazyFunction(lambda: ["CH-5122"])
    rating = "considerable"
    subdivision = "+"
    hazard_text = "Die Gefahr von trockenen Lawinen steigt an."


class SourcePassFactory(factory.django.DjangoModelFactory[SourcePass]):
    """Factory for ingest's SourcePass — a season pass's document (SNOW-1271)."""

    class Meta:
        """Factory metadata."""

        model = SourcePass

    slug = factory.Sequence(lambda n: f"pass-{n}")
    document = factory.LazyAttribute(
        lambda obj: {"name": obj.slug.title(), "website": ""}
    )
    content_hash = factory.LazyAttribute(lambda obj: content_hash(obj.document))


class SourceResortFactory(factory.django.DjangoModelFactory[SourceResort]):
    """Factory for ingest's SourceResort — a resort's document (SNOW-1271)."""

    class Meta:
        """Factory metadata."""

        model = SourceResort

    slug = factory.Sequence(lambda n: f"resort-{n}")
    document = factory.LazyAttribute(
        lambda obj: {
            "fields": {"name": obj.slug.title()},
            "region": "CH-1111",
            "location": None,
            "passes": [],
            "locations": [],
        }
    )
    content_hash = factory.LazyAttribute(lambda obj: content_hash(obj.document))


def _ski_line(n: int) -> dict[str, Any]:
    """A short line near the Silvrettahütte, offset by ``n`` (SNOW-1276)."""
    lon, lat = 10.05 + n * 0.001, 46.85
    return {
        "type": "MultiLineString",
        "coordinates": [[[lon, lat], [lon + 0.002, lat + 0.001]]],
    }


def _rest_zone_polygon(n: int) -> dict[str, Any]:
    """A small square near the Silvrettahütte, offset by ``n`` (SNOW-1263)."""
    lon, lat = 10.05 + n * 0.01, 46.86
    ring = [[lon, lat], [lon + 0.005, lat], [lon + 0.005, lat + 0.005], [lon, lat]]
    return {"type": "MultiPolygon", "coordinates": [[ring]]}


def _ring_edge(geometry: dict[str, Any], axis: int, pick: Any) -> float:
    """One edge of a MultiPolygon's first ring: ``pick`` over ``axis``."""
    return float(pick(point[axis] for point in geometry["coordinates"][0][0]))


def rest_zone_document(n: int) -> dict[str, Any]:
    """A rest-zone document as ``rest_zone_document()`` builds it (SNOW-1263)."""
    return {
        "feature_id": 30000 + n,
        "name": f"Zone {n}",
        "binding": True,
        "status": {"de": "rechtsverbindlich", "fr": "contraignant", "it": "vincolante"},
        "restriction_code": "R20",
        "restriction": {"de": "Zutrittsverbot", "fr": "Interdiction", "it": "Divieto"},
        "period": "21.12. - 30.04.",
        "basis": "Nutzungsplanung",
        "decided": "2001",
        "note": "",
        "canton": "GR",
        "url": None,
        "geometry": _rest_zone_polygon(n),
    }


class SourceRestZoneFactory(factory.django.DjangoModelFactory[SourceRestZone]):
    """Factory for ingest's SourceRestZone — one FOEN rest zone (SNOW-1263)."""

    class Meta:
        """Factory metadata."""

        model = SourceRestZone

    slug = factory.Sequence(lambda n: f"zone-{n}-{30000 + n}")
    document = factory.Sequence(rest_zone_document)
    content_hash = factory.LazyAttribute(lambda obj: content_hash(obj.document))


class SourceSkiSegmentFactory(factory.django.DjangoModelFactory[SourceSkiSegment]):
    """Factory for ingest's SourceSkiSegment — one network segment (SNOW-1276)."""

    class Meta:
        """Factory metadata."""

        model = SourceSkiSegment

    slug = factory.Sequence(lambda n: f"segment-{n}")
    document = factory.Sequence(
        lambda n: {
            "segment_id": n,
            "discipline": "ski_tour",
            "direction": 0,
            "access": 0,
            "route_info": 1,
            "geometry": _ski_line(n),
        }
    )
    content_hash = factory.LazyAttribute(lambda obj: content_hash(obj.document))


class SourceSkiTourFactory(factory.django.DjangoModelFactory[SourceSkiTour]):
    """Factory for ingest's SourceSkiTour — one SAC tour (SNOW-1276)."""

    class Meta:
        """Factory metadata."""

        model = SourceSkiTour

    slug = factory.Sequence(lambda n: f"piz-buin-{n}")
    document = factory.Sequence(
        lambda n: {
            "sac_id": 1000 + n,
            "sac_tour_id": None,
            "route_number": "",
            "source": "swisstopo_sac",
            "source_text": "©swisstopo",
            "name": f"Piz Buin {n}",
            "names": {"de": f"Piz Buin {n}", "fr": "", "it": "", "en": ""},
            "difficulty": 4,
            "grade": "PD",
            "grades": {"de": "WS", "fr": "PD", "it": "PD", "en": "PD"},
            "ascent_m": 1100,
            "ascent_time_min": 240,
            "ascent_time_label": "04:00 h",
            "descent_m": None,
            "target_name": "Piz Buin",
            "target_altitude_m": 3312,
            "urls": {"en": "https://www.sac-cas.ch/en/"},
            "geometry": _ski_line(n),
        }
    )
    content_hash = factory.LazyAttribute(lambda obj: content_hash(obj.document))


class SourceWeatherFactory(factory.django.DjangoModelFactory[SourceWeather]):
    """Factory for ingest's SourceWeather — one place-day (SNOW-1253).

    Defaults to today, the writable day, as ``WeatherFactory`` does.
    """

    class Meta:
        """Factory metadata."""

        model = SourceWeather

    location = factory.SubFactory(SourceLocationFactory)
    observed_on = factory.LazyFunction(django_timezone.localdate)
    fetched_at = factory.LazyFunction(django_timezone.now)
    weather_code = 3
    sunrise = factory.LazyFunction(
        lambda: django_timezone.now().replace(hour=6, minute=30)
    )
    sunset = factory.LazyFunction(
        lambda: django_timezone.now().replace(hour=18, minute=45)
    )
    temperature_2m_max = 4.5
    temperature_2m_min = -2.0
    snowfall_sum = 1.2
    hourly = None
    # The day of the fetch that wrote it: today for today and a day ahead,
    # the day itself for a past one (lead time zero, SNOW-1337).
    forecast_on = factory.LazyAttribute(
        lambda row: min(row.observed_on, django_timezone.localdate())
    )


class RegionBulletinFactory(factory.django.DjangoModelFactory[RegionBulletin]):
    """Factory for RegionBulletin instances."""

    class Meta:
        """Factory metadata."""

        model = RegionBulletin

    bulletin = factory.SubFactory(BulletinFactory)
    region = factory.SubFactory(MicroRegionFactory)
    region_name_at_time = factory.LazyAttribute(lambda obj: obj.region.name)


class RegionDayRatingFactory(factory.django.DjangoModelFactory[RegionDayRating]):
    """Factory for RegionDayRating instances.

    Defaults ``min_rating`` to the same value as ``max_rating`` (uniform day)
    so existing tests that only set one field continue to work without change.

    ``source`` defaults to the model's blank default (empty string).
    ``bands`` defaults to the model's null default (None, meaning no
    elevation-band breakdown — the ALBINA-only field).

    ``am_rating`` and ``pm_rating`` default to ``None`` (no time split), mirroring
    the model defaults.
    """

    class Meta:
        """Factory metadata."""

        model = RegionDayRating

    region = factory.SubFactory(MicroRegionFactory)
    date = factory.LazyFunction(lambda: datetime.date.today())
    min_rating = RegionDayRating.Rating.LOW
    min_subdivision = ""
    max_rating = RegionDayRating.Rating.LOW
    max_subdivision = ""
    am_rating = None
    am_subdivision = ""
    pm_rating = None
    pm_subdivision = ""
    source_bulletin = None
    version = DAY_RATING_VERSION
    source = ""
    bands = None


class LocationFactory(factory.django.DjangoModelFactory[Location]):
    """
    Factory for Location instances.

    Defaults to a **named, curated** location, because that is the case
    almost every test is about — the anonymous rows SNOW-704 and SNOW-709
    mint are the exception, and the ``anonymous`` trait produces one.

    ``elevation_m`` is left null by default, matching a freshly imported
    row: it is resolved out-of-band via an Open-Meteo elevation call. The
    ``resolved`` trait supplies it for tests that need a location whose
    height is already known.
    """

    class Meta:
        """Factory metadata."""

        model = Location

    class Params:
        """Traits for common variations."""

        # A location minted from a favourite or an observation: no name and
        # no kind, because naming is a curation act.
        anonymous = factory.Trait(name="", kind="")
        # Elevation filled in, as after an out-of-band resolution pass.
        resolved = factory.Trait(elevation_m=1500.0)
        # SNOW-1608: a listed place — a named village staff added without
        # curating it into a resort.
        place = factory.Trait(kind=Location.KIND.VILLAGE, listed=True)

    name = factory.Sequence(lambda n: f"Location {n}")
    kind = Location.KIND.PEAK
    latitude = 46.1
    longitude = 7.4
    # SNOW-1609: set on a place approved from the candidate list only.
    osm_id = None
    alt_names = factory.LazyFunction(list)


class PlaceCandidateFactory(factory.django.DjangoModelFactory[PlaceCandidate]):
    """
    Factory for PlaceCandidate instances (SNOW-1609).

    Defaults to a pending village with no resort match, in a fresh Swiss
    micro-region. The point is inside ``_SQUARE``-style test polygons
    (46.2 N, 7.2 E) so a test that gives its region a boundary can reuse it.
    """

    class Meta:
        """Factory metadata."""

        model = PlaceCandidate

    osm_id = factory.Sequence(lambda n: f"node/{1000 + n}")
    name = factory.Sequence(lambda n: f"Village {n}")
    alt_names = factory.LazyFunction(list)
    latitude = 46.2
    longitude = 7.2
    settlement = PlaceCandidate.SETTLEMENT.VILLAGE
    qualified_by = "lift within 300 m"
    nearest_lift_name = "Télécabine"
    nearest_lift_m = 300
    micro_region = factory.SubFactory(MicroRegionFactory)
    status = PlaceCandidate.STATUS.PENDING
    match_score = 0
    match_reason = ""


class PlaceSuggestionFactory(factory.django.DjangoModelFactory[PlaceSuggestion]):
    """
    Factory for PlaceSuggestion instances (SNOW-1610).

    Defaults to an open "Lifts = 12" suggestion from a fresh reader for a
    fresh listed place. Pass ``field=PlaceSuggestion.FIELD.REMOVAL`` with
    ``value=""`` for a "Not a ski village?".
    """

    class Meta:
        """Factory metadata."""

        model = PlaceSuggestion

    location = factory.SubFactory(LocationFactory, place=True)
    # UserFactory is defined further down, so it is named by path.
    user = factory.SubFactory(
        "tests.factories.UserFactory",
        is_staff=False,
        email=factory.Sequence(lambda n: f"skier{n}@example.com"),
    )
    field = PlaceSuggestion.FIELD.LIFTS
    value = "12"
    source = "The lift map at the station"
    status = PlaceSuggestion.STATUS.OPEN


class ResortLocationFactory(factory.django.DjangoModelFactory[ResortLocation]):
    """
    Factory for ResortLocation instances.

    Defaults to a non-primary ``TOP`` link, so a test that wants the resort
    page's hero has to say ``is_primary=True`` rather than getting it by
    accident.
    """

    class Meta:
        """Factory metadata."""

        model = ResortLocation

    resort = factory.SubFactory(ResortFactory)
    location = factory.SubFactory(LocationFactory)
    role = ResortLocation.ROLE.TOP
    is_primary = False


class CommandRunFactory(factory.django.DjangoModelFactory[CommandRun]):
    """Factory for CommandRun instances — a finished, successful shell run."""

    class Meta:
        """Factory metadata."""

        model = CommandRun

    command = "rebuild_render_models"
    app_label = "bulletins"
    arguments = factory.LazyFunction(lambda: {"commit": True})
    argv = "rebuild_render_models --commit"
    mode = CommandRun.MODE.COMMIT
    status = CommandRun.STATUS.SUCCEEDED
    exit_code = 0
    started_at = factory.LazyFunction(django_timezone.now)
    finished_at = factory.LazyAttribute(lambda o: o.started_at)
    counts = factory.LazyFunction(lambda: {"relinked": 0})
    invoked_via = CommandRun.INVOKED_VIA.SHELL
    operator = "hugo"
    environment = "test"
    git_sha = "dev"
    release = "45"


class LeaseFactory(factory.django.DjangoModelFactory[Lease]):
    """Factory for Lease instances — a live lease held for another 30 seconds."""

    class Meta:
        """Factory metadata."""

        model = Lease

    key = factory.Sequence(lambda n: f"test-lease:{n}")
    token = factory.LazyFunction(uuid.uuid4)
    expires_at = factory.LazyFunction(
        lambda: django_timezone.now() + datetime.timedelta(seconds=30)
    )


class TunableValueFactory(factory.django.DjangoModelFactory[TunableValue]):
    """Factory for TunableValue instances — an override of the weather map's Map slider."""

    class Meta:
        """Factory metadata."""

        model = TunableValue
        django_get_or_create = ("key",)

    key = "weather.map.fade"
    value = 75


class RequestLogFactory(factory.django.DjangoModelFactory[RequestLog]):
    """Factory for RequestLog instances."""

    class Meta:
        """Factory metadata."""

        model = RequestLog

    account = None  # nullable — anonymous requests are the common case
    session_key = factory.Sequence(lambda n: f"session-{n:04d}")
    method = "POST"
    path = "/"
    referer = ""
    user_agent = "Mozilla/5.0 (Test)"
    ip_address = factory.Sequence(lambda n: f"203.0.113.{n % 255 + 1}")
    country_code = ""
    subdivision_code = ""
    city = ""
    latitude = None
    longitude = None
    accuracy_radius_km = None
    accept_language = ""
    language = ""


class UserFactory(factory.django.DjangoModelFactory[User]):
    """Factory for plain Django auth.User instances (non-account staff).

    ``username`` is derived from ``email`` via LazyAttribute so that the
    production invariant (username == email) is upheld by default.  Override
    either field individually or together — LazyAttribute always resolves from
    whatever ``email`` was set to on the same instance.
    """

    class Meta:
        """Factory metadata."""

        model = User

    email = factory.Sequence(lambda n: f"staff{n}@example.com")
    username = factory.LazyAttribute(lambda obj: obj.email)
    password = factory.django.Password("pass")
    is_staff = True


class AccountFactory(factory.django.DjangoModelFactory[Account]):
    """Factory for Account identity-profile instances (SNOW-430).

    Creates a linked non-staff User (``user__username`` derived from
    ``user__email`` to uphold the username == email invariant) and defaults
    to a **verified** account — the common state for tests that need a
    logged-in user able to submit field reports.  Pass ``is_verified=False``
    for the pre-verification case; ``verified_at`` then defaults to None.
    """

    class Meta:
        """Factory metadata."""

        model = Account

    user = factory.SubFactory(
        UserFactory,
        is_staff=False,
        email=factory.Sequence(lambda n: f"account{n}@example.com"),
    )
    is_verified = True
    verified_at = factory.LazyAttribute(
        lambda obj: django_timezone.now() if obj.is_verified else None
    )
    display_name = ""
    # SNOW-1551: blank, as for an account made before the zone was known.
    time_zone = ""
    time_zone_declined = ""


class PasskeyCredentialFactory(factory.django.DjangoModelFactory[PasskeyCredential]):
    """Factory for PasskeyCredential instances.

    Passkeys are keyed to auth.User (not to Account), so the factory uses
    UserFactory as its subfactory.  If you need a passkey for an account,
    pass ``user=account.user`` at the call site.
    """

    class Meta:
        """Factory metadata."""

        model = PasskeyCredential

    user = factory.SubFactory(UserFactory)
    credential_id = factory.Sequence(lambda n: f"cred-id-{n:04d}")
    public_key = b"\x00" * 77
    sign_count = 0
    aaguid = None
    name = factory.Sequence(lambda n: f"Device passkey — {n}")
    device_type = "platform"
    backed_up = False
    last_used_at = None


class BulletinShareFactory(factory.django.DjangoModelFactory[BulletinShare]):
    """Factory for BulletinShare instances."""

    class Meta:
        """Factory metadata."""

        model = BulletinShare

    token = factory.Sequence(lambda n: f"tok{n:04d}")
    bulletin = factory.SubFactory(BulletinFactory)
    region = factory.SubFactory(MicroRegionFactory)
    target_date = factory.LazyFunction(lambda: datetime.date.today())


class BulletinShareClickFactory(factory.django.DjangoModelFactory[BulletinShareClick]):
    """Factory for BulletinShareClick instances."""

    class Meta:
        """Factory metadata."""

        model = BulletinShareClick

    share = factory.SubFactory(BulletinShareFactory)
    request = factory.SubFactory(RequestLogFactory)
    visitor_hash = "abcdef1234567890"


class PushSubscriptionFactory(factory.django.DjangoModelFactory[PushSubscription]):
    """Factory for PushSubscription instances."""

    class Meta:
        """Factory metadata."""

        model = PushSubscription

    account = None  # nullable — use AccountFactory.create() to set
    endpoint = factory.Sequence(lambda n: f"https://push.example.com/endpoint/{n:04d}")
    p256dh = factory.Sequence(lambda n: f"p256dh-key-{n:04d}")
    auth = factory.Sequence(lambda n: f"auth-secret-{n:04d}")
    user_agent = "Mozilla/5.0 (Test)"
    last_used_at = None
    mechanism = PushSubscription.Mechanism.SW
    inactive_at = None
    confirmed_at = None
    unconfirmed_pushes = 0
    unconfirmed_since = None
    retired_reason = ""
    retired_notice_sent_at = None


class BulletinAlertFactory(factory.django.DjangoModelFactory[BulletinAlert]):
    """Factory for BulletinAlert send-log rows (SNOW-942).

    Defaults to a SENT push for an unrated, problem-free state; pass
    ``state=`` and ``fingerprint=`` together to record a real one.
    """

    class Meta:
        """Factory metadata."""

        model = BulletinAlert

    account = factory.SubFactory(AccountFactory)
    region = factory.SubFactory(MicroRegionFactory)
    target_date = factory.LazyFunction(lambda: datetime.date.today())
    bulletin = None
    fingerprint = factory.Sequence(lambda n: f"fp{n:014d}")
    state = factory.LazyFunction(dict)
    kind = BulletinAlert.Kind.NEW
    outcome = BulletinAlert.Outcome.SENT
    sent_push = True
    sent_email = False
    # No stored push delivery, as on a row from before SNOW-1495.
    push_urgency = ""
    push_expires_at = None


class PowderSendDayFactory(factory.django.DjangoModelFactory[PowderSendDay]):
    """Factory for PowderSendDay account-day claims (SNOW-1575)."""

    class Meta:
        """Factory metadata."""

        model = PowderSendDay

    account = factory.SubFactory(AccountFactory)
    day = factory.LazyFunction(lambda: datetime.date.today())
    delivered = True


class PowderAlertFactory(factory.django.DjangoModelFactory[PowderAlert]):
    """Factory for PowderAlert send-log rows (SNOW-1575).

    Defaults to a SENT push of 30 cm starting in six hours.
    """

    class Meta:
        """Factory metadata."""

        model = PowderAlert

    account = factory.SubFactory(AccountFactory)
    location = factory.SubFactory("tests.factories.LocationFactory")
    onset_at = factory.LazyFunction(
        lambda: django_timezone.now() + datetime.timedelta(hours=6)
    )
    total_cm = 30.0
    outcome = PowderAlert.Outcome.SENT
    send_day = None
    sent_push = True
    sent_email = False
    title = "New snow at Verbier"
    body = "30 cm by Saturday."
    url = "/today/"


class BulletinGroupingFactory(factory.django.DjangoModelFactory[BulletinGrouping]):
    """Factory for BulletinGrouping instances.

    Produces a BulletinGrouping with a minimal valid GeoJSON Polygon boundary
    and a single CH country entry.  Override ``boundary`` and/or ``countries``
    as needed in individual tests.
    """

    class Meta:
        """Factory metadata."""

        model = BulletinGrouping

    bulletin = factory.SubFactory(BulletinFactory)
    target_date = factory.LazyAttribute(
        lambda obj: target_day_for_valid_from(obj.bulletin.valid_from)
    )
    boundary = factory.LazyFunction(
        lambda: {
            "type": "Polygon",
            "coordinates": [
                [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0], [0.0, 0.0]]
            ],
        }
    )
    countries = factory.LazyFunction(lambda: ["CH"])


class FieldObservationFactory(factory.django.DjangoModelFactory[FieldObservation]):
    """Factory for FieldObservation instances.

    Defaults to a CH-alpine GPS fix (Martigny area) with observation_type
    WHUMPFING and location_source GPS.  Override any field as needed.
    """

    class Meta:
        """Factory metadata."""

        model = FieldObservation

    class Params:
        """Where the report's Location is, not fields of the model.

        ``latitude`` / ``longitude`` left the model in SNOW-714; they stay
        here as shorthand for ``location__latitude`` / ``location__longitude``.
        WGS-84 coordinates inside Martigny / CH-4115 territory.
        """

        latitude = 46.10
        longitude = 7.10

    user = factory.SubFactory(UserFactory)
    region = factory.SubFactory(MicroRegionFactory)
    # The anonymous Location this report happened at (SNOW-709).
    location = factory.SubFactory(
        LocationFactory,
        anonymous=True,
        latitude=factory.LazyAttribute(lambda obj: obj.factory_parent.latitude),
        longitude=factory.LazyAttribute(lambda obj: obj.factory_parent.longitude),
    )
    accuracy_radius_km = None
    # Raw GPS fix — defaults to None (gps_lat/gps_lon not set separately).
    gps_latitude = None
    gps_longitude = None
    location_source = FieldObservation.LOCATION_SOURCE.GPS
    observed_at = factory.LazyFunction(django_timezone.now)
    observation_type = FieldObservation.OBSERVATION_TYPE.WHUMPFING


class FavouriteFactory(factory.django.DjangoModelFactory[Favourite]):
    """Factory for Favourite instances.

    ``latitude`` / ``longitude`` / ``elevation`` are parameters, not model
    fields (SNOW-714): shorthand for the ``location`` SubFactory's own,
    varying per instance so each pin gets its own anonymous Location.
    """

    class Meta:
        """Factory metadata."""

        model = Favourite

    class Params:
        """Traits for common variations."""

        # SNOW-802: a region pin — the region is the subject, and there is
        # no Location. Pass ``region=`` too.
        region_pin = factory.Trait(location=None)
        latitude = factory.Sequence(lambda n: 46.1 + n * 0.05)
        longitude = factory.Sequence(lambda n: 7.4 + n * 0.05)
        elevation = 1500.0

    user = factory.SubFactory(UserFactory)
    name = ""
    # The anonymous Location this pin is (SNOW-704) — what
    # ``create_favourite`` builds.
    location = factory.SubFactory(
        LocationFactory,
        anonymous=True,
        latitude=factory.LazyAttribute(lambda obj: obj.factory_parent.latitude),
        longitude=factory.LazyAttribute(lambda obj: obj.factory_parent.longitude),
        elevation_m=factory.LazyAttribute(lambda obj: obj.factory_parent.elevation),
    )
    region = None
    resort = None


def _stored_render(o: Any) -> dict[str, Any]:
    """The render the one writer would store for a factory row (SNOW-1309).

    Built from the row's own points and terrain, so a test that passes a
    ``slope_samples`` gets a route or trip whose stored drawing matches it,
    as every real write path guarantees. Time-free, as theirs is (SNOW-751).
    """
    timing = getattr(o, "timing", None)
    return build_track_render(
        strip_time(o.points),
        getattr(o, "slope_samples", None),
        ascent_m=o.ascent_m,
        descent_m=o.descent_m,
        # SNOW-994: a Route's lift rides, as render_of places them.
        lifts=ride_ranges_m(o.points, timing.get("lifts"))
        if isinstance(timing, dict)
        else None,
        # SNOW-1732: a kept line's gaps, drawn stretch by stretch.
        breaks=getattr(o, "breaks", None),
    )


def _edited_original(o: Any) -> dict[str, Any]:
    """The ``Route.original`` of a factory row whose start was removed.

    SNOW-1536. The row's own points with one more ahead of them, about
    1.3 km down the valley: the stretch the owner cut off. ``kept`` is the
    row's own points along that original, as ``edits.snapshot`` and a cut
    would have written them: version 2's list of windows (SNOW-1732),
    holding one.
    """
    original = _edited_original_v1(o)
    return {
        **original,
        "v": 2,
        "breaks": [],
        "kept": [original["kept"]],
    }


def _edited_original_v1(o: Any) -> dict[str, Any]:
    """``_edited_original`` as version 1 wrote it, before SNOW-1732.

    ``kept`` is one ``[from_m, to_m]`` pair and there is no ``breaks``: a
    row edited before kept lines could have gaps, which is still read.
    """
    points = [[7.39, 46.09, 1450.0], *o.points]
    length_m = line_length_m(points)
    return {
        "v": 1,
        "points": points,
        "length_m": length_m,
        "distance_m": o.distance_m + 1300.0,
        "ascent_m": (o.ascent_m or 0.0) + 50.0,
        "descent_m": o.descent_m,
        "started_at": "2026-03-13T08:30:00+00:00",
        "finished_at": "2026-03-13T11:00:00+00:00",
        "point_count": len(points),
        "source_point_count": o.source_point_count,
        "bounds": [7.39, 46.09, 7.42, 46.12],
        "crossed_regions": None,
        "slope_samples": None,
        "timing": None,
        "kept": [length_m - line_length_m(o.points), length_m],
    }


class RouteFactory(factory.django.DjangoModelFactory[Route]):
    """Factory for Route instances (SNOW-685).

    Produces a short three-point track climbing 100 m, with the derived
    fields consistent with ``points`` so a test that reads ``bounds`` or
    ``point_count`` off a factory-built row sees the same relationship
    ``apps.routes.services.gpx.parse_gpx`` would have produced.
    ``distance_m`` is a round stand-in rather than the true great-circle
    length of those coordinates — tests that care about the real maths
    exercise the parser directly.

    The default track only climbs, so ``descent_m`` is a true 0.0 rather
    than a null: null means "the source file carried no elevation data",
    and these points plainly carry some. A test that needs the unknown
    case passes ``ascent_m=None, descent_m=None`` with elevation-free
    ``points`` to match.

    ``started_at`` / ``finished_at`` default to a two-hour span, the shape
    a recorded upload has (SNOW-750). A test that needs an untimed route —
    a planned ``<rte>``, or a row predating migration ``0003`` — passes
    ``started_at=None, finished_at=None``; the pair is always set or unset
    together, never one of the two.

    ``slope_samples`` (SNOW-910) is deliberately NOT set, and is the one
    field the consistency promise above does not extend to. It is not
    derived from ``points`` at all — it is the terrain's own steepness,
    which only the tile origin can answer — so there is no figure this
    factory could compute that would be true of these coordinates. Its
    default null is the honest state for a row nothing has sampled, which
    is also the state every route is in between its upload and its
    background sampling landing. A test that needs a sampled route passes
    a record of the shape
    ``apps.routes.services.slope_segments.build_slope_samples`` returns.

    The ``timed`` trait (SNOW-751) gives each point its ``t`` across the
    two-hour span, and a timing record holding one 20-minute stop, the
    shape a timed upload has. The default row keeps three-ordinate points
    and a null ``timing``: the started/finished pair alone is what every
    route uploaded between SNOW-750 and SNOW-751 holds.

    The ``edited`` trait (SNOW-1536) gives the row an ``original``: the
    same track with a stretch ahead of it that its owner removed.

    The ``skied`` trait (SNOW-1568) makes it a route saved from a recorded
    trip: ``skied_on_trip`` is a tour of the same owner, and the row carries
    no times and no GPX provenance, as Save to my routes wrote it. SNOW-1738
    retired the action, so the trait is how a test builds one of the copies
    made before.

    ``gpx_element`` and ``gpx_creator`` (SNOW-1537) default to a recorded
    ``<trk>`` from "Suunto" on a GPX row and to blank on a drawn or SAC
    one, as the upload and the drawing services write them.
    """

    class Meta:
        """Factory metadata."""

        model = Route

    class Params:
        """Traits for common variations."""

        timed = factory.Trait(
            points=factory.LazyFunction(
                lambda: [
                    [7.4, 46.1, 1500.0, 0],
                    [7.41, 46.11, 1550.0, 3600],
                    [7.42, 46.12, 1600.0, 7200],
                ]
            ),
            timing=factory.LazyFunction(
                lambda: {
                    "v": 1,
                    "grain": {
                        "radius_m": 30,
                        "pause_s": 120,
                        "join_s": 120,
                        "gap_s": 60,
                    },
                    "paused_s": 1200,
                    "pauses": [[3000, 4200, 7.41, 46.11]],
                    "gaps": [],
                }
            ),
        )

        edited = factory.Trait(original=factory.LazyAttribute(_edited_original))
        # SNOW-1732: a route edited before kept windows were a list.
        edited_v1 = factory.Trait(original=factory.LazyAttribute(_edited_original_v1))

        # SNOW-1568: a route saved from a recorded trip by Save to my routes
        # (retired by SNOW-1738) — linked to the owner's own tour, with no
        # times and no provenance.
        skied = factory.Trait(
            skied_on_trip=factory.SubFactory(
                "tests.factories.TripFactory",
                tour=True,
                created_by=factory.SelfAttribute("..user"),
            ),
            source_filename="",
            started_at=None,
            finished_at=None,
            gpx_element="",
            gpx_creator="",
        )

    user = factory.SubFactory(UserFactory)
    source = Route.Source.GPX
    name = factory.Sequence(lambda n: f"Route {n}")
    source_filename = "track.gpx"
    # SNOW-1537: an upload's provenance — a recorded <trk> from a watch;
    # blank on a drawn or SAC row, as the services write them.
    gpx_element = factory.LazyAttribute(
        lambda o: Route.GpxElement.TRK if o.source == Route.Source.GPX else ""
    )
    gpx_creator = factory.LazyAttribute(
        lambda o: "Suunto" if o.source == Route.Source.GPX else ""
    )
    # [lon, lat, ele] — GeoJSON axis order, as stored.
    points = factory.LazyFunction(
        lambda: [
            [7.4, 46.1, 1500.0],
            [7.41, 46.11, 1550.0],
            [7.42, 46.12, 1600.0],
        ]
    )
    distance_m = 2500.0
    ascent_m = 100.0
    descent_m = 0.0
    started_at = datetime.datetime(2026, 3, 13, 9, 0, tzinfo=UTC)
    finished_at = datetime.datetime(2026, 3, 13, 11, 0, tzinfo=UTC)
    point_count = 3
    # SNOW-988. Equal to ``point_count``, which is what a real ingest
    # writes for any track under ``gpx.MAX_POINTS`` — simplification
    # returns such a track untouched. A test for the thinned case sets a
    # larger value; one for a pre-SNOW-988 row sets None.
    source_point_count = 3
    bounds = factory.LazyFunction(lambda: [7.4, 46.1, 7.42, 46.12])
    track_render = factory.LazyAttribute(_stored_render)


class SkiSegmentFactory(factory.django.DjangoModelFactory[SkiSegment]):
    """Factory for SkiSegment — a synced network segment (SNOW-1276).

    Its bounding box is the default line's; a test placing a segment
    elsewhere passes ``geometry`` and the four edges together.
    """

    class Meta:
        """Factory metadata."""

        model = SkiSegment

    source_uuid = factory.LazyFunction(uuid.uuid4)
    source_updated_at = factory.LazyFunction(django_timezone.now)
    segment_id = factory.Sequence(lambda n: n)
    discipline = SkiSegment.SKI_TOUR
    direction = 0
    access = 0
    geometry = factory.LazyAttribute(lambda o: _ski_line(o.segment_id % 100))
    west = factory.LazyAttribute(lambda o: o.geometry["coordinates"][0][0][0])
    south = factory.LazyAttribute(lambda o: o.geometry["coordinates"][0][0][1])
    east = factory.LazyAttribute(lambda o: o.geometry["coordinates"][0][-1][0])
    north = factory.LazyAttribute(lambda o: o.geometry["coordinates"][0][-1][1])


class SkiTourFactory(factory.django.DjangoModelFactory[SkiTour]):
    """Factory for SkiTour — a synced SAC tour (SNOW-1276)."""

    class Meta:
        """Factory metadata."""

        model = SkiTour

    source_uuid = factory.LazyFunction(uuid.uuid4)
    source_updated_at = factory.LazyFunction(django_timezone.now)
    sac_id = factory.Sequence(lambda n: 1000 + n)
    name = factory.Sequence(lambda n: f"Piz Buin {n}")
    grade = "PD"
    difficulty = 4
    ascent_m = 1100
    target_name = "Piz Buin"
    target_altitude_m = 3312
    geometry = factory.LazyFunction(lambda: _ski_line(0))
    west = 10.05
    south = 46.85
    east = 10.052
    north = 46.851


class RouteShareFactory(factory.django.DjangoModelFactory[RouteShare]):
    """Factory for RouteShare instances (SNOW-764).

    Defaults to a CLAIMABLE share: a route that still exists and a window
    that is still open, which is the state every surface reads. The two
    dead states are different facts and are reached differently:

        RouteShareFactory.create(expires_at=<a past datetime>)  # expired

        route = RouteFactory.create()                           # revoked
        RouteShareFactory.create(route=route)
        route.delete()

    The second is written as a real deletion rather than ``route=None``
    because that is how the null actually arrives — ``Route.shares`` is
    ``SET_NULL`` — and it exercises the FK rule rather than assuming it.
    Deleting through a separately-held ``Route`` rather than through
    ``share.route`` also keeps mypy honest: the FK is nullable, so the
    attribute is ``Route | None``.

    ``created_by`` defaults to the route's own owner rather than to a
    fresh user: only an owner can create a share (``create_route_share``
    is owner-scoped), so a factory making those two different by default
    would build a row the service can never produce. It falls back to a
    fresh user for a routeless share, which has no owner to read.
    """

    class Meta:
        """Factory metadata."""

        model = RouteShare

    token = factory.Sequence(lambda n: f"rtok{n:04d}")
    route = factory.SubFactory(RouteFactory)
    created_by = factory.LazyAttribute(
        lambda o: o.route.user if o.route is not None else UserFactory.create()
    )
    expires_at = factory.LazyFunction(
        lambda: django_timezone.now() + datetime.timedelta(days=30)
    )

    class Params:
        """Traits."""

        # SNOW-1230: the example route every visitor is offered —
        # ``RouteShareFactory.create(example=True)``. Never expires and is
        # never claimable, whatever ``expires_at`` says.
        example = factory.Trait(
            is_example=True,
            example_date=datetime.date(2026, 4, 10),
        )


class TripFactory(factory.django.DjangoModelFactory[Trip]):
    """Factory for Trip instances (SNOW-819).

    Produces a trip whose SNAPSHOT matches ``RouteFactory``'s default track,
    so a test reading ``bounds``, ``point_count`` or ``distance_km`` off a
    factory-built trip sees the same relationship ``create_trip`` would have
    copied across. It does NOT thread the snapshot from ``route`` — the whole
    point of the snapshot is that the two can diverge, and a factory that kept
    them in step would make the divergence untestable.

    ``ascent_m`` / ``descent_m`` default to real figures. A test that needs the
    unknown case passes ``ascent_m=None, descent_m=None``: null means "the
    source route carried no elevation data", which is a different fact from
    flat.

    ``meeting_point`` is the anonymous Location ``create_trip`` mints, threaded
    from the first stored coordinate so the pin and the track agree. Note the
    axis flip: ``points`` is ``[lon, lat, ele]`` and the Location's fields are
    named, so latitude reads index 1.

    **The organiser's participant row IS created**, by the ``post_generation``
    hook below, because every trip that exists in production has one —
    ``create_trip`` writes it in the same transaction as the trip — and a
    factory that omitted it would build a row the service can never produce.
    Every participation-scoped read (``Trip.objects.for_user``,
    ``trips:detail``) would then 404 for the organiser, which looks like a
    bug in the view rather than a gap in the fixture.

    The ``without_organiser`` trait opts out, for the one assertion that has
    to distinguish "on the roster" from "created it".
    """

    class Meta:
        """Factory metadata."""

        model = Trip
        # The post_generation hook below writes a SEPARATE row and never
        # touches the trip, so factory_boy's re-save of the instance after
        # postgeneration is pure overhead — and it is deprecated, which is
        # what the warning without this says.
        skip_postgeneration_save = True

    class Params:
        """Traits for common variations."""

        # A trip with an EMPTY roster — the state no real trip is ever in.
        # For asserting that for_user() is genuinely the participants
        # relation rather than a union that happens to include created_by.
        without_organiser = factory.Trait(organiser_participation=False)

        # SNOW-1604: the sample shared trip the homepage opens —
        # ``TripFactory.create(example=True)``. Shared, with a link that
        # never expires whatever ``share_expires_at`` says, and joinable by
        # nobody. The window is set in the past to make that visible.
        example = factory.Trait(
            is_example=True,
            share_token=factory.Sequence(lambda n: f"example{n:04d}"),
            share_expires_at=datetime.datetime(2026, 1, 1, tzinfo=UTC),
        )

        # SNOW-1562: a tour made from a timed upload — closed at its finish,
        # with the recording on the row and no source route.
        tour = factory.Trait(
            route=None,
            points=factory.LazyFunction(
                lambda: [
                    [7.4, 46.1, 1500.0, 0],
                    [7.41, 46.11, 1550.0, 3600],
                    [7.42, 46.12, 1600.0, 7200],
                ]
            ),
            timing=factory.LazyFunction(
                lambda: {
                    "v": 1,
                    "grain": {
                        "radius_m": 30,
                        "pause_s": 120,
                        "join_s": 120,
                        "gap_s": 60,
                    },
                    "paused_s": 1200,
                    "pauses": [[3000, 4200, 7.41, 46.11]],
                    "gaps": [],
                }
            ),
            started_at=datetime.datetime(2026, 3, 13, 9, 0, tzinfo=UTC),
            finished_at=datetime.datetime(2026, 3, 13, 11, 0, tzinfo=UTC),
            has_happened=True,
            date=datetime.date(2026, 3, 13),
            start_time=datetime.time(10, 0),
            duration=datetime.timedelta(hours=2),
            gpx_element="TRK",
            gpx_creator="Suunto",
            source_point_count=3,
        )

    created_by = factory.SubFactory(UserFactory)
    route = factory.SubFactory(RouteFactory)
    meeting_point = factory.SubFactory(
        LocationFactory,
        anonymous=True,
        latitude=46.1,
        longitude=7.4,
    )
    date = datetime.date(2026, 3, 14)
    start_time = datetime.time(7, 30)
    name = factory.Sequence(lambda n: f"Trip {n}")
    description = ""
    # [lon, lat, ele] — GeoJSON axis order, as stored. Matches RouteFactory.
    points = factory.LazyFunction(
        lambda: [
            [7.4, 46.1, 1500.0],
            [7.41, 46.11, 1550.0],
            [7.42, 46.12, 1600.0],
        ]
    )
    bounds = factory.LazyFunction(lambda: [7.4, 46.1, 7.42, 46.12])
    distance_m = 2500.0
    ascent_m = 100.0
    descent_m = 0.0
    point_count = 3
    track_render = factory.LazyAttribute(_stored_render)
    # 4h05m exactly — the canonical span in duration_hm's own docstring,
    # so a rendered figure reads as the documented example. A test that
    # needs the untimed case passes ``duration=None``, which is what the
    # majority of real uploads produce: only an activity or workout export
    # carries per-point times.
    duration = datetime.timedelta(hours=4, minutes=5)
    # Declared so ``planned_duration`` below can read it; the model's own
    # default. The ``tour`` trait sets it.
    has_happened = False
    # SNOW-1570: a plan's estimate, as trips.0011's backfill gives a plan
    # with a duration; null on a trip that has happened (the ``tour``
    # trait), whose duration is the day's own recording.
    planned_duration = factory.LazyAttribute(
        lambda trip: None if trip.has_happened else trip.duration
    )
    route_name = "Route"

    @factory.post_generation
    def organiser_participation(
        obj: Trip,
        create: bool,
        extracted: object,
        **kwargs: object,
    ) -> None:
        """Write the organiser's own roster row, as ``create_trip`` does.

        Skipped for ``build()`` — there is no trip row for a participant to
        point at — and when the caller passes ``False``, which the
        ``without_organiser`` trait does.

        Args:
            obj: The trip just built.
            create: Whether the strategy wrote it to the database.
            extracted: The value passed for this declaration; ``None`` when
                the caller said nothing, and ``False`` to opt out.
            **kwargs: Unused; part of the post_generation signature.

        """
        if not create or extracted is False:
            return
        TripParticipant.objects.get_or_create(trip=obj, user=obj.created_by)


class TripParticipantFactory(factory.django.DjangoModelFactory[TripParticipant]):
    """Factory for TripParticipant instances (SNOW-819).

    ``user`` defaults to a FRESH user rather than the trip's organiser: the
    organiser already has a row when a trip is created through the service, so
    a factory defaulting to them would collide with the ``(trip, user)``
    uniqueness constraint in the common case. Pass ``user=trip.created_by``
    explicitly when a factory-built trip needs its organiser's row.
    """

    class Meta:
        """Factory metadata."""

        model = TripParticipant

    trip = factory.SubFactory(TripFactory)
    user = factory.SubFactory(UserFactory)


class TrackShareFactory(factory.django.DjangoModelFactory[TrackShare]):
    """Factory for TrackShare instances (SNOW-1572).

    A live link to a recorded trip's track, shared by the trip's organiser:
    the trip is the ``tour`` trait's, with ``started_at`` set, because the
    service refuses to share a trip with no recorded track. Pass
    ``revoked_at=`` for a link that was turned off.
    """

    class Meta:
        """Factory metadata."""

        model = TrackShare

    trip = factory.SubFactory(TripFactory, tour=True)
    created_by = factory.LazyAttribute(lambda share: share.trip.created_by)
    token = factory.Sequence(lambda n: f"track{n:06d}")
    revoked_at = None


class FeedbackMessageFactory(factory.django.DjangoModelFactory[FeedbackMessage]):
    """Factory for FeedbackMessage instances (SNOW-1503).

    Defaults to a signed-out reader who left an email, the common case on
    the feedback page. Pass ``user=`` for a signed-in one and ``email=""``
    for a message nobody can reply to.
    """

    class Meta:
        """Factory metadata."""

        model = FeedbackMessage

    message = "The 3D view is brilliant, but the slope colours are hard to read."
    email = factory.Sequence(lambda n: f"reader{n}@example.com")
    user = None
    release = "v74"
    user_agent = "Mozilla/5.0 (test)"


class SocialPostFactory(factory.django.DjangoModelFactory[SocialPost]):
    """Factory for SocialPost instances (SNOW-1631).

    Defaults to a ``PENDING`` row for a distinct day, with a resort and a
    caption and no images yet: the row ``prepare_social_briefing`` writes.
    The ``ready`` trait adds five image URLs and sets ``READY``.
    """

    class Meta:
        """Factory metadata."""

        model = SocialPost

    class Params:
        """Traits for common variations."""

        ready = factory.Trait(
            status=SocialPost.STATUS.READY,
            image_urls=factory.LazyAttribute(
                lambda obj: [
                    f"https://social.example.test/briefing/{obj.day}/{n}.jpg"
                    for n in range(1, 6)
                ]
            ),
        )

    day = factory.Sequence(
        lambda n: datetime.date(2026, 12, 1) - datetime.timedelta(days=n)
    )
    resort = factory.SubFactory(ResortFactory)
    status = SocialPost.STATUS.PENDING
    caption = "Verbier · Mon 7 Dec\n\n#verbier #skitouring"


class DownloadAreaFactory(factory.django.DjangoModelFactory[DownloadArea]):
    """Factory for DownloadArea instances (SNOW-749).

    Defaults to a REGION area, which is the common case and the one with
    the simpler shape: ``area_id`` and ``region_id`` agree, and ``bbox``
    stays null because a region's tiles are computed from its own
    boundary rather than a box.

    A custom area needs both halves overridden together — the ``custom-``
    prefix is what ``apps.downloads.views`` and
    ``basemap_download_core.js``'s ``isCustomAreaId`` each read to decide
    what an id is, so an ``area_id`` and a ``kind`` that disagree would
    describe a row neither side could act on:

        DownloadAreaFactory.create(
            area_id="custom-abc",
            kind=DownloadArea.KIND.CUSTOM,
            region_id="",
            bbox=[7.0, 45.9, 7.3, 46.1],
        )
    """

    class Meta:
        """Factory metadata."""

        model = DownloadArea

    user = factory.SubFactory(UserFactory)
    region_id = factory.Sequence(lambda n: f"ch-{4000 + n}")
    area_id = factory.LazyAttribute(lambda o: f"region-{o.region_id}")
    kind = DownloadArea.KIND.REGION
    bbox = None
    basemap_key = "outdoor"
    name = ""


class OAuthApplicationFactory(factory.django.DjangoModelFactory[Application]):
    """Factory for django-oauth-toolkit Application rows (SNOW-1193).

    Defaults to the public, PKCE, authorization-code client a dynamic
    registration creates for Claude, with its hosted callback as the one
    redirect URI.
    """

    class Meta:
        """Factory metadata."""

        model = Application

    name = "Claude"
    client_type = Application.CLIENT_PUBLIC
    authorization_grant_type = Application.GRANT_AUTHORIZATION_CODE
    redirect_uris = "https://claude.ai/api/mcp/auth_callback"


class OAuthAccessTokenFactory(factory.django.DjangoModelFactory[AccessToken]):
    """Factory for a live access token bound to ``/api/mcp/`` (SNOW-1193).

    The token value goes through ``set_token_value``, as the toolkit's own
    issuance does, so the stored row is redacted exactly like a real one.
    Pass ``raw_token=`` to know the value a test will present; it is also
    left on the instance as ``raw_token``.
    """

    class Meta:
        """Factory metadata."""

        model = AccessToken

    user = factory.SubFactory(UserFactory, is_staff=False)
    application = factory.SubFactory(OAuthApplicationFactory)
    scope = "mcp offline_access"
    resource = factory.LazyFunction(lambda: ["http://testserver/api/mcp/"])
    expires = factory.LazyFunction(
        lambda: django_timezone.now() + datetime.timedelta(hours=1)
    )
    raw_token = factory.LazyFunction(lambda: secrets.token_urlsafe(32))

    @classmethod
    def _create(
        cls, model_class: type[AccessToken], *args: Any, **kwargs: Any
    ) -> AccessToken:
        """Store the token through ``set_token_value``, keeping the raw value."""
        raw_token = kwargs.pop("raw_token")
        token = model_class(**kwargs)
        set_token_value(token, raw_token)
        token.save()
        token.raw_token = raw_token
        return token


class OAuthRefreshTokenFactory(factory.django.DjangoModelFactory[RefreshToken]):
    """Factory for an unrevoked refresh token (SNOW-1193)."""

    class Meta:
        """Factory metadata."""

        model = RefreshToken

    user = factory.SubFactory(UserFactory, is_staff=False)
    application = factory.SubFactory(OAuthApplicationFactory)
    revoked = None
    raw_token = factory.LazyFunction(lambda: secrets.token_urlsafe(32))

    @classmethod
    def _create(
        cls, model_class: type[RefreshToken], *args: Any, **kwargs: Any
    ) -> RefreshToken:
        """Store the token through ``set_token_value``."""
        raw_token = kwargs.pop("raw_token")
        token = model_class(**kwargs)
        set_token_value(token, raw_token)
        token.save()
        return token


class WeatherFactory(factory.django.DjangoModelFactory[Weather]):
    """Factory for Weather instances.

    Defaults to **today**, because today's row is the writable one and a
    test that wants the immutable case should have to say
    ``observed_on=<a past date>`` rather than getting it by accident of
    when the suite runs.

    ``forecast_on`` defaults to the day of the fetch that would have written
    the row: today for today or a day ahead, the day itself for a past one.
    """

    class Meta:
        """Factory metadata."""

        model = Weather

    location = factory.SubFactory(LocationFactory)
    observed_on = factory.LazyFunction(django_timezone.localdate)
    fetched_at = factory.LazyFunction(django_timezone.now)
    weather_code = 3
    sunrise = factory.LazyFunction(
        lambda: django_timezone.now().replace(hour=6, minute=30)
    )
    sunset = factory.LazyFunction(
        lambda: django_timezone.now().replace(hour=18, minute=45)
    )
    temperature_2m_max = 4.5
    temperature_2m_min = -2.0
    snowfall_sum = 1.2
    hourly = None
    forecast_on = factory.LazyAttribute(
        lambda row: min(row.observed_on, django_timezone.localdate())
    )


def following_days(
    location: Location,
    first: datetime.date,
    codes: list[int],
    snow: list[float] | None = None,
) -> list[Weather]:
    """Create the ``Weather`` rows for the days after ``first`` (SNOW-1337).

    One row per code, as ``fetch_weather`` writes the days ahead of the
    lead day: day ``n`` is ``first + n`` (from 1), a high of ``4 - n``°, a
    low of ``-5 - n``°, daylight 07:40–18:20 at UTC+2, and the given new
    snow (none by default).

    Args:
        location: The place the rows describe.
        first: The lead row's own day; the rows start the day after.
        codes: One WMO weather code per following day.
        snow: New snow per following day, cm; zeros when omitted.

    Returns:
        The rows, oldest day first.

    """
    offset = datetime.timezone(datetime.timedelta(hours=2))
    rows = []
    for n, code in enumerate(codes, start=1):
        day = first + datetime.timedelta(days=n)
        rows.append(
            WeatherFactory.create(
                location=location,
                observed_on=day,
                sunrise=datetime.datetime.combine(day, datetime.time(7, 40), offset),
                sunset=datetime.datetime.combine(day, datetime.time(18, 20), offset),
                weather_code=code,
                temperature_2m_max=4.0 - n,
                temperature_2m_min=-5.0 - n,
                snowfall_sum=(snow or [0.0] * len(codes))[n - 1],
            )
        )
    return rows


# SNOW-1043: a short track and a slope record whose model heights disagree
# with it — the shape of a drifting altimeter, small enough to work by
# hand. The track is 0.001° of meridian (about 111 m) recorded from 2100 m
# to 2300 m; the model puts the same ground at 2000 m rising to 2040 m.
# The stride walk lands five boundaries on it (0, 25, 50, 75 and the end,
# which absorbs the stub), so the model's figures are 40.0 m of ascent and
# 0.0 m of descent where the recording says 200.0 m and 0.0 m.
DRIFTING_TRACK: list[list[float | None]] = [
    [7.0, 46.0, 2100.0],
    [7.0, 46.0005, 2200.0],
    [7.0, 46.001, 2300.0],
]


def drifting_track_record() -> dict[str, object]:
    """Return a slope record for ``DRIFTING_TRACK`` carrying model heights.

    Returns:
        A record of the shape ``build_slope_samples`` writes: five
        boundaries, four gentle segments and the model's ``heights``.

    """
    boundaries = [
        [round(lon, 6), round(lat, 6)]
        for lon, lat in stride_coordinates(DRIFTING_TRACK, 25.0)
    ]
    return {
        "window_m": 10.0,
        "stride_m": 25.0,
        "grid": "snowdesk-terrain-5m-3035",
        "points": boundaries,
        "segments": [{"angle_deg": 12.0, "aspect_deg": 180.0}] * 4,
        "heights": [2000.0, 2010.0, 2020.0, 2030.0, 2040.0],
    }


def weather_rows_from_days(
    location: Location, days: Sequence[Mapping[str, Any]] | None
) -> list[Weather]:
    """Create one ``Weather`` row per day dict, the shape tests describe days in.

    Since SNOW-1337 each day ahead is its own row, so a test that once
    wrote a ``forecast`` list of day dicts onto today's row writes those
    days as rows instead. Each dict carries ``date`` (ISO string) and any
    ``Weather`` field; ISO strings for ``sunrise`` / ``sunset`` are parsed.
    A legacy ``icon`` key is dropped — the icon is derived from
    ``weather_code``.

    Args:
        location: The place the rows describe.
        days: The day dicts, or ``None`` for none.

    Returns:
        The rows, in the order given.

    """
    rows = []
    for entry in days or ():
        fields = dict(entry)
        observed_on = datetime.date.fromisoformat(fields.pop("date"))
        fields.pop("icon", None)
        for key in ("sunrise", "sunset"):
            if isinstance(fields.get(key), str):
                fields[key] = datetime.datetime.fromisoformat(fields[key])
        rows.append(
            WeatherFactory.create(location=location, observed_on=observed_on, **fields)
        )
    return rows


class RestZoneFactory(factory.django.DjangoModelFactory[RestZone]):
    """Factory for RestZone — a synced FOEN rest zone (SNOW-1263).

    Its bounding box is the default square's; a test placing a zone
    elsewhere passes ``geometry`` and the four edges together.
    """

    class Meta:
        """Factory metadata."""

        model = RestZone

    source_uuid = factory.LazyFunction(uuid.uuid4)
    source_updated_at = factory.LazyFunction(django_timezone.now)
    feature_id = factory.Sequence(lambda n: 30000 + n)
    name = factory.Sequence(lambda n: f"Zone {n}")
    binding = True
    period = "21.12. - 30.04."
    canton = "GR"
    geometry = factory.LazyFunction(lambda: _rest_zone_polygon(0))
    west = factory.LazyAttribute(lambda o: _ring_edge(o.geometry, 0, min))
    south = factory.LazyAttribute(lambda o: _ring_edge(o.geometry, 1, min))
    east = factory.LazyAttribute(lambda o: _ring_edge(o.geometry, 0, max))
    north = factory.LazyAttribute(lambda o: _ring_edge(o.geometry, 1, max))


class FeedBodyFactory(factory.django.DjangoModelFactory[FeedBody]):
    """Factory for FeedBody instances: one stored map feed answer, ``{}``.

    Its ``source_version`` matches no feed, so a view or a warm builds it
    again; a test of a current row makes one with ``warm``.
    """

    class Meta:
        """Factory metadata."""

        model = FeedBody

    feed = FeedBody.Feed.RATINGS
    day = factory.LazyFunction(django_timezone.localdate)
    country = "CH"
    body = factory.LazyFunction(lambda: gzip.compress(b"{}", mtime=0))
    etag = 'W/"0"'
    generated_at = None
    source_version = "v0:test"
    built_at = factory.LazyFunction(django_timezone.now)
    checked_at = factory.LazyFunction(django_timezone.now)


class Map3dDeviceTestFactory(factory.django.DjangoModelFactory[Map3dDeviceTest]):
    """Factory for Map3dDeviceTest instances: one anonymous 3D test result."""

    class Meta:
        """Factory metadata."""

        model = Map3dDeviceTest

    verdict = Map3dDeviceTest.Verdict.SMOOTH
    gpu = "Mali-G715"
    device_pixel_ratio = 2.625
    pixel_ratio = 2.0
    canvas_width = 824
    canvas_height = 1830
    user_agent = "Mozilla/5.0 (Linux; Android 14) Chrome/131.0 Mobile Safari/537.36"
    client_version = "test"
    probe = False
    overlays = factory.LazyFunction(lambda: ["terrain", "ski_tours"])
    passes = factory.LazyFunction(
        lambda: [
            {
                "label": "Saas-Fee z12.6",
                "frames": 720,
                "median_ms": 16.7,
                "p95_ms": 28.0,
                "worst_ms": 61.2,
                "over_budget": 0.04,
                "slow_windows": 0,
                "settle_ms": 3100,
            },
            {
                "label": "Valais z9",
                "frames": 700,
                "median_ms": 17.1,
                "p95_ms": 33.4,
                "worst_ms": 80.0,
                "over_budget": 0.06,
                "slow_windows": 0,
                "settle_ms": 6800,
            },
        ]
    )


class SnowOutlookFactory(factory.django.DjangoModelFactory[SnowOutlook]):
    """Factory for SnowOutlook rows (SNOW-1575): one fetch's next 48 hours.

    Defaults to 30 cm starting six hours after a fetch made now.
    """

    class Meta:
        """Factory metadata."""

        model = SnowOutlook

    location = factory.SubFactory(LocationFactory)
    fetched_at = factory.LazyFunction(django_timezone.now)
    total_48h_cm = 30.0
    onset_at = factory.LazyAttribute(
        lambda row: row.fetched_at + datetime.timedelta(hours=6)
    )


class GridPointFactory(factory.django.DjangoModelFactory[GridPoint]):
    """Factory for GridPoint rows (SNOW-1641): one point of the storm grid.

    Defaults to a Swiss point at 2,250 m, each a little further east than
    the last so the coordinate constraint never collides.
    """

    class Meta:
        """Factory metadata."""

        model = GridPoint

    latitude = 46.1
    longitude = factory.Sequence(lambda n: round(7.0 + n * 0.0001, 4))
    elevation_m = 2250.0
    country = "CH"


class SnowStationFactory(factory.django.DjangoModelFactory[SnowStation]):
    """Factory for SnowStation rows (SNOW-1725): one SLF station's latest depth.

    Defaults to an automatic flat-field station at 2,200 m near Verbier,
    reading 72 cm an hour ago, each with its own code.
    """

    class Meta:
        """Factory metadata."""

        model = SnowStation

    network = SnowStation.Network.IMIS
    code = factory.Sequence(lambda n: f"TST{n}")
    label = factory.Sequence(lambda n: f"Station {n}")
    latitude = 46.08
    longitude = 7.25
    elevation_m = 2200
    country = "CH"
    station_type = "SNOW_FLAT"
    snow_depth_cm = 72
    measured_at = factory.LazyFunction(
        lambda: django_timezone.now() - datetime.timedelta(hours=1)
    )


class SnowStationDayFactory(factory.django.DjangoModelFactory[SnowStationDay]):
    """Factory for SnowStationDay rows (SNOW-1782): one station's measured day.

    Defaults to yesterday at a new flat-field station: 12 cm new on 80 cm.
    """

    class Meta:
        """Factory metadata."""

        model = SnowStationDay

    station = factory.SubFactory(SnowStationFactory)
    day = factory.LazyFunction(
        lambda: django_timezone.localdate() - datetime.timedelta(days=1)
    )
    new_snow_cm = 12.0
    snow_depth_cm = 80.0


class GridHourlyFactory(factory.django.DjangoModelFactory[GridHourly]):
    """Factory for GridHourly rows (SNOW-1691): a grid point's latest hours.

    Defaults to today's run with two hours from midnight UTC. Pass
    ``hours=…`` for a longer series.
    """

    class Meta:
        """Factory metadata."""

        model = GridHourly

    grid_point = factory.SubFactory(GridPointFactory)
    forecast_on = factory.LazyFunction(
        lambda: django_timezone.now().astimezone(datetime.UTC).date()
    )
    hours = factory.LazyAttribute(
        lambda row: {
            "time": [
                f"{row.forecast_on.isoformat()}T00:00:00+00:00",
                f"{row.forecast_on.isoformat()}T01:00:00+00:00",
            ],
            "temperature_850hpa": [-6.5, -6.8],
            "relative_humidity_700hpa": [88.0, 91.0],
        }
    )


class ForecastRecordFactory(factory.django.DjangoModelFactory[ForecastRecord]):
    """Factory for ForecastRecord rows (SNOW-1640): one run's slim forecast.

    Defaults to a location's run today forecasting 25 cm two days out. Pass
    ``location=None, grid_point=…`` for a storm-grid record (SNOW-1641).
    """

    class Meta:
        """Factory metadata."""

        model = ForecastRecord
        django_get_or_create = ("location", "grid_point", "forecast_on", "observed_on")

    location = factory.SubFactory(LocationFactory)
    grid_point = None
    forecast_on = factory.LazyFunction(django_timezone.localdate)
    observed_on = factory.LazyAttribute(
        lambda row: row.forecast_on + datetime.timedelta(days=2)
    )
    lead_days = factory.LazyAttribute(
        lambda row: (row.observed_on - row.forecast_on).days
    )
    source = ForecastRecord.Source.LIVE
    snowfall_cm = 25.0
    rain_mm = 0.0
    freezing_level_min_m = 1200.0
    temperature_min_c = -6.0
    temperature_max_c = -1.0
    freezing_level_max_m = 1600.0
    gust_max_kmh = 45.0
    wind_direction_deg = 300.0


class StormCandidateFactory(factory.django.DjangoModelFactory[StormCandidate]):
    """Factory for StormCandidate rows (SNOW-1642): one run's storm window.

    Defaults to an unconfirmed Swiss Nordstau found by today's run, one
    and two days ahead, bringing 20 cm to 18 of 41 resorts. A run holds
    one candidate per first day (SNOW-1694); pass ``countries=[…]`` for a
    storm across a border.
    """

    class Meta:
        """Factory metadata."""

        model = StormCandidate

    countries = factory.LazyFunction(lambda: ["CH"])
    forecast_on = factory.LazyFunction(django_timezone.localdate)
    first_day = factory.LazyAttribute(
        lambda row: row.forecast_on + datetime.timedelta(days=1)
    )
    last_day = factory.LazyAttribute(
        lambda row: row.first_day + datetime.timedelta(days=1)
    )
    pattern = StormCandidate.Pattern.NORDSTAU
    grid_share = 0.42
    points_total = 120
    steering_direction_deg = 330.0
    freezing_level_drop_m = 300.0
    resorts_hit = 18
    resorts_total = 41
    threshold_cm = 20.0
    regions = factory.LazyFunction(
        lambda: [{"region_id": "CH-4115", "name": "Obergoms", "count": 18}]
    )
    runs_seen = 1
    continues = None


class FrontFactory(factory.django.DjangoModelFactory[Front]):
    """Factory for Front rows (SNOW-1676): one snapshot of one front.

    Defaults to a Swiss cold front found by today's (UTC) run, valid from
    06:00 to 12:00 UTC the next day, moving east-south-east along three
    grid points. Each front is anchored a little further east than the
    last, so the snapshot key never collides; pass ``points=[…]`` and the
    anchor for a front of your own.
    """

    class Meta:
        """Factory metadata."""

        model = Front

    forecast_on = factory.LazyFunction(
        lambda: django_timezone.now().astimezone(datetime.UTC).date()
    )
    valid_to = factory.LazyAttribute(
        lambda row: datetime.datetime.combine(
            row.forecast_on + datetime.timedelta(days=1),
            datetime.time(12),
            tzinfo=datetime.UTC,
        )
    )
    valid_from = factory.LazyAttribute(
        lambda row: row.valid_to - datetime.timedelta(hours=6)
    )
    kind = Front.Kind.COLD
    countries = factory.LazyFunction(lambda: ["CH"])
    anchor_latitude = 46.1
    anchor_longitude = factory.Sequence(lambda n: round(7.0 + n * 0.0001, 4))
    points = factory.LazyAttribute(
        lambda row: [
            [row.anchor_latitude, row.anchor_longitude],
            [round(row.anchor_latitude + 0.09, 4), row.anchor_longitude],
            [round(row.anchor_latitude + 0.18, 4), row.anchor_longitude],
        ]
    )
    mean_direction_deg = 110.0
    mean_change_c = -2.4


class FrontRunFactory(factory.django.DjangoModelFactory[FrontRun]):
    """Factory for FrontRun rows (SNOW-1676): one reconciled run's marker.

    Defaults to today's (UTC) run holding one front.
    """

    class Meta:
        """Factory metadata."""

        model = FrontRun
        django_get_or_create = ("forecast_on",)

    forecast_on = factory.LazyFunction(
        lambda: django_timezone.now().astimezone(datetime.UTC).date()
    )
    fronts_found = 1
