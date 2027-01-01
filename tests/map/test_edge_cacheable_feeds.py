"""
tests/map/test_edge_cacheable_feeds.py — the feeds Cloudflare may cache.

SNOW-1789. A Cloudflare Cache Rule keeps these paths at the edge and gives
one visitor's answer to the next, so each must depend on its URL alone: a
public ``Cache-Control``, no cookie, a ``Vary`` on nothing but the encoding,
the same body signed in or out, and no public header on an error.
``EDGE_CACHED`` must equal the list in the rule, which is in
``docs/runbooks/cloudflare-edge.md``
(``docs/decisions/shared-map-feeds-are-edge-cached.md``).
"""

from __future__ import annotations

import datetime
import re
from pathlib import Path

import pytest
from django.conf import settings
from django.core.cache import cache
from django.test import Client
from django.utils import timezone

from tests.factories import (
    BulletinFactory,
    BulletinGroupingFactory,
    FavouriteFactory,
    LocationFactory,
    MajorRegionFactory,
    MicroRegionFactory,
    RegionDayRatingFactory,
    ResortFactory,
    SkiSegmentFactory,
    SkiTourFactory,
    SubRegionFactory,
    UserFactory,
    WeatherFactory,
)

_DAY = datetime.date(2026, 1, 15).isoformat()

# Every path in the rule, with the queries the map sends.
EDGE_CACHED: dict[str, tuple[str, ...]] = {
    "/api/ratings/": (f"?d={_DAY}&country=ch", "?country=ch"),
    "/api/rating-subdivisions/": (f"?d={_DAY}&country=ch", "?country=ch"),
    "/api/problem-terrain/": (f"?d={_DAY}",),
    "/api/bulletin-groupings.geojson": (f"?d={_DAY}",),
    "/api/weather.geojson": ("",),
    "/api/regions.geojson": ("?country=ch",),
    "/api/major-regions.geojson": ("?country=ch",),
    "/api/sub-regions.geojson": ("?country=ch",),
    "/api/resorts.geojson": ("",),
    "/api/resorts-by-region/": ("",),
    "/api/places.json": ("",),
    "/api/ski-summits.json": ("",),
    "/api/ski-network.geojson": ("?overview=1", "?bbox=10.0,46.8,10.1,46.9"),
}

# A request each feed that reads its query refuses.
REFUSED = (
    "/api/ratings/?d=2026-13-99",
    "/api/ratings/?country=xx",
    "/api/rating-subdivisions/?d=2026-13-99",
    "/api/rating-subdivisions/?country=xx",
    "/api/problem-terrain/?d=yesterday",
    "/api/bulletin-groupings.geojson",
    "/api/bulletin-groupings.geojson?d=2026-13-99",
    "/api/bulletin-groupings.geojson?d=2026-01-15&country=xx",
    "/api/regions.geojson",
    "/api/major-regions.geojson",
    "/api/sub-regions.geojson",
    "/api/ski-network.geojson",
    "/api/ski-network.geojson?bbox=0,0,90,90",
)

# Public or not, their answers depend on more than the URL.
NEVER_CACHED = (
    "/api/ski-tours.geojson",
    "/api/rest-zones.geojson",
    "/api/community-reports.geojson",
    "/api/mcp",
)

URLS = [path + query for path, queries in EDGE_CACHED.items() for query in queries]


@pytest.fixture(autouse=True)
def _clear_cache() -> None:
    """Each test builds its own answers."""
    cache.clear()


@pytest.fixture
def map_data() -> None:
    """Something for every feed to answer with."""
    major = MajorRegionFactory.create(country="CH")
    region = MicroRegionFactory.create(subregion=SubRegionFactory.create(major=major))
    RegionDayRatingFactory.create(
        region=region,
        date=datetime.date.fromisoformat(_DAY),
        source_bulletin=BulletinFactory.create(),
    )
    ResortFactory.create(region=region, latitude=46.05, longitude=7.25)
    WeatherFactory.create(observed_on=timezone.localdate())
    BulletinGroupingFactory.create(target_date=datetime.date.fromisoformat(_DAY))
    LocationFactory.create(place=True)
    SkiSegmentFactory.create(segment_id=0)
    SkiTourFactory.create()


@pytest.mark.django_db
@pytest.mark.parametrize("url", URLS)
def test_an_answer_may_be_shared(map_data: None, url: str) -> None:
    """Signed out and as staff, the same public answer and no cookie."""
    signed_out = Client().get(url)
    user = UserFactory.create(is_staff=True)
    FavouriteFactory.create(user=user)
    client = Client()
    client.force_login(user)
    cache.clear()
    signed_in = client.get(url)

    for response in (signed_out, signed_in):
        assert response.status_code == 200
        directives = response["Cache-Control"]
        assert "public" in directives
        assert re.search(r"\bmax-age=[1-9]", directives)
        assert "private" not in directives
        assert not response.cookies
        assert response["Vary"] == "Accept-Encoding"
    assert signed_in.content == signed_out.content


@pytest.mark.django_db
@pytest.mark.parametrize("url", REFUSED)
def test_an_error_is_not_cached(url: str) -> None:
    """The rule bypasses the cache when there is no Cache-Control."""
    response = Client().get(url)
    assert response.status_code == 400
    assert "public" not in response.get("Cache-Control", "")
    assert "max-age" not in response.get("Cache-Control", "")


@pytest.mark.django_db
@pytest.mark.parametrize(
    "path",
    ["/api/places.json", "/api/ski-summits.json", "/api/ski-network.geojson"],
)
def test_a_refused_method_is_not_cached(path: str) -> None:
    """The feeds that take GET alone answer 405 with no public header."""
    response = Client().post(path)
    assert response.status_code == 405
    assert "Cache-Control" not in response


def test_the_runbook_rule_lists_exactly_these_paths() -> None:
    """Hugo pastes the rule from the runbook, so the two may not drift."""
    runbook = Path(settings.BASE_DIR) / "docs" / "runbooks" / "cloudflare-edge.md"
    section = runbook.read_text().split("### Rule 4 — ")[1].split("\n## ")[0]
    expression = section.split("```")[1]
    assert set(re.findall(r'"(/api/[^"]+)"', expression)) == set(EDGE_CACHED)


@pytest.mark.parametrize("path", NEVER_CACHED)
def test_a_reader_dependent_feed_is_left_out(path: str) -> None:
    """Cloudflare ignores Vary on anything but the encoding."""
    assert path not in EDGE_CACHED
