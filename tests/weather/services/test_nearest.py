"""
tests/weather/services/test_nearest.py — the curated forecast a place borrows.

Covers ``apps.weather.services.nearest`` (Hugo, 2026-10-28: only Snowdesk
decides where a forecast is fetched) and the one sentence every borrowing
surface prints about it, ``includes/_forecast_source.html``.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable
from typing import Any

import pytest
from django.template.loader import render_to_string

from apps.weather.models import Weather
from apps.weather.services.nearest import (
    ForecastCandidate,
    forecast_candidates,
    forecast_label,
    nearest_candidate,
    nearest_forecast,
    nearest_forecasts,
    preferred_candidate,
)
from tests.factories import (
    FavouriteFactory,
    LocationFactory,
    MicroRegionFactory,
    ResortFactory,
    ResortLocationFactory,
    WeatherFactory,
)

DAY = datetime.date(2026, 10, 28)


@pytest.mark.django_db
class TestNearestForecast:
    """``nearest_forecast`` — the closest public point with a row for the day."""

    def test_the_closest_point_wins_at_any_distance(self) -> None:
        """No cap: a point 100 km away is still the answer when it is nearest."""
        far = LocationFactory.create(name="Far", latitude=46.9, longitude=7.4)
        ResortLocationFactory.create(location=far)
        WeatherFactory.create(location=far, observed_on=DAY)

        nearest = nearest_forecast(46.0, 7.4, DAY)

        assert nearest is not None
        assert nearest.location == far
        assert nearest.distance_km == pytest.approx(100.1, abs=0.1)
        assert str(nearest) == "Far (100.1 km)"

    def test_only_rows_for_the_day_count(self) -> None:
        """A closer point with no row that day loses to a farther one with one."""
        near = LocationFactory.create(latitude=46.01, longitude=7.4)
        ResortLocationFactory.create(location=near)
        WeatherFactory.create(location=near, observed_on=DAY - datetime.timedelta(1))
        centroid = LocationFactory.create(name="", latitude=46.2, longitude=7.4)
        MicroRegionFactory.create(name="Val de Bagnes", centroid_location=centroid)
        WeatherFactory.create(location=centroid, observed_on=DAY)

        nearest = nearest_forecast(46.0, 7.4, DAY)

        assert nearest is not None
        assert nearest.location == centroid
        assert nearest.label == "Val de Bagnes"

    def test_a_private_pin_is_never_borrowed(self) -> None:
        """A favourite's own row would name somebody's private place."""
        favourite = FavouriteFactory.create(
            location=LocationFactory.create(latitude=46.0, longitude=7.4)
        )
        WeatherFactory.create(location=favourite.location, observed_on=DAY)

        assert nearest_forecast(46.0, 7.4, DAY) is None

    def test_a_listed_place_is_never_a_candidate(self) -> None:
        """SNOW-1608: a place borrows, so it lends nothing, even with a row."""
        place = LocationFactory.create(place=True, latitude=46.0, longitude=7.4)
        WeatherFactory.create(location=place, observed_on=DAY)

        assert forecast_candidates(DAY) == []
        assert nearest_forecast(46.0, 7.4, DAY) is None

    def test_the_same_place_is_flagged(self) -> None:
        """A saved resort's own pin is, near enough, the forecast point."""
        point = LocationFactory.create(latitude=46.0, longitude=7.4, elevation_m=1499.6)
        ResortLocationFactory.create(location=point)
        WeatherFactory.create(location=point, observed_on=DAY)

        nearest = nearest_forecast(46.0, 7.4, DAY)

        assert nearest is not None
        assert nearest.is_same_place
        assert nearest.elevation_m == 1500


@pytest.mark.django_db
class TestForecastCandidateHelpers:
    """The scan and the choice ``nearest_forecast`` composes (SNOW-965)."""

    def test_the_helpers_agree_with_nearest_forecast(self) -> None:
        """One scan, then a pick per place, answers as the composition does."""
        near = LocationFactory.create(latitude=46.1, longitude=7.4)
        ResortLocationFactory.create(location=near)
        WeatherFactory.create(location=near, observed_on=DAY)
        far = LocationFactory.create(latitude=46.9, longitude=7.4)
        ResortLocationFactory.create(location=far)
        WeatherFactory.create(location=far, observed_on=DAY)

        candidates = forecast_candidates(DAY)
        for latitude in (46.0, 46.6, 47.0):
            picked = nearest_candidate(latitude, 7.4, candidates)
            composed = nearest_forecast(latitude, 7.4, DAY)
            assert picked is not None
            assert composed is not None
            assert picked[0].short_id == composed.location.short_id
            assert picked[1] == pytest.approx(composed.distance_km)

    def test_candidates_are_one_query(
        self, django_assert_num_queries: Callable[..., Any]
    ) -> None:
        """The scan reads bare coordinates in a single query."""
        for latitude in (46.0, 46.5):
            point = LocationFactory.create(latitude=latitude, longitude=7.4)
            ResortLocationFactory.create(location=point)
            WeatherFactory.create(location=point, observed_on=DAY)

        with django_assert_num_queries(1):
            candidates = forecast_candidates(DAY)

        assert {c.short_id for c in candidates} == {
            row.location.short_id for row in Weather.objects.all()
        }

    def test_no_candidates_picks_nothing(self) -> None:
        """An empty day borrows nothing."""
        assert forecast_candidates(DAY) == []
        assert nearest_candidate(46.0, 7.4, []) is None


@pytest.mark.django_db
class TestNearestForecasts:
    """``nearest_forecasts`` — many places, a fixed number of queries (SNOW-1359)."""

    @staticmethod
    def _points() -> list[Any]:
        """One public point per label precedence, each with a row for DAY."""
        named = LocationFactory.create(name="Mont Fort", latitude=46.0, longitude=7.0)
        ResortLocationFactory.create(location=named)
        pinned = LocationFactory.create(name="", latitude=46.0, longitude=8.0)
        ResortFactory.create(name="Verbier", location=pinned)
        linked = LocationFactory.create(name="", latitude=46.0, longitude=9.0)
        ResortLocationFactory.create(
            location=linked, resort=ResortFactory.create(name="Nendaz")
        )
        centroid = LocationFactory.create(name="", latitude=46.0, longitude=10.0)
        MicroRegionFactory.create(name="Val de Bagnes", centroid_location=centroid)
        points = [named, pinned, linked, centroid]
        for point in points:
            WeatherFactory.create(location=point, observed_on=DAY)
        return points

    def test_each_place_borrows_as_nearest_forecast_does(self) -> None:
        """Same point, same distance and the label ``forecast_label`` gives."""
        points = self._points()
        places = {i: (46.01, p.longitude) for i, p in enumerate(points)}

        borrowed = nearest_forecasts(places, DAY)

        for key, (lat, lon) in places.items():
            one = nearest_forecast(lat, lon, DAY)
            assert one is not None
            assert borrowed[key].location == one.location
            assert borrowed[key].distance_km == pytest.approx(one.distance_km)
            assert borrowed[key].label == forecast_label(one.location)
        assert [borrowed[i].label for i in range(4)] == [
            "Mont Fort",
            "Verbier",
            "Nendaz",
            "Val de Bagnes",
        ]

    @pytest.mark.parametrize("n", [1, 4])
    def test_a_fixed_number_of_queries(
        self, n: int, django_assert_num_queries: Callable[..., Any]
    ) -> None:
        """The scan, the rows, and one query per prefetched relation."""
        points = self._points()
        places = {i: (46.01, points[i].longitude) for i in range(n)}

        with django_assert_num_queries(6):
            borrowed = nearest_forecasts(places, DAY)
            labels = [b.label for b in borrowed.values()]

        assert len(labels) == n

    def test_nothing_to_borrow(
        self, django_assert_num_queries: Callable[..., Any]
    ) -> None:
        """No places queries nothing; a day with no rows borrows nothing."""
        with django_assert_num_queries(0):
            assert nearest_forecasts({}, DAY) == {}
        assert nearest_forecasts({"a": (46.0, 7.0)}, DAY) == {}


def _candidate(pk: int, lat: float, elevation_m: float | None) -> ForecastCandidate:
    """Return a bare candidate on the 7.4° meridian."""
    return ForecastCandidate(
        pk=pk, short_id=f"p{pk}", lat=lat, lon=7.4, elevation_m=elevation_m
    )


_BAND = (2000.0, 3000.0)


class TestPreferredCandidate:
    """``preferred_candidate`` — a point at tour height near a start (SNOW-1793)."""

    @pytest.mark.parametrize(
        ("elevation", "in_band"),
        [
            pytest.param(1999.0, False, id="just-below"),
            pytest.param(2000.0, True, id="floor"),
            pytest.param(3000.0, True, id="ceiling"),
            pytest.param(3001.0, False, id="just-above"),
            pytest.param(None, False, id="unknown"),
        ],
    )
    def test_the_band_includes_its_ends_and_never_an_unknown_height(
        self, elevation: float | None, in_band: bool
    ) -> None:
        """A point 5 km off beats the one at the start only when it is in band."""
        village = _candidate(1, 46.0, 1500.0)
        peak = _candidate(2, 46.045, elevation)

        best = preferred_candidate(46.0, 7.4, [village, peak], _BAND, 10.0)

        assert best is not None
        assert best[0] == (peak if in_band else village)

    def test_the_nearest_in_band_point_wins(self) -> None:
        """Of two points in band, the nearer."""
        near = _candidate(1, 46.02, 2500.0)
        far = _candidate(2, 46.05, 2500.0)

        best = preferred_candidate(46.0, 7.4, [far, near], _BAND, 10.0)

        assert best is not None
        assert best[0] == near

    def test_beyond_the_radius_the_nearest_point_wins(self) -> None:
        """An in-band point 11 km away loses to the nearer valley point."""
        village = _candidate(1, 46.0, 1500.0)
        peak = _candidate(2, 46.1, 2500.0)

        best = preferred_candidate(46.0, 7.4, [village, peak], _BAND, 10.0)

        assert best is not None
        assert best[0] == village

    def test_no_candidates_picks_nothing(self) -> None:
        """An empty day borrows nothing."""
        assert preferred_candidate(46.0, 7.4, [], _BAND, 10.0) is None


@pytest.mark.django_db
class TestNearestForecastsInABand:
    """``nearest_forecasts`` with a preferred band (SNOW-1793)."""

    @staticmethod
    def _village_and_peak() -> tuple[Any, Any]:
        """A village point at the start and a peak 5 km north, both with rows."""
        village = LocationFactory.create(
            name="Verbier", latitude=46.0, longitude=7.4, elevation_m=1520.0
        )
        peak = LocationFactory.create(
            name="Mont Fort", latitude=46.045, longitude=7.4, elevation_m=2750.0
        )
        for point in (village, peak):
            ResortLocationFactory.create(location=point)
            WeatherFactory.create(location=point, observed_on=DAY)
        return village, peak

    def test_the_band_prefers_the_point_at_height(self) -> None:
        """With a band the peak is borrowed; without one, the village."""
        village, peak = self._village_and_peak()

        banded = nearest_forecasts(
            {"a": (46.0, 7.4)}, DAY, band=_BAND, band_radius_km=10.0
        )
        plain = nearest_forecasts({"a": (46.0, 7.4)}, DAY)

        assert banded["a"].location == peak
        assert banded["a"].elevation_m == 2750
        assert plain["a"].location == village

    def test_candidates_carry_their_height(self) -> None:
        """The scan reads each point's height with its coordinates."""
        self._village_and_peak()

        heights = {c.elevation_m for c in forecast_candidates(DAY)}

        assert heights == {1520.0, 2750.0}

    def test_the_band_adds_no_query(
        self, django_assert_num_queries: Callable[..., Any]
    ) -> None:
        """The band is chosen from the same scan: still six queries."""
        self._village_and_peak()

        with django_assert_num_queries(6):
            borrowed = nearest_forecasts(
                {"a": (46.0, 7.4), "b": (46.04, 7.4)},
                DAY,
                band=_BAND,
                band_radius_km=10.0,
            )
            labels = [b.label for b in borrowed.values()]

        assert labels == ["Mont Fort", "Mont Fort"]


def _source(**overrides: object) -> dict[str, object]:
    """A stand-in for a NearestForecast / TripWeather, as the partial reads it."""
    return {
        "label": "Mont Fort",
        "elevation_m": 3329,
        "distance_km": 2.13,
        "is_same_place": False,
        **overrides,
    }


def _render(source: dict[str, object], anchor: str) -> str:
    """Render the sentence, whitespace collapsed."""
    html = render_to_string(
        "includes/_forecast_source.html", {"source": source, "anchor": anchor}
    )
    return " ".join(html.split())


class TestForecastSourceSentence:
    """``includes/_forecast_source.html`` — one sentence, three anchors."""

    @pytest.mark.parametrize(
        ("anchor", "tail"),
        [
            ("pin", "from this pin."),
            ("meeting", "from the meeting point."),
            ("start", "from the route's start."),
        ],
    )
    def test_each_anchor_names_point_height_and_distance(
        self, anchor: str, tail: str
    ) -> None:
        assert (
            _render(_source(), anchor)
            == f"Forecast for Mont Fort (3329 m), 2.1 km {tail}"
        )

    def test_an_unknown_height_is_left_out(self) -> None:
        assert _render(_source(elevation_m=None), "pin") == (
            "Forecast for Mont Fort, 2.1 km from this pin."
        )

    def test_the_same_place_drops_the_distance(self) -> None:
        assert _render(_source(is_same_place=True), "pin") == (
            "Forecast for Mont Fort (3329 m)."
        )
        assert _render(_source(is_same_place=True, elevation_m=None), "start") == (
            "Forecast for Mont Fort."
        )
