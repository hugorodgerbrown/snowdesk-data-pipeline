"""
tests/map/services/test_feed_bodies.py — the map's stored feeds (SNOW-1787).

``stored_body`` serves a row without its builder, builds and keeps a missing
one, and compares an unchecked one itself. ``warm`` stores every day of the
map's date track, rebuilds what a write changed (a changed or deleted
rating, a renamed resort, a moved point, a newer version), leaves settled
days alone unless asked, and keeps going past a feed that fails.
"""

from __future__ import annotations

import datetime
import json
import threading
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from typing import Any
from unittest import mock

import pytest
from django.db import DatabaseError
from django.test import override_settings
from django.utils import timezone

from apps.bulletins.models import Bulletin, RegionDayRating
from apps.ingest.public import SourceWeather
from apps.locations.models import Location
from apps.map.api import GROUPINGS_FEED, RATINGS_FEED, SUBDIVISIONS_FEED, WEATHER_FEED
from apps.map.models import FeedBody
from apps.map.problem_terrain import PROBLEM_TERRAIN_FEED
from apps.map.services import feed_bodies
from apps.map.services.feed_bodies import (
    BUILT,
    CHECK_AFTER,
    DELETED,
    FAILED,
    SETTLED,
    TO_BUILD,
    TO_DELETE,
    UNCHANGED,
    MapFeed,
    required_day,
    stored_body,
    track_days,
    warm,
)
from apps.regions.models import MicroRegion, Resort
from apps.weather.models import Weather
from apps.weather.services.station_tasks import fetch_station_task
from tests.factories import (
    BulletinFactory,
    FeedBodyFactory,
    MajorRegionFactory,
    MicroRegionFactory,
    RegionDayRatingFactory,
    ResortFactory,
    ResortLocationFactory,
    SourceLocationFactory,
    SubRegionFactory,
    WeatherFactory,
)

pytestmark = pytest.mark.django_db

_SETTLED_BEFORE = "apps.map.services.feed_bodies.earliest_mutable_date"


def _rating(day: datetime.date, **fields: Any) -> RegionDayRating:
    """Rate a new Swiss region for a day, by a bulletin stored an hour ago."""
    major = MajorRegionFactory.create(country="CH")
    region = MicroRegionFactory.create(subregion=SubRegionFactory.create(major=major))
    rating = RegionDayRatingFactory.create(
        region=region, date=day, source_bulletin=BulletinFactory.create(), **fields
    )
    _quiet()
    return rating


def _quiet() -> None:
    """Date every bulletin's last write before the quiet period."""
    Bulletin.objects.update(updated_at=timezone.now() - datetime.timedelta(hours=1))


def _states(*feeds: MapFeed, commit: bool = True, **options: Any) -> dict[str, str]:
    """Warm the feeds and return each variant's state by its label."""
    return {label: state for _, label, state in warm(feeds, commit=commit, **options)}


def _long_ago() -> None:
    """Date every rating's last write before the margin a warm allows."""
    RegionDayRating.objects.update(
        updated_at=timezone.now() - datetime.timedelta(hours=1)
    )


def _other(rating: RegionDayRating) -> MicroRegion:
    """Return a new region beside a rating's own."""
    return MicroRegionFactory.create(subregion=rating.region.subregion)


def _payload(feed: MapFeed, day: datetime.date | None, country: str = "") -> Any:
    """Return a variant's stored answer."""
    row = FeedBody.objects.for_variant(feed.name, day, country).get()
    return json.loads(row.json_body().plain())


def _unchecked(feed: MapFeed) -> None:
    """Date a feed's last comparison past the time a view trusts it."""
    FeedBody.objects.filter(feed=feed.name).update(
        checked_at=timezone.now() - CHECK_AFTER
    )


class TestStoredBody:
    """What a view sends, and when it builds."""

    def test_a_missing_row_is_built_and_kept(self) -> None:
        """The first request stores what the builder gives."""
        today = timezone.localdate()
        _rating(today)
        built, _ = RATINGS_FEED.build(today, "CH")

        row = stored_body(RATINGS_FEED, today, "CH")

        assert json.loads(row.json_body().plain()) == json.loads(json.dumps(built))
        assert _payload(RATINGS_FEED, today, "CH")

    def test_a_request_that_waited_uses_what_the_other_built(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Requests arriving together build one answer, not one each (SNOW-1790)."""
        today = timezone.localdate()
        _rating(today)
        builds: list[datetime.date | None] = []

        def build(day: datetime.date | None, country: str) -> Any:
            """Count the builds."""
            builds.append(day)
            return RATINGS_FEED.build(day, country)

        feed = replace(RATINGS_FEED, build=build)
        other = mock.Mock()

        def acquire(blocking: bool = True) -> bool:
            """Be held at first; by the time it is free the row is stored."""
            if blocking:
                monkeypatch.setattr(feed_bodies, "_BUILD_LOCK", threading.Lock())
                stored_body(feed, today, "CH")
                monkeypatch.setattr(feed_bodies, "_BUILD_LOCK", other)
            return blocking

        other.acquire.side_effect = acquire
        monkeypatch.setattr(feed_bodies, "_BUILD_LOCK", other)
        row = stored_body(feed, today, "CH")

        assert row.pk is not None
        assert builds == [today]
        other.release.assert_called_once_with()

    def test_waiting_does_not_lose_that_a_row_is_stale(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The view has dropped its stale key by then, so nobody else would know."""
        today = timezone.localdate()
        _rating(today)
        before = stored_body(RATINGS_FEED, today, "CH")
        busy = mock.Mock()
        busy.acquire.side_effect = lambda blocking=True: blocking
        monkeypatch.setattr(feed_bodies, "_BUILD_LOCK", busy)

        after = stored_body(RATINGS_FEED, today, "CH", stale=True)

        assert after.built_at > before.built_at

    def test_an_empty_answer_nobody_stored_is_not_kept(self) -> None:
        """A typed date with no data adds no row."""
        row = stored_body(RATINGS_FEED, datetime.date(1999, 1, 1), "CH")
        assert row.json_body().plain() == b"{}"
        assert not FeedBody.objects.exists()

    def test_a_recent_row_is_served_without_its_sources(self) -> None:
        """Neither the builder nor the source tables are read."""
        today = timezone.localdate()
        _rating(today)
        first = stored_body(RATINGS_FEED, today, "CH")
        broken = replace(RATINGS_FEED, build=mock.Mock(), fingerprint=mock.Mock())

        assert stored_body(broken, today, "CH") == first
        broken.build.assert_not_called()  # type: ignore[attr-defined]
        broken.fingerprint.assert_not_called()  # type: ignore[attr-defined]

    def test_an_unchecked_row_is_compared_then_served(self) -> None:
        """Unchanged, it is only marked checked; changed, it is built again."""
        today = timezone.localdate()
        rating = _rating(today, max_rating=RegionDayRating.Rating.LOW)
        first = stored_body(RATINGS_FEED, today, "CH")
        _unchecked(RATINGS_FEED)

        assert stored_body(RATINGS_FEED, today, "CH").built_at == first.built_at
        first.refresh_from_db()
        assert timezone.now() - first.checked_at < CHECK_AFTER

        rating.max_rating = RegionDayRating.Rating.HIGH
        rating.save()
        # Checked a moment ago: the scheduled job finds the change, not a view.
        assert stored_body(RATINGS_FEED, today, "CH").built_at == first.built_at
        _unchecked(RATINGS_FEED)
        assert stored_body(RATINGS_FEED, today, "CH").built_at > first.built_at

    def test_a_settled_row_is_never_compared(self) -> None:
        """However long ago it was checked."""
        today = timezone.localdate()
        _rating(today)
        first = stored_body(RATINGS_FEED, today, "CH")
        _unchecked(RATINGS_FEED)
        FeedBody.objects.update(settled=True)
        RegionDayRating.objects.all().delete()

        assert stored_body(RATINGS_FEED, today, "CH").etag == first.etag

    def test_a_newer_version_rebuilds_a_settled_row(self) -> None:
        """A deploy that changes the shape must not serve the old one."""
        today = timezone.localdate()
        _rating(today)
        stored_body(RATINGS_FEED, today, "CH")
        FeedBody.objects.update(settled=True)
        newer = replace(
            RATINGS_FEED, version=99, build=lambda day, country: ({"new": 1}, None)
        )

        assert stored_body(newer, today, "CH").json_body().plain() == b'{"new":1}'

    @pytest.mark.parametrize("broken", ["build", "fingerprint"])
    def test_a_row_that_cannot_be_rebuilt_is_served_as_it_was(
        self, broken: str
    ) -> None:
        """An older answer, never a 500."""
        today = timezone.localdate()
        _rating(today)
        first = stored_body(RATINGS_FEED, today, "CH")
        feed = replace(RATINGS_FEED, **{broken: mock.Mock(side_effect=ValueError)})
        _unchecked(RATINGS_FEED)
        RegionDayRating.objects.all().delete()
        assert stored_body(feed, today, "CH").etag == first.etag

    def test_an_answer_that_cannot_be_stored_is_still_sent(self) -> None:
        """Nobody waits on the table."""
        today = timezone.localdate()
        _rating(today)
        with mock.patch.object(
            FeedBody.objects, "update_or_create", side_effect=DatabaseError
        ):
            row = stored_body(RATINGS_FEED, today, "CH")
        assert not FeedBody.objects.exists()
        assert row.json_body().plain() != b"{}"

    def test_compare_checks_a_recent_row(self) -> None:
        """For an answer browsers may keep for days."""
        today = timezone.localdate()
        rating = _rating(today, max_rating=RegionDayRating.Rating.LOW)
        first = stored_body(RATINGS_FEED, today, "CH")
        rating.max_rating = RegionDayRating.Rating.HIGH
        rating.save()
        assert stored_body(RATINGS_FEED, today, "CH").etag == first.etag
        assert stored_body(RATINGS_FEED, today, "CH", compare=True).etag != first.etag

    def test_an_emptied_row_is_rebuilt_in_place(self) -> None:
        """A stored answer that becomes empty is replaced, not left."""
        today = timezone.localdate()
        _rating(today)
        stored_body(RATINGS_FEED, today, "CH")
        RegionDayRating.objects.all().delete()
        _unchecked(RATINGS_FEED)

        stored_body(RATINGS_FEED, today, "CH")
        assert _payload(RATINGS_FEED, today, "CH") == {}


class TestWarm:
    """What the scheduled job builds, and what it leaves."""

    def test_every_day_of_the_track_is_stored(self) -> None:
        """First rated day to today, the unrated days between included."""
        today = timezone.localdate()
        _rating(today - datetime.timedelta(days=3))

        states = _states(RATINGS_FEED, SUBDIVISIONS_FEED, GROUPINGS_FEED)

        assert set(states.values()) == {BUILT}
        days = {today - datetime.timedelta(days=n) for n in range(4)}
        for feed in (RATINGS_FEED, SUBDIVISIONS_FEED, GROUPINGS_FEED):
            stored = FeedBody.objects.filter(feed=feed.name, day__isnull=False)
            assert set(stored.values_list("day", flat=True)) == days
        season = FeedBody.objects.filter(feed=RATINGS_FEED.name, day=None)
        assert set(season.values_list("country", flat=True)) == {"CH", "AT", "IT", "FR"}

    def test_a_second_run_builds_nothing(self) -> None:
        """Unchanged tables leave every body where it was."""
        _rating(timezone.localdate())
        _states(RATINGS_FEED)
        before = list(FeedBody.objects.values_list("pk", "built_at"))

        assert set(_states(RATINGS_FEED).values()) == {UNCHANGED}
        assert list(FeedBody.objects.values_list("pk", "built_at")) == before

    def test_a_read_only_run_writes_nothing(self) -> None:
        """Without commit, each variant is only predicted."""
        _rating(timezone.localdate())
        assert set(_states(RATINGS_FEED, commit=False).values()) == {TO_BUILD}
        assert not FeedBody.objects.exists()

    def test_a_changed_then_a_deleted_rating_is_picked_up(self) -> None:
        """The deleted row moves no updated_at; the count catches it."""
        today = timezone.localdate()
        kept, gone = _rating(today), _rating(today)
        _states(RATINGS_FEED)
        label = f"RATINGS {today} CH"

        kept.max_rating = RegionDayRating.Rating.HIGH
        kept.save()
        assert _states(RATINGS_FEED)[label] == BUILT
        region_id = gone.region.region_id
        assert region_id in _payload(RATINGS_FEED, today, "CH")[today.isoformat()]
        RegionDayRating.objects.filter(pk=gone.pk).delete()
        assert _states(RATINGS_FEED)[label] == BUILT
        assert region_id not in _payload(RATINGS_FEED, today, "CH")[today.isoformat()]

    def test_a_settled_day_is_left_alone_unless_asked(self) -> None:
        """Past days settle; --from compares them again."""
        today = timezone.localdate()
        past = today - datetime.timedelta(days=5)
        rating = _rating(past)
        label = f"RATINGS {past} CH"
        with mock.patch(_SETTLED_BEFORE, return_value=today):
            assert _states(RATINGS_FEED)[label] == BUILT
            _long_ago()
            # A write that moves no updated_at: only --from finds it.
            RegionDayRating.objects.update(max_rating=RegionDayRating.Rating.HIGH)
            RegionDayRatingFactory.create(date=past, region=_other(rating))
            _long_ago()
            assert _states(RATINGS_FEED)[label] == SETTLED
            later = past + datetime.timedelta(days=1)
            assert _states(RATINGS_FEED, recheck_from=later)[label] == SETTLED
            assert _states(RATINGS_FEED, recheck_from=past)[label] == BUILT
            # And it is settled again afterwards.
            assert _states(RATINGS_FEED)[label] == SETTLED

    def test_a_settled_day_whose_ratings_are_written_is_rebuilt(self) -> None:
        """A backfill or a render-model rebuild heals without an operator."""
        today = timezone.localdate()
        past = today - datetime.timedelta(days=5)
        rating = _rating(past)
        label = f"RATINGS {past} CH"
        with mock.patch(_SETTLED_BEFORE, return_value=today):
            _states(RATINGS_FEED)
            _long_ago()
            assert _states(RATINGS_FEED)[label] == SETTLED
            rating.max_rating = RegionDayRating.Rating.HIGH
            rating.save()
            assert _states(RATINGS_FEED)[label] == BUILT
            assert FeedBody.objects.filter(day=past, settled=True).exists()

    def test_a_new_release_rebuilds_a_settled_day(self) -> None:
        """The terrain tiles are switched on after the past days settled."""
        today = timezone.localdate()
        past = today - datetime.timedelta(days=5)
        _rating(past)
        label = f"PROBLEM_TERRAIN {past} all"
        with mock.patch(_SETTLED_BEFORE, return_value=today):
            _states(PROBLEM_TERRAIN_FEED)
            _long_ago()
            assert _states(PROBLEM_TERRAIN_FEED)[label] == SETTLED
            with override_settings(TERRAIN_CLASS_TILE_URL="https://tiles.example/x"):
                assert _states(PROBLEM_TERRAIN_FEED)[label] == BUILT

    def test_a_row_replaced_during_the_run_is_not_settled(self) -> None:
        """Only the answer that was compared may settle."""
        today = timezone.localdate()
        past = today - datetime.timedelta(days=5)
        _rating(past)
        with mock.patch(_SETTLED_BEFORE, return_value=today):
            run = warm([RATINGS_FEED], commit=True)
            for _, label, _ in run:
                if label == f"RATINGS {past} CH":
                    FeedBody.objects.filter(day=past).update(source_version="v1:x")
        assert not FeedBody.objects.get(day=past).settled

    def test_no_day_settles_during_an_ingest(self) -> None:
        """A fetch part-way through its days must not freeze one of them."""
        past = timezone.localdate() - datetime.timedelta(days=5)
        _rating(past)
        BulletinFactory.create()
        with mock.patch(_SETTLED_BEFORE, return_value=timezone.localdate()):
            _states(RATINGS_FEED)
        assert not FeedBody.objects.filter(settled=True).exists()

    def test_a_failing_feed_stops_no_other(self) -> None:
        """Each variant of the broken feed fails; the next feed is built."""
        today = timezone.localdate()
        _rating(today)
        broken = replace(RATINGS_FEED, build=mock.Mock(side_effect=ValueError("no")))

        states = _states(broken, GROUPINGS_FEED)

        assert Counter(states.values()) == {FAILED: 5, BUILT: 1}
        assert states[f"GROUPINGS {today} all"] == BUILT

    def test_a_variant_a_visitor_asked_for_is_kept_up_to_date(self) -> None:
        """An Austrian day is not warmed unasked, but follows once stored."""
        today = timezone.localdate()
        FeedBodyFactory.create(day=today, country="AT")
        assert _states(RATINGS_FEED)[f"RATINGS {today} AT"] == BUILT


class TestWeather:
    """The weather feed: today and tomorrow, and who it names."""

    @pytest.fixture
    def resort(self) -> Resort:
        """A resort with a point that has weather today."""
        resort = ResortFactory.create(name="Verbier")
        link = ResortLocationFactory.create(resort=resort)
        WeatherFactory.create(location=link.location, observed_on=timezone.localdate())
        return resort

    def test_today_and_tomorrow_are_stored_and_past_days_dropped(self) -> None:
        """The map asks for no other day, and a past one is never read again."""
        today = timezone.localdate()
        yesterday = today - datetime.timedelta(days=1)
        FeedBodyFactory.create(feed=WEATHER_FEED.name, day=yesterday, country="")
        assert _states(WEATHER_FEED) == {
            f"WEATHER {yesterday} all": DELETED,
            f"WEATHER {today} all": BUILT,
            f"WEATHER {today + datetime.timedelta(days=1)} all": BUILT,
        }
        assert not FeedBody.objects.filter(day=yesterday).exists()

    @pytest.mark.parametrize(
        "change",
        [
            lambda: Resort.objects.get().save(),
            lambda: Location.objects.filter(resort_locations__isnull=False)[0].save(),
            lambda: Weather.objects.get().delete(),
        ],
        ids=["resort renamed", "point moved", "weather deleted"],
    )
    def test_a_write_to_a_source_rebuilds_it(
        self, resort: Resort, change: Callable[[], Any]
    ) -> None:
        """Every table the builder reads is in the fingerprint."""
        label = f"WEATHER {timezone.localdate()} all"
        _states(WEATHER_FEED)
        assert _states(WEATHER_FEED)[label] == UNCHANGED
        change()
        assert _states(WEATHER_FEED)[label] == BUILT

    def test_read_only_deletes_no_past_day(self) -> None:
        """It says what it would delete."""
        yesterday = timezone.localdate() - datetime.timedelta(days=1)
        FeedBodyFactory.create(feed=WEATHER_FEED.name, day=yesterday, country="")
        states = _states(WEATHER_FEED, commit=False)
        assert states[f"WEATHER {yesterday} all"] == TO_DELETE
        assert FeedBody.objects.filter(day=yesterday).exists()

    def test_an_hour_old_row_is_rebuilt_whatever_its_version(
        self, resort: Resort
    ) -> None:
        """The bound on a write that moves no updated_at."""
        _states(WEATHER_FEED)
        FeedBody.objects.update(built_at=timezone.now() - datetime.timedelta(hours=1))
        assert set(_states(WEATHER_FEED).values()) == {BUILT}

    def test_a_station_finished_after_the_warm_is_in_the_next_one(self) -> None:
        """fetch_weather only enqueues: its stations finish later, in any order."""
        today = timezone.localdate()
        station = SourceLocationFactory.create(fetched=True)
        link = ResortLocationFactory.create(location__source_uuid=station.uuid)
        _states(WEATHER_FEED)
        [feature] = _payload(WEATHER_FEED, today)["features"]
        assert feature["properties"]["days"] == {}

        response = mock.Mock()
        response.json.return_value = {
            "daily": {
                "time": [today.isoformat()],
                "weather_code": [3],
                "sunrise": [f"{today}T06:30+02:00"],
                "sunset": [f"{today}T18:45+02:00"],
                "temperature_2m_max": [4.5],
                "temperature_2m_min": [-2.0],
            }
        }
        with mock.patch("requests.get", return_value=response):
            fetch_station_task.call(station.pk)
        assert SourceWeather.objects.exists()
        assert Weather.objects.filter(location=link.location).exists()

        assert _states(WEATHER_FEED)[f"WEATHER {today} all"] == BUILT
        [feature] = _payload(WEATHER_FEED, today)["features"]
        assert today.isoformat() in feature["properties"]["days"]


def test_the_track_is_today_alone_when_nothing_is_rated() -> None:
    """An empty database still has a day to store."""
    today = timezone.localdate()
    assert track_days(today) == [today]


def test_a_day_feed_refuses_the_season() -> None:
    """Three of the feeds answer one day at a time."""
    with pytest.raises(ValueError, match="whole season"):
        required_day(None)
