"""
tests/data_feed/management/commands/test_pull_reference_data.py — pull_reference_data (SNOW-1272).

As for ``pull_production_data``, the weight is carried end to end. The
estate is built the way production holds it: curated rows mirrored into
the service (``mirror_reference_data``), a bulletin stored and applied,
its day rating computed by the service, and a day of weather applied
from the service's row. Then:

* pointed at this test server (one database), every item must come back
  unchanged — idempotency checked against the live feeds;
* captured, the client's tables emptied, and replayed, every row comes
  back under the service's uuids, a dry run first failing nothing, and a
  second commit changing nothing.

The rest cover the window, tombstones through the command, the refusals
and the exit code, and a window at SLF's 2026/27 per-region volume
(SNOW-998). SNOW-1702: the grid's hours — mixed run days, a newer run
still landing, a read failure partway, and the coverage tallies.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import uuid
from io import StringIO
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test.utils import override_settings
from django.utils import timezone
from oauth2_provider.models import Application

from apps.bulletins.models import Bulletin, RegionBulletin, RegionDayRating
from apps.bulletins.services.apply import apply_bulletin
from apps.core.models import CommandRun
from apps.data_feed import contract
from apps.data_feed.feeds import (
    serialise_grid_forecast,
    serialise_grid_hourly,
    serialise_grid_point,
)
from apps.data_feed.management.commands.pull_reference_data import (
    ALL_FEEDS,
    describe_item,
    item_key,
    parse_feeds,
    place_label,
)
from apps.ingest.public import (
    NormalisedBulletin,
    SourceLocation,
    SourceTendency,
    SourceWeather,
    serialise_source_document,
)
from apps.locations.models import Location, ResortLocation
from apps.regions.models import MicroRegion, Pass, Resort
from apps.regions.services.reference import mirror_reference_data
from apps.routes.models import RestZone, SkiSegment, SkiTour
from apps.routes.services.ski_network import REST_ZONE_KINDS, apply_from_service
from apps.weather.models import (
    ForecastRecord,
    Front,
    FrontRun,
    GridHourly,
    GridPoint,
    SnowStation,
    StormCandidate,
    Weather,
)
from apps.weather.services.reference import apply_source_weather
from apps.weather_site.services.story import latest_complete_run
from tests.data_feed.management.commands.test_pull_production_data import (
    SECRET,
    _LiveSession,
    _ReplaySession,
)
from tests.factories import (
    FavouriteFactory,
    ForecastRecordFactory,
    FrontFactory,
    FrontRunFactory,
    GridHourlyFactory,
    GridPointFactory,
    LocationFactory,
    MicroRegionFactory,
    OAuthApplicationFactory,
    PassFactory,
    PipelineRunFactory,
    ResortFactory,
    ResortLocationFactory,
    SkiSegmentFactory,
    SnowStationFactory,
    SourceRestZoneFactory,
    SourceSkiSegmentFactory,
    SourceSkiTourFactory,
    SourceTendencyFactory,
    SourceWeatherFactory,
    StormCandidateFactory,
)

FEED = "http://localhost/api/data/v1/"
FEED_V2 = "http://localhost/api/data/v2/"
FEED_SETTINGS = {
    "DATA_FEED_URL": FEED,
    "DATA_FEED_CLIENT_ID": "staging-client",
    "DATA_FEED_CLIENT_SECRET": SECRET,
    "DATA_FEED_V2_TOKEN": "",
    "SITE_BASE_URL": "https://staging.example",
}
FEEDS = (
    "locations",
    "passes",
    "resorts",
    "ski-network",
    "ski-tours",
    "rest-zones",
    "bulletins",
    "day-ratings",
    "tendencies",
    "weather",
    "grid-points",
    "snow-stations",
    "grid-forecasts",
    "grid-hourly",
    "storm-candidates",
    "front-runs",
    "fronts",
)


@pytest.fixture
def service_client(db: None) -> Application:
    """The service client the command authenticates as."""
    return OAuthApplicationFactory.create(
        client_id="staging-client",
        client_secret=SECRET,
        client_type=Application.CLIENT_CONFIDENTIAL,
        authorization_grant_type=Application.GRANT_CLIENT_CREDENTIALS,
        redirect_uris="",
    )


@pytest.fixture
def estate(db: None) -> dict[str, Any]:
    """The service's estate: mirrored places, a pass, a resort, a bulletin, weather."""
    region = MicroRegionFactory.create(region_id="CH-4115")
    resort = ResortFactory.create(name="Verbier", geocoded=True, region=region)
    resort.passes.add(PassFactory.create(slug="magic-pass", name="Magic Pass"))
    link = ResortLocationFactory.create(
        resort=resort, role=ResortLocation.ROLE.BASE, is_primary=True
    )
    centroid = LocationFactory.create(name="", kind="")
    MicroRegion.objects.filter(pk=region.pk).update(centroid_location=centroid)
    mirror_reference_data()

    today = timezone.localdate()
    start = f"{today - dt.timedelta(days=1)}T15:00:00Z"
    apply_bulletin(
        NormalisedBulletin(
            "b-1",
            "SLF",
            {
                "bulletinID": "b-1",
                "publicationTime": start,
                "validTime": {"startTime": start, "endTime": f"{today}T15:00:00Z"},
                "lang": "en",
                "regions": [{"regionID": "CH-4115", "name": "Piz Buin"}],
                "dangerRatings": [],
                "avalancheProblems": [],
                "customData": {"CH": {}},
            },
            lambda: "",
        ),
        PipelineRunFactory.create(),
    )
    link.location.refresh_from_db()
    assert link.location.source_uuid is not None
    place = SourceLocation.objects.get(uuid=link.location.source_uuid)
    apply_source_weather(SourceWeatherFactory.create(location=place))
    # SNOW-1276: a segment and a tour, imported and applied as the
    # service's host does.
    SourceSkiSegmentFactory.create()
    SourceSkiTourFactory.create()
    apply_from_service(commit=True)
    # SNOW-1263: a rest zone, imported and applied the same way.
    SourceRestZoneFactory.create()
    apply_from_service(commit=True, kinds=REST_ZONE_KINDS)
    # SNOW-1657: a grid point, its record for tomorrow and a storm. A
    # place's own record stays on production.
    point = GridPointFactory.create()
    # SNOW-1725: one SLF station and its latest depth.
    SnowStationFactory.create(code="VER2", label="Les Ruinettes")
    ForecastRecordFactory.create(
        location=None, grid_point=point, observed_on=today + dt.timedelta(days=1)
    )
    ForecastRecordFactory.create(location=link.location)
    # SNOW-1702: the point's hours of the same run, only series the feed sends.
    GridHourlyFactory.create(
        grid_point=point,
        forecast_on=today,
        hours={"time": [f"{today}T00:00:00+00:00"], "snowfall": [1.5]},
    )
    StormCandidateFactory.create(forecast_on=today)
    # SNOW-1676: a run's marker and its front.
    FrontRunFactory.create(forecast_on=today, fronts_found=1)
    FrontFactory.create(forecast_on=today)
    # SNOW-999: SLF's tendency for the day after tomorrow.
    SourceTendencyFactory.create(
        bulletin_id="t-1", target_date=today + dt.timedelta(days=2)
    )
    return {"resort": resort, "link": link, "centroid": centroid}


def _run(*args: str) -> str:
    """Run the command and return its stdout."""
    out = StringIO()
    call_command("pull_reference_data", *args, stdout=out)
    return out.getvalue()


def _counts() -> dict[str, int]:
    """The counts of the most recent recorded run."""
    run = CommandRun.objects.for_command("pull_reference_data").latest("started_at")
    counts: dict[str, int] = run.counts
    return counts


def _written(counts: dict[str, int]) -> int:
    """Sum every count that means a row was (or would be) written."""
    return sum(
        v
        for k, v in counts.items()
        if k.endswith(("_created", "_updated", "_deleted", "_detached"))
    )


def _capture() -> dict[tuple[str, str | None], dict]:
    """Read every v2 feed whole through the live endpoints, by path."""
    live = _LiveSession()
    token = live.client.post(
        "/oauth/token/",
        {
            "grant_type": "client_credentials",
            "client_id": "staging-client",
            "client_secret": SECRET,
            "scope": "data",
            "resource": FEED_V2,
        },
    ).json()["access_token"]
    capture: dict[tuple[str, str | None], dict] = {}
    for feed in FEEDS:
        path = f"/api/data/v2/{feed}/"
        body = live.client.get(
            path, {"limit": "500"}, headers={"Authorization": f"Bearer {token}"}
        ).json()
        assert body["next_cursor"] is None
        capture[(path, None)] = body
    return capture


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_live_pull_against_itself_changes_nothing(
    monkeypatch: pytest.MonkeyPatch,
    service_client: Application,
    estate: dict[str, Any],
) -> None:
    """The real token endpoint and v2 feeds, one database: every item unchanged."""
    monkeypatch.setattr("apps.data_feed.client.requests.Session", _LiveSession)
    output = _run("--commit")
    counts = _counts()
    assert counts["locations_unchanged"] == 3  # the pin, the link, the centroid
    assert counts["passes_unchanged"] == 1
    assert counts["resorts_unchanged"] == 1
    assert counts["bulletins_unchanged"] == 1
    assert counts["day-ratings_unchanged"] == 1
    assert counts["tendencies_unchanged"] == 1
    assert counts["weather_unchanged"] == 1
    assert counts["ski-network_unchanged"] == counts["ski-tours_unchanged"] == 1
    assert counts["rest-zones_unchanged"] == 1
    assert counts["grid-points_unchanged"] == 1
    assert counts["snow-stations_unchanged"] == 1
    assert counts["grid-forecasts_unchanged"] == 1  # the place's is not sent
    assert counts["grid-hourly_unchanged"] == 1
    assert (counts["grid_hours_rows"], counts["grid_hours_shortfall"]) == (1, 0)
    assert counts["storm-candidates_unchanged"] == 1
    assert counts["storm-candidates_deleted"] == 0
    assert counts["front-runs_unchanged"] == counts["fronts_unchanged"] == 1
    assert counts["fronts_deleted"] == 0
    assert counts["failed"] == 0
    assert _written(counts) == 0
    assert "verbier" in output  # the countdown names each resort
    link = estate["link"].location
    assert link.name
    assert f"at {link.name}" in output  # and each day of weather by its place
    assert str(link.source_uuid) not in output
    assert "centre of CH-4115" in output  # an unnamed centre by its region


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_replay_into_an_empty_instance_restores_everything(
    monkeypatch: pytest.MonkeyPatch,
    service_client: Application,
    estate: dict[str, Any],
) -> None:
    """Capture the feeds, empty the client's tables, pull: every row is back."""
    capture = _capture()
    centroid_source = estate["centroid"].uuid
    Weather.objects.all().delete()
    RegionDayRating.objects.all().delete()
    RegionBulletin.objects.all().delete()
    Bulletin.objects.all().delete()
    Resort.objects.all().delete()
    ResortLocation.objects.all().delete()
    MicroRegion.objects.update(centroid_location=None)
    Location.objects.all().delete()
    Pass.objects.all().delete()
    SkiSegment.objects.all().delete()
    SkiTour.objects.all().delete()
    RestZone.objects.all().delete()
    StormCandidate.objects.all().delete()
    ForecastRecord.objects.all().delete()
    GridHourly.objects.all().delete()
    GridPoint.objects.all().delete()
    SnowStation.objects.all().delete()
    Front.objects.all().delete()
    FrontRun.objects.all().delete()
    monkeypatch.setattr(
        "apps.data_feed.client.requests.Session", lambda: _ReplaySession(capture)
    )

    # A preview (SNOW-1706): counts what production serves against what
    # is held here, one page per feed, and writes nothing.
    assert "[READ-ONLY]" in _run()
    counts = _counts()
    assert counts["failed"] == counts["feeds_unread"] == 0
    # Held counts the rows a pull writes, not the ingest tables the
    # service serves from (Codex, PR 2015): the places are gone here.
    assert (counts["locations_served"], counts["locations_held"]) == (3, 0)
    assert (counts["weather_served"], counts["weather_held"]) == (1, 0)
    assert counts["ski-network_served"] == counts["ski-tours_served"] == 1
    assert counts["grid-points_served"] == counts["fronts_served"] == 1
    assert (counts["snow-stations_served"], counts["snow-stations_held"]) == (1, 0)
    assert not Location.objects.exists()
    assert not GridPoint.objects.exists()
    assert not StormCandidate.objects.exists()
    assert not SkiSegment.objects.exists()

    _run("--commit")
    counts = _counts()
    assert counts["failed"] == 0
    assert (counts["locations_created"], counts["passes_created"]) == (3, 1)
    assert (counts["resorts_created"], counts["bulletins_created"]) == (1, 1)
    assert counts["weather_created"] == 1
    resort = Resort.objects.get(slug=estate["resort"].slug)
    assert resort.location is not None
    assert resort.resort_locations.get().is_primary
    assert list(resort.passes.values_list("slug", flat=True)) == ["magic-pass"]
    centroid = MicroRegion.objects.get(region_id="CH-4115").centroid_location
    assert centroid is not None
    assert centroid.source_uuid == centroid_source == centroid.uuid
    assert RegionBulletin.objects.filter(bulletin__bulletin_id="b-1").count() == 1
    assert RegionDayRating.objects.filter(region__region_id="CH-4115").exists()
    assert Weather.objects.count() == 1
    assert SkiSegment.objects.count() == SkiTour.objects.count() == 1
    zone = RestZone.objects.get()
    assert zone.binding and zone.canton == "GR"
    record = ForecastRecord.objects.get()
    assert record.grid_point is not None and record.location is None
    assert record.source == ForecastRecord.Source.LIVE
    hourly = GridHourly.objects.get()
    assert hourly.grid_point_id == record.grid_point_id
    assert hourly.hours["snowfall"] == [1.5]
    assert hourly.forecast_on == record.forecast_on
    assert counts["grid-hourly_created"] == 1
    assert (counts["grid_hours_rows"], counts["grid_hours_shortfall"]) == (1, 0)
    storm = StormCandidate.objects.get()
    assert storm.continues is None
    assert FrontRun.objects.get().fronts_found == 1
    assert Front.objects.get().points
    station = SnowStation.objects.get()
    assert (station.code, station.label, station.snow_depth_cm) == (
        "VER2",
        "Les Ruinettes",
        72,
    )
    assert counts["snow-stations_created"] == 1

    _run("--commit")
    assert _written(_counts()) == 0

    # SNOW-1657: a storm production no longer has for a run it served goes.
    # SNOW-1694: matched on run and first day, whatever its countries.
    gone = StormCandidateFactory.create(
        forecast_on=storm.forecast_on,
        first_day=storm.first_day + dt.timedelta(days=2),
        countries=["AT"],
    )
    _run("--commit")
    assert _counts()["storm-candidates_deleted"] == 1
    assert not StormCandidate.objects.filter(pk=gone.pk).exists()
    assert StormCandidate.objects.filter(pk=storm.pk).exists()


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_a_resort_recreated_under_its_slug_replaces_the_old_one(
    monkeypatch: pytest.MonkeyPatch,
    service_client: Application,
    estate: dict[str, Any],
) -> None:
    """Codex on #1268: the old row is buried, then the new uuid takes its slug.

    The live replacement wants a slug the old row still holds, so it is
    deferred until the old tombstone is applied, not adopted onto the old
    row (which the tombstone would then delete) and not failed.
    """
    capture = _capture()
    body = capture[("/api/data/v2/resorts/", None)]
    (old,) = body["results"]
    replacement = old | {"uuid": str(uuid.uuid4())}
    body["results"] = [replacement, old | {"deleted_at": timezone.now().isoformat()}]
    monkeypatch.setattr(
        "apps.data_feed.client.requests.Session", lambda: _ReplaySession(capture)
    )
    _run("--commit")
    counts = _counts()
    assert counts["failed"] == 0
    assert (counts["resorts_created"], counts["resorts_deleted"]) == (1, 1)
    resort = Resort.objects.get(slug=estate["resort"].slug)
    assert str(resort.source_uuid) == replacement["uuid"]
    assert resort.resort_locations.get().is_primary


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_a_tombstone_detaches_a_favourited_place(
    monkeypatch: pytest.MonkeyPatch,
    service_client: Application,
    estate: dict[str, Any],
) -> None:
    """A removed place a user saved stays theirs; it leaves the estate.

    Its days, still served, are skipped rather than failing the run
    (Codex on #1268).
    """
    location = estate["link"].location
    FavouriteFactory.create(location=location)
    SourceLocation.objects.filter(uuid=location.source_uuid).update(
        deleted_at=timezone.now()
    )
    assert SourceWeather.objects.exists()
    monkeypatch.setattr("apps.data_feed.client.requests.Session", _LiveSession)
    _run("--commit")
    counts = _counts()
    assert counts["locations_detached"] == 1
    assert counts["weather_skipped"] == SourceWeather.objects.count()
    assert counts["failed"] == 0
    location.refresh_from_db()
    assert location.source_uuid is None
    assert not ResortLocation.objects.filter(location=location).exists()


class _Recording(_ReplaySession):
    """A replay that records the query parameters of every feed request."""

    seen: dict[str, dict]

    def get(self, url: str, *, params: dict, **kwargs: Any) -> Any:
        """Record ``params`` by feed, then answer an empty page."""
        self.seen[url.rstrip("/").rsplit("/", 1)[-1]] = dict(params)
        body: dict[str, Any] = {"results": [], "next_cursor": None, "count": 0}
        return type("R", (), {"status_code": 200, "text": "", "json": lambda s: body})()


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
@pytest.mark.parametrize(
    ("args", "day_from", "day_to"),
    [
        ((), "recent:14", None),
        (("--recent", "3"), "recent:3", None),
        (("--golden-week",), "2026-02-09", "2026-02-15"),
    ],
)
def test_the_window_reaches_the_series_and_not_the_estate(
    monkeypatch: pytest.MonkeyPatch,
    args: tuple[str, ...],
    day_from: str,
    day_to: str | None,
) -> None:
    """--recent and --golden-week window the time series; the estate is whole."""
    session = _Recording({})
    session.seen = {}
    monkeypatch.setattr("apps.data_feed.client.requests.Session", lambda: session)
    output = _run(*args)
    if day_from.startswith("recent:"):
        days = int(day_from.split(":")[1])
        day_from = (timezone.localdate() - dt.timedelta(days=days)).isoformat()
    for feed in (
        "bulletins",
        "day-ratings",
        "weather",
        "grid-forecasts",
        "grid-hourly",
        "storm-candidates",
        "front-runs",
        "fronts",
    ):
        assert session.seen[feed].get("from") == day_from
        assert session.seen[feed].get("to") == day_to
    for feed in (
        "locations",
        "passes",
        "resorts",
        "ski-network",
        "ski-tours",
        "rest-zones",
        "grid-points",
        "snow-stations",
    ):
        assert "from" not in session.seen[feed]
        assert "since" not in session.seen[feed]
    assert "/api/data/v2/" in output


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_the_ski_lines_are_pulled_since_the_newest_held(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SNOW-1276: incremental, from the newest line this instance holds."""
    held = SkiSegmentFactory.create()
    session = _Recording({})
    session.seen = {}
    monkeypatch.setattr("apps.data_feed.client.requests.Session", lambda: session)
    _run("--commit")
    assert session.seen["ski-network"]["since"] == held.source_updated_at.isoformat()
    assert "since" not in session.seen["ski-tours"]


@pytest.mark.django_db
@override_settings(**{**FEED_SETTINGS, "DATA_FEED_V2_TOKEN": "minted"})
def test_a_minted_v2_token_needs_no_client_pair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DATA_FEED_V2_TOKEN is sent as the bearer and no token is requested."""
    seen: list[str] = []

    class _Session(_Recording):
        """Records the bearer, and refuses any token request."""

        def post(self, url: str, **_: Any) -> Any:
            """Fail: a minted token must not be exchanged."""
            raise AssertionError("token requested")

        def get(self, url: str, *, params: dict, **kwargs: Any) -> Any:
            """Record the bearer."""
            seen.append(kwargs["headers"]["Authorization"])
            return super().get(url, params=params)

    session = _Session({})
    session.seen = {}
    monkeypatch.setattr("apps.data_feed.client.requests.Session", lambda: session)
    with override_settings(DATA_FEED_CLIENT_ID="", DATA_FEED_CLIENT_SECRET=""):
        _run()
    assert set(seen) == {"Bearer minted"}


@pytest.mark.django_db
def test_refusals() -> None:
    """No settings, its own host, a URL naming no version, a negative window."""
    with override_settings(DATA_FEED_URL="", DATA_FEED_V2_TOKEN=""):
        with pytest.raises(CommandError, match="DATA_FEED_URL"):
            _run()
    with override_settings(
        **{**FEED_SETTINGS, "DATA_FEED_URL": "https://staging.example/api/data/v1/"}
    ):
        with pytest.raises(CommandError, match="its own feed"):
            _run()
    with override_settings(
        **{**FEED_SETTINGS, "DATA_FEED_URL": "https://prod.example/api/"}
    ):
        with pytest.raises(CommandError, match="does not end in"):
            _run()
    with pytest.raises(CommandError, match="--recent"):
        _run("--recent", "-1")


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_a_failed_item_fails_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """One bad item is counted, the rest applied, and the exit is non-zero."""
    empty: dict[str, Any] = {"results": [], "next_cursor": None, "count": 0}
    capture: dict[tuple[str, str | None], dict] = {
        (f"/api/data/v2/{feed}/", None): empty for feed in FEEDS
    }
    capture[("/api/data/v2/passes/", None)] = {
        "results": [{"uuid": "not-a-uuid", "slug": "x", "document": {}}],
        "next_cursor": None,
        "count": 1,
    }
    monkeypatch.setattr(
        "apps.data_feed.client.requests.Session", lambda: _ReplaySession(capture)
    )
    with pytest.raises(CommandError, match="1 failed item"):
        _run("--commit")
    counts = _counts()
    assert counts["passes_failed"] == counts["failed"] == 1
    assert counts["weather_unchanged"] == 0  # zeros are recorded too


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_a_failed_ski_page_stops_the_feed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing of a failed page is written and the next page is not asked for.

    The next pull starts from the newest line held, so a line written past
    a failure would carry it beyond the failed one for good.
    """
    empty: dict[str, Any] = {"results": [], "next_cursor": None, "count": 0}
    capture: dict[tuple[str, str | None], dict] = {
        (f"/api/data/v2/{feed}/", None): empty for feed in FEEDS
    }
    good = serialise_source_document(SourceSkiSegmentFactory.create())
    capture[("/api/data/v2/ski-network/", None)] = {
        "results": [good, {**good, "uuid": "not-a-uuid"}],
        "next_cursor": "page-2",  # not captured: asking for it would fail
        "count": 3,
    }
    monkeypatch.setattr(
        "apps.data_feed.client.requests.Session", lambda: _ReplaySession(capture)
    )
    with pytest.raises(CommandError, match="1 failed item"):
        _run("--commit")
    assert not SkiSegment.objects.exists()
    assert _counts()["ski-network_failed"] == 1


@pytest.mark.parametrize(
    ("item", "label"),
    [
        ({"uuid": "u-1", "fields": {"name": "Mont Fort"}}, "Mont Fort"),
        (
            {
                "uuid": "u-2",
                "fields": {"name": ""},
                "document": {"centroid_of": ["CH-2", "CH-1"]},
            },
            "centre of CH-1, CH-2",
        ),
        ({"uuid": "u-3", "fields": {"name": None}, "document": {}}, "u-3"),
        ({"uuid": "u-4", "deleted_at": "2026-10-28T00:00:00+00:00"}, "u-4"),
    ],
)
def test_place_label(item: dict[str, Any], label: str) -> None:
    """A place reads by its name, then its regions, then its uuid."""
    assert place_label(item) == label


def test_a_day_of_weather_is_described_by_its_place() -> None:
    """The weather label reads the place's label; an unknown place its uuid."""
    describe = describe_item("weather", {"u-1": "Mont Fort"})
    assert describe({"observed_on": "2026-10-28", "location": "u-1"}) == (
        "2026-10-28 at Mont Fort"
    )
    assert describe({"observed_on": "2026-10-28", "location": "u-9"}) == (
        "2026-10-28 at u-9"
    )


class _Refusing(_ReplaySession):
    """Answers like a service on an older release: one feed is not served.

    ``status`` 404 is a feed the release lacks (SNOW-1727); any other is a
    feed that cannot be read.
    """

    def __init__(
        self,
        capture: dict[tuple[str, str | None], dict],
        missing: str,
        status: int = 404,
    ) -> None:
        """Hold the captured pages, the refused path and its status."""
        super().__init__(capture)
        self.missing = missing
        self.status = status

    def get(self, url: str, *, params: dict, **kwargs: Any) -> Any:
        """Answer ``status`` for the missing feed, the capture for the rest."""
        if urlsplit(url).path == self.missing:
            text = '{"error": "not_found"}' if self.status == 404 else "boom"
            return type(
                "R", (), {"status_code": self.status, "text": text, "json": None}
            )()
        return super().get(url, params=params, **kwargs)


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_an_unread_feed_costs_only_itself(
    service_client: Application, estate: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A feed that cannot be read fails the run, but the rest still arrive.

    Staging on ``main`` pulled from a production on an older release: the
    ski-network 404 aborted the run before the weather, so staging's days
    stopped. A failure (here a 500) is named and fails the run.
    """
    capture = _capture()
    Weather.objects.all().delete()
    monkeypatch.setattr(
        "apps.data_feed.client.requests.Session",
        lambda: _Refusing(capture, "/api/data/v2/ski-network/", status=500),
    )
    with pytest.raises(CommandError, match=r"could not read ski-network \(.*500"):
        _run("--commit")
    assert Weather.objects.exists()
    counts = _counts()
    assert counts["feeds_unread"] == 1
    assert counts["feeds_not_served"] == 0
    assert counts["weather_created"] == Weather.objects.count()
    assert counts["ski-tours_unchanged"] == 1


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
@pytest.mark.parametrize("feed", ["ski-network", "snow-stations"])
def test_a_feed_not_served_yet_is_skipped_with_a_warning(
    service_client: Application,
    estate: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    feed: str,
) -> None:
    """SNOW-1727: a 404 is a feed production's release lacks; the run succeeds.

    Staging asked production for snow-stations a release early and the
    cron failed every day until the next release.
    """
    capture = _capture()
    Weather.objects.all().delete()
    monkeypatch.setattr(
        "apps.data_feed.client.requests.Session",
        lambda: _Refusing(capture, f"/api/data/v2/{feed}/"),
    )
    err = StringIO()
    out = StringIO()
    call_command("pull_reference_data", "--commit", stdout=out, stderr=err)
    assert f"{feed}: not served yet, skipped" in err.getvalue()
    assert f"Skipped, not served by the service yet: {feed}." in out.getvalue()
    assert Weather.objects.exists()
    counts = _counts()
    assert counts["feeds_not_served"] == 1
    assert counts["feeds_unread"] == 0


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_the_estate_not_served_still_fails_the_run(
    service_client: Application, estate: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """SNOW-1727: a 404 on the places is a wrong feed address, not a new feed."""
    capture = _capture()
    monkeypatch.setattr(
        "apps.data_feed.client.requests.Session",
        lambda: _Refusing(capture, "/api/data/v2/locations/"),
    )
    with pytest.raises(CommandError, match="locations.*404"):
        _run("--commit")


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_a_preview_fails_when_the_estate_is_not_served(
    service_client: Application, estate: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """SNOW-1727: the estate's 404 fails a preview too (Codex, PR 2057)."""
    capture = _capture()
    monkeypatch.setattr(
        "apps.data_feed.client.requests.Session",
        lambda: _Refusing(capture, "/api/data/v2/locations/"),
    )
    with pytest.raises(CommandError, match=r"could not read locations \(.*404"):
        _run("--feeds", "locations")
    counts = _counts()
    assert (counts["feeds_unread"], counts["feeds_not_served"]) == (1, 0)


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_a_preview_skips_a_feed_not_served_yet(
    service_client: Application, estate: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """SNOW-1727: the preview lists it as unserved and succeeds."""
    capture = _capture()
    monkeypatch.setattr(
        "apps.data_feed.client.requests.Session",
        lambda: _Refusing(capture, "/api/data/v2/snow-stations/"),
    )
    output = _run("--feeds", "snow-stations,fronts")
    rows = {line.split()[0]: line.split()[1:] for line in output.splitlines()}
    assert rows["snow-stations"][0] == "unserved"
    assert "Skipped, not served by the service yet: snow-stations." in output
    counts = _counts()
    assert (counts["feeds_not_served"], counts["feeds_unread"]) == (1, 0)


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_a_preview_fails_on_a_feed_it_cannot_read(
    service_client: Application, estate: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A preview's 500 is still a failure, listed as unread."""
    capture = _capture()
    monkeypatch.setattr(
        "apps.data_feed.client.requests.Session",
        lambda: _Refusing(capture, "/api/data/v2/snow-stations/", status=500),
    )
    with pytest.raises(CommandError, match=r"could not read snow-stations \(.*500"):
        _run("--feeds", "snow-stations")
    assert _counts()["feeds_unread"] == 1


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_an_unread_storm_feed_deletes_nothing(
    service_client: Application, estate: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """SNOW-1657: reconciliation needs the feed read to the end."""
    capture = _capture()
    local = StormCandidateFactory.create(
        countries=["AT"], first_day=timezone.localdate() + dt.timedelta(days=3)
    )
    monkeypatch.setattr(
        "apps.data_feed.client.requests.Session",
        lambda: _Refusing(capture, "/api/data/v2/storm-candidates/"),
    )
    _run("--commit")
    assert StormCandidate.objects.filter(pk=local.pk).exists()
    assert _counts()["feeds_not_served"] == 1
    assert _counts()["storm-candidates_deleted"] == 0


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_old_country_rows_are_skipped_not_written_or_reconciled(
    service_client: Application, estate: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """SNOW-1694: a producer still on country rows; two share both dates.

    Both are skipped and counted, neither collides on the new key, and the
    run they belong to is not reconciled, so the row held here stays.
    """
    capture = _capture()
    page = capture[("/api/data/v2/storm-candidates/", None)]
    [item] = page["results"]
    legacy = []
    for country in ("CH", "AT"):
        old = json.loads(json.dumps(item))
        old["country"] = country
        del old["fields"]["countries"]
        legacy.append(old)
    page["results"] = legacy
    held = StormCandidate.objects.get()
    monkeypatch.setattr(
        "apps.data_feed.client.requests.Session", lambda: _ReplaySession(capture)
    )
    output = _run("--commit")
    counts = _counts()
    assert counts["storm-candidates_skipped"] == 2
    assert counts["storm-candidates_created"] == 0
    assert counts["storm-candidates_deleted"] == 0
    assert counts["failed"] == 0
    assert list(StormCandidate.objects.all()) == [held]
    assert "storm-candidates: 0 created, 0 updated, 0 unchanged, 0 deleted, " in output
    assert "AT run " in output  # the countdown names an old row by its country


def _front_page(
    capture: dict[tuple[str, str | None], dict], feed: str = "fronts"
) -> dict:
    """Return the captured first page of a front feed."""
    return capture[(f"/api/data/v2/{feed}/", None)]


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_two_disconnected_fronts_of_one_kind_survive_a_re_pull(
    service_client: Application, estate: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """SNOW-1676: same run, time and kind, two anchors: two rows, kept twice."""
    held = Front.objects.get()
    FrontFactory.create(
        forecast_on=held.forecast_on, valid_to=held.valid_to, kind=held.kind
    )
    FrontRun.objects.update(fronts_found=2)
    capture = _capture()
    Front.objects.all().delete()
    monkeypatch.setattr(
        "apps.data_feed.client.requests.Session", lambda: _ReplaySession(capture)
    )
    _run("--commit")
    assert _counts()["fronts_created"] == 2
    assert Front.objects.count() == 2
    _run("--commit")
    counts = _counts()
    assert counts["fronts_unchanged"] == 2
    assert counts["fronts_deleted"] == 0
    assert Front.objects.count() == 2


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_a_marked_run_served_with_no_front_loses_its_stale_ones(
    service_client: Application, estate: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A complete run with no fronts: its marker says so, the old ones go."""
    capture = _capture()
    _front_page(capture)["results"] = []
    _front_page(capture, "front-runs")["results"][0]["fields"]["fronts_found"] = 0
    monkeypatch.setattr(
        "apps.data_feed.client.requests.Session", lambda: _ReplaySession(capture)
    )
    output = _run("--commit")
    assert _counts()["fronts_deleted"] == 1
    assert not Front.objects.exists()
    assert FrontRun.objects.get().fronts_found == 0
    assert "fronts: 0 created, 0 updated, 0 unchanged, 1 deleted" in output


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_a_run_with_no_marker_is_left_untouched(
    service_client: Application, estate: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """No marker served for the run: its fronts here stay, served or not."""
    capture = _capture()
    _front_page(capture, "front-runs")["results"] = []
    local = FrontFactory.create(forecast_on=Front.objects.get().forecast_on)
    monkeypatch.setattr(
        "apps.data_feed.client.requests.Session", lambda: _ReplaySession(capture)
    )
    _run("--commit")
    assert _counts()["fronts_deleted"] == 0
    assert Front.objects.filter(pk=local.pk).exists()


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
@pytest.mark.parametrize("feed", ["front-runs", "fronts"])
def test_an_absent_front_feed_is_tolerated_and_deletes_nothing(
    service_client: Application,
    estate: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    feed: str,
) -> None:
    """A production not serving a front feed yet: the rest is pulled, nothing goes.

    SNOW-1727: the feed is skipped with a warning and the run succeeds;
    every other feed is still applied.
    """
    capture = _capture()
    local = FrontFactory.create(forecast_on=Front.objects.get().forecast_on)
    monkeypatch.setattr(
        "apps.data_feed.client.requests.Session",
        lambda: _Refusing(capture, f"/api/data/v2/{feed}/"),
    )
    _run("--commit")
    counts = _counts()
    assert counts["fronts_deleted"] == 0
    assert counts["feeds_not_served"] == 1
    assert counts["storm-candidates_unchanged"] == 1
    assert Front.objects.filter(pk=local.pk).exists()


class _BreaksAfterFirstPage(_ReplaySession):
    """A replay whose fronts feed fails on its second page."""

    def get(self, url: str, *, params: dict, **kwargs: Any) -> Any:
        """Answer 500 for the fronts' second page, the capture for the rest."""
        if urlsplit(url).path == "/api/data/v2/fronts/" and params.get("cursor"):
            return type("R", (), {"status_code": 500, "text": "boom", "json": None})()
        return super().get(url, params=params, **kwargs)


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_a_front_feed_failing_partway_deletes_nothing(
    service_client: Application, estate: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first page applies; the reconcile never runs."""
    capture = _capture()
    _front_page(capture)["next_cursor"] = "more"
    local = FrontFactory.create(forecast_on=Front.objects.get().forecast_on)
    monkeypatch.setattr(
        "apps.data_feed.client.requests.Session",
        lambda: _BreaksAfterFirstPage(capture),
    )
    with pytest.raises(CommandError, match="could not read fronts"):
        _run("--commit")
    counts = _counts()
    assert counts["fronts_unchanged"] == 1
    assert counts["fronts_deleted"] == 0
    assert Front.objects.filter(pk=local.pk).exists()


def test_front_items_are_described_and_keyed() -> None:
    """A front is named by kind, run and time and keyed by its anchor too."""
    front = {
        "forecast_on": "2026-12-18",
        "valid_to": "2026-12-19T12:00:00+00:00",
        "kind": "COLD",
        "anchor": [46.1, 7.0],
    }
    assert describe_item("fronts")(front) == (
        "COLD run 2026-12-18, to 2026-12-19T12:00:00+00:00"
    )
    assert describe_item("front-runs")({"forecast_on": "2026-12-18"}) == (
        "run 2026-12-18"
    )
    assert item_key(front) == (
        "2026-12-18",
        "2026-12-19T12:00:00+00:00",
        "COLD",
        (46.1, 7.0),
    )
    assert item_key({"forecast_on": "2026-12-18"}) == "2026-12-18"


class _Counting(_ReplaySession):
    """A replay that counts the pages asked of each feed."""

    def __init__(self, capture: dict[tuple[str, str | None], dict]) -> None:
        """Hold the captured pages and an empty tally."""
        super().__init__(capture)
        self.requests: dict[str, int] = {}
        self.params: list[dict] = []

    def get(self, url: str, *, params: dict, **kwargs: Any) -> Any:
        """Count the request against its path, then serve the capture."""
        path = urlsplit(url).path
        self.requests[path] = self.requests.get(path, 0) + 1
        self.params.append(dict(params))
        return super().get(url, params=params, **kwargs)


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
@pytest.mark.parametrize(
    ("args", "days", "pages"),
    [
        (("--recent", "14"), 14, 42),
        (("--golden-week",), 7, 21),
    ],
    ids=["recent-14", "golden-week"],
)
def test_a_de_aggregated_window_is_consumed_within_its_page_budget(
    monkeypatch: pytest.MonkeyPatch,
    args: tuple[str, ...],
    days: int,
    pages: int,
) -> None:
    """A window at ~149 bulletins an issue, two a day, reads cleanly.

    Real per-region items (the sentinel slice, re-identified) for every
    day of the window — 4,172 for ``--recent 14``, 2,086 for
    ``--golden-week`` — in pages of the client's MAX_LIMIT: every item is
    reached, none fails, and the walk asks for exactly the pages the item
    count needs. A dry run, because the write per item is the one the
    fetch_bulletins slice test already drives; what this proves is the
    client at the volume.
    """
    slice_path = (
        Path(__file__).resolve().parents[3]
        / "sentinels"
        / "slf"
        / "per-region-slice.ndjson"
    )
    sample = [json.loads(line) for line in slice_path.read_text().splitlines()]
    total = days * 149 * 2
    items = [
        {
            "bulletin_id": f"per-region-{n:05d}",
            "updated_at": "2026-10-31T09:00:00+00:00",
            "pdf_url": "",
            "caaml": {**sample[n % len(sample)], "bulletinID": f"per-region-{n:05d}"},
            "render_model": None,
        }
        for n in range(total)
    ]
    path = "/api/data/v2/bulletins/"
    capture: dict[tuple[str, str | None], dict] = {
        (f"/api/data/v2/{feed}/", None): {
            "results": [],
            "next_cursor": None,
            "count": 0,
        }
        for feed in FEEDS
    }
    budget = math.ceil(total / contract.MAX_LIMIT)
    for page in range(budget):
        chunk = items[page * contract.MAX_LIMIT : (page + 1) * contract.MAX_LIMIT]
        body: dict[str, Any] = {
            "results": chunk,
            "next_cursor": f"p{page + 1}" if page + 1 < budget else None,
        }
        if page == 0:
            body["count"] = total
        capture[(path, f"p{page}" if page else None)] = body
    session = _Counting(capture)
    monkeypatch.setattr("apps.data_feed.client.requests.Session", lambda: session)

    # SNOW-1706: only a --commit run walks the feed. This test has no
    # regions, so every bulletin fails to apply; each is still consumed.
    with pytest.raises(CommandError):
        _run(*args, "--commit")

    counts = _counts()
    assert counts["bulletins_created"] + counts["bulletins_failed"] == total
    assert session.requests[path] == budget == pages


# ---------------------------------------------------------------------------
# SNOW-1702: the grid's hours
# ---------------------------------------------------------------------------


def _hours_grid(runs: list[dt.date], complete: dt.date, *, lead_1: int) -> None:
    """Write one grid point per entry of ``runs``, each holding that run's hours.

    Every point has a lead-1 record of ``complete``; the first ``lead_1``
    also have one of the newest run, so that run is complete only when
    ``lead_1`` reaches the grid's ``COMPLETE_SHARE``.
    """
    newest = max(runs)
    for n, run in enumerate(runs):
        point = GridPointFactory.create()
        for day in {complete, newest} if n < lead_1 else {complete}:
            ForecastRecordFactory.create(
                location=None,
                grid_point=point,
                forecast_on=day,
                observed_on=day + dt.timedelta(days=1),
            )
        start = dt.datetime.combine(run, dt.time(0), tzinfo=dt.UTC)
        GridHourlyFactory.create(
            grid_point=point,
            forecast_on=run,
            hours={
                "time": [(start + dt.timedelta(hours=h)).isoformat() for h in range(3)],
                "snowfall": [0.5, 1.0, 0.0],
                "wind_speed_700hpa": [30.0] * 3,
                "relative_humidity_700hpa": [90.0] * 3,
            },
        )


def _grid_capture(pages: int = 1) -> dict[tuple[str, str | None], dict]:
    """Every feed empty but the storm grid's, served from this database's rows.

    ``grid-hourly`` is split into ``pages`` pages chained by cursor.
    """
    capture: dict[tuple[str, str | None], dict] = {
        (f"/api/data/v2/{feed}/", None): {"results": [], "next_cursor": None}
        for feed in FEEDS
    }

    def put(feed: str, items: list[dict[str, Any]]) -> None:
        """Serve ``items`` as the feed's one page."""
        capture[(f"/api/data/v2/{feed}/", None)] = {
            "results": items,
            "next_cursor": None,
            "count": len(items),
        }

    put("grid-points", [serialise_grid_point(p) for p in GridPoint.objects.all()])
    put(
        "grid-forecasts",
        [
            serialise_grid_forecast(r)
            for r in ForecastRecord.objects.filter(grid_point__isnull=False)
        ],
    )
    hourly = [
        serialise_grid_hourly(row)
        for row in GridHourly.objects.select_related("grid_point").order_by("pk")
    ]
    size = math.ceil(len(hourly) / pages)
    path = "/api/data/v2/grid-hourly/"
    for page in range(pages):
        capture[(path, f"p{page}" if page else None)] = {
            "results": hourly[page * size : (page + 1) * size],
            "next_cursor": f"p{page + 1}" if page + 1 < pages else None,
            "count": len(hourly),
        }
    return capture


def _replay(monkeypatch: pytest.MonkeyPatch, session: _ReplaySession) -> None:
    """Point the command's client at ``session``."""
    monkeypatch.setattr("apps.data_feed.client.requests.Session", lambda: session)


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_hours_of_mixed_run_days_are_copied_each_on_its_own_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A point production has not refreshed keeps its older run here too.

    Each point's row lands with its own run day; the coverage counts only
    the latest complete run's, and a second run writes nothing.
    """
    today = timezone.localdate()
    yesterday = today - dt.timedelta(days=1)
    _hours_grid([today, today, yesterday], today, lead_1=3)
    capture = _grid_capture()
    GridHourly.objects.all().delete()
    _replay(monkeypatch, _ReplaySession(capture))

    output = _run("--commit")
    counts = _counts()
    assert counts["grid-hourly_created"] == 3
    assert counts["failed"] == 0
    runs = sorted(GridHourly.objects.values_list("forecast_on", flat=True))
    assert runs == [yesterday, today, today]
    assert all(
        set(hours) == {"time", "snowfall", "wind_speed_700hpa"}
        for hours in GridHourly.objects.values_list("hours", flat=True)
    )
    assert (counts["grid_hours_rows"], counts["grid_hours_shortfall"]) == (2, 1)
    assert f"grid hours: 2 point(s) hold run {today}, 3 needed, 1 short" in output
    assert "grid-hourly: 3 created, 0 updated, 0 unchanged, 0 skipped" in output
    assert " · run " in output  # the countdown names each point's run

    _run("--commit")
    counts = _counts()
    assert counts["grid-hourly_unchanged"] == 3
    assert _written(counts) == 0


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_a_newer_run_still_landing_leaves_the_older_complete_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Three of ten points hold today's run: the page stays on yesterday's.

    Yesterday's run is the latest complete one; seven points still hold
    its hours, two short of the nine the timeline needs. The shortfall is
    tallied and printed, and does not fail the run.
    """
    today = timezone.localdate()
    yesterday = today - dt.timedelta(days=1)
    _hours_grid([today] * 3 + [yesterday] * 7, yesterday, lead_1=3)
    capture = _grid_capture()
    GridHourly.objects.all().delete()
    _replay(monkeypatch, _ReplaySession(capture))

    output = _run("--commit")
    counts = _counts()
    assert counts["grid-hourly_created"] == 10
    assert latest_complete_run() == yesterday
    assert (counts["grid_hours_rows"], counts["grid_hours_shortfall"]) == (7, 2)
    assert counts["failed"] == counts["feeds_unread"] == 0
    assert f"7 point(s) hold run {yesterday}, 9 needed, 2 short" in output


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_a_read_only_run_reports_the_coverage_stored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nothing is written, and the coverage line says it is what is stored."""
    today = timezone.localdate()
    _hours_grid([today] * 2, today, lead_1=2)
    capture = _grid_capture()
    GridHourly.objects.all().delete()
    _replay(monkeypatch, _ReplaySession(capture))
    output = _run("--feeds", "grid-hourly")
    counts = _counts()
    assert (counts["grid-hourly_served"], counts["grid-hourly_held"]) == (2, 0)
    assert not GridHourly.objects.exists()
    assert (counts["grid_hours_rows"], counts["grid_hours_shortfall"]) == (0, 2)
    assert "(stored here; nothing was written)" in output


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_no_complete_run_tallies_no_coverage(monkeypatch: pytest.MonkeyPatch) -> None:
    """With no complete run there is nothing to cover: zeros, said so."""
    empty: dict[tuple[str, str | None], dict] = {
        (f"/api/data/v2/{feed}/", None): {"results": [], "next_cursor": None}
        for feed in FEEDS
    }
    _replay(monkeypatch, _ReplaySession(empty))
    output = _run("--commit")
    counts = _counts()
    assert (counts["grid_hours_rows"], counts["grid_hours_shortfall"]) == (0, 0)
    assert counts["grid-hourly_created"] == 0
    assert "grid hours: no complete run to cover" in output


class _HoursBreakOnSecondPage(_ReplaySession):
    """A replay whose grid-hourly feed fails on its second page."""

    def get(self, url: str, *, params: dict, **kwargs: Any) -> Any:
        """Answer 500 for the hours' second page, the capture for the rest."""
        if urlsplit(url).path == "/api/data/v2/grid-hourly/" and params.get("cursor"):
            return type("R", (), {"status_code": 500, "text": "boom", "json": None})()
        return super().get(url, params=params, **kwargs)


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_hours_failing_partway_keep_the_first_page_and_cost_only_themselves(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The first page's rows stay written; the feeds after it are still pulled."""
    today = timezone.localdate()
    _hours_grid([today] * 4, today, lead_1=4)
    FrontRunFactory.create(forecast_on=today, fronts_found=0)
    capture = _grid_capture(pages=2)
    capture[("/api/data/v2/front-runs/", None)] = {
        "results": [
            {
                "forecast_on": today.isoformat(),
                "updated_at": timezone.now().isoformat(),
                "fields": {"fronts_found": 0},
            }
        ],
        "next_cursor": None,
    }
    GridHourly.objects.all().delete()
    _replay(monkeypatch, _HoursBreakOnSecondPage(capture))
    with pytest.raises(CommandError, match=r"could not read grid-hourly \(.*500"):
        _run("--commit")
    counts = _counts()
    assert counts["grid-hourly_created"] == 2
    assert GridHourly.objects.count() == 2
    assert counts["feeds_unread"] == 1
    assert counts["front-runs_unchanged"] == 1  # pulled after the hours
    assert (counts["grid_hours_rows"], counts["grid_hours_shortfall"]) == (2, 2)


def test_grid_hours_are_described_and_keyed() -> None:
    """A point's hours are named by its coordinates and its run."""
    item = {"grid_point": [46.5, 8.0], "forecast_on": "2026-12-18"}
    assert describe_item("grid-hourly")(item) == "46.5, 8.0 · run 2026-12-18"
    assert item_key(item) == ([46.5, 8.0], "2026-12-18", None)


class _FeedsAsked(_ReplaySession):
    """Answers from a capture and remembers every feed asked for (SNOW-1703)."""

    def __init__(self, capture: dict[tuple[str, str | None], dict]) -> None:
        """Hold the captured pages and an empty list of paths asked."""
        super().__init__(capture)
        self.asked: list[str] = []

    def get(self, url: str, *, params: dict, **kwargs: Any) -> Any:
        """Note the path, then serve the capture."""
        self.asked.append(urlsplit(url).path)
        return super().get(url, params=params, **kwargs)


def test_parse_feeds() -> None:
    """SNOW-1703: names come back in pull order; none means every feed."""
    assert parse_feeds(None) == ALL_FEEDS
    assert set(ALL_FEEDS) == set(FEEDS)
    assert parse_feeds(" fronts,grid-hourly ") == ("grid-hourly", "fronts")
    with pytest.raises(CommandError, match=r"Unknown feed\(s\): nope\. Choose from"):
        parse_feeds("grid-hourly,nope")
    with pytest.raises(CommandError, match="none given"):
        parse_feeds(",")


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_feeds_pulls_only_the_named_feeds(
    service_client: Application, estate: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """SNOW-1703: only grid-hourly is asked for; every other key tallies zero."""
    session = _FeedsAsked(_capture())
    GridHourly.objects.all().delete()
    _replay(monkeypatch, session)
    output = _run("--feeds", "grid-hourly", "--commit")
    assert set(session.asked) == {"/api/data/v2/grid-hourly/"}
    assert GridHourly.objects.count() == 1
    counts = _counts()
    assert counts["grid-hourly_created"] == 1
    assert counts["locations_unchanged"] == 0
    assert counts["fronts_deleted"] == 0
    assert "feeds: grid-hourly" in output
    assert "grid hours:" in output


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_front_runs_alone_deletes_no_front(
    service_client: Application, estate: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """SNOW-1703: the markers without the fronts must not reconcile them away."""
    _replay(monkeypatch, _ReplaySession(_capture()))
    output = _run("--feeds", "front-runs", "--commit")
    assert Front.objects.count() == 1
    assert _counts()["fronts_deleted"] == 0
    assert "grid hours:" not in output


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_a_read_only_run_prints_counts_from_one_page_per_feed(
    service_client: Application, estate: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """SNOW-1706: a preview asks one one-row page per feed and walks nothing."""
    capture = _capture()
    GridHourly.objects.all().delete()
    session = _Counting(capture)
    _replay(monkeypatch, session)

    def _no_index() -> None:
        """A preview must not load the estate (Codex, PR 2015)."""
        raise AssertionError("ReferenceIndex.load on a preview")

    monkeypatch.setattr(
        "apps.data_feed.management.commands.pull_reference_data.ReferenceIndex.load",
        _no_index,
    )
    output = _run("--feeds", "grid-hourly,fronts")
    assert session.requests == {
        "/api/data/v2/grid-hourly/": 1,
        "/api/data/v2/fronts/": 1,
    }
    assert all(seen.get("limit") == "1" for seen in session.params)
    assert "remaining" not in output
    assert "Summary" not in output
    rows = {line.split()[0]: line.split()[1:] for line in output.splitlines()}
    assert rows["feed"] == ["production", "here", "difference"]
    assert rows["grid-hourly"] == ["1", "0", "+1"]
    assert rows["fronts"] == ["1", "1", "+0"]
    assert "locations" not in rows
    assert not GridHourly.objects.exists()


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_a_commit_run_prints_its_rows_and_the_summary(
    service_client: Application, estate: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """SNOW-1703: the countdown stays on a commit run, with the same table."""
    _replay(monkeypatch, _ReplaySession(_capture()))
    output = _run("--feeds", "grid-hourly", "--commit")
    assert "1 grid-hourly item(s) remaining" in output
    assert "Summary\n" in output


@pytest.mark.django_db
@override_settings(**FEED_SETTINGS)
def test_tendencies_are_counted_then_copied_once(
    service_client: Application, estate: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """SNOW-999: preview writes nothing; commit creates; a re-pull is unchanged."""
    capture = _capture()
    served = SourceTendency.objects.get(bulletin_id="t-1")
    SourceTendency.objects.all().delete()
    _replay(monkeypatch, _ReplaySession(capture))

    _run("--feeds", "tendencies")
    counts = _counts()
    assert (counts["tendencies_served"], counts["tendencies_held"]) == (1, 0)
    assert not SourceTendency.objects.exists()

    _run("--feeds", "tendencies", "--commit")
    counts = _counts()
    assert counts["tendencies_created"] == 1
    # Every outcome is tallied, zeros included.
    assert counts["tendencies_updated"] == counts["tendencies_unchanged"] == 0
    assert counts["tendencies_failed"] == 0
    row = SourceTendency.objects.get(bulletin_id="t-1")
    assert row.caaml == {}
    assert (row.content_hash, row.target_date) == (
        served.content_hash,
        served.target_date,
    )
    assert (row.rating, row.subdivision, row.hazard_text) == (
        served.rating,
        served.subdivision,
        served.hazard_text,
    )
    assert row.region_codes == served.region_codes
    assert row.issued_at == served.issued_at

    _run("--feeds", "tendencies", "--commit")
    assert _counts()["tendencies_unchanged"] == 1
    assert _written(_counts()) == 0

    # Not "0" * 64: the factory's first hash is exactly that, so the stale
    # hash must differ from whatever the served row carries.
    stale = "f" * 64 if served.content_hash != "f" * 64 else "e" * 64
    SourceTendency.objects.filter(pk=row.pk).update(content_hash=stale)
    _run("--feeds", "tendencies", "--commit")
    assert _counts()["tendencies_updated"] == 1
    row.refresh_from_db()
    assert row.content_hash == served.content_hash


def test_a_tendency_is_described_and_keyed() -> None:
    """SNOW-999: its bulletin id and the day it forecasts."""
    item = {"bulletin_id": "t-1", "target_date": "2026-12-25"}
    assert describe_item("tendencies")(item) == "t-1 2026-12-25"
    assert item_key(item) == "t-1"
