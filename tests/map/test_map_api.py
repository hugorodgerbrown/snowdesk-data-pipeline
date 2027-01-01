"""
tests/map/test_map_api.py — Tests for the /api/ JSON endpoints.

Covers the endpoints consumed by the /map/ page:

* ``api:ratings``               — unified ratings endpoint (SNOW-239).
                                  Optional ?d=YYYY-MM-DD and ?country= filters.
* ``api:resorts_by_region``     — resort list per region.
* ``api:regions_geojson``       — FeatureCollection of L4 region polygons;
                                  carries ``slug`` property (SNOW-314).
* ``api:major_regions_geojson`` — FeatureCollection of L1 region polygons (SNOW-59).
* ``api:sub_regions_geojson``   — FeatureCollection of L2 region polygons (SNOW-59).
* ``api:region_summary``        — tooltip with danger-rating chip (?d= aware),
                                  English breadcrumb, date caption, and bulletin
                                  CTA (SNOW-174). Resort list removed.
                                  SNOW-501: curated metadata rows (operator,
                                  website, lift/run counts, piste length,
                                  elevation range, typical season) — blank
                                  fields render a placeholder instead of
                                  being omitted, staff-worded via ``is_staff``.

SNOW-252 — peak semantics:
* ``api:ratings`` choropleth emits peak (max_rating) for two-period escalating days.
* ``api:region_summary`` tooltip chip shows peak, not morning, on split days.

SNOW-419:
* ``api:community_reports_geojson`` — anonymised, day-windowed
  ``FieldObservation`` overlay.

SNOW-1456:
* ``api:map_3d_test`` — POST one anonymous 3D test result: 204 written,
  204 dropped over the rate limit, 400 for a bad shape, verdict or overlay,
  403 without CSRF, 405 for a GET, 413 over 16 KiB.

"""

from __future__ import annotations

import datetime as dt
import gzip
import json
from collections.abc import Callable
from typing import Any
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.db import connection
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from freezegun import freeze_time
from pytest_django.fixtures import Settings

from apps.bulletins.models import Bulletin, RegionDayRating
from apps.bulletins.services.grouping import compute_bulletin_grouping_boundary
from apps.bulletins.services.slf_fetcher import BulletinSource
from apps.map import api as map_api
from apps.map.models import FeedBody, Map3dDeviceTest
from apps.observations.models import FieldObservation
from apps.regions.models import Resort
from apps.regions.services.basemap_tiles import MICRO_BAND, blob_summary, build_blob
from tests.factories import (
    BulletinFactory,
    BulletinGroupingFactory,
    FieldObservationFactory,
    LocationFactory,
    MajorRegionFactory,
    MicroRegionFactory,
    RegionBulletinFactory,
    RegionDayRatingFactory,
    ResortFactory,
    SubRegionFactory,
    UserFactory,
)

# ---------------------------------------------------------------------------
# ratings (SNOW-239)
# ---------------------------------------------------------------------------

# Shared fixture data used across ratings tests.
# CH: two regions, two dates. FR: one region, one date.
_RATINGS_DAY_ONE = dt.date(2026, 1, 15)
_RATINGS_DAY_TWO = dt.date(2026, 1, 16)


def _make_ratings_fixture() -> None:
    """Create RegionDayRating rows spanning CH and FR for two dates."""
    ch_major = MajorRegionFactory.create(prefix="CH-4", country="CH")
    ch_sub = SubRegionFactory.create(prefix="CH-41", major=ch_major)
    region_a = MicroRegionFactory.create(
        region_id="CH-4115", slug="ch-4115", subregion=ch_sub
    )
    region_b = MicroRegionFactory.create(
        region_id="CH-4116", slug="ch-4116", subregion=ch_sub
    )

    fr_major = MajorRegionFactory.create(prefix="FR-1", country="FR")
    fr_sub = SubRegionFactory.create(prefix="FR-1A", major=fr_major)
    region_fr = MicroRegionFactory.create(
        region_id="FR-01", slug="fr-01", subregion=fr_sub
    )

    RegionDayRatingFactory.create(
        region=region_a,
        date=_RATINGS_DAY_ONE,
        max_rating=RegionDayRating.Rating.CONSIDERABLE,
    )
    RegionDayRatingFactory.create(
        region=region_b,
        date=_RATINGS_DAY_ONE,
        max_rating=RegionDayRating.Rating.MODERATE,
    )
    RegionDayRatingFactory.create(
        region=region_a,
        date=_RATINGS_DAY_TWO,
        max_rating=RegionDayRating.Rating.HIGH,
    )
    RegionDayRatingFactory.create(
        region=region_fr,
        date=_RATINGS_DAY_ONE,
        max_rating=RegionDayRating.Rating.LOW,
    )


@pytest.fixture(autouse=True)
def clear_ratings_cache() -> None:
    """Ensure the ratings cache is clear before every test in this module."""
    cache.clear()


@pytest.mark.django_db
def test_ratings_empty_when_no_day_ratings() -> None:
    """No RegionDayRating rows → empty dict."""
    client = Client()
    response = client.get(reverse("api:ratings"))
    assert response.status_code == 200
    assert response.json() == {}


@pytest.mark.django_db
def test_ratings_no_filters_returns_all_countries_and_dates() -> None:
    """No filters → full season, all countries, expected shape and ints."""
    _make_ratings_fixture()
    response = Client().get(reverse("api:ratings"))
    assert response.status_code == 200
    data = response.json()

    assert set(data.keys()) == {"2026-01-15", "2026-01-16"}
    # Considerable=3, moderate=2, high=4, low=1 — see _RATING_TO_INT.
    assert data["2026-01-15"]["CH-4115"] == 3
    assert data["2026-01-15"]["CH-4116"] == 2
    assert data["2026-01-15"]["FR-01"] == 1
    assert data["2026-01-16"]["CH-4115"] == 4
    assert "FR-01" not in data["2026-01-16"]


@pytest.mark.django_db
def test_ratings_date_filter_returns_single_key_dict() -> None:
    """?d=YYYY-MM-DD → single-key dict for that date only."""
    _make_ratings_fixture()
    response = Client().get(reverse("api:ratings") + "?d=2026-01-15")
    assert response.status_code == 200
    data = response.json()

    assert set(data.keys()) == {"2026-01-15"}
    assert data["2026-01-15"]["CH-4115"] == 3
    assert data["2026-01-15"]["CH-4116"] == 2


@pytest.mark.django_db
def test_ratings_country_filter_returns_only_that_country() -> None:
    """?country=ch → season filtered to CH regions only."""
    _make_ratings_fixture()
    response = Client().get(reverse("api:ratings") + "?country=ch")
    assert response.status_code == 200
    data = response.json()

    # CH-4115 and CH-4116 present; FR-01 absent.
    assert "2026-01-15" in data
    assert "CH-4115" in data["2026-01-15"]
    assert "CH-4116" in data["2026-01-15"]
    assert "FR-01" not in data.get("2026-01-15", {})


@pytest.mark.django_db
def test_ratings_date_and_country_filter() -> None:
    """?d=YYYY-MM-DD&country=ch → single-day, single-country."""
    _make_ratings_fixture()
    response = Client().get(reverse("api:ratings") + "?d=2026-01-15&country=ch")
    assert response.status_code == 200
    data = response.json()

    assert set(data.keys()) == {"2026-01-15"}
    assert "CH-4115" in data["2026-01-15"]
    assert "FR-01" not in data["2026-01-15"]


@pytest.mark.django_db
def test_ratings_rejects_unknown_country() -> None:
    """An unknown ?country= code returns 400."""
    response = Client().get(reverse("api:ratings") + "?country=zz")
    assert response.status_code == 400
    assert response.json()["error"] == "unknown country"


@pytest.mark.django_db
def test_ratings_rejects_malformed_date_string() -> None:
    """A malformed ?d= value returns 400."""
    for bad in ("not-a-date", "2026-13-99", "20260115", ""):
        if bad == "":
            # Empty string is treated as "no filter", not an error.
            continue
        response = Client().get(reverse("api:ratings") + f"?d={bad}")
        assert response.status_code == 400, f"Expected 400 for ?d={bad!r}"
        assert response.json()["error"] == "malformed date"


@pytest.mark.django_db
def test_ratings_country_filter_case_insensitive() -> None:
    """?country=CH and ?country=ch are treated identically."""
    _make_ratings_fixture()
    r_lower = Client().get(reverse("api:ratings") + "?country=ch")
    r_upper = Client().get(reverse("api:ratings") + "?country=CH")
    assert r_lower.status_code == 200
    assert r_upper.status_code == 200
    assert r_lower.json() == r_upper.json()


@pytest.mark.django_db
def test_ratings_cache_hit_avoids_db_on_second_call() -> None:
    """After the first call, the stored row answers and nothing is built."""
    _make_ratings_fixture()
    client = Client()
    url = reverse("api:ratings") + "?d=2026-01-15&country=ch"

    # First call — populates the cache.
    resp1 = client.get(url)
    assert resp1.status_code == 200

    # Second call — should return from cache without hitting _build_ratings_payload.
    with patch("apps.map.api._build_ratings_payload") as mock_build:
        resp2 = client.get(url)
        assert resp2.status_code == 200
        assert resp2.json() == resp1.json()
        mock_build.assert_not_called()


@pytest.mark.django_db
def test_ratings_cache_control_header() -> None:
    """Cache-Control is public, max-age=300."""
    response = Client().get(reverse("api:ratings"))
    assert response.status_code == 200
    cc = response.get("Cache-Control", "")
    assert "public" in cc
    assert "max-age=300" in cc


@pytest.mark.django_db
def test_ratings_emits_freshness_headers_when_data_present() -> None:
    """SNOW-370: ratings response carries the three freshness headers.

    ``X-Data-Generated-At`` reflects the newest ``updated_at`` across the
    returned rows (freshest fact in the payload). ``X-Data-Max-Age`` and
    ``X-Data-Unsafe-After`` are the safety-critical defaults.
    """
    _make_ratings_fixture()
    response = Client().get(reverse("api:ratings"))
    assert response.status_code == 200
    assert "X-Data-Generated-At" in response
    assert "X-Data-Max-Age" in response
    assert "X-Data-Unsafe-After" in response
    # Ratings are safety-critical, so both max-age and unsafe-after
    # are always emitted (spec §5.4).
    assert int(response["X-Data-Max-Age"]) > 0
    assert int(response["X-Data-Unsafe-After"]) > int(response["X-Data-Max-Age"])


@pytest.mark.django_db
def test_ratings_emits_freshness_headers_when_empty() -> None:
    """Empty payload still emits freshness headers using a ``now`` fallback."""
    response = Client().get(reverse("api:ratings"))
    assert response.status_code == 200
    assert response.json() == {}
    # ``X-Data-Generated-At`` is present even on empty data — a missing
    # header would signal "server doesn't know the freshness contract"
    # to the PWA client, which is wrong.
    assert "X-Data-Generated-At" in response


@pytest.mark.django_db
def test_ratings_vary_accept_encoding_not_cookie() -> None:
    """Vary header includes Accept-Encoding but not Cookie."""
    response = Client().get(reverse("api:ratings"))
    assert response.status_code == 200
    vary = response.get("Vary", "")
    assert "Accept-Encoding" in vary
    assert "Cookie" not in vary


@pytest.mark.django_db
def test_ratings_vary_no_cookie_with_analytics_enabled() -> None:
    """SNOW-299 regression: Vary: Cookie absent on ratings even (SNOW-1182: no analytics middleware).

    Nothing on this path may read request.user: that would make
    SessionMiddleware append Vary: Cookie and defeat Cache-Control: public
    CDN caching. (Until SNOW-1182 PostHog's middleware did, behind an
    exemption list; the test now guards the property itself.)
    """
    response = Client().get(reverse("api:ratings"))
    assert response.status_code == 200
    vary = response.get("Vary", "")
    assert "Accept-Encoding" in vary
    assert "Cookie" not in vary


# ---------------------------------------------------------------------------
# rating subdivisions (SNOW-1529)
# ---------------------------------------------------------------------------


def _make_subdivisions_fixture() -> None:
    """Create CH rows carrying "+", "-", "=" and blank, and an FR row."""
    ch_major = MajorRegionFactory.create(prefix="CH-4", country="CH")
    ch_sub = SubRegionFactory.create(prefix="CH-41", major=ch_major)
    regions = [
        MicroRegionFactory.create(
            region_id=f"CH-411{n}", slug=f"ch-411{n}", subregion=ch_sub
        )
        for n in range(4)
    ]
    fr_major = MajorRegionFactory.create(prefix="FR-1", country="FR")
    fr_sub = SubRegionFactory.create(prefix="FR-1A", major=fr_major)
    region_fr = MicroRegionFactory.create(
        region_id="FR-01", slug="fr-01", subregion=fr_sub
    )
    for region, suffix in zip(regions, ["+", "-", "=", ""], strict=True):
        RegionDayRatingFactory.create(
            region=region,
            date=_RATINGS_DAY_ONE,
            max_rating=RegionDayRating.Rating.CONSIDERABLE,
            max_subdivision=suffix,
        )
    RegionDayRatingFactory.create(
        region=regions[0],
        date=_RATINGS_DAY_TWO,
        max_rating=RegionDayRating.Rating.MODERATE,
        max_subdivision="-",
    )
    RegionDayRatingFactory.create(
        region=region_fr,
        date=_RATINGS_DAY_ONE,
        max_rating=RegionDayRating.Rating.LOW,
        max_subdivision="+",
    )


@pytest.mark.django_db
def test_rating_subdivisions_empty_when_no_day_ratings() -> None:
    """No RegionDayRating rows → empty dict."""
    response = Client().get(reverse("api:rating_subdivisions"))
    assert response.status_code == 200
    assert response.json() == {}


@pytest.mark.django_db
def test_rating_subdivisions_sends_each_suffix_verbatim_and_omits_blank() -> None:
    """A suffix goes out as stored ("=" too); a blank suffix is left out."""
    _make_subdivisions_fixture()
    response = Client().get(reverse("api:rating_subdivisions"))
    assert response.status_code == 200
    data = response.json()
    assert data == {
        "2026-01-15": {
            "CH-4110": "+",
            "CH-4111": "-",
            "CH-4112": "=",
            "FR-01": "+",
        },
        "2026-01-16": {"CH-4110": "-"},
    }


@pytest.mark.django_db
def test_rating_subdivisions_date_and_country_filter() -> None:
    """?d= and ?country= narrow the payload as on the ratings feed."""
    _make_subdivisions_fixture()
    response = Client().get(
        reverse("api:rating_subdivisions") + "?d=2026-01-15&country=CH"
    )
    assert response.status_code == 200
    assert response.json() == {
        "2026-01-15": {"CH-4110": "+", "CH-4111": "-", "CH-4112": "="},
    }


@pytest.mark.django_db
def test_rating_subdivisions_rejects_unknown_country() -> None:
    """An unknown ?country= code returns 400."""
    response = Client().get(reverse("api:rating_subdivisions") + "?country=zz")
    assert response.status_code == 400
    assert response.json()["error"] == "unknown country"


@pytest.mark.django_db
@pytest.mark.parametrize("bad", ["not-a-date", "2026-13-99", "20260115"])
def test_rating_subdivisions_rejects_malformed_date(bad: str) -> None:
    """A malformed ?d= value returns 400."""
    response = Client().get(reverse("api:rating_subdivisions") + f"?d={bad}")
    assert response.status_code == 400
    assert response.json()["error"] == "malformed date"


@pytest.mark.django_db
def test_rating_subdivisions_cache_hit_avoids_db_on_second_call() -> None:
    """The second call for one key is served from the server-side cache."""
    _make_subdivisions_fixture()
    client = Client()
    url = reverse("api:rating_subdivisions") + "?d=2026-01-15&country=ch"
    first = client.get(url)
    with patch("apps.map.api._build_subdivisions_payload") as mock_build:
        second = client.get(url)
        mock_build.assert_not_called()
    assert second.json() == first.json()


@pytest.mark.django_db
def test_rating_subdivisions_headers_match_the_ratings_feed() -> None:
    """Public 300 s cache, freshness headers, Vary without Cookie."""
    _make_subdivisions_fixture()
    response = Client().get(reverse("api:rating_subdivisions"))
    cc = response.get("Cache-Control", "")
    assert "public" in cc
    assert "max-age=300" in cc
    assert "X-Data-Generated-At" in response
    assert int(response["X-Data-Unsafe-After"]) > int(response["X-Data-Max-Age"])
    vary = response.get("Vary", "")
    assert "Accept-Encoding" in vary
    assert "Cookie" not in vary


@pytest.mark.django_db
def test_map_page_carries_the_rating_subdivisions_url() -> None:
    """The #map element hands the feed's URL to map.js."""
    response = Client().get(reverse("public:map"))
    assert response.status_code == 200
    expected = f'data-rating-subdivisions-url="{reverse("api:rating_subdivisions")}"'
    assert expected in response.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url_name",
    ["api:regions_geojson", "api:major_regions_geojson", "api:sub_regions_geojson"],
)
def test_geojson_no_cookie_vary_with_analytics_enabled(url_name: str) -> None:
    """SNOW-299 regression: Vary: Cookie absent on GeoJSON endpoints (SNOW-1182: no analytics middleware).

    Nothing on these paths may read request.user: that would make
    SessionMiddleware append Vary: Cookie and defeat Cache-Control: public
    CDN caching.
    """
    url = reverse(url_name) + "?country=ch"
    response = Client().get(url)
    assert response.status_code == 200
    vary = response.get("Vary", "")
    assert "Accept-Encoding" in vary, (
        f"Expected Accept-Encoding in Vary with analytics enabled; got: {vary!r}"
    )
    assert "Cookie" not in vary, f"Vary: Cookie must not be set ; got: {vary!r}"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url",
    [
        "api:resorts_by_region",
        "api:resorts_geojson",
        # bulletin_groupings requires a ?d= param to return 200.
        "api:bulletin_groupings_geojson?d=2026-01-15",
    ],
)
def test_remaining_cacheable_endpoints_no_cookie_vary_with_analytics_enabled(
    url: str,
) -> None:
    """SNOW-299 regression: the remaining exempt cacheable endpoints stay Cookie-free.

    Covers the three paths not exercised by the ratings/GeoJSON regression
    tests above. A read of request.user would let SessionMiddleware append
    Vary: Cookie, defeating the Cache-Control: public CDN caching these
    endpoints set.
    """
    name, _, query = url.partition("?")
    target = reverse(name) + (f"?{query}" if query else "")
    response = Client().get(target)
    assert response.status_code == 200
    vary = response.get("Vary", "")
    assert "Accept-Encoding" in vary, (
        f"Expected Accept-Encoding in Vary with analytics enabled; got: {vary!r}"
    )
    assert "Cookie" not in vary, f"Vary: Cookie must not be set ; got: {vary!r}"


# ---------------------------------------------------------------------------
# resorts-by-region
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_resorts_by_region_empty_when_no_resorts() -> None:
    """No Resort rows → empty dict."""
    client = Client()
    response = client.get(reverse("api:resorts_by_region"))
    assert response.status_code == 200
    assert response.json() == {}


@pytest.mark.django_db
def test_resorts_by_region_groups_names_alphabetically() -> None:
    """Resorts are grouped by region_id and returned in alphabetical order."""
    region = MicroRegionFactory.create(region_id="CH-4115", slug="ch-4115")
    ResortFactory.create(region=region, name="Verbier")
    ResortFactory.create(region=region, name="La Chaux")

    # A region with no resorts should be absent from the response.
    MicroRegionFactory.create(region_id="CH-9999", slug="ch-9999")

    client = Client()
    data = client.get(reverse("api:resorts_by_region")).json()
    assert data == {"CH-4115": ["La Chaux", "Verbier"]}


# ---------------------------------------------------------------------------
# regions.geojson
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_regions_geojson_returns_feature_collection() -> None:
    """Every Region with a non-null boundary becomes a Feature (CH filter)."""
    boundary = {
        "type": "Polygon",
        "coordinates": [
            [[6.9, 46.4], [7.0, 46.4], [7.0, 46.5], [6.9, 46.5], [6.9, 46.4]]
        ],
    }
    ch_major = MajorRegionFactory.create(prefix="CH-4", country="CH")
    sub_with_name = SubRegionFactory.create(
        prefix="CH-41",
        major=ch_major,
        name_native="Bas-Valais",
        name_en="Lower Valais",
    )
    # AT/IT fixtures store the prefix as the placeholder name; the API
    # blanks it out so the client doesn't render a redundant code.
    at_major = MajorRegionFactory.create(prefix="AT-02", country="AT")
    sub_placeholder = SubRegionFactory.create(
        prefix="AT-02-01",
        major=at_major,
        name_native="AT-02-01",
        name_en="AT-02-01",
    )
    MicroRegionFactory.create(
        region_id="CH-4115",
        name="Valais",
        slug="ch-4115",
        boundary=boundary,
        subregion=sub_with_name,
    )
    MicroRegionFactory.create(
        region_id="AT-02-01-01",
        name="AT-02-01-01",
        slug="at-02-01-01",
        boundary=boundary,
        subregion=sub_placeholder,
    )
    # Region without boundary — should be skipped.
    MicroRegionFactory.create(
        region_id="CH-9999",
        name="No geometry",
        slug="ch-9999",
        boundary=None,
    )

    client = Client()
    response = client.get(reverse("api:regions_geojson") + "?country=ch")
    assert response.status_code == 200
    data = response.json()

    assert data["type"] == "FeatureCollection"
    # Find our CH-4115 feature among any that exist.
    by_id = {f["properties"]["id"]: f for f in data["features"]}
    assert "CH-4115" in by_id
    assert "CH-9999" not in by_id  # boundary=None → skipped
    feature = by_id["CH-4115"]
    assert feature["type"] == "Feature"
    assert feature["properties"]["id"] == "CH-4115"
    assert feature["properties"]["name"] == "Valais"
    assert feature["properties"]["country"] == "CH"
    assert feature["properties"]["subregion_name"] == "Lower Valais"
    assert feature["geometry"] == boundary

    # AT placeholder name_en (== prefix) is suppressed by the view.
    at_response = client.get(reverse("api:regions_geojson") + "?country=at")
    at_by_id = {f["properties"]["id"]: f for f in at_response.json()["features"]}
    assert at_by_id["AT-02-01-01"]["properties"]["subregion_name"] == ""


@pytest.mark.django_db
def test_regions_geojson_features_carry_major_name() -> None:
    """SNOW-342: each feature's properties include the L1 major-region name.

    The season-header readout uses major_name to build the Major › Minor › Micro
    breadcrumb without a second fetch. The CH feature should carry the English
    name of its MajorRegion; the AT feature uses name_en as well (no placeholder
    suppression logic applies at L1).
    """
    boundary = {
        "type": "Polygon",
        "coordinates": [
            [[6.9, 46.4], [7.0, 46.4], [7.0, 46.5], [6.9, 46.5], [6.9, 46.4]]
        ],
    }
    ch_major = MajorRegionFactory.create(
        prefix="CH-4",
        country="CH",
        name_en="Wallis",
        name_native="Valais",
    )
    sub_ch = SubRegionFactory.create(prefix="CH-41", major=ch_major)
    MicroRegionFactory.create(
        region_id="CH-4115",
        name="Valais",
        slug="ch-4115",
        boundary=boundary,
        subregion=sub_ch,
    )

    at_major = MajorRegionFactory.create(
        prefix="AT-02",
        country="AT",
        name_en="Styria",
        name_native="Steiermark",
    )
    sub_at = SubRegionFactory.create(prefix="AT-02-01", major=at_major)
    MicroRegionFactory.create(
        region_id="AT-02-01-01",
        name="AT-02-01-01",
        slug="at-02-01-01",
        boundary=boundary,
        subregion=sub_at,
    )

    client = Client()
    ch_data = client.get(reverse("api:regions_geojson") + "?country=ch").json()
    by_id = {f["properties"]["id"]: f for f in ch_data["features"]}
    assert by_id["CH-4115"]["properties"]["major_name"] == "Wallis"

    # AT region: name_en present → used as major_name.
    at_data = client.get(reverse("api:regions_geojson") + "?country=at").json()
    at_by_id = {f["properties"]["id"]: f for f in at_data["features"]}
    assert at_by_id["AT-02-01-01"]["properties"]["major_name"] == "Styria"


@pytest.mark.django_db
def test_regions_geojson_features_carry_slug() -> None:
    """SNOW-314: each feature's properties include the region's name_slug value.

    The slug is used by the client-side readout chip to build the bulletin URL
    without a second lookup (``/ch-4115/martigny-verbier/<date>/``).
    ``name_slug`` is a ``@property`` derived from ``slugify(name)`` so the
    factory receives ``name`` and we derive the expected slug value from it.
    """
    boundary = {
        "type": "Polygon",
        "coordinates": [
            [[6.9, 46.4], [7.0, 46.4], [7.0, 46.5], [6.9, 46.5], [6.9, 46.4]]
        ],
    }
    ch_major = MajorRegionFactory.create(prefix="CH-4", country="CH")
    sub = SubRegionFactory.create(prefix="CH-41", major=ch_major)
    # slugify("Martigny Verbier") == "martigny-verbier"
    MicroRegionFactory.create(
        region_id="CH-4115",
        name="Martigny Verbier",
        boundary=boundary,
        subregion=sub,
    )
    client = Client()
    response = client.get(reverse("api:regions_geojson") + "?country=ch")
    assert response.status_code == 200
    data = response.json()
    by_id = {f["properties"]["id"]: f for f in data["features"]}
    assert "slug" in by_id["CH-4115"]["properties"]
    assert by_id["CH-4115"]["properties"]["slug"] == "martigny-verbier"


@pytest.mark.django_db
def test_regions_geojson_serves_rfc7946_winding_and_a_label() -> None:
    """SNOW-1375: outer rings counter-clockwise, and a label at the centroid.

    The map's edge band is a negative line-offset, inside only for RFC 7946
    winding, and the stored boundary here is clockwise. The level label sits
    at the region's centroid Location; a region without one has no label.
    """
    from apps.regions.services.geometry import ring_area  # noqa: PLC0415 — this test alone needs it

    clockwise = {
        "type": "Polygon",
        "coordinates": [
            [[6.9, 46.4], [6.9, 46.5], [7.0, 46.5], [7.0, 46.4], [6.9, 46.4]]
        ],
    }
    ch_major = MajorRegionFactory.create(prefix="CH-4", country="CH")
    sub = SubRegionFactory.create(prefix="CH-41", major=ch_major)
    centroid = LocationFactory.create(latitude=46.45, longitude=6.95)
    MicroRegionFactory.create(
        region_id="CH-4115",
        boundary=clockwise,
        subregion=sub,
        centroid_location=centroid,
    )
    MicroRegionFactory.create(region_id="CH-4116", boundary=clockwise, subregion=sub)
    cache.clear()
    data = Client().get(reverse("api:regions_geojson") + "?country=ch").json()
    by_id = {f["properties"]["id"]: f for f in data["features"]}
    for feature in by_id.values():
        assert ring_area(feature["geometry"]["coordinates"][0]) > 0
    assert by_id["CH-4115"]["properties"]["label"] == [6.95, 46.45]
    assert "label" not in by_id["CH-4116"]["properties"]


# SNOW-1788: a stored boundary at full precision, and as the map draws it.
_FULL_BOUNDARY = {
    "type": "Polygon",
    "coordinates": [
        [
            [6.90000012345, 46.4, 900.0],
            [7.00000067891, 46.4, 900.0],
            [7.00000067891, 46.5, 900.0],
            [6.90000012345, 46.4, 900.0],
        ]
    ],
}
_DRAWN_BOUNDARY = {
    "type": "Polygon",
    "coordinates": [[[6.9, 46.4], [7.000001, 46.4], [7.000001, 46.5], [6.9, 46.4]]],
}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("url_name", "tier"),
    [
        ("api:regions_geojson", "micro"),
        ("api:major_regions_geojson", "major"),
        ("api:sub_regions_geojson", "sub"),
    ],
)
def test_region_feeds_are_rounded_past_an_old_cache_entry(
    url_name: str, tier: str
) -> None:
    """Each tier serves 6 decimal places, and not what was cached before it did."""
    major = MajorRegionFactory.create(
        prefix="CH-4", country="CH", boundary=_FULL_BOUNDARY
    )
    sub = SubRegionFactory.create(prefix="CH-41", major=major, boundary=_FULL_BOUNDARY)
    region = MicroRegionFactory.create(
        region_id="CH-4115", subregion=sub, boundary=_FULL_BOUNDARY
    )
    # What the same request was cached under before the version moved.
    live_key = map_api._region_geojson_cache_key(tier, "CH")
    assert ":v3:" in live_key
    cache.set(live_key.replace(":v3:", ":v2:"), {"features": []}, 300)

    data = Client().get(reverse(url_name) + "?country=ch").json()

    assert [f["geometry"] for f in data["features"]] == [_DRAWN_BOUNDARY]
    region.refresh_from_db()
    assert region.boundary == _FULL_BOUNDARY


# ---------------------------------------------------------------------------
# major-regions.geojson / sub-regions.geojson  (SNOW-59)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_major_regions_geojson_returns_feature_collection() -> None:
    """L1 majors with a non-null boundary become Features; null boundary skipped.

    Uses AT prefix to avoid collisions with any pre-loaded CH-* fixture rows.
    """
    boundary = {
        "type": "Polygon",
        "coordinates": [
            [[6.9, 46.4], [7.0, 46.4], [7.0, 46.5], [6.9, 46.5], [6.9, 46.4]]
        ],
    }
    MajorRegionFactory.create(
        prefix="AT-1", country="AT", name_en="Vorarlberg", boundary=boundary
    )
    # Major without boundary — should be skipped.
    MajorRegionFactory.create(
        prefix="AT-2", country="AT", name_en="Tirol", boundary=None
    )

    client = Client()
    response = client.get(reverse("api:major_regions_geojson") + "?country=at")
    assert response.status_code == 200
    data = response.json()
    assert data["type"] == "FeatureCollection"

    by_prefix = {f["properties"]["prefix"]: f for f in data["features"]}
    assert "AT-1" in by_prefix
    assert "AT-2" not in by_prefix  # boundary=None → skipped

    feature = by_prefix["AT-1"]
    assert feature["type"] == "Feature"
    assert feature["properties"]["prefix"] == "AT-1"
    assert feature["properties"]["name_en"] == "Vorarlberg"
    assert feature["properties"]["country"] == "AT"
    assert feature["geometry"] == boundary


@pytest.mark.django_db
def test_sub_regions_geojson_returns_feature_collection() -> None:
    """L2 subs with a non-null boundary become Features; null boundary skipped."""
    major = MajorRegionFactory.create(prefix="AT-1", country="AT", name_en="Vorarlberg")
    boundary = {
        "type": "Polygon",
        "coordinates": [
            [[6.9, 46.4], [7.0, 46.4], [7.0, 46.5], [6.9, 46.5], [6.9, 46.4]]
        ],
    }
    SubRegionFactory.create(
        prefix="AT-11",
        major=major,
        name_en="Vorarlberg North",
        boundary=boundary,
    )
    SubRegionFactory.create(
        prefix="AT-12",
        major=major,
        name_en="Vorarlberg South",
        boundary=None,
    )

    client = Client()
    response = client.get(reverse("api:sub_regions_geojson") + "?country=at")
    assert response.status_code == 200
    data = response.json()
    assert data["type"] == "FeatureCollection"

    by_prefix = {f["properties"]["prefix"]: f for f in data["features"]}
    assert "AT-11" in by_prefix
    assert "AT-12" not in by_prefix  # boundary=None → skipped

    feature = by_prefix["AT-11"]
    assert feature["properties"]["prefix"] == "AT-11"
    assert feature["properties"]["name_en"] == "Vorarlberg North"
    assert feature["properties"]["country"] == "AT"
    assert feature["geometry"] == boundary


# ---------------------------------------------------------------------------
# properties.download + region-basemap-tiles  (SNOW-521 — MicroRegion only)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_major_regions_geojson_never_carries_download() -> None:
    """MajorRegion (L1) has no basemap_download field — the key never appears."""
    MajorRegionFactory.create(
        prefix="AT-1",
        country="AT",
        boundary={
            "type": "Polygon",
            "coordinates": [
                [[6.9, 46.4], [7.0, 46.4], [7.0, 46.5], [6.9, 46.5], [6.9, 46.4]]
            ],
        },
    )
    client = Client()
    data = client.get(reverse("api:major_regions_geojson") + "?country=at").json()
    feature = next(f for f in data["features"] if f["properties"]["prefix"] == "AT-1")
    assert "download" not in feature["properties"]


@pytest.mark.django_db
def test_sub_regions_geojson_never_carries_download() -> None:
    """SubRegion (L2) has no basemap_download field — the key never appears."""
    major = MajorRegionFactory.create(prefix="AT-1", country="AT")
    SubRegionFactory.create(
        prefix="AT-11",
        major=major,
        boundary={
            "type": "Polygon",
            "coordinates": [
                [[6.9, 46.4], [7.0, 46.4], [7.0, 46.5], [6.9, 46.5], [6.9, 46.4]]
            ],
        },
    )
    client = Client()
    data = client.get(reverse("api:sub_regions_geojson") + "?country=at").json()
    feature = next(f for f in data["features"] if f["properties"]["prefix"] == "AT-11")
    assert "download" not in feature["properties"]


@pytest.mark.django_db
def test_regions_geojson_download_is_flat_micro_summary() -> None:
    """L4's properties.download is the region's own flat summary, no tier nesting."""
    boundary = {
        "type": "Polygon",
        "coordinates": [
            [[6.9, 46.4], [7.0, 46.4], [7.0, 46.5], [6.9, 46.5], [6.9, 46.4]]
        ],
    }
    micro_blob = build_blob([6.9, 46.4, 7.0, 46.5], *MICRO_BAND)
    MicroRegionFactory.create(
        region_id="CH-4115",
        boundary=boundary,
        basemap_download=micro_blob,
    )

    client = Client()
    data = client.get(reverse("api:regions_geojson") + "?country=ch").json()
    feature = next(f for f in data["features"] if f["properties"]["id"] == "CH-4115")
    download = feature["properties"]["download"]
    assert download == blob_summary(micro_blob)
    assert "z" not in download
    assert "micro" not in download
    assert "minor" not in download
    assert "major" not in download


@pytest.mark.django_db
def test_regions_geojson_omits_download_when_unset() -> None:
    """The download key is omitted when the region has no computed blob."""
    boundary = {
        "type": "Polygon",
        "coordinates": [
            [[6.9, 46.4], [7.0, 46.4], [7.0, 46.5], [6.9, 46.5], [6.9, 46.4]]
        ],
    }
    MicroRegionFactory.create(
        region_id="CH-4115",
        boundary=boundary,
        basemap_download=None,
    )

    client = Client()
    data = client.get(reverse("api:regions_geojson") + "?country=ch").json()
    feature = next(f for f in data["features"] if f["properties"]["id"] == "CH-4115")
    assert "download" not in feature["properties"]


@pytest.mark.django_db
def test_region_basemap_tiles_returns_full_blob_for_micro_region() -> None:
    """?id=<region_id> resolves a MicroRegion and returns its full blob incl. z."""
    blob = build_blob([6.9, 46.4, 7.0, 46.5], *MICRO_BAND)
    MicroRegionFactory.create(region_id="CH-4115", basemap_download=blob)

    client = Client()
    response = client.get(reverse("api:region_basemap_tiles") + "?id=CH-4115")
    assert response.status_code == 200
    assert response.json() == blob
    assert "z" in response.json()


@pytest.mark.django_db
def test_region_basemap_tiles_unknown_id_returns_404() -> None:
    """An id matching no MicroRegion 404s."""
    client = Client()
    response = client.get(reverse("api:region_basemap_tiles") + "?id=ZZ-9999")
    assert response.status_code == 404


@pytest.mark.django_db
def test_region_basemap_tiles_does_not_resolve_major_or_sub_region_prefix() -> None:
    """A MajorRegion/SubRegion prefix never resolves — MicroRegion only."""
    major = MajorRegionFactory.create(prefix="CH-4", country="CH")
    SubRegionFactory.create(prefix="CH-41", major=major)

    client = Client()
    assert (
        client.get(reverse("api:region_basemap_tiles") + "?id=CH-4").status_code == 404
    )
    assert (
        client.get(reverse("api:region_basemap_tiles") + "?id=CH-41").status_code == 404
    )


@pytest.mark.django_db
def test_region_basemap_tiles_known_region_without_blob_returns_404() -> None:
    """A known region_id whose basemap_download hasn't been computed 404s."""
    MicroRegionFactory.create(region_id="CH-4115", basemap_download=None)
    client = Client()
    response = client.get(reverse("api:region_basemap_tiles") + "?id=CH-4115")
    assert response.status_code == 404


def test_region_basemap_tiles_missing_id_returns_400() -> None:
    """A request with no ?id= param 400s rather than 404ing or 500ing."""
    client = Client()
    response = client.get(reverse("api:region_basemap_tiles"))
    assert response.status_code == 400


@pytest.mark.django_db
def test_region_basemap_tiles_cache_control_header() -> None:
    """The endpoint sets the same Cache-Control as the geojson feeds."""
    blob = build_blob([6.9, 46.4, 7.0, 46.5], *MICRO_BAND)
    MicroRegionFactory.create(region_id="CH-4115", basemap_download=blob)
    client = Client()
    response = client.get(reverse("api:region_basemap_tiles") + "?id=CH-4115")
    assert "public" in response["Cache-Control"]
    # SNOW-902: the day-long lifetime moved from max-age to the stale window,
    # so a returning client still gets an instant answer but can be told when
    # a deploy has redrawn the blob.
    assert "max-age=300" in response["Cache-Control"]
    assert "stale-while-revalidate=86400" in response["Cache-Control"]


# ---------------------------------------------------------------------------
# region-summary  (SNOW-174 pivot: tooltip, no bulletin dependency)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_region_summary_returns_html_for_known_region() -> None:
    """200 response with a single ``html`` key containing the region name."""
    major = MajorRegionFactory.create(prefix="CH-4", country="CH", name_native="Wallis")
    sub = SubRegionFactory.create(
        prefix="CH-41", major=major, name_native="Lower Valais"
    )
    MicroRegionFactory.create(
        region_id="CH-4115",
        name="Martigny – Verbier",
        slug="ch-4115",
        subregion=sub,
    )
    client = Client()
    response = client.get(reverse("api:region_summary", args=["ch-4115"]))
    assert response.status_code == 200
    data = response.json()
    assert set(data.keys()) == {"html", "level"}
    assert "Martigny" in data["html"]


@pytest.mark.django_db
def test_region_summary_includes_geographic_breadcrumb() -> None:
    """The tooltip HTML includes three breadcrumb labels (country › L1 › L2) in order.

    The region name moved to the header row alongside the chip and is no
    longer the trailing breadcrumb entry.
    """
    major = MajorRegionFactory.create(
        prefix="CH-4", country="CH", name_native="Wallis", name_en="Valais"
    )
    sub = SubRegionFactory.create(
        prefix="CH-41", major=major, name_native="Bas-Valais", name_en="Lower Valais"
    )
    MicroRegionFactory.create(
        region_id="CH-4115",
        name="Martigny – Verbier",
        slug="ch-4115",
        subregion=sub,
    )
    client = Client()
    response = client.get(reverse("api:region_summary", args=["ch-4115"]))
    assert response.status_code == 200
    html = response.json()["html"]
    # Country name is the English form from COUNTRY_NAMES, not the ISO code.
    assert "Switzerland" in html
    # English names for L1 and L2.
    assert "Valais" in html
    assert "Lower Valais" in html
    # Region name still present in the header <h2>.
    assert "Martigny" in html
    # French/German native names must not appear — the template prefers name_en.
    assert "Wallis" not in html
    assert "Bas-Valais" not in html
    # Chevron separator.
    assert "›" in html
    # The breadcrumb paragraph carries three labels; check order within it.
    breadcrumb_start = html.index("region-tooltip-breadcrumb")
    breadcrumb = html[breadcrumb_start:]
    assert breadcrumb.index("Switzerland") < breadcrumb.index("Valais")
    assert breadcrumb.index("Valais") < breadcrumb.index("Lower Valais")
    # Region name must not be inside the breadcrumb paragraph.
    bc_para_end = breadcrumb.index("</p>")
    bc_para = breadcrumb[:bc_para_end]
    assert "Martigny" not in bc_para


@pytest.mark.django_db
def test_region_summary_unknown_region_returns_404() -> None:
    """An unknown region_id returns 404."""
    client = Client()
    response = client.get(reverse("api:region_summary", args=["xx-9999"]))
    assert response.status_code == 404


@pytest.mark.django_db
def test_region_summary_emits_freshness_headers() -> None:
    """SNOW-370: tooltip response carries the three freshness headers."""
    major = MajorRegionFactory.create(prefix="CH-4", country="CH")
    sub = SubRegionFactory.create(prefix="CH-41", major=major)
    region = MicroRegionFactory.create(
        region_id="CH-4115", slug="ch-4115", subregion=sub
    )
    RegionDayRatingFactory.create(
        region=region,
        date=_RATINGS_DAY_ONE,
        max_rating=RegionDayRating.Rating.CONSIDERABLE,
    )
    response = Client().get(
        reverse("api:region_summary", args=["ch-4115"]) + "?d=2026-01-15"
    )
    assert response.status_code == 200
    assert "X-Data-Generated-At" in response
    assert "X-Data-Max-Age" in response
    assert "X-Data-Unsafe-After" in response


@pytest.mark.django_db
def test_region_summary_query_count() -> None:
    """The tooltip view issues at most 2 DB queries when the coverage cache is warm.

    SNOW-54: covered_region_ids() adds one query on a cold cache, so we
    pre-warm it before the measured block to keep the assertion deterministic.
    The warm-cache path issues zero additional queries.
    """
    from apps.bulletins.services.coverage import covered_region_ids

    major = MajorRegionFactory.create(prefix="CH-4", country="CH", name_native="Wallis")
    sub = SubRegionFactory.create(
        prefix="CH-41", major=major, name_native="Lower Valais"
    )
    MicroRegionFactory.create(region_id="CH-4115", slug="ch-4115", subregion=sub)

    # Pre-warm the coverage cache so the view's covered_region_ids() call is free.
    cache.clear()
    covered_region_ids()

    client = Client()
    with CaptureQueriesContext(connection) as ctx:
        response = client.get(reverse("api:region_summary", args=["ch-4115"]))
    assert response.status_code == 200
    # Queries: region + subregion + major join (1), RegionDayRating lookup (1).
    # The resorts prefetch was dropped in SNOW-174 when the resort list was removed.
    # Coverage cache is pre-warmed, so covered_region_ids() adds 0 queries.
    assert len(ctx.captured_queries) <= 2


@pytest.mark.django_db
def test_region_summary_accepts_date_query_param() -> None:
    """?d=YYYY-MM-DD is honoured and the chip reflects that day's rating."""
    major = MajorRegionFactory.create(prefix="CH-4", country="CH", name_native="Wallis")
    sub = SubRegionFactory.create(
        prefix="CH-41", major=major, name_native="Lower Valais"
    )
    region = MicroRegionFactory.create(
        region_id="CH-4115", slug="ch-4115", subregion=sub
    )
    target_date = dt.date(2026, 1, 15)
    RegionDayRatingFactory.create(
        region=region,
        date=target_date,
        max_rating=RegionDayRating.Rating.CONSIDERABLE,
    )

    client = Client()
    response = client.get(
        reverse("api:region_summary", args=["ch-4115"]) + "?d=2026-01-15"
    )
    assert response.status_code == 200
    html = response.json()["html"]
    # The chip should carry the considerable rating.
    assert 'data-level="considerable"' in html
    # Digit inside the chip.
    assert ">3<" in html


@pytest.mark.django_db
def test_region_summary_rejects_bad_date() -> None:
    """A malformed ?d= value returns 400 with {"error": "bad_date"}."""
    major = MajorRegionFactory.create(prefix="CH-4", country="CH", name_native="Wallis")
    sub = SubRegionFactory.create(
        prefix="CH-41", major=major, name_native="Lower Valais"
    )
    MicroRegionFactory.create(region_id="CH-4115", slug="ch-4115", subregion=sub)

    client = Client()
    response = client.get(
        reverse("api:region_summary", args=["ch-4115"]) + "?d=not-a-date"
    )
    assert response.status_code == 400
    assert response.json() == {"error": "bad_date"}


@pytest.mark.django_db
def test_region_summary_includes_headline_rating_chip() -> None:
    """The chip is a presentational .danger-tile[data-level] span — no link wrapper."""
    major = MajorRegionFactory.create(prefix="CH-4", country="CH", name_native="Wallis")
    sub = SubRegionFactory.create(
        prefix="CH-41", major=major, name_native="Lower Valais"
    )
    region = MicroRegionFactory.create(
        region_id="CH-4115", slug="ch-4115", subregion=sub
    )
    target_date = dt.date(2026, 1, 15)
    RegionDayRatingFactory.create(
        region=region,
        date=target_date,
        max_rating=RegionDayRating.Rating.HIGH,
    )

    client = Client()
    response = client.get(
        reverse("api:region_summary", args=["ch-4115"]) + "?d=2026-01-15"
    )
    assert response.status_code == 200
    html = response.json()["html"]
    # The chip carries the test id.
    assert 'data-testid="region-tooltip-rating-chip"' in html
    # The chip carries the expected data-level.
    assert 'data-level="high"' in html
    # The digit for high is 4.
    assert ">4<" in html
    # The chip is not wrapped in an anchor — only the bulletin CTA below
    # is a link (and it points at the dated bulletin URL).
    assert 'data-testid="region-tooltip-rating-link"' not in html
    assert "/ch-4115/" in html
    assert "2026-01-15" in html


@pytest.mark.django_db
def test_region_summary_no_rating_shows_fallback_icon() -> None:
    """A region with no RegionDayRating row shows the favicon icon, not a chip."""
    major = MajorRegionFactory.create(prefix="CH-4", country="CH", name_native="Wallis")
    sub = SubRegionFactory.create(
        prefix="CH-41", major=major, name_native="Lower Valais"
    )
    MicroRegionFactory.create(region_id="CH-4115", slug="ch-4115", subregion=sub)

    client = Client()
    # Use a date far in the past where no rating exists.
    response = client.get(
        reverse("api:region_summary", args=["ch-4115"]) + "?d=2000-01-01"
    )
    assert response.status_code == 200
    html = response.json()["html"]
    # No danger-tile chip rendered when there is no bulletin.
    assert "danger-tile" not in html
    assert 'data-level="no_rating"' not in html
    # Fallback icon present instead.
    assert "favicon.svg" in html


@pytest.mark.django_db
def test_region_summary_breadcrumb_uses_english_names() -> None:
    """Breadcrumb renders three levels (country › L1 › L2) in English.

    The region name is no longer the trailing breadcrumb entry — it moved
    to the inline header row alongside the chip.
    """
    major = MajorRegionFactory.create(
        prefix="CH-4", country="CH", name_native="Wallis", name_en="Valais"
    )
    sub = SubRegionFactory.create(
        prefix="CH-41",
        major=major,
        name_native="Bas-Valais",
        name_en="Lower Valais",
    )
    MicroRegionFactory.create(
        region_id="CH-4115",
        name="Martigny-Verbier",
        slug="ch-4115",
        subregion=sub,
    )

    client = Client()
    response = client.get(reverse("api:region_summary", args=["ch-4115"]))
    assert response.status_code == 200
    html = response.json()["html"]

    # Three breadcrumb labels present.
    assert "Switzerland" in html
    assert "Valais" in html
    assert "Lower Valais" in html
    # Region name appears in the header row, not the breadcrumb.
    assert "Martigny-Verbier" in html

    # Native-language names must not appear.
    assert "Wallis" not in html
    assert "Bas-Valais" not in html

    # Breadcrumb order: Switzerland › Valais › Lower Valais (no trailing region).
    breadcrumb_start = html.index("region-tooltip-breadcrumb")
    # The breadcrumb paragraph ends before the header div ends; extract just
    # the breadcrumb paragraph text for ordering assertions.
    bc = html[breadcrumb_start:]
    assert bc.index("Switzerland") < bc.index("Valais")
    assert bc.index("Valais") < bc.index("Lower Valais")
    # The region name must NOT appear inside the breadcrumb paragraph.
    # It lives in the header row (before the breadcrumb), so extract the
    # breadcrumb up to the closing </p> and verify the region name is absent.
    bc_para_end = bc.index("</p>")
    bc_para = bc[:bc_para_end]
    assert "Martigny-Verbier" not in bc_para


@pytest.mark.django_db
def test_region_summary_includes_level_key() -> None:
    """JSON response carries a ``level`` key matching the day's max_rating."""
    major = MajorRegionFactory.create(prefix="CH-4", country="CH", name_native="Wallis")
    sub = SubRegionFactory.create(
        prefix="CH-41", major=major, name_native="Lower Valais"
    )
    region = MicroRegionFactory.create(
        region_id="CH-4115", slug="ch-4115", subregion=sub
    )
    target_date = dt.date(2026, 1, 15)
    RegionDayRatingFactory.create(
        region=region,
        date=target_date,
        max_rating=RegionDayRating.Rating.CONSIDERABLE,
    )

    client = Client()
    response = client.get(
        reverse("api:region_summary", args=["ch-4115"]) + "?d=2026-01-15"
    )
    assert response.status_code == 200
    data = response.json()
    assert "level" in data
    assert data["level"] == "considerable"


@pytest.mark.django_db
def test_region_summary_level_key_falls_back_to_no_rating() -> None:
    """When no RegionDayRating exists, ``level`` is ``'no_rating'``."""
    major = MajorRegionFactory.create(prefix="CH-4", country="CH", name_native="Wallis")
    sub = SubRegionFactory.create(
        prefix="CH-41", major=major, name_native="Lower Valais"
    )
    MicroRegionFactory.create(region_id="CH-4115", slug="ch-4115", subregion=sub)

    client = Client()
    response = client.get(
        reverse("api:region_summary", args=["ch-4115"]) + "?d=2000-01-01"
    )
    assert response.status_code == 200
    assert response.json()["level"] == "no_rating"


@pytest.mark.django_db
def test_region_summary_cta_label_includes_date() -> None:
    """The bulletin CTA carries the displayed date in its label when a bulletin exists."""
    major = MajorRegionFactory.create(prefix="CH-4", country="CH", name_native="Wallis")
    sub = SubRegionFactory.create(
        prefix="CH-41", major=major, name_native="Lower Valais"
    )
    region = MicroRegionFactory.create(
        region_id="CH-4115", slug="ch-4115", subregion=sub
    )
    target_date = dt.date(2026, 1, 15)
    RegionDayRatingFactory.create(
        region=region,
        date=target_date,
        max_rating=RegionDayRating.Rating.MODERATE,
    )

    client = Client()
    response = client.get(
        reverse("api:region_summary", args=["ch-4115"]) + "?d=2026-01-15"
    )
    assert response.status_code == 200
    html = response.json()["html"]
    # CTA link is present with the expected test id.
    assert 'data-testid="region-tooltip-bulletin-link"' in html
    # CTA label carries the date — single source of truth for the displayed
    # day; no separate caption line.
    assert "Open bulletin for" in html
    # Date formatted as "j M Y" → "15 Jan 2026" (M = 3-letter month, no period;
    # SNOW-318 switched from "j N Y" so the format matches the JS scrub relabel).
    assert "15 Jan" in html
    assert "2026" in html
    # The earlier separate "Showing …" caption is gone.
    assert "Showing" not in html


# ---------------------------------------------------------------------------
# Content type
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_endpoints_return_json_content_type() -> None:
    """All map-page endpoints advertise application/json."""
    client = Client()
    for name in (
        "api:ratings",
        "api:resorts_by_region",
    ):
        response = client.get(reverse(name))
        assert response.status_code == 200
        assert response["Content-Type"].startswith("application/json")
        json.loads(response.content)

    # GeoJSON endpoints require ?country= param.
    for name in (
        "api:regions_geojson",
        "api:major_regions_geojson",
        "api:sub_regions_geojson",
    ):
        response = client.get(reverse(name) + "?country=ch")
        assert response.status_code == 200
        assert response["Content-Type"].startswith("application/json")
        json.loads(response.content)


# ---------------------------------------------------------------------------
# French regions (SNOW-179)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_regions_geojson_includes_fr_regions() -> None:
    """French L4 micro-regions appear in /api/regions.geojson?country=fr.

    The factory's auto-derived SubRegion prefix from ``region_id[:5]`` would
    produce ``"FR-68"`` which is not a valid SubRegion prefix. We pass
    ``subregion=`` explicitly so the FK points to a properly-prefixed row.
    """
    boundary = {
        "type": "MultiPolygon",
        "coordinates": [
            [[[0.5, 42.8], [0.7, 42.8], [0.7, 43.0], [0.5, 43.0], [0.5, 42.8]]]
        ],
    }
    major = MajorRegionFactory.create(prefix="FR-3", country="FR", name_en="Pyrenees")
    sub = SubRegionFactory.create(prefix="FR-3A", major=major, name_en="Pyrenees")
    MicroRegionFactory.create(
        region_id="FR-68",
        name="Louchonnais",
        slug="fr-68",
        subregion=sub,
        boundary=boundary,
    )

    client = Client()
    response = client.get(reverse("api:regions_geojson") + "?country=fr")
    assert response.status_code == 200
    data = response.json()

    ids = {f["properties"]["id"] for f in data["features"]}
    assert "FR-68" in ids

    fr_feature = next(f for f in data["features"] if f["properties"]["id"] == "FR-68")
    assert fr_feature["properties"]["name"] == "Louchonnais"
    assert fr_feature["properties"]["country"] == "FR"
    assert fr_feature["geometry"] == boundary


# ---------------------------------------------------------------------------
# display_on_map filtering (SNOW-196)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_regions_geojson_excludes_hidden_major_regions() -> None:
    """L4 micro-regions under a hidden major region are excluded from the L4 endpoint.

    A MajorRegion with display_on_map=False must not appear in
    /api/regions.geojson even when its child MicroRegion has a non-null boundary.
    A visible MajorRegion (display_on_map=True) with the same country must
    still be included.
    """
    boundary = {
        "type": "Polygon",
        "coordinates": [
            [[0.5, 42.8], [0.7, 42.8], [0.7, 43.0], [0.5, 43.0], [0.5, 42.8]]
        ],
    }

    # Hidden major region (simulates FR-3 Pyrenees).
    hidden_major = MajorRegionFactory.create(
        prefix="FR-3", country="FR", name_en="Pyrenees", display_on_map=False
    )
    hidden_sub = SubRegionFactory.create(
        prefix="FR-3A", major=hidden_major, name_en="Pyrenees"
    )
    MicroRegionFactory.create(
        region_id="FR-68",
        name="Louchonnais",
        slug="fr-68",
        subregion=hidden_sub,
        boundary=boundary,
    )

    # Visible major region (simulates FR-1 Alpes du Nord).
    visible_major = MajorRegionFactory.create(
        prefix="FR-1", country="FR", name_en="Alpes du Nord", display_on_map=True
    )
    visible_sub = SubRegionFactory.create(
        prefix="FR-1A", major=visible_major, name_en="Alpes du Nord"
    )
    MicroRegionFactory.create(
        region_id="FR-01",
        name="Chartreuse",
        slug="fr-01",
        subregion=visible_sub,
        boundary=boundary,
    )

    client = Client()
    response = client.get(reverse("api:regions_geojson") + "?country=fr")
    assert response.status_code == 200
    data = response.json()

    ids = {f["properties"]["id"] for f in data["features"]}
    assert "FR-01" in ids, "Visible micro-region must be included"
    assert "FR-68" not in ids, "Micro-region under hidden major must be excluded"


@pytest.mark.django_db
def test_major_regions_geojson_excludes_hidden_major_regions() -> None:
    """A MajorRegion with display_on_map=False is excluded from the L1 endpoint.

    display_on_map=True with a boundary must be included; display_on_map=False
    must not appear even when boundary is set.
    """
    boundary = {
        "type": "Polygon",
        "coordinates": [
            [[0.5, 42.8], [0.7, 42.8], [0.7, 43.0], [0.5, 43.0], [0.5, 42.8]]
        ],
    }

    MajorRegionFactory.create(
        prefix="FR-3",
        country="FR",
        name_en="Pyrenees",
        boundary=boundary,
        display_on_map=False,
    )
    MajorRegionFactory.create(
        prefix="FR-1",
        country="FR",
        name_en="Alpes du Nord",
        boundary=boundary,
        display_on_map=True,
    )

    client = Client()
    response = client.get(reverse("api:major_regions_geojson") + "?country=fr")
    assert response.status_code == 200
    data = response.json()

    by_prefix = {f["properties"]["prefix"]: f for f in data["features"]}
    assert "FR-1" in by_prefix, "Visible major region must be included"
    assert "FR-3" not in by_prefix, "Hidden major region must be excluded"


@pytest.mark.django_db
def test_sub_regions_geojson_excludes_hidden_major_regions() -> None:
    """A SubRegion whose parent MajorRegion has display_on_map=False is excluded.

    The L2 endpoint filters via major__display_on_map=True, so sub-regions
    under a hidden major must not appear even with a non-null boundary.
    """
    boundary = {
        "type": "Polygon",
        "coordinates": [
            [[0.5, 42.8], [0.7, 42.8], [0.7, 43.0], [0.5, 43.0], [0.5, 42.8]]
        ],
    }

    hidden_major = MajorRegionFactory.create(
        prefix="FR-3", country="FR", name_en="Pyrenees", display_on_map=False
    )
    SubRegionFactory.create(
        prefix="FR-3A", major=hidden_major, name_en="Pyrenees", boundary=boundary
    )

    visible_major = MajorRegionFactory.create(
        prefix="FR-1", country="FR", name_en="Alpes du Nord", display_on_map=True
    )
    SubRegionFactory.create(
        prefix="FR-1A", major=visible_major, name_en="Alpes du Nord", boundary=boundary
    )

    client = Client()
    response = client.get(reverse("api:sub_regions_geojson") + "?country=fr")
    assert response.status_code == 200
    data = response.json()

    by_prefix = {f["properties"]["prefix"]: f for f in data["features"]}
    assert "FR-1A" in by_prefix, "Sub-region under visible major must be included"
    assert "FR-3A" not in by_prefix, "Sub-region under hidden major must be excluded"


# ---------------------------------------------------------------------------
# Country-aware GeoJSON endpoints (SNOW-172)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_regions_geojson_rejects_missing_country() -> None:
    """Omitting ?country= returns 400."""
    client = Client()
    response = client.get(reverse("api:regions_geojson"))
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_country"


@pytest.mark.django_db
def test_regions_geojson_rejects_unknown_country() -> None:
    """An unrecognised ?country= value returns 400."""
    client = Client()
    response = client.get(reverse("api:regions_geojson") + "?country=zz")
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_country"


@pytest.mark.django_db
def test_regions_geojson_filters_by_country() -> None:
    """?country=ch returns only CH features; FR features are excluded."""
    boundary = {
        "type": "Polygon",
        "coordinates": [
            [[6.9, 46.4], [7.0, 46.4], [7.0, 46.5], [6.9, 46.5], [6.9, 46.4]]
        ],
    }
    ch_major = MajorRegionFactory.create(prefix="CH-4", country="CH")
    ch_sub = SubRegionFactory.create(prefix="CH-41", major=ch_major)
    MicroRegionFactory.create(
        region_id="CH-4115", slug="ch-4115", subregion=ch_sub, boundary=boundary
    )

    fr_major = MajorRegionFactory.create(prefix="FR-3", country="FR")
    fr_sub = SubRegionFactory.create(prefix="FR-3A", major=fr_major)
    MicroRegionFactory.create(
        region_id="FR-68", slug="fr-68", subregion=fr_sub, boundary=boundary
    )

    client = Client()
    ch_data = client.get(reverse("api:regions_geojson") + "?country=ch").json()
    ch_ids = {f["properties"]["id"] for f in ch_data["features"]}
    assert "CH-4115" in ch_ids
    assert "FR-68" not in ch_ids

    fr_data = client.get(reverse("api:regions_geojson") + "?country=fr").json()
    fr_ids = {f["properties"]["id"] for f in fr_data["features"]}
    assert "FR-68" in fr_ids
    assert "CH-4115" not in fr_ids


@pytest.mark.django_db
def test_major_regions_geojson_rejects_unknown_country() -> None:
    """An unrecognised ?country= value returns 400 for major regions."""
    client = Client()
    response = client.get(reverse("api:major_regions_geojson") + "?country=zz")
    assert response.status_code == 400


@pytest.mark.django_db
def test_sub_regions_geojson_rejects_unknown_country() -> None:
    """An unrecognised ?country= value returns 400 for sub-regions."""
    client = Client()
    response = client.get(reverse("api:sub_regions_geojson") + "?country=zz")
    assert response.status_code == 400


@pytest.mark.django_db
def test_regions_geojson_accepts_country_case_insensitive() -> None:
    """?country=CH and ?country=ch are treated identically."""
    boundary = {
        "type": "Polygon",
        "coordinates": [
            [[6.9, 46.4], [7.0, 46.4], [7.0, 46.5], [6.9, 46.5], [6.9, 46.4]]
        ],
    }
    MicroRegionFactory.create(region_id="CH-4115", slug="ch-4115", boundary=boundary)
    client = Client()
    r_lower = client.get(reverse("api:regions_geojson") + "?country=ch")
    r_upper = client.get(reverse("api:regions_geojson") + "?country=CH")
    assert r_lower.status_code == 200
    assert r_upper.status_code == 200
    assert r_lower.json() == r_upper.json()


@pytest.mark.django_db
def test_regions_geojson_sets_cache_control() -> None:
    """The Cache-Control header is set on region GeoJSON responses."""
    _ch_region_with_boundary()
    client = Client()
    response = client.get(reverse("api:regions_geojson") + "?country=ch")
    assert response.status_code == 200
    # SNOW-902: max-age is short and the day is spent in the stale window.
    assert "max-age=300" in response.get("Cache-Control", "")
    assert "stale-while-revalidate=86400" in response.get("Cache-Control", "")


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url_name",
    ["api:regions_geojson", "api:major_regions_geojson", "api:sub_regions_geojson"],
)
def test_geojson_endpoints_have_public_cache_headers(url_name: str) -> None:
    """GeoJSON endpoints carry public Cache-Control and Vary: Accept-Encoding.

    ``public`` makes the response eligible for shared caches (CDNs, proxies).
    ``Vary: Accept-Encoding`` prevents Django's SessionMiddleware from
    appending ``Vary: Cookie``, which would prevent cross-navigation caching
    in most browsers even for identical requests.
    """
    _ch_region_with_boundary()
    client = Client()
    url = reverse(url_name) + "?country=ch"
    response = client.get(url)
    assert response.status_code == 200
    cache_control = response.get("Cache-Control", "")
    assert "public" in cache_control, (
        f"Expected 'public' in Cache-Control; got: {cache_control!r}"
    )
    assert "stale-while-revalidate=86400" in cache_control, (
        f"Expected the day-long stale window; got: {cache_control!r}"
    )
    vary = response.get("Vary", "")
    assert "Cookie" not in vary, (
        f"Vary: Cookie must not be set on GeoJSON endpoints; got Vary: {vary!r}"
    )
    assert "Accept-Encoding" in vary, (
        f"Expected 'Accept-Encoding' in Vary; got: {vary!r}"
    )


@pytest.mark.django_db
def test_regions_geojson_query_count() -> None:
    """Regions GeoJSON for a country issues a bounded number of DB queries."""
    boundary = {
        "type": "Polygon",
        "coordinates": [
            [[6.9, 46.4], [7.0, 46.4], [7.0, 46.5], [6.9, 46.5], [6.9, 46.4]]
        ],
    }
    ch_major = MajorRegionFactory.create(prefix="CH-4", country="CH")
    ch_sub = SubRegionFactory.create(prefix="CH-41", major=ch_major)
    MicroRegionFactory.create(
        region_id="CH-4115", slug="ch-4115", subregion=ch_sub, boundary=boundary
    )
    MicroRegionFactory.create(
        region_id="CH-4116", slug="ch-4116", subregion=ch_sub, boundary=boundary
    )

    # SNOW-54: pre-warm the coverage cache so the view's covered_region_ids()
    # call is served from cache and the captured query count reflects only the
    # region SELECT (the autouse clear_ratings_cache fixture empties it first).
    from apps.bulletins.services.coverage import covered_region_ids

    covered_region_ids()

    client = Client()
    with CaptureQueriesContext(connection) as ctx:
        response = client.get(reverse("api:regions_geojson") + "?country=ch")
    assert response.status_code == 200
    # One SELECT with select_related joins — single query regardless of feature
    # count; coverage is pre-warmed above so it adds none.
    assert len(ctx.captured_queries) <= 1


# ---------------------------------------------------------------------------
# region-summary — no-bulletin branch (SNOW-172)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_region_summary_no_bulletin_shows_favicon_icon() -> None:
    """When no RegionDayRating exists, the tooltip shows the favicon icon instead of a chip."""
    major = MajorRegionFactory.create(prefix="FR-3", country="FR", name_en="Pyrenees")
    sub = SubRegionFactory.create(prefix="FR-3A", major=major, name_en="Pyrenees")
    MicroRegionFactory.create(
        region_id="FR-68",
        name="Haute-Tarentaise",
        slug="fr-68",
        subregion=sub,
    )

    client = Client()
    response = client.get(
        reverse("api:region_summary", args=["fr-68"]) + "?d=2026-01-15"
    )
    assert response.status_code == 200
    html = response.json()["html"]
    # Favicon icon is present.
    assert "favicon.svg" in html
    # No danger-tile chip rendered.
    assert "danger-tile" not in html
    assert (
        "<span"
        not in html.split("region-tooltip-header")[1].split("region-tooltip-name")[0]
    )


@pytest.mark.django_db
def test_region_summary_no_bulletin_shows_no_bulletin_text() -> None:
    """A covered region with no rating on the queried date shows "No bulletin available" text.

    SNOW-54: the "no bulletin" path requires the region to be covered (at least
    one RegionDayRating exists for it).  A rating on a different date makes
    the region covered; querying an unrated date then exercises the
    "covered but no rating today" branch.
    """
    major = MajorRegionFactory.create(prefix="FR-3", country="FR", name_en="Pyrenees")
    sub = SubRegionFactory.create(prefix="FR-3A", major=major, name_en="Pyrenees")
    region = MicroRegionFactory.create(
        region_id="FR-68",
        name="Haute-Tarentaise",
        slug="fr-68",
        subregion=sub,
    )
    # Create a rating on a different date so the region is covered.
    cache.clear()
    RegionDayRatingFactory.create(
        region=region,
        date=dt.date(2026, 1, 10),
        max_rating=RegionDayRating.Rating.LOW,
    )

    client = Client()
    response = client.get(
        # Query a date with no rating → "no bulletin available" branch.
        reverse("api:region_summary", args=["fr-68"]) + "?d=2026-01-15"
    )
    assert response.status_code == 200
    html = response.json()["html"]
    # "No bulletin available" text is shown with the date.
    assert "No bulletin available for" in html
    assert "15 Jan" in html
    assert "2026" in html
    # The bulletin link is absent.
    assert "Open bulletin for" not in html


@pytest.mark.django_db
def test_region_summary_no_bulletin_testid_present() -> None:
    """A covered region with no rating on the queried date carries the no-bulletin test id.

    SNOW-54: making the region covered (a rating exists on another date) ensures
    the "no bulletin available" branch is taken, not the uncovered branch.
    """
    major = MajorRegionFactory.create(prefix="FR-3", country="FR", name_en="Pyrenees")
    sub = SubRegionFactory.create(prefix="FR-3A", major=major, name_en="Pyrenees")
    region = MicroRegionFactory.create(
        region_id="FR-68",
        name="Haute-Tarentaise",
        slug="fr-68",
        subregion=sub,
    )
    # Make the region covered so the "no bulletin" path applies.
    cache.clear()
    RegionDayRatingFactory.create(
        region=region,
        date=dt.date(2026, 1, 10),
        max_rating=RegionDayRating.Rating.LOW,
    )

    client = Client()
    response = client.get(
        reverse("api:region_summary", args=["fr-68"]) + "?d=2026-01-15"
    )
    assert response.status_code == 200
    html = response.json()["html"]
    assert 'data-testid="region-tooltip-no-bulletin"' in html
    # The bulletin link test id must not be present.
    assert 'data-testid="region-tooltip-bulletin-link"' not in html


@pytest.mark.django_db
def test_region_summary_with_bulletin_renders_chip_and_link() -> None:
    """The existing bulletin path still renders the chip + CTA link (regression guard)."""
    major = MajorRegionFactory.create(prefix="CH-4", country="CH", name_native="Wallis")
    sub = SubRegionFactory.create(
        prefix="CH-41", major=major, name_native="Lower Valais"
    )
    region = MicroRegionFactory.create(
        region_id="CH-4115", slug="ch-4115", subregion=sub
    )
    target_date = dt.date(2026, 1, 15)
    RegionDayRatingFactory.create(
        region=region,
        date=target_date,
        max_rating=RegionDayRating.Rating.CONSIDERABLE,
    )

    client = Client()
    response = client.get(
        reverse("api:region_summary", args=["ch-4115"]) + "?d=2026-01-15"
    )
    assert response.status_code == 200
    html = response.json()["html"]
    # Chip is present with the correct rating.
    assert "danger-tile" in html
    assert 'data-level="considerable"' in html
    # Bulletin CTA link is present.
    assert 'data-testid="region-tooltip-bulletin-link"' in html
    assert "Open bulletin for" in html
    # Fallback elements must not appear.
    assert "favicon.svg" not in html
    assert "No bulletin available" not in html


# ---------------------------------------------------------------------------
# SNOW-252 — peak semantics regression
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_ratings_choropleth_emits_peak_for_split_day() -> None:
    """
    SNOW-252 regression: choropleth (api:ratings) emits the peak (max_rating)
    for a two-period escalating day.

    Fixture: morning=moderate (2), afternoon=considerable (3) → peak=3.
    The choropleth must return 3, not 2.
    """
    ch_major = MajorRegionFactory.create(prefix="CH-4", country="CH")
    ch_sub = SubRegionFactory.create(prefix="CH-41", major=ch_major)
    region = MicroRegionFactory.create(
        region_id="CH-4115", slug="ch-4115", subregion=ch_sub
    )
    target_date = dt.date(2026, 3, 20)
    # Split day: morning=moderate, afternoon=considerable.
    RegionDayRatingFactory.create(
        region=region,
        date=target_date,
        min_rating=RegionDayRating.Rating.MODERATE,
        max_rating=RegionDayRating.Rating.CONSIDERABLE,
    )

    response = Client().get(reverse("api:ratings") + "?d=2026-03-20&country=ch")
    assert response.status_code == 200
    data = response.json()

    # considerable = 3 in _RATING_TO_INT; peak, not morning (moderate=2).
    assert data["2026-03-20"]["CH-4115"] == 3


@pytest.mark.django_db
def test_region_summary_tooltip_chip_shows_peak_on_split_day() -> None:
    """
    SNOW-252 regression: region_summary tooltip chip reflects max_rating (peak)
    for a two-period escalating day, not the morning (min_rating) level.

    Fixture: morning=moderate (2), afternoon=considerable (3) → chip shows 3.
    """
    major = MajorRegionFactory.create(prefix="CH-4", country="CH", name_native="Wallis")
    sub = SubRegionFactory.create(
        prefix="CH-41", major=major, name_native="Lower Valais"
    )
    region = MicroRegionFactory.create(
        region_id="CH-4115", slug="ch-4115", subregion=sub
    )
    target_date = dt.date(2026, 3, 20)
    # Split day: morning=moderate, afternoon=considerable.
    RegionDayRatingFactory.create(
        region=region,
        date=target_date,
        min_rating=RegionDayRating.Rating.MODERATE,
        max_rating=RegionDayRating.Rating.CONSIDERABLE,
    )

    client = Client()
    response = client.get(
        reverse("api:region_summary", args=["ch-4115"]) + "?d=2026-03-20"
    )
    assert response.status_code == 200
    data = response.json()

    # ``level`` key in the JSON response must be the peak (considerable).
    assert data["level"] == "considerable"

    html = data["html"]
    # The chip data-level attribute must reflect the peak (considerable = 3).
    assert 'data-level="considerable"' in html
    # Digit 3 in the chip (considerable).
    assert ">3<" in html
    # Morning-only level (moderate = 2) must NOT appear as the chip's data-level.
    assert 'data-level="moderate"' not in html


# ---------------------------------------------------------------------------
# bulletin_groupings_geojson (SNOW-323)
# ---------------------------------------------------------------------------


def _make_groupings_fixture() -> None:
    """Create two BulletinGrouping rows spanning two dates and two countries.

    Row 1: date=2026-01-15, countries=['CH']
    Row 2: date=2026-01-16, countries=['AT', 'IT']

    Each row is paired with a RegionDayRating naming its bulletin as the
    ``source_bulletin`` for the same day. That pairing is not decoration: the
    endpoint only serves groupings whose bulletin won at least one region that
    day, which is how it drops the duplicate outline produced by the
    morning-of-X and previous-evening issues both targeting X. Ingest always
    writes both rows together (``upsert_bulletin`` calls
    ``apply_bulletin_day_ratings`` then ``compute_bulletin_grouping_boundary``),
    so a grouping with no matching rating is a state production cannot reach.
    """
    for target_date, countries, boundary in (
        (
            dt.date(2026, 1, 15),
            ["CH"],
            {
                "type": "Polygon",
                "coordinates": [
                    [[6.9, 46.4], [7.0, 46.4], [7.0, 46.5], [6.9, 46.5], [6.9, 46.4]]
                ],
            },
        ),
        (
            dt.date(2026, 1, 16),
            ["AT", "IT"],
            {
                "type": "Polygon",
                "coordinates": [
                    [
                        [10.0, 46.0],
                        [11.0, 46.0],
                        [11.0, 47.0],
                        [10.0, 47.0],
                        [10.0, 46.0],
                    ]
                ],
            },
        ),
    ):
        grouping = BulletinGroupingFactory.create(
            target_date=target_date,
            countries=countries,
            boundary=boundary,
        )
        RegionDayRatingFactory.create(
            date=target_date,
            source_bulletin=grouping.bulletin,
        )


def _groupings_url(date_key: str, country: str | None = None) -> str:
    """Build the single-date groupings URL for ``date_key`` (+ optional country)."""
    url = reverse("api:bulletin_groupings_geojson") + f"?d={date_key}"
    if country is not None:
        url += f"&country={country}"
    return url


@pytest.mark.django_db
def test_groupings_requires_date() -> None:
    """A request with no ?d= returns 400 — the whole-season scan is gone."""
    response = Client().get(reverse("api:bulletin_groupings_geojson"))
    assert response.status_code == 400
    assert response.json()["error"] == "date_required"


@pytest.mark.django_db
@pytest.mark.parametrize("bad_date", ["2026-13-01", "not-a-date", "20260115"])
def test_groupings_malformed_date_returns_400(bad_date: str) -> None:
    """A malformed ?d= value (incl. unhyphenated ISO) returns 400."""
    response = Client().get(
        reverse("api:bulletin_groupings_geojson") + f"?d={bad_date}"
    )
    assert response.status_code == 400
    assert "error" in response.json()


@pytest.mark.django_db
def test_groupings_empty_when_no_rows() -> None:
    """A date with no BulletinGrouping rows → an empty FeatureCollection."""
    response = Client().get(_groupings_url("2026-01-15"))
    assert response.status_code == 200
    assert response.json() == {"type": "FeatureCollection", "features": []}


@pytest.mark.django_db
def test_groupings_payload_shape() -> None:
    """Response is a single-date FeatureCollection with valid feature props."""
    _make_groupings_fixture()
    response = Client().get(_groupings_url("2026-01-15"))
    assert response.status_code == 200
    fc = response.json()

    assert fc["type"] == "FeatureCollection"
    assert isinstance(fc["features"], list)
    assert len(fc["features"]) == 1
    feature = fc["features"][0]
    assert feature["type"] == "Feature"
    props = feature["properties"]
    assert "bulletin_id" in props
    assert props["date"] == "2026-01-15"
    assert props["countries"] == ["CH"]


@pytest.mark.django_db
def test_groupings_returns_only_requested_date() -> None:
    """?d= scopes the response to that day — other dates' rows never appear."""
    _make_groupings_fixture()
    response = Client().get(_groupings_url("2026-01-16"))
    assert response.status_code == 200
    fc = response.json()
    assert len(fc["features"]) == 1
    assert fc["features"][0]["properties"]["date"] == "2026-01-16"


@pytest.mark.django_db
def test_groupings_excludes_the_superseded_issue_for_the_day() -> None:
    """Only the bulletin that won the day is drawn, not every one targeting it.

    SLF publishes twice daily, and both the morning-of-X issue and the
    previous evening's satisfy ``target_date == X``, so both hold a
    BulletinGrouping row for X. ``recompute_region_day`` picks one winner per
    region; the endpoint must follow that verdict rather than returning two
    overlapping outlines for the same terrain.
    """
    winner = BulletinGroupingFactory.create(
        target_date=dt.date(2026, 2, 10),
        countries=["CH"],
    )
    superseded = BulletinGroupingFactory.create(
        target_date=dt.date(2026, 2, 10),
        countries=["CH"],
    )
    # Only the winner is named as a source_bulletin for the day — exactly what
    # the day-rating arbitration leaves behind.
    RegionDayRatingFactory.create(
        date=dt.date(2026, 2, 10),
        source_bulletin=winner.bulletin,
    )

    response = Client().get(_groupings_url("2026-02-10"))
    assert response.status_code == 200
    features = response.json()["features"]

    assert len(features) == 1
    assert features[0]["properties"]["bulletin_id"] == winner.bulletin.bulletin_id
    served = {f["properties"]["bulletin_id"] for f in features}
    assert superseded.bulletin.bulletin_id not in served


@pytest.mark.django_db
def test_groupings_country_filter_ch() -> None:
    """?country=ch filters within the date — the AT/IT day yields no features."""
    _make_groupings_fixture()
    response = Client().get(_groupings_url("2026-01-16", country="ch"))
    assert response.status_code == 200
    assert response.json()["features"] == []


@pytest.mark.django_db
def test_groupings_country_filter_case_insensitive() -> None:
    """?country=CH and ?country=ch are treated identically."""
    _make_groupings_fixture()
    r_lower = Client().get(_groupings_url("2026-01-15", country="ch"))
    r_upper = Client().get(_groupings_url("2026-01-15", country="CH"))
    assert r_lower.status_code == 200
    assert r_upper.status_code == 200
    assert r_lower.json() == r_upper.json()


@pytest.mark.django_db
def test_groupings_country_filter_multi_country_row() -> None:
    """A grouping with ['AT', 'IT'] appears when ?country=at is requested."""
    _make_groupings_fixture()
    response = Client().get(_groupings_url("2026-01-16", country="at"))
    assert response.status_code == 200
    fc = response.json()
    assert len(fc["features"]) == 1
    assert fc["features"][0]["properties"]["countries"] == ["AT", "IT"]


@pytest.mark.django_db
def test_groupings_invalid_country_returns_400() -> None:
    """An unrecognised ?country= value returns 400."""
    response = Client().get(_groupings_url("2026-01-15", country="zz"))
    assert response.status_code == 400
    assert "error" in response.json()


@pytest.mark.django_db
def test_groupings_cache_control_header() -> None:
    """Response carries a public Cache-Control header."""
    response = Client().get(_groupings_url("2026-01-15"))
    assert response.status_code == 200
    cc = response.get("Cache-Control", "")
    assert "public" in cc
    assert "max-age=" in cc


def _stub_get_sources(
    latest: dt.date,
) -> Callable[[], dict[str, BulletinSource]]:
    """Build a ``get_sources``-shaped callable with one source's latest date fixed.

    Used to control ``apps.bulletins.services.settled.earliest_mutable_date()``'s
    result deterministically (see the SNOW-526 plan's sparse-fixture-DB risk
    note) without depending on real ``Bulletin`` rows or seed data.
    """

    def _get_sources() -> dict[str, BulletinSource]:
        return {
            "STUB": BulletinSource(
                name="STUB",
                pipeline_fn=lambda **kwargs: None,  # type: ignore[arg-type]
                latest_date_fn=lambda: latest,
                live_url_setting="SLF_API_BASE_URL",
                mirror_url_setting="SLF_API_LOCAL_MIRROR_URL",
                archive_path_setting="SLF_ARCHIVE_PATH",
                stash_writer=lambda records, path: 0,
            )
        }

    return _get_sources


@pytest.mark.django_db
def test_groupings_settled_date_gets_immutable_long_cache() -> None:
    """A date before the earliest-mutable threshold is public/7d/immutable (SNOW-526)."""
    with patch(
        "apps.bulletins.services.settled.get_sources",
        _stub_get_sources(dt.date(2026, 1, 20)),
    ):
        response = Client().get(_groupings_url("2026-01-15"))
    assert response.status_code == 200
    cc = response.get("Cache-Control", "")
    assert "public" in cc
    assert "max-age=604800" in cc
    assert "immutable" in cc


@pytest.mark.django_db
def test_groupings_settled_date_is_not_immutable_while_bulletins_are_written() -> None:
    """A catch-up fetch may be part-way through the day (SNOW-1789)."""
    bulletin = BulletinFactory.create()
    with patch(
        "apps.bulletins.services.settled.get_sources",
        _stub_get_sources(dt.date(2026, 1, 20)),
    ):
        during = Client().get(_groupings_url("2026-01-15"))
        Bulletin.objects.filter(pk=bulletin.pk).update(
            updated_at=timezone.now() - dt.timedelta(hours=1)
        )
        after = Client().get(_groupings_url("2026-01-15"))
    assert "immutable" not in during["Cache-Control"]
    assert "max-age=300" in during["Cache-Control"]
    assert "immutable" in after["Cache-Control"]


@pytest.mark.django_db
def test_groupings_unsettled_date_keeps_short_cache_no_immutable() -> None:
    """A date on/after the threshold keeps the existing public/300s, no immutable."""
    with patch(
        "apps.bulletins.services.settled.get_sources",
        _stub_get_sources(dt.date(2026, 1, 10)),
    ):
        response = Client().get(_groupings_url("2026-01-15"))
    assert response.status_code == 200
    cc = response.get("Cache-Control", "")
    assert "public" in cc
    assert "max-age=300" in cc
    assert "immutable" not in cc


@pytest.mark.django_db
@freeze_time("2026-01-15")
def test_groupings_today_keeps_short_cache_no_immutable() -> None:
    """Today's date is never settled — earliest_mutable_date() is capped at today."""
    response = Client().get(_groupings_url("2026-01-15"))
    assert response.status_code == 200
    cc = response.get("Cache-Control", "")
    assert "public" in cc
    assert "max-age=300" in cc
    assert "immutable" not in cc


@pytest.mark.django_db
def test_groupings_boundary_date_is_unsettled() -> None:
    """The date equal to earliest_mutable_date() itself is not yet settled.

    The regression that matters: an off-by-one in ``is_settled``'s ``<``
    comparison would make the boundary day cacheable-forever the moment a
    provider's next ingest run could still rewrite it.
    """
    with patch(
        "apps.bulletins.services.settled.get_sources",
        _stub_get_sources(dt.date(2026, 1, 15)),
    ):
        response = Client().get(_groupings_url("2026-01-15"))
    assert response.status_code == 200
    cc = response.get("Cache-Control", "")
    assert "max-age=300" in cc
    assert "immutable" not in cc


@pytest.mark.django_db
def test_groupings_cache_hit_avoids_db_on_second_call() -> None:
    """After the first call the DB is not queried again for the same cache key."""
    _make_groupings_fixture()
    url = _groupings_url("2026-01-15")

    # Prime the cache.
    resp1 = Client().get(url)
    assert resp1.status_code == 200

    with patch("apps.map.api._build_groupings_payload") as mock_build:
        resp2 = Client().get(url)
        assert resp2.status_code == 200
        assert resp2.json() == resp1.json()
        mock_build.assert_not_called()


@pytest.mark.django_db
def test_groupings_feed_is_rounded() -> None:
    """An ingested bulletin's outline is served at 6 places (SNOW-1788)."""
    sub = SubRegionFactory.create(prefix="CH-41")
    bulletin = BulletinFactory.create()
    for region_id in ("CH-4115", "CH-4116"):
        region = MicroRegionFactory.create(
            region_id=region_id, subregion=sub, boundary=_FULL_BOUNDARY
        )
        RegionBulletinFactory.create(bulletin=bulletin, region=region)
    grouping = compute_bulletin_grouping_boundary(bulletin)
    assert grouping is not None
    RegionDayRatingFactory.create(date=grouping.target_date, source_bulletin=bulletin)
    day = grouping.target_date.isoformat()

    features = Client().get(_groupings_url(day)).json()["features"]

    assert len(features) == 1
    ring = features[0]["geometry"]["coordinates"][0]
    assert {tuple(p) for p in ring} == {(6.9, 46.4), (7.000001, 46.4), (7.000001, 46.5)}


@pytest.mark.django_db
def test_groupings_query_count() -> None:
    """A stored row is one query, with the settled threshold already known.

    SNOW-526's settled-threshold check (one aggregate per registered
    ``BulletinSource``) is memoised at the call site
    (``apps.map.api._cached_earliest_mutable_date``) for 60s, so it must NOT
    show up here on every request — only on a cold memo, warmed below.
    """
    _make_groupings_fixture()
    url = _groupings_url("2026-01-15", country="ch")
    assert Client().get(url).status_code == 200
    FeedBody.objects.update(settled=True)
    cache.clear()
    map_api._cached_earliest_mutable_date()

    with CaptureQueriesContext(connection) as ctx:
        response = Client().get(url)
    assert response.status_code == 200
    assert len(ctx.captured_queries) == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("make", "url"),
    [
        ("_make_ratings_fixture", "/api/ratings/?d=2026-01-15&country=ch"),
        ("_make_ratings_fixture", "/api/ratings/?country=ch"),
        ("_make_subdivisions_fixture", "/api/rating-subdivisions/?country=ch"),
        ("_make_groupings_fixture", "/api/bulletin-groupings.geojson?d=2026-01-15"),
    ],
)
def test_a_stored_feed_is_sent_as_it_is(make: str, url: str) -> None:
    """SNOW-1787: one answer, gzipped or plain, with the same headers and a 304."""
    globals()[make]()
    built = Client().get(url)
    plain = Client().get(url)
    zipped = Client().get(url, headers={"accept-encoding": "gzip"})

    assert built.json() and plain.content == built.content
    assert zipped["Content-Encoding"] == "gzip"
    assert gzip.decompress(zipped.content) == plain.content
    for name in ("ETag", "Cache-Control", "Vary"):
        assert zipped[name] == plain[name] == built[name]
    assert zipped.get("X-Data-Generated-At") == built.get("X-Data-Generated-At")

    held = Client().get(url, headers={"if-none-match": plain["ETag"]})
    assert held.status_code == 304
    assert held.content == b""
    assert held["Cache-Control"] == plain["Cache-Control"]


# ---------------------------------------------------------------------------
# SNOW-54 — coverage property on regions_geojson / region_summary
# ---------------------------------------------------------------------------


def _make_ch_region(
    region_id: str = "CH-4115",
) -> tuple[object, object]:
    """Return (major, region) for a minimal CH micro-region."""
    major = MajorRegionFactory.create(
        prefix="CH-4",
        country="CH",
        name_native="Wallis",
        name_en="Valais",
    )
    sub = SubRegionFactory.create(
        prefix="CH-41",
        major=major,
        name_native="Bas-Valais",
        name_en="Lower Valais",
    )
    boundary = {
        "type": "Polygon",
        "coordinates": [
            [[6.9, 46.4], [7.0, 46.4], [7.0, 46.5], [6.9, 46.5], [6.9, 46.4]]
        ],
    }
    region = MicroRegionFactory.create(
        region_id=region_id,
        name="Test Region",
        slug=region_id.lower(),
        boundary=boundary,
        subregion=sub,
    )
    return major, region


@pytest.mark.django_db
def test_regions_geojson_covered_property_true_for_rated_region() -> None:
    """SNOW-54: a feature for a region with a RegionDayRating has covered=True."""
    cache.clear()
    _, region = _make_ch_region("CH-4115")
    RegionDayRatingFactory.create(
        region=region,
        date=dt.date(2026, 1, 15),
        max_rating=RegionDayRating.Rating.LOW,
    )

    client = Client()
    response = client.get(reverse("api:regions_geojson") + "?country=ch")
    assert response.status_code == 200
    by_id = {f["properties"]["id"]: f for f in response.json()["features"]}
    assert by_id["CH-4115"]["properties"]["covered"] is True


@pytest.mark.django_db
def test_regions_geojson_covered_property_false_for_unrated_region() -> None:
    """SNOW-54: a feature for a region with no RegionDayRating has covered=False."""
    cache.clear()
    _make_ch_region("CH-9311")  # no rating created

    client = Client()
    response = client.get(reverse("api:regions_geojson") + "?country=ch")
    assert response.status_code == 200
    by_id = {f["properties"]["id"]: f for f in response.json()["features"]}
    assert by_id["CH-9311"]["properties"]["covered"] is False


@pytest.mark.django_db
def test_region_summary_uncovered_region_shows_gap_tooltip() -> None:
    """SNOW-54: an uncovered region renders the provider-gap tooltip copy."""
    cache.clear()
    _, region = _make_ch_region("CH-9311")
    # No RegionDayRating for CH-9311 → uncovered.

    client = Client()
    response = client.get(
        reverse("api:region_summary", args=["ch-9311"]) + "?d=2026-01-15"
    )
    assert response.status_code == 200
    html = response.json()["html"]
    assert 'data-testid="region-tooltip-uncovered"' in html
    assert "SLF" in html
    assert 'data-testid="region-tooltip-no-bulletin"' not in html


@pytest.mark.django_db
def test_region_summary_covered_no_rating_shows_no_bulletin_tooltip() -> None:
    """SNOW-54: a covered region with no rating on the queried date shows 'no bulletin'."""
    cache.clear()
    _, region = _make_ch_region("CH-4115")
    # Create a rating on a different date so the region is covered, but not today.
    RegionDayRatingFactory.create(
        region=region,
        date=dt.date(2026, 1, 10),
        max_rating=RegionDayRating.Rating.LOW,
    )

    client = Client()
    response = client.get(
        # Query a date with no rating.
        reverse("api:region_summary", args=["ch-4115"]) + "?d=2026-01-15"
    )
    assert response.status_code == 200
    html = response.json()["html"]
    assert 'data-testid="region-tooltip-no-bulletin"' in html
    assert 'data-testid="region-tooltip-uncovered"' not in html


# ---------------------------------------------------------------------------
# community_reports_geojson (SNOW-419)
# ---------------------------------------------------------------------------


# Everything a community-report feature may carry — anything else is a leak.
PROPERTY_KEYS = {
    "submission",
    "types",
    "type_labels",
    "family",
    "observed_at",
    "observed_on",
    "region_id",
    "region_name",
    # SNOW-1480: whether the reader wrote it — a boolean, never an id.
    "mine",
}


@pytest.mark.django_db
class TestCommunityReportsGeojson:
    """community_reports_geojson — the anonymised "On the ground" layer."""

    def test_feature_collection_shape(self) -> None:
        """Returns a FeatureCollection of Point features."""
        region = MicroRegionFactory.create(name="Martigny-Verbier")
        FieldObservationFactory.create(
            region=region,
            latitude=46.123456,
            longitude=7.654321,
            observation_type=FieldObservation.OBSERVATION_TYPE.WHUMPFING,
            observed_at=timezone.now(),
        )
        response = Client().get(reverse("api:community_reports_geojson"))
        assert response.status_code == 200
        data = response.json()
        assert data["type"] == "FeatureCollection"
        assert len(data["features"]) == 1
        feature = data["features"][0]
        assert feature["type"] == "Feature"
        assert feature["geometry"]["type"] == "Point"
        assert feature["properties"]["types"] == ["WHUMPFING"]
        assert feature["properties"]["type_labels"] == ["Whumpfing"]
        assert feature["properties"]["family"] == "WARNING"
        assert feature["properties"]["region_id"] == region.region_id
        assert feature["properties"]["region_name"] == "Martigny-Verbier"

    def test_no_three_word_address_ever_reaches_the_payload(self) -> None:
        """THE ANONYMISATION BOUNDARY, made executable (SNOW-883).

        This endpoint is public and carries everyone's reports, which is
        why it rounds coordinates to three decimals (~80-110 m) and never
        sends the raw field. A three word address names a 3m SQUARE, so one
        in this payload would hand back an order of magnitude more
        precision than the coordinate beside it and undo the anonymisation
        entirely — while looking, in a diff, like nothing more than the
        field the reporter's own panel already shows.

        The reporter's own list is where an address belongs
        (``apps.observations.views._attach_three_word_addresses``); this is
        where it must not go.
        """
        location = LocationFactory.create(what3words="filled.count.soap")
        FieldObservationFactory.create(
            location=location,
            latitude=46.123456,
            longitude=7.654321,
            observed_at=timezone.now(),
        )

        response = Client().get(reverse("api:community_reports_geojson"))

        body = response.content.decode()
        assert "filled.count.soap" not in body
        assert "what3words" not in body
        properties = response.json()["features"][0]["properties"]
        assert set(properties) == PROPERTY_KEYS

    def test_region_name_is_null_when_region_unset(self) -> None:
        """A report with no resolved region carries region_name: null."""
        FieldObservationFactory.create(region=None, observed_at=timezone.now())
        response = Client().get(reverse("api:community_reports_geojson"))
        data = response.json()
        assert data["features"][0]["properties"]["region_name"] is None
        assert data["features"][0]["properties"]["region_id"] is None

    # Today is Thursday 29 October 2026; settings.TIME_ZONE is the boundary.
    TODAY = "2026-10-29T15:00:00Z"

    def _features(self, query: str = "") -> list[dict]:
        """GET the endpoint with an optional query string; return features."""
        url = reverse("api:community_reports_geojson") + query
        response = Client().get(url)
        assert response.status_code == 200
        features: list[dict] = response.json()["features"]
        return features

    def test_today_includes_midnight_three_days_back(self) -> None:
        """Today's window opens at local midnight three days back (SNOW-1290)."""
        with freeze_time(self.TODAY):
            FieldObservationFactory.create(
                observed_at=dt.datetime(2026, 10, 26, 0, 0, tzinfo=dt.UTC),
            )
            assert len(self._features()) == 1

    def test_today_excludes_the_fourth_day_back(self) -> None:
        """A report one second before that midnight has dropped off."""
        with freeze_time(self.TODAY):
            FieldObservationFactory.create(
                observed_at=dt.datetime(2026, 10, 25, 23, 59, 59, tzinfo=dt.UTC),
            )
            assert self._features() == []

    def test_today_by_date_matches_no_date(self) -> None:
        """?d=<today> reads the same live-and-recent window as no ?d=."""
        with freeze_time(self.TODAY):
            FieldObservationFactory.create(
                observed_at=dt.datetime(2026, 10, 27, 9, 0, tzinfo=dt.UTC),
            )
            assert len(self._features("?d=2026-10-29")) == 1

    def test_today_includes_a_report_a_little_ahead_of_the_server(self) -> None:
        """A device clock a few seconds fast does not hide its report."""
        with freeze_time(self.TODAY):
            FieldObservationFactory.create(
                observed_at=timezone.now() + dt.timedelta(seconds=30),
            )
            assert len(self._features()) == 1

    def test_past_date_returns_that_day_only(self) -> None:
        """A scrubbed map shows only what was observed on the day it shows."""
        with freeze_time(self.TODAY):
            on_the_day = FieldObservationFactory.create(
                observed_at=dt.datetime(2026, 10, 20, 11, 0, tzinfo=dt.UTC),
            )
            FieldObservationFactory.create(
                observed_at=dt.datetime(2026, 10, 19, 23, 59, tzinfo=dt.UTC),
            )
            FieldObservationFactory.create(
                observed_at=dt.datetime(2026, 10, 21, 0, 0, tzinfo=dt.UTC),
            )
            features = self._features("?d=2026-10-20")
        assert [f["properties"]["submission"] for f in features] == [
            str(on_the_day.submission)
        ]
        assert features[0]["properties"]["observed_on"] == "2026-10-20"

    def test_future_date_is_empty(self) -> None:
        """Nothing has been observed on a day that has not happened."""
        with freeze_time(self.TODAY):
            FieldObservationFactory.create(observed_at=timezone.now())
            assert self._features("?d=2026-10-30") == []

    @pytest.mark.parametrize("raw", ["yesterday", "20261029", "2026-13-01"])
    def test_malformed_date_is_400(self, raw: str) -> None:
        """A ?d= that is not a real YYYY-MM-DD date is a 400."""
        response = Client().get(reverse("api:community_reports_geojson") + f"?d={raw}")
        assert response.status_code == 400

    def test_one_feature_per_submission(self) -> None:
        """The rows one report wrote are one pin listing every type (SNOW-1289)."""
        observed_at = timezone.now()
        location = LocationFactory.create()
        submission = FieldObservationFactory.create(
            observed_at=observed_at,
            location=location,
            observation_type=FieldObservation.OBSERVATION_TYPE.BUSY,
        ).submission
        FieldObservationFactory.create(
            observed_at=observed_at,
            location=location,
            submission=submission,
            observation_type=FieldObservation.OBSERVATION_TYPE.POWDER,
        )
        FieldObservationFactory.create(observed_at=observed_at)
        features = self._features()
        assert len(features) == 2
        report = next(
            f for f in features if f["properties"]["submission"] == str(submission)
        )
        # Most serious family first, and the pin takes its colour.
        assert report["properties"]["types"] == ["POWDER", "BUSY"]
        assert report["properties"]["type_labels"] == ["Powder", "Busy"]
        assert report["properties"]["family"] == "SURFACE"

    def test_warning_sign_outranks_every_other_family(self) -> None:
        """A report with any warning sign is a warning pin."""
        observed_at = timezone.now()
        submission = FieldObservationFactory.create(
            observed_at=observed_at,
            observation_type=FieldObservation.OBSERVATION_TYPE.QUIET,
        ).submission
        FieldObservationFactory.create(
            observed_at=observed_at,
            submission=submission,
            observation_type=FieldObservation.OBSERVATION_TYPE.SHOOTING_CRACKS,
        )
        (feature,) = self._features()
        assert feature["properties"]["family"] == "WARNING"

    def test_a_trail_only_report_is_a_trail_pin(self) -> None:
        """Busy on its own colours the pin by the trail family."""
        FieldObservationFactory.create(
            observed_at=timezone.now(),
            observation_type=FieldObservation.OBSERVATION_TYPE.BUSY,
        )
        (feature,) = self._features()
        assert feature["properties"]["family"] == "TRAIL"

    def test_coordinates_rounded_to_three_decimal_places(self) -> None:
        """Coordinates are [lon, lat] rounded to 3 dp — never full precision."""
        FieldObservationFactory.create(
            latitude=46.123456789,
            longitude=7.987654321,
            observed_at=timezone.now(),
        )
        response = Client().get(reverse("api:community_reports_geojson"))
        coords = response.json()["features"][0]["geometry"]["coordinates"]
        assert coords == [7.988, 46.123]

    def test_queries_do_not_grow_with_the_reports(self) -> None:
        """Each report's coordinate is read from its joined Location (SNOW-714)."""

        def queries() -> int:
            with CaptureQueriesContext(connection) as ctx:
                Client().get(reverse("api:community_reports_geojson"))
            return len(ctx)

        FieldObservationFactory.create(observed_at=timezone.now())
        one = queries()
        for _ in range(4):
            FieldObservationFactory.create(observed_at=timezone.now())

        assert queries() == one

    def test_observed_at_is_sent_at_full_precision(self) -> None:
        """observed_at crosses the wire as recorded, to the second.

        It was floored to the preceding quarter hour as part of the SNOW-419
        anonymisation. Nothing in this payload names a reporter, so the floor
        identified nobody — it only made the map's own popup read up to
        fifteen minutes older than the same report in the reporter's panel,
        and always in that direction. Precision is the thing that keeps the
        two surfaces agreeing; the anonymity is carried by the rounded
        coordinates and the absent identity fields, which the tests either
        side of this one cover.
        """
        observed_at = dt.datetime(2026, 7, 19, 10, 37, 42, tzinfo=dt.UTC)
        # Freeze "now" alongside the fixed observed_at so the report stays
        # inside the endpoint's window regardless of the wall-clock date
        # the suite runs on (otherwise this assertion rots and features empties).
        with freeze_time("2026-07-19T11:00:00Z"):
            FieldObservationFactory.create(observed_at=observed_at)
            response = Client().get(reverse("api:community_reports_geojson"))
        properties = response.json()["features"][0]["properties"]
        assert properties["observed_at"] == observed_at.isoformat()

    def test_response_never_exposes_raw_coordinates_or_identity(self) -> None:
        """No full-precision coord, gps_*, user, or pk fields cross the wire."""
        FieldObservationFactory.create(
            latitude=46.123456789,
            longitude=7.987654321,
            gps_latitude=46.111111,
            gps_longitude=7.222222,
            accuracy_radius_km=0.05,
            observed_at=timezone.now(),
        )
        response = Client().get(reverse("api:community_reports_geojson"))
        body = response.content.decode()
        # Full-precision coordinates never appear, only the 3dp-rounded pair.
        assert "46.123456789" not in body
        assert "7.987654321" not in body
        assert "46.111111" not in body
        assert "7.222222" not in body
        # Forbidden keys never appear in the raw body — a stronger check than
        # parsing, since it also rules out the key showing up unexpectedly
        # nested inside "properties".
        for forbidden_key in (
            "gps_latitude",
            "gps_longitude",
            "accuracy_radius_km",
            "user",
            '"id"',
            '"pk"',
        ):
            assert forbidden_key not in body
        data = response.json()
        properties = data["features"][0]["properties"]
        assert set(properties) == PROPERTY_KEYS

    def test_freshness_headers_present(self) -> None:
        """X-Data-Generated-At / X-Data-Max-Age headers are set from the newest row."""
        observed_at = timezone.now() - dt.timedelta(hours=1)
        FieldObservationFactory.create(observed_at=observed_at)
        response = Client().get(reverse("api:community_reports_geojson"))
        assert response.has_header("X-Data-Generated-At")
        assert response.has_header("X-Data-Max-Age")
        # apply_freshness_headers truncates to whole seconds.
        assert response["X-Data-Generated-At"] == observed_at.isoformat(
            timespec="seconds"
        )

    def test_freshness_max_age_is_the_community_window(self) -> None:
        """X-Data-Max-Age is the 120s community window.

        Regression coverage: apply_freshness_headers defaults max_age to
        24h, which would silently diverge from the intended 120s freshness
        window unless passed explicitly. The window is independent of
        Cache-Control now that the response is no-store (SNOW-459) and no
        longer carries a max-age.
        """
        FieldObservationFactory.create(observed_at=timezone.now())
        response = Client().get(reverse("api:community_reports_geojson"))
        assert response["X-Data-Max-Age"] == "120"
        # unsafe_after is deliberately omitted for non-safety-critical data.
        assert "X-Data-Unsafe-After" not in response

    def test_freshness_falls_back_to_now_when_empty(self) -> None:
        """With no rows in the window, freshness falls back to 'now'."""
        before = timezone.now()
        response = Client().get(reverse("api:community_reports_geojson"))
        after = timezone.now()
        generated_at = dt.datetime.fromisoformat(response["X-Data-Generated-At"])
        # apply_freshness_headers truncates to whole seconds, so widen the
        # window by one second on each side rather than asserting exact
        # microsecond containment.
        assert before - dt.timedelta(seconds=1) <= generated_at
        assert generated_at <= after + dt.timedelta(seconds=1)

    def test_cache_control_prevents_shared_caching(self) -> None:
        """SNOW-459: response is private/no-store, never public.

        The overlay is per-user (each viewer's own reports are surfaced
        distinctly), so a shared cache must not be able to replay one user's
        response to another. Making it publicly cacheable is deferred to
        SNOW-469. ``public`` must be absent; ``no-store`` present.
        """
        response = Client().get(reverse("api:community_reports_geojson"))
        cache_control = response.get("Cache-Control", "")
        assert "no-store" in cache_control
        assert "private" in cache_control
        assert "public" not in cache_control

    def test_not_shared_cacheable_with_analytics_enabled(self) -> None:
        """SNOW-459: no-store holds whatever Vary a middleware might add.

        Unlike the SNOW-299 public endpoints, this one must never be
        shared-cached regardless of Vary — so the bypass is closed by
        no-store, not by suppressing Vary: Cookie.
        """
        response = Client().get(reverse("api:community_reports_geojson"))
        assert response.status_code == 200
        assert "no-store" in response.get("Cache-Control", "")

    # SNOW-1480: the reader's own reports, marked ``mine``.

    @staticmethod
    def _mine_by_submission(client: Client) -> dict[str, bool]:
        """Return each feature's ``mine``, keyed by its submission."""
        response = client.get(reverse("api:community_reports_geojson"))
        return {
            f["properties"]["submission"]: f["properties"]["mine"]
            for f in response.json()["features"]
        }

    def test_mine_is_true_for_the_author(self) -> None:
        """The signed-in author's own report is marked mine."""
        author = UserFactory.create()
        obs = FieldObservationFactory.create(user=author, observed_at=timezone.now())
        client = Client()
        client.force_login(author)
        assert self._mine_by_submission(client) == {str(obs.submission): True}

    def test_mine_is_false_for_another_user(self) -> None:
        """Someone else's report is not mine to a signed-in reader."""
        obs = FieldObservationFactory.create(observed_at=timezone.now())
        client = Client()
        client.force_login(UserFactory.create())
        assert self._mine_by_submission(client) == {str(obs.submission): False}

    def test_mine_is_false_for_an_anonymous_reader(self) -> None:
        """A signed-out reader owns nothing."""
        obs = FieldObservationFactory.create(observed_at=timezone.now())
        assert self._mine_by_submission(Client()) == {str(obs.submission): False}

    def test_mine_is_per_viewer_on_a_mixed_day(self) -> None:
        """Two authors on one day each see their own report, and only it, as mine.

        The report of two types (two rows, one submission) is one pin, and
        mine for its author.
        """
        alice = UserFactory.create()
        bob = UserFactory.create()
        now = timezone.now()
        alices = FieldObservationFactory.create(user=alice, observed_at=now)
        FieldObservationFactory.create(
            user=alice,
            submission=alices.submission,
            observed_at=now,
            observation_type=FieldObservation.OBSERVATION_TYPE.POWDER,
        )
        bobs = FieldObservationFactory.create(user=bob, observed_at=now)

        as_alice = Client()
        as_alice.force_login(alice)
        as_bob = Client()
        as_bob.force_login(bob)

        assert self._mine_by_submission(as_alice) == {
            str(alices.submission): True,
            str(bobs.submission): False,
        }
        assert self._mine_by_submission(as_bob) == {
            str(alices.submission): False,
            str(bobs.submission): True,
        }

    def test_mine_carries_no_user_id_or_name(self) -> None:
        """The author's own payload names nobody: no id, username or email."""
        author = UserFactory.create(
            email="mira.lindqvist@example.com", first_name="Mira", last_name="Q"
        )
        FieldObservationFactory.create(user=author, observed_at=timezone.now())
        client = Client()
        client.force_login(author)
        response = client.get(reverse("api:community_reports_geojson"))
        body = response.content.decode()
        assert "mira.lindqvist" not in body
        assert "Mira" not in body
        assert "user" not in body
        properties = response.json()["features"][0]["properties"]
        assert set(properties) == PROPERTY_KEYS
        assert properties["mine"] is True
        assert str(author.pk) not in {str(v) for v in properties.values()}

    def test_mine_keeps_the_response_private_and_unstored(self) -> None:
        """A response that marks a report mine is still private, no-store."""
        author = UserFactory.create()
        FieldObservationFactory.create(user=author, observed_at=timezone.now())
        client = Client()
        client.force_login(author)
        response = client.get(reverse("api:community_reports_geojson"))
        cache_control = response.get("Cache-Control", "")
        assert "no-store" in cache_control
        assert "private" in cache_control
        assert "public" not in cache_control


# ---------------------------------------------------------------------------
# kind=RESORT filtering (SNOW-544)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_resorts_by_region_excludes_touring_terrain() -> None:
    """Lift-less touring terrain is not a resort, so it is not listed."""
    region = MicroRegionFactory.create(region_id="CH-4115", slug="ch-4115")
    ResortFactory.create(region=region, name="Verbier")
    ResortFactory.create(
        region=region, name="Grimsel", kind=Resort.Kind.TOURING_TERRAIN
    )

    data = Client().get(reverse("api:resorts_by_region")).json()
    assert data == {"CH-4115": ["Verbier"]}


@pytest.mark.django_db
def test_resorts_by_region_omits_a_region_left_with_no_resorts() -> None:
    """A region holding only touring terrain drops out entirely.

    The endpoint already omits regions with no resorts; filtering must
    not leave one behind with an empty list.
    """
    region = MicroRegionFactory.create(region_id="CH-1247", slug="ch-1247")
    ResortFactory.create(
        region=region, name="Grimsel", kind=Resort.Kind.TOURING_TERRAIN
    )

    assert Client().get(reverse("api:resorts_by_region")).json() == {}


@pytest.mark.django_db
def test_resorts_geojson_excludes_touring_terrain() -> None:
    """Drawing touring terrain as a resort pin would claim lifts that don't exist."""
    region = MicroRegionFactory.create(region_id="CH-4115", slug="ch-4115")
    ResortFactory.create(region=region, name="Verbier", latitude=46.1, longitude=7.2)
    ResortFactory.create(
        region=region,
        name="Grimsel",
        latitude=46.57,
        longitude=8.33,
        kind=Resort.Kind.TOURING_TERRAIN,
    )

    data = Client().get(reverse("api:resorts_geojson")).json()
    names = [f["properties"]["name"] for f in data["features"]]
    assert names == ["Verbier"]


@pytest.mark.django_db
def test_resorts_geojson_names_each_resorts_region() -> None:
    """Search labels a resort with its region before that region has loaded."""
    region = MicroRegionFactory.create(region_id="FR-10", slug="fr-10", name="Vanoise")
    ResortFactory.create(region=region, name="Méribel", latitude=45.4, longitude=6.57)

    data = Client().get(reverse("api:resorts_geojson")).json()
    props = data["features"][0]["properties"]
    assert props["region_id"] == "FR-10"
    assert props["region_name"] == "Vanoise"


# ---------------------------------------------------------------------------
# SNOW-896 — the three region-boundary endpoints are cached server-side
# ---------------------------------------------------------------------------
#
# ``regions_geojson`` was the only map endpoint with no server-side cache,
# while its three siblings had used ``cache.get_or_set`` since SNOW-191. It is
# also the largest payload the map fetches and it sits on the boot critical
# path, so every cold visitor paid a walk over every MicroRegion row plus a
# re-serialisation of every polygon.
#
# The cache-hit assertions patch the builder rather than counting queries:
# ``covered_region_ids()`` has its own hour-long cache, so a query count would
# be measuring two caches at once and would pass for the wrong reason.


def _make_boundary_fixture() -> None:
    """Seed one CH and one AT region at every tier, each with a boundary.

    Both countries are needed because the per-country keying assertion has to
    compare two distinct payloads; the AT names differ from the CH ones so the
    comparison cannot pass by accident on an empty collection.
    """
    boundary = {
        "type": "Polygon",
        "coordinates": [
            [[6.9, 46.4], [7.0, 46.4], [7.0, 46.5], [6.9, 46.5], [6.9, 46.4]]
        ],
    }
    ch_major = MajorRegionFactory.create(
        prefix="CH-4", country="CH", name_en="Valais", boundary=boundary
    )
    ch_sub = SubRegionFactory.create(
        prefix="CH-41", major=ch_major, name_en="Lower Valais", boundary=boundary
    )
    MicroRegionFactory.create(
        region_id="CH-4115",
        name="Valais",
        slug="ch-4115",
        boundary=boundary,
        subregion=ch_sub,
    )
    at_major = MajorRegionFactory.create(
        prefix="AT-02", country="AT", name_en="Carinthia", boundary=boundary
    )
    at_sub = SubRegionFactory.create(
        prefix="AT-02-01", major=at_major, name_en="Carinthia North", boundary=boundary
    )
    MicroRegionFactory.create(
        region_id="AT-02-01-01",
        name="Carinthia North",
        slug="at-02-01-01",
        boundary=boundary,
        subregion=at_sub,
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("url_name", "builder"),
    [
        ("api:regions_geojson", "_build_micro_regions_payload"),
        ("api:major_regions_geojson", "_build_major_regions_payload"),
        ("api:sub_regions_geojson", "_build_sub_regions_payload"),
    ],
)
def test_region_geojson_second_call_is_served_from_cache(
    url_name: str, builder: str
) -> None:
    """A repeat request for the same country never rebuilds the payload."""
    _make_boundary_fixture()
    client = Client()
    url = reverse(url_name) + "?country=ch"

    first = client.get(url)
    assert first.status_code == 200

    # A real dict, not a bare MagicMock: without it an uncached endpoint fails
    # on JsonResponse rejecting the mock, and the error names serialisation
    # rather than the missing cache. The assertion below should be what breaks.
    sentinel = {"type": "FeatureCollection", "features": []}
    with patch(f"apps.map.api.{builder}", return_value=sentinel) as mock_build:
        second = client.get(url)
        assert second.status_code == 200
        mock_build.assert_not_called()
        assert second.json() == first.json()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url_name",
    ["api:regions_geojson", "api:major_regions_geojson", "api:sub_regions_geojson"],
)
def test_region_geojson_cache_is_keyed_per_country(url_name: str) -> None:
    """A second country gets its own entry, not the first country's payload.

    The failure this guards is a cache key that forgets the country — every
    visitor would then be served whichever country happened to warm the cache
    first, which on a map of Switzerland would be silently wrong rather than
    visibly broken.
    """
    _make_boundary_fixture()
    client = Client()

    ch = client.get(reverse(url_name) + "?country=ch").json()
    at = client.get(reverse(url_name) + "?country=at").json()

    assert ch != at


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("url_name", "tier"),
    [
        ("api:regions_geojson", "micro"),
        ("api:major_regions_geojson", "major"),
        ("api:sub_regions_geojson", "sub"),
    ],
)
def test_region_geojson_invalid_country_is_not_cached(url_name: str, tier: str) -> None:
    """An unrecognised country 400s and never becomes a cache key.

    Validation runs before the cache lookup precisely so that a junk value
    cannot occupy an entry.

    The key is built by the same helper the views use, against the real tier
    name. Raised in review on the SNOW-896 PR: this asserted on a key
    assembled from the URL NAME (``region-geojson:v1:api:regions_geojson:zz``),
    which no view can ever write — so it passed vacuously and would have kept
    passing if validation moved after the cache call and ``?country=zz``
    really did pollute the cache. Asserting the write did not happen means
    naming the key the write would have used.
    """
    _make_boundary_fixture()
    client = Client()

    bad = client.get(reverse(url_name) + "?country=zz")
    assert bad.status_code == 400

    assert cache.get(map_api._region_geojson_cache_key(tier, "ZZ")) is None

    good = client.get(reverse(url_name) + "?country=ch")
    assert good.status_code == 200
    assert good.json()["type"] == "FeatureCollection"
    # And the valid request DID write, so the assertion above is a real
    # negative rather than a key nothing ever populates.
    assert cache.get(map_api._region_geojson_cache_key(tier, "CH")) is not None


# ---------------------------------------------------------------------------
# Region GeoJSON caching (SNOW-902)
# ---------------------------------------------------------------------------
#
# These four endpoints used to carry ``public, max-age=86400`` and no
# validator, which a client cannot revalidate: it does not ask again until the
# day is out. That pinned an EMPTY answer just as hard as a populated one, so
# a deployment that had not loaded a country's geometry yet kept serving "no
# regions" for a day after it did.


def _ch_region_with_boundary(region_id: str = "CH-4115") -> None:
    """Create one Swiss region at every tier, each carrying a boundary.

    All three, because the L1 and L2 endpoints filter on ``boundary__isnull``
    too — a fixture with geometry only at L4 makes those two answer empty and
    take the empty-payload branch this section is distinguishing from.
    """
    boundary = {
        "type": "Polygon",
        "coordinates": [
            [[6.9, 46.4], [7.0, 46.4], [7.0, 46.5], [6.9, 46.5], [6.9, 46.4]]
        ],
    }
    suffix = region_id[-1]
    major = MajorRegionFactory.create(
        prefix=f"CH-{suffix}", country="CH", boundary=boundary
    )
    sub = SubRegionFactory.create(
        prefix=f"CH-4{suffix}", major=major, boundary=boundary
    )
    MicroRegionFactory.create(
        region_id=region_id,
        slug=region_id.lower(),
        subregion=sub,
        boundary=boundary,
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url_name",
    ["api:regions_geojson", "api:major_regions_geojson", "api:sub_regions_geojson"],
)
def test_geojson_populated_response_is_revalidatable(url_name: str) -> None:
    """A populated tier carries an ETag, a short max-age and a day's stale window."""
    _ch_region_with_boundary()

    response = Client().get(reverse(url_name) + "?country=ch")

    assert response.status_code == 200
    assert response["ETag"].startswith('"')
    cache_control = response["Cache-Control"]
    assert "max-age=300" in cache_control
    assert "stale-while-revalidate=86400" in cache_control


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url_name",
    ["api:regions_geojson", "api:major_regions_geojson", "api:sub_regions_geojson"],
)
def test_geojson_matching_if_none_match_returns_304(url_name: str) -> None:
    """A client offering the current ETag is told "unchanged", not sent the geometry."""
    _ch_region_with_boundary()
    client = Client()
    url = reverse(url_name) + "?country=ch"
    etag = client.get(url)["ETag"]

    response = client.get(url, headers={"if-none-match": etag})

    assert response.status_code == 304
    assert response.content == b""
    # The 304 repeats both, or the client is left holding an entry it cannot
    # check again.
    assert response["ETag"] == etag
    assert "stale-while-revalidate=86400" in response["Cache-Control"]


@pytest.mark.django_db
def test_geojson_etag_changes_when_the_geometry_does() -> None:
    """The validator tracks the payload: a new region invalidates the old ETag."""
    _ch_region_with_boundary()
    client = Client()
    url = reverse("api:regions_geojson") + "?country=ch"
    first = client.get(url)["ETag"]

    _ch_region_with_boundary("CH-4116")
    # SNOW-896 memoises the payload server-side for a day, and region geometry
    # only changes when an operator runs a fixture import — which is a deploy,
    # and a deploy restarts the process. Clearing stands in for that here: what
    # this test pins is that a CHANGED payload gets a different validator, not
    # how long the memo holds the old one.
    cache.clear()
    second = client.get(url)

    assert second["ETag"] != first
    # And the stale validator no longer satisfies the request.
    assert client.get(url, headers={"if-none-match": first}).status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url_name",
    ["api:regions_geojson", "api:major_regions_geojson", "api:sub_regions_geojson"],
)
def test_geojson_empty_collection_gets_no_stale_window(url_name: str) -> None:
    """An empty answer is transient — this deployment has no geometry for that
    country YET — so it never gets the day-long stale window a populated one does.
    """
    response = Client().get(reverse(url_name) + "?country=it")

    assert response.status_code == 200
    assert response.json()["features"] == []
    cache_control = response["Cache-Control"]
    assert "max-age=300" in cache_control
    assert "stale-while-revalidate" not in cache_control


@pytest.mark.django_db
@pytest.mark.parametrize(
    "offered",
    ["W/{etag}", '{etag}, W/"other"', "*"],
    ids=["weak", "one-of-several", "star"],
)
def test_geojson_if_none_match_is_compared_weakly(offered: str) -> None:
    """RFC 9110 §13.1.2: If-None-Match on a GET uses the WEAK comparison.

    Not pedantry: ``GZipMiddleware`` (production, perf) marks a compressed
    response's ETag weak, so every production client that accepts gzip offers
    ``W/"…"`` back for a validator this view issued strong. A byte comparison
    would answer 200 with the whole payload every time, and the validator
    would save nothing where it matters.
    """
    _ch_region_with_boundary()
    client = Client()
    url = reverse("api:regions_geojson") + "?country=ch"
    etag = client.get(url)["ETag"]

    response = client.get(url, headers={"if-none-match": offered.format(etag=etag)})

    assert response.status_code == 304


@pytest.mark.django_db
def test_geojson_empty_payload_is_not_memoised_for_a_day() -> None:
    """The server-side memo makes the same exception the HTTP policy does.

    SNOW-896 caches these payloads for a day. Applied to an empty one that
    would pin the blank map a layer below where any cache header can reach it:
    the country's geometry lands, and the map keeps drawing nothing because
    the process is still answering from its own memo.
    """
    url = reverse("api:regions_geojson") + "?country=ch"
    client = Client()

    with freeze_time("2026-01-15 09:00:00") as frozen:
        assert client.get(url).json()["features"] == []

        # The fixtures land — an operator import, a migration, a backfill.
        _ch_region_with_boundary()
        # Still inside the short window the empty answer was given.
        assert client.get(url).json()["features"] == []

        frozen.tick(301)
        assert len(client.get(url).json()["features"]) == 1


@pytest.mark.django_db
def test_geojson_304_still_suppresses_cookie_vary() -> None:
    """SNOW-299's Vary contract holds on the revalidation path too."""
    _ch_region_with_boundary()
    client = Client()
    url = reverse("api:regions_geojson") + "?country=ch"
    etag = client.get(url)["ETag"]

    response = client.get(url, headers={"if-none-match": etag})

    assert response.status_code == 304
    vary = response.get("Vary", "")
    assert "Accept-Encoding" in vary
    assert "Cookie" not in vary


@pytest.mark.django_db
def test_region_basemap_tiles_is_revalidatable() -> None:
    """The per-region tile blob takes the same policy as the geojson tiers."""
    blob = build_blob([6.9, 46.4, 7.0, 46.5], *MICRO_BAND)
    MicroRegionFactory.create(region_id="CH-4115", basemap_download=blob)
    client = Client()
    url = reverse("api:region_basemap_tiles") + "?id=CH-4115"

    response = client.get(url)

    assert response.status_code == 200
    assert "stale-while-revalidate=86400" in response["Cache-Control"]
    assert (
        client.get(url, headers={"if-none-match": response["ETag"]}).status_code == 304
    )


# ---------------------------------------------------------------------------
# map_3d_test (SNOW-1456)
# ---------------------------------------------------------------------------

_CSRF_SECRET = "a" * 32


def _test_result(**overrides: object) -> dict[str, object]:
    """Return a valid 3D test result body, with ``overrides`` applied."""
    body: dict[str, object] = {
        "verdict": "stutter",
        "gpu": "Mali-G715",
        "device_pixel_ratio": 2.625,
        "pixel_ratio": 2,
        "canvas_width": 824,
        "canvas_height": 1830,
        "user_agent": "Mozilla/5.0 (Linux; Android 14) Chrome/131.0",
        "client_version": "2026.11.06",
        "probe": False,
        "overlays": ["ski_tours", "terrain"],
        "passes": [
            {
                "label": "Saas-Fee z12.6",
                "frames": 720,
                "median_ms": 16.7,
                "p95_ms": 28,
                "worst_ms": 61.2,
                "over_budget": 0.04,
                "slow_windows": 0,
                "settle_ms": 3100,
            },
            {
                "label": "Valais z9",
                "frames": 330,
                "median_ms": 36.4,
                "p95_ms": 58.2,
                "worst_ms": 120,
                "over_budget": 0.61,
                "slow_windows": 4,
                "settle_ms": 6800,
            },
        ],
    }
    body.update(overrides)
    return body


def _post_result(client: Client, body: object, **extra: Any) -> Any:
    """POST ``body`` as JSON to the 3D test endpoint."""
    return client.post(
        reverse("api:map_3d_test"),
        data=json.dumps(body),
        content_type="application/json",
        **extra,
    )


@pytest.mark.django_db
class TestMap3dTestReceive:
    """POST /api/map-3d-test/ stores one anonymous result."""

    def test_an_anonymous_post_writes_a_row_overlays_included(
        self, client: Client
    ) -> None:
        """A valid post answers 204 and writes one row as sent."""
        response = _post_result(client, _test_result())
        assert response.status_code == 204
        row = Map3dDeviceTest.objects.get()
        assert row.verdict == Map3dDeviceTest.Verdict.STUTTER
        assert row.gpu == "Mali-G715"
        assert row.pixel_ratio == 2.0
        assert (row.canvas_width, row.canvas_height) == (824, 1830)
        assert row.client_version == "2026.11.06"
        assert row.probe is False
        # In the allowlist's order, each once.
        assert row.overlays == ["terrain", "ski_tours"]
        assert [p["label"] for p in row.passes] == ["Saas-Fee z12.6", "Valais z9"]
        assert row.passes[1]["slow_windows"] == 4

    def test_a_signed_in_readers_post_stores_no_user(self, client: Client) -> None:
        """Signed in or not, nothing in the row says who sent it."""
        user = UserFactory.create(email="reader@example.com")
        client.force_login(user)
        assert _post_result(client, _test_result()).status_code == 204
        row = Map3dDeviceTest.objects.values().get()
        assert "reader@example.com" not in json.dumps(row, default=str)
        assert not {"user_id", "created_by_id", "session_key", "ip"} & set(row)

    def test_csrf_is_enforced(self, settings: Settings) -> None:
        """No token gets a 403 and writes nothing; a valid token gets a 204.

        The token rides in the cookie ``CSRF_COOKIE_NAME`` names, which is
        Snowdesk's own since SNOW-1541; Django's ``csrftoken`` is not read.
        """
        client = Client(enforce_csrf_checks=True)
        assert _post_result(client, _test_result()).status_code == 403
        assert not Map3dDeviceTest.objects.exists()
        assert settings.CSRF_COOKIE_NAME == "snowdesk_csrftoken"
        client.cookies["csrftoken"] = _CSRF_SECRET
        response = _post_result(client, _test_result(), HTTP_X_CSRFTOKEN=_CSRF_SECRET)
        assert response.status_code == 403
        del client.cookies["csrftoken"]
        client.cookies[settings.CSRF_COOKIE_NAME] = _CSRF_SECRET
        response = _post_result(client, _test_result(), HTTP_X_CSRFTOKEN=_CSRF_SECRET)
        assert response.status_code == 204
        assert Map3dDeviceTest.objects.count() == 1

    @pytest.mark.parametrize(
        ("label", "body"),
        [
            ("not an object", ["smooth"]),
            ("no passes", _test_result(passes=[])),
            ("a pass with a string figure", _test_result(passes=[{"label": "x"}])),
            ("a bool for a number", _test_result(pixel_ratio=True)),
            ("a negative canvas", _test_result(canvas_width=-1)),
            ("probe not a bool", _test_result(probe="yes")),
            ("an unknown verdict", _test_result(verdict="unmeasured")),
            ("an unknown overlay", _test_result(overlays=["terrain", "everything"])),
        ],
    )
    def test_a_bad_result_gets_a_400(
        self, client: Client, label: str, body: object
    ) -> None:
        """A bad shape, an unknown verdict or an unknown overlay is refused."""
        assert _post_result(client, body).status_code == 400, label
        assert not Map3dDeviceTest.objects.exists()

    def test_a_body_that_is_not_json_gets_a_400(self, client: Client) -> None:
        """Malformed JSON is a bad shape too."""
        response = client.post(
            reverse("api:map_3d_test"), data="{", content_type="application/json"
        )
        assert response.status_code == 400

    def test_an_oversized_body_gets_a_413(self, client: Client) -> None:
        """Over 16 KiB is refused before it is read as JSON."""
        body = _test_result(gpu="x" * (map_api.MAP_3D_TEST_MAX_BYTES + 1))
        assert _post_result(client, body).status_code == 413
        assert not Map3dDeviceTest.objects.exists()

    def test_a_get_gets_a_405(self, client: Client) -> None:
        """POST only."""
        assert client.get(reverse("api:map_3d_test")).status_code == 405

    @override_settings(RATELIMIT_ENABLE=True)
    def test_the_eleventh_post_in_an_hour_answers_204_and_writes_nothing(
        self, client: Client
    ) -> None:
        """The per-IP limit drops the result quietly."""
        cache.clear()
        with freeze_time("2026-11-06 10:00:00"):
            codes = [
                _post_result(client, _test_result()).status_code for _ in range(11)
            ]
        assert codes == [204] * 11
        assert Map3dDeviceTest.objects.count() == 10
        cache.clear()
