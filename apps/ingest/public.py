"""
apps/ingest/public.py — The one module the rest of Snowdesk imports from ingest.

Everything outside ``apps/ingest`` that needs ingest's code imports it from
here, never from a module inside the package. That keeps the boundary in one
file: what is listed below is the contract a rehosted ingest service must keep,
and anything not listed may move or change without a caller noticing.
``tests/ingest/test_boundary.py`` fails the build on a reach past this module
from ``apps/`` or ``config/`` (SNOW-1248).

Tests and the offline scripts under ``scripts/`` are exempt: a test may
exercise a private helper, and the scripts run without Django, so they import
the pure module they need directly.

The names are grouped by what they are for:

  Bulletin envelopes and archives
      Outcome tags shared by the three pipelines, unwrapping a provider's
      response into a flat list, and the NDJSON stash files.
  SLF
      Response shape detection, timestamp parsing and the archive PDF URL.
  ALBINA
      The on-demand PDF URL.
  Météo-France
      The DPBRA translator, the bulletin identity grammar and the Alpine
      massif catalogue.
  Weather
      Parsing an Open-Meteo forecast response, and the hourly shape it
      returns; the storm grid's hours, ``parse_grid_forecast`` into
      ``GridHour`` (SNOW-1641); the WMO code → icon bucket table
      (``WMO_CODE_TO_ICON_BUCKET``, ``icon_bucket_for_code``), and the
      buckets drawn as a day/night pair (SNOW-1343).
  A point
      What Open-Meteo says about one coordinate — ``fetch_forecast`` over a
      date range (``history_base_url`` for the backfill) and
      ``fetch_elevation``, or ``fetch_elevations`` for many at once, and
      ``fetch_grid_forecast``, one storm-grid point's week (SNOW-1641),
      ``GRID_FORECAST_DAYS`` long (SNOW-1691),
      and ``fetch_previous_runs``, a point's past runs over a window, parsed
      by ``parse_previous_runs`` into hours per lead (SNOW-1646) —
      and its what3words address, ``convert_to_3wa`` (``fake_address``
      offline). Each takes a coordinate, never a ``Location`` (SNOW-1249).
  Fetching bulletins
      ``fetch_bulletins`` walks one provider and yields ``NormalisedBulletin``
      and ``FetchOutcome`` items; what to do with each is the caller's
      (SNOW-1249). ``pdf_session`` is the session the Météo-France BRA
      archive is read over.
  Storing bulletins
      ``SourceBulletin``, ingest's own table, and ``store_bulletin``, which
      writes a fetched bulletin only when its content hash changes
      (SNOW-1250), building its render model as it does (SNOW-1270);
      ``rebuild_render_model`` rebuilds one stored row's model, and
      ``source_bulletin_exists`` says, without writing, whether a row is
      held — what a dry run counts (SNOW-1538).
      ``lock_source_day_ratings`` locks the day ratings a task recomputes
      (SNOW-1346).
  SLF's tendency bulletin
      ``SourceTendency``, its own table, never a ``SourceBulletin``
      (SNOW-999). ``ingest_slf_tendencies`` fetches and stores the
      evening's tendencies and counts each of ``TENDENCY_OUTCOMES``;
      ``store_tendency`` writes one, only when its hash changes;
      ``read_slf_tendency`` reads its level and hazard text.
  The weather service
      ``SourceLocation``, the reference places the service fetches, and
      ``SourceWeather``, its account of each day (SNOW-1253).
      ``sync_source_locations`` makes the place list equal what a host hands
      it, ``fetch_source_weather`` walks it, ``store_source_weather`` holds
      the past-day rule, and ``forecast_rows`` is the one request-and-parse —
      one row per day of the window (SNOW-1337) — that both the service and
      a host's own fetch share.
      ``WEATHER_COLUMNS`` names what an apply copies.
  Reading a bulletin
      The render model (SNOW-1270): ``build_render_model`` and its version,
      the provider detection, the period transition and the day-character
      cascade key — the service's interpretation of a bulletin's CAAML —
      plus the prose parser registry it uses (``parse_prose_for``), and
      what follows from the model: the day a bulletin forecasts and the
      danger range it gives it (``target_day_for_valid_from``,
      ``rate_render_model``), and its problems as terrain rules
      (``terrain_rules``) and the problems one point of ground is on
      (``problems_at``, SNOW-1395), the shape of its one core zone
      (``CoreZone``, read from the derived block, SNOW-1719), and what
      an alert compares about it (``bulletin_state``, ``BulletinState``,
      SNOW-1341). The labels and copy a page shows for them, and
      which bulletin governs a region's day, are the instance's.
  The weather backfill
      Filling a station's missing past days from the historical forecast
      API (SNOW-1275): ``plan_sweep`` and ``sweep_block``, the hourly
      budgeted walk planned and then filled a unit per task (SNOW-1399), and
      ``backfill_locations``, the admin's whole-window walk, each with an
      ``on_row`` hook for the host's apply; the window helpers and the
      weighted-call arithmetic, including ``GRID_REQUEST_WEIGHT``, what one
      storm-grid point's daily request costs (SNOW-1641), and
      ``daily_calls``, ``daily_spare`` and ``previous_runs_weight``, the
      allowance a day, what the live fetches leave of it and what a
      forecast history request costs (SNOW-1646).
  SLF's stations
      ``fetch_snow_stations``, every SLF measuring station with the latest
      snow depth it reported, as ``SnowStationReading`` (SNOW-1725), from
      the responses ``fetch_payloads`` returns as ``SlfPayload``. Measured
      new snow a day at a time, as ``DailySnowReading`` (SNOW-1782):
      ``parse_study_plot_days`` over those same responses,
      ``fetch_imis_daily_snow`` and ``fetch_study_plot_history``.
  Passes and resorts
      ``SourcePass`` and ``SourceResort``, the curated records held as the
      JSON document a client applies, and ``sync_source_documents``, which
      makes either list equal what a host hands it (SNOW-1271).
  The ski-touring map
      ``SourceSkiSegment`` and ``SourceSkiTour``, swisstopo's network and
      SAC's tours over it, and ``import_ski_archive``, which makes both
      equal one GeoPackage zip, downloaded by ``download_ski_archive``
      (SNOW-1276). ``SKI_NETWORK`` and ``SKI_TOURS`` name the two kinds.
      Each tour's walk and drawing, made once, offline, by the service
      (SNOW-1316): ``tours_to_render`` names the tours with a walk or a
      drawing to make, ``render_source_tour`` makes it — idempotent by
      fingerprint — with ``tour_summits`` and ``terrain_grid`` loaded once
      per run, or ``tour_summit`` for one tour rendered as a task
      (SNOW-1345), which ``needs_render`` re-checks and ``needs_walk``
      says will ask the tile origin (SNOW-1397); ``RenderOutcome``
      names what it did.
  Wildlife rest zones
      ``SourceRestZone``, FOEN's Wildruhezonen as polygons, and
      ``import_rest_zones``, which makes them equal what geo.admin holds —
      every canton read before anything is written, so one failed canton
      raises ``RestZoneImportError`` and changes nothing (SNOW-1263).
      ``REST_ZONES`` names the kind.
  The data feed
      ``WEATHER_FEED_V2`` (``/api/data/v2/weather/``, keyed by the
      service's place uuid, SNOW-1253), the v2 ``LOCATIONS_FEED``,
      ``PASSES_FEED`` and ``RESORTS_FEED`` (SNOW-1271), the
      ``SKI_NETWORK_FEED`` and ``SKI_TOURS_FEED`` (SNOW-1276), the
      ``REST_ZONES_FEED`` (SNOW-1263), the ``TENDENCIES_FEED`` (SNOW-999)
      and ``BULLETINS_FEED``, with their serialisers, and the keyset paging every
      feed shares (``feed_page``, ``parse_feed_since``, ``parse_feed_limit``
      and the ``FEED_*`` constants). The host mounts them behind its own
      authentication.
"""

import apps.ingest.normalise.prose.en  # noqa: F401, I001 — registers the "en" prose parser
from apps.ingest.api.bulletins import (
    BULLETINS_FEED,
    BULLETINS_FEED_V2,
    bulletin_identity,
    serialise_source_bulletin,
)
from apps.ingest.api.day_ratings import DAY_RATINGS_FEED, serialise_source_day_rating
from apps.ingest.api.tendencies import TENDENCIES_FEED, serialise_source_tendency
from apps.ingest.day_ratings import (
    DAY_RATING_FIELDS,
    day_pairs,
    lock_source_day_ratings,
    refresh_source_day_ratings,
)
from apps.ingest.api.paging import (
    DEFAULT_LIMIT as FEED_DEFAULT_LIMIT,
    MAX_LIMIT as FEED_MAX_LIMIT,
    PARAMETER_ERRORS as FEED_PARAMETER_ERRORS,
    VERSION as FEED_VERSION,
    Feed,
    FeedQueryError,
    page as feed_page,
    parse_day as parse_feed_day,
    parse_limit as parse_feed_limit,
    parse_since as parse_feed_since,
)
from apps.ingest.api.reference import (
    LOCATIONS_FEED,
    PASSES_FEED,
    RESORTS_FEED,
    REST_ZONES_FEED,
    SKI_NETWORK_FEED,
    SKI_TOURS_FEED,
    serialise_source_document,
    serialise_source_ski_tour,
    serialise_source_location,
)
from apps.ingest.api.weather import (
    WEATHER_FEED as WEATHER_FEED_V2,
    serialise_source_weather,
)
from apps.ingest.backfill import (
    ADMIN_MAX_LOCATIONS,
    GRID_REQUEST_WEIGHT,
    INTER_LOCATION_DELAY,
    LIVE_FETCHES_PER_DAY,
    BackfillResult,
    SweepResult,
    SweepUnit,
    backfill_floor,
    backfill_locations,
    backfill_until,
    daily_calls,
    daily_spare,
    expected_days,
    plan_sweep,
    previous_runs_weight,
    request_weight,
    sweep_block,
    sweep_budget,
    upstream_unavailable,
)
from apps.ingest.models import (
    WEATHER_COLUMNS,
    ImmutableSourceWeatherError,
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
from apps.ingest.normalise.albina import albina_pdf_url
from apps.ingest.normalise.fetcher_common import (
    OUTCOME_CREATED,
    OUTCOME_FAILED,
    OUTCOME_SKIPPED,
    OUTCOME_UPDATED,
    merge_ndjson_records,
    normalise_bulletin_response,
    write_ndjson_archive,
)
from apps.ingest.normalise.meteofrance.identity import (
    BULLETIN_ID_RE,
    build_bulletin_id,
    compact_publication_stamp,
)
from apps.ingest.normalise.meteofrance.massifs import (
    ALPINE_MASSIFS,
    SLUG_TO_CODE,
    normalise_slug,
    slug_to_region_id,
)
from apps.ingest.normalise.bulletin_state import (
    BULLETIN_STATE_VERSION,
    CLOCKWISE_ASPECTS,
    DANGER_NUMBER,
    DANGER_ORDER,
    NEUTRAL_PROBLEMS,
    BulletinState,
    ProblemState,
    bulletin_state,
)
from apps.ingest.normalise.day_rating import (
    DAY_RATING_VERSION,
    NO_RATING,
    DayRating,
    rate_render_model,
    target_day_for_valid_from,
    unrated_day,
)
from apps.ingest.normalise.meteofrance.translator import (
    MeteoFranceDelegatedRegionError,
    MeteoFranceTranslationError,
    format_comment_as_html,
    parse_dpbra_xml,
)
from apps.ingest.normalise.problem_terrain import (
    WET_PROBLEM_TYPES,
    CoreZone,
    ProblemAtPoint,
    TerrainRule,
    problems_at,
    terrain_rules,
)
from apps.ingest.normalise.prose import ParsedScope, parse_for as parse_prose_for
from apps.ingest.normalise.render_model import (
    DRY_PROBLEM_TYPES,
    KNOWN_PROBLEM_TYPES,
    PROBLEM_TYPE_TO_CATEGORY,
    RENDER_MODEL_VERSION,
    PeriodTransition,
    RenderModelBuildError,
    band_id_for_problem,
    band_label_for_elevation,
    build_derived,
    build_render_model,
    compute_period_transition,
    day_character_key,
    derive_problem_family,
    derived_of,
    detect_prose_spatial,
    detect_source,
    period_transition_of,
    problem_types_for,
    state_of,
)
from apps.ingest.normalise.slf import (
    CAAML_SHAPE_AGGREGATED,
    CAAML_SHAPE_PER_REGION,
    CAAML_SHAPE_UNKNOWN,
    DEFAULT_LANG as SLF_DEFAULT_LANG,
    SLF_BULLETIN_PAGE_BASE,
    CaamlPayloadShape,
    detect_caaml_shape,
    is_slf_tendency,
    normalise_slf_response,
    parse_dt,
    read_slf_tendency,
    resolve_issued_at,
    slf_pdf_url,
)
from apps.ingest.normalise.slf_archive import (
    merge as merge_slf_archive,
    read_archive as read_slf_archive,
    write_archive as write_slf_archive,
)
from apps.ingest.normalise.weather import (
    DAILY_VARIABLES,
    HOURLY_VARIABLES,
    GridHour,
    HourlyRow,
    daily_dates,
    daily_fields,
    daily_max_freezing_level,
    day_is_complete,
    hourly_rows_for_day,
    parse_dt_preserve_offset,
    parse_grid_forecast,
    parse_previous_runs,
)
from apps.ingest.normalise.weather_icons import (
    WEATHER_ICON_BUCKETS_WITH_DAY_NIGHT,
    WMO_CODE_TO_ICON_BUCKET,
    icon_bucket_for_code,
)
from apps.ingest.reference import DocumentRecord, sync_source_documents
from apps.ingest.runs import (
    OUTCOME_DELEGATED,
    OUTCOME_DUPLICATE,
    OUTCOME_SKIPPED_NEWER,
    OUTCOME_SKIPPED_OLDER,
    OUTCOME_SKIPPED_TENDENCY,
    PROVIDER_ALBINA,
    PROVIDER_METEOFRANCE,
    PROVIDER_SLF,
    FetchOutcome,
    FetchStats,
    NormalisedBulletin,
    SlfConflictingBulletinIdError,
    fetch_bulletins,
)
from apps.ingest.sources.meteofrance import pdf_session
from apps.ingest.sources.slf_stations import (
    DailySnowReading,
    SlfPayload,
    SnowStationReading,
    fetch_imis_daily_snow,
    fetch_payloads,
    fetch_snow_stations,
    fetch_study_plot_history,
    parse_study_plot_days,
)
from apps.ingest.sources.open_meteo import (
    GRID_FORECAST_DAYS,
    fetch_elevation,
    fetch_elevations,
    fetch_forecast,
    fetch_grid_forecast,
    fetch_previous_runs,
    history_base_url,
)
from apps.ingest.rest_zones import (
    REST_ZONES,
    RestZoneImportError,
    import_rest_zones,
)
from apps.ingest.ski import (
    SKI_NETWORK,
    SKI_TOURS,
    SkiArchiveError,
    import_ski_archive,
)
from apps.ingest.ski_render import (
    RenderOutcome,
    needs_render,
    needs_walk,
    render_source_tour,
    terrain_grid,
    tour_summit,
    tour_summits,
    tours_to_render,
)
from apps.ingest.sources.slf import PAGE_SIZE as SLF_PAGE_SIZE
from apps.ingest.sources.swisstopo import SwisstopoError, download_ski_archive
from apps.ingest.sources.what3words import convert_to_3wa, fake_address
from apps.ingest.store import (
    OUTCOME_UNCHANGED,
    REBUILD_FAILED,
    REBUILT,
    caaml_envelope,
    rebuild_render_model,
    source_bulletin_exists,
    source_caaml,
    store_bulletin,
)
from apps.ingest.tendencies import (
    TENDENCY_OUTCOMES,
    ingest_slf_tendencies,
    store_tendency,
)
from apps.ingest.weather import (
    FORECAST_DAYS,
    HOURLY_DAYS,
    LocationRecord,
    fetch_source_location,
    fetch_source_weather,
    forecast_rows,
    store_source_weather,
    sync_source_locations,
)

__all__ = [
    "BULLETIN_STATE_VERSION",
    "BulletinState",
    "CLOCKWISE_ASPECTS",
    "DANGER_NUMBER",
    "DANGER_ORDER",
    "NEUTRAL_PROBLEMS",
    "ProblemState",
    "bulletin_state",
    "RenderOutcome",
    "needs_render",
    "needs_walk",
    "render_source_tour",
    "terrain_grid",
    "tour_summit",
    "tour_summits",
    "tours_to_render",
    "parse_feed_day",
    "BULLETINS_FEED_V2",
    "ADMIN_MAX_LOCATIONS",
    "ALPINE_MASSIFS",
    "BULLETINS_FEED",
    "BULLETIN_ID_RE",
    "CAAML_SHAPE_AGGREGATED",
    "CAAML_SHAPE_PER_REGION",
    "CAAML_SHAPE_UNKNOWN",
    "DAILY_VARIABLES",
    "DAY_RATINGS_FEED",
    "DAY_RATING_FIELDS",
    "DAY_RATING_VERSION",
    "DRY_PROBLEM_TYPES",
    "FEED_DEFAULT_LIMIT",
    "FEED_MAX_LIMIT",
    "FEED_PARAMETER_ERRORS",
    "FEED_VERSION",
    "FORECAST_DAYS",
    "GRID_FORECAST_DAYS",
    "GRID_REQUEST_WEIGHT",
    "HOURLY_DAYS",
    "HOURLY_VARIABLES",
    "INTER_LOCATION_DELAY",
    "KNOWN_PROBLEM_TYPES",
    "LIVE_FETCHES_PER_DAY",
    "LOCATIONS_FEED",
    "NO_RATING",
    "OUTCOME_CREATED",
    "OUTCOME_DELEGATED",
    "OUTCOME_DUPLICATE",
    "OUTCOME_FAILED",
    "OUTCOME_SKIPPED",
    "OUTCOME_SKIPPED_NEWER",
    "OUTCOME_SKIPPED_OLDER",
    "OUTCOME_SKIPPED_TENDENCY",
    "OUTCOME_UNCHANGED",
    "OUTCOME_UPDATED",
    "PASSES_FEED",
    "PROBLEM_TYPE_TO_CATEGORY",
    "PROVIDER_ALBINA",
    "PROVIDER_METEOFRANCE",
    "PROVIDER_SLF",
    "REBUILD_FAILED",
    "REBUILT",
    "RENDER_MODEL_VERSION",
    "RESORTS_FEED",
    "REST_ZONES",
    "REST_ZONES_FEED",
    "SKI_NETWORK",
    "SKI_NETWORK_FEED",
    "SKI_TOURS",
    "SKI_TOURS_FEED",
    "SLF_BULLETIN_PAGE_BASE",
    "SLF_DEFAULT_LANG",
    "SLF_PAGE_SIZE",
    "SLUG_TO_CODE",
    "TENDENCIES_FEED",
    "TENDENCY_OUTCOMES",
    "WEATHER_COLUMNS",
    "WEATHER_FEED_V2",
    "WEATHER_ICON_BUCKETS_WITH_DAY_NIGHT",
    "WMO_CODE_TO_ICON_BUCKET",
    "WET_PROBLEM_TYPES",
    "BackfillResult",
    "CaamlPayloadShape",
    "CoreZone",
    "DailySnowReading",
    "DayRating",
    "DocumentRecord",
    "Feed",
    "FeedQueryError",
    "FetchOutcome",
    "FetchStats",
    "GridHour",
    "HourlyRow",
    "ImmutableSourceWeatherError",
    "LocationRecord",
    "MeteoFranceDelegatedRegionError",
    "MeteoFranceTranslationError",
    "NormalisedBulletin",
    "ParsedScope",
    "PeriodTransition",
    "ProblemAtPoint",
    "RenderModelBuildError",
    "SourceBulletin",
    "SourceDayRating",
    "SourceLocation",
    "SourcePass",
    "SourceResort",
    "SourceRestZone",
    "RestZoneImportError",
    "SourceSkiSegment",
    "SourceSkiTour",
    "SourceTendency",
    "SourceWeather",
    "SkiArchiveError",
    "SlfConflictingBulletinIdError",
    "SlfPayload",
    "SnowStationReading",
    "SwisstopoError",
    "SweepResult",
    "SweepUnit",
    "TerrainRule",
    "albina_pdf_url",
    "backfill_floor",
    "backfill_locations",
    "backfill_until",
    "band_id_for_problem",
    "band_label_for_elevation",
    "build_bulletin_id",
    "build_derived",
    "build_render_model",
    "compact_publication_stamp",
    "compute_period_transition",
    "convert_to_3wa",
    "daily_calls",
    "daily_dates",
    "daily_fields",
    "daily_max_freezing_level",
    "daily_spare",
    "day_character_key",
    "day_is_complete",
    "day_pairs",
    "derive_problem_family",
    "derived_of",
    "detect_caaml_shape",
    "detect_prose_spatial",
    "detect_source",
    "download_ski_archive",
    "expected_days",
    "fake_address",
    "feed_page",
    "fetch_bulletins",
    "fetch_elevation",
    "fetch_elevations",
    "fetch_forecast",
    "fetch_grid_forecast",
    "fetch_previous_runs",
    "fetch_imis_daily_snow",
    "fetch_payloads",
    "fetch_snow_stations",
    "fetch_study_plot_history",
    "fetch_source_location",
    "fetch_source_weather",
    "forecast_rows",
    "format_comment_as_html",
    "history_base_url",
    "import_rest_zones",
    "import_ski_archive",
    "hourly_rows_for_day",
    "icon_bucket_for_code",
    "lock_source_day_ratings",
    "merge_ndjson_records",
    "merge_slf_archive",
    "normalise_bulletin_response",
    "normalise_slf_response",
    "normalise_slug",
    "parse_dpbra_xml",
    "parse_dt",
    "parse_dt_preserve_offset",
    "parse_grid_forecast",
    "parse_study_plot_days",
    "parse_previous_runs",
    "parse_feed_limit",
    "parse_feed_since",
    "parse_prose_for",
    "plan_sweep",
    "previous_runs_weight",
    "period_transition_of",
    "pdf_session",
    "problem_types_for",
    "problems_at",
    "rate_render_model",
    "read_slf_archive",
    "rebuild_render_model",
    "source_bulletin_exists",
    "source_caaml",
    "caaml_envelope",
    "content_hash",
    "refresh_source_day_ratings",
    "request_weight",
    "resolve_issued_at",
    "is_slf_tendency",
    "ingest_slf_tendencies",
    "read_slf_tendency",
    "serialise_source_tendency",
    "store_tendency",
    "serialise_source_bulletin",
    "bulletin_identity",
    "serialise_source_day_rating",
    "serialise_source_document",
    "serialise_source_ski_tour",
    "serialise_source_location",
    "serialise_source_weather",
    "slf_pdf_url",
    "slug_to_region_id",
    "state_of",
    "store_bulletin",
    "store_source_weather",
    "sweep_block",
    "sweep_budget",
    "sync_source_documents",
    "sync_source_locations",
    "target_day_for_valid_from",
    "upstream_unavailable",
    "terrain_rules",
    "unrated_day",
    "write_ndjson_archive",
    "write_slf_archive",
]
