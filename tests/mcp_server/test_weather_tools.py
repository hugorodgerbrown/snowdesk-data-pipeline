"""
tests/mcp_server/test_weather_tools.py — the public MCP server's weather tools (SNOW-1794).

* ``get_alps_week``: the weather page's week (the link on ``/weather/`` and
  on the weather host, each band's level and amount, alert days, wind,
  past days, headline, no run, a repeat call served from the cache);
* ``get_place_forecast``: three points of 7 days, a borrowed forecast
  naming its lender, an unknown place, a region-only match, a private pin;
* ``get_measured_snow``: the resort page's stations, the window from the
  record's first day, ``days``, gaps, outside Switzerland, no station;
* ``get_forecast_accuracy``: 7 days to yesterday, a window past the
  record's start, leads 1–6 beside measured, a missing record, backfill
  left out, the grid-point fallback;
* ``get_forecast_changes``: runs in order, one day or every coming day, a
  day out of range refused, the point in 2,000–3,000 m;
* ``get_observations``: window and radius, grouped by report, rounded
  coordinates, nothing that identifies the reporter.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from typing import Any
from unittest import mock

import pytest
from django.core.cache import cache
from django.utils import timezone
from pytest_django.fixtures import Settings

from apps.locations.models import ResortLocation
from apps.mcp_server import weather_tools
from apps.mcp_server.tools import ToolError
from apps.mcp_server.weather_tools import (
    get_alps_week,
    get_forecast_accuracy,
    get_forecast_changes,
    get_measured_snow,
    get_observations,
    get_place_forecast,
)
from apps.observations.models import FieldObservation
from apps.regions.models import Resort
from apps.weather.models import ForecastRecord, SnowStation
from apps.weather.services.climate_bands import BAND_NAMES, INNER, NORTH, SOUTH
from apps.weather.services.snow_depth import resort_snow_depths
from apps.weather_site.services.story import BandStory, DaySummary, Story, Wind
from tests.factories import (
    FieldObservationFactory,
    ForecastRecordFactory,
    GridPointFactory,
    LocationFactory,
    MicroRegionFactory,
    ResortFactory,
    ResortLocationFactory,
    SnowStationDayFactory,
    SnowStationFactory,
    StormCandidateFactory,
    WeatherFactory,
    non_swiss_micro_region,
)

RUN = dt.date(2026, 12, 10)
TODAY = dt.date(2027, 1, 1)


@pytest.fixture(autouse=True)
def _clear_cache() -> None:
    """Start each test with no cached search pool or week."""
    cache.clear()


def _verbier(**kwargs: Any) -> Resort:
    """Return a Swiss resort named Verbier, pinned at 46.1 N 7.4 E, 1,500–3,000 m."""
    values: dict[str, Any] = {
        "name": "Verbier",
        "geocoded": True,
        "base_elevation_m": 1500,
        "top_elevation_m": 3000,
    }
    values.update(kwargs)
    return ResortFactory.create(**values)


# ---------------------------------------------------------------------------
# get_alps_week
# ---------------------------------------------------------------------------


def _summary(
    day: dt.date,
    mid: float | None = 0.0,
    top: float | None = 0.0,
    *,
    points: int = 10,
    rain: float = 0.0,
) -> DaySummary:
    """Return one band's day."""
    return DaySummary(
        day=day,
        points=points,
        snow_mid=mid,
        snow_top=top,
        freezing_m=1800.0,
        temperature_c=-6.0,
        gust_kmh=40.0,
        rain_share=rain,
        temperature_max_c=-1.0,
        freezing_max_m=2000.0,
    )


def _story() -> Story:
    """Return a run: one past day, then seven; snow Friday, an alert Fri–Sat."""
    past = [RUN - dt.timedelta(days=1)]
    days = [RUN + dt.timedelta(days=n) for n in range(7)]
    friday = RUN + dt.timedelta(days=1)
    special: dict[str, dict[dt.date, DaySummary]] = {
        NORTH: {friday: _summary(friday, 10.0, 25.0)},
        INNER: {friday: _summary(friday, 0.0, 3.0)},
        SOUTH: {
            friday: _summary(friday, 0.0, 0.0, rain=0.8),
            RUN: _summary(RUN, None, None, points=0),
        },
    }
    bands = [
        BandStory(
            band=band,
            name=BAND_NAMES[band],
            days=[
                special[band].get(day, _summary(day, 0.0, 0.5))
                for day in [*past, *days]
            ],
        )
        for band in (NORTH, INNER, SOUTH)
    ]
    storm = StormCandidateFactory.build(
        forecast_on=RUN,
        first_day=friday,
        last_day=friday + dt.timedelta(days=1),
        countries=["CH"],
    )
    return Story(
        run=RUN,
        runs=[RUN],
        days=days,
        points={},
        snow={},
        bands=bands,
        storms=[storm],
        wind={
            friday: Wind(direction_deg=300.0, speed_kmh=45.4, over="snow"),
            RUN: Wind(direction_deg=180.0, speed_kmh=20.0),
        },
        past=past,
    )


@pytest.fixture
def week_run() -> Any:
    """Serve ``_story`` as the latest complete run, and count its builds."""
    with (
        mock.patch.object(weather_tools, "latest_complete_run", return_value=RUN),
        mock.patch.object(weather_tools, "story_cache_key", return_value="key-1"),
        mock.patch.object(
            weather_tools, "cached_story", return_value=_story()
        ) as built,
    ):
        yield built


@pytest.mark.django_db
class TestGetAlpsWeek:
    """The weather page's week, as data."""

    def test_each_band_has_its_level_and_amount(
        self, week_run: Any, settings: Settings
    ) -> None:
        """Heavy with a range, light up to, rain, dry and no data."""
        settings.WEATHER_SITE_AT_PATH = True
        result = get_alps_week(today=RUN)
        days = {entry["date"]: entry for entry in result["days"]}
        friday = days["2026-12-11"]["levels"]
        assert friday[NORTH] == {"level": "heavy", "amount": "10–25 cm"}
        assert friday[INNER] == {"level": "light", "amount": "up to 3 cm"}
        assert friday[SOUTH]["amount"] == "rain"
        assert days["2026-12-12"]["levels"][NORTH] == {"level": "none", "amount": "dry"}
        assert days["2026-12-10"]["levels"][SOUTH] == {
            "level": "no_data",
            "amount": "no data",
        }

    def test_alerts_wind_past_days_and_headline(self, week_run: Any) -> None:
        """Alert days, the wind line, the past day first, each day's heading."""
        result = get_alps_week(today=RUN)
        assert result["run"] == "2026-12-10"
        assert result["opening_day"] == "2026-12-10"
        first, *rest = result["days"]
        assert (first["date"], first["past"], first["snow_alert"]) == (
            "2026-12-09",
            True,
            False,
        )
        assert [d["date"] for d in rest if d["snow_alert"]] == [
            "2026-12-11",
            "2026-12-12",
        ]
        friday = rest[1]
        assert friday["wind_line"] == "NW wind 45 km/h at 3,000 m, where it snows"
        assert rest[0]["wind_line"] == "S wind 20 km/h at 3,000 m, across the Alps"
        assert rest[2]["wind_line"] is None
        assert friday["heading"].startswith("Snow")
        assert "10–25 cm in the Northern Alps" in friday["heading"]
        assert "past, per the model" in result["summary"]
        assert "snow alert" in result["summary"]

    def test_the_link_at_the_path(self, week_run: Any, settings: Settings) -> None:
        """On /weather/ the link is SITE_BASE_URL's."""
        settings.SITE_BASE_URL = "https://snowdesk.example.test"
        settings.WEATHER_SITE_AT_PATH = True
        result = get_alps_week()
        assert result["weather_url"] == "https://snowdesk.example.test/weather/"
        assert result["summary"].endswith("https://snowdesk.example.test/weather/")

    def test_the_link_on_the_weather_host(
        self, week_run: Any, settings: Settings
    ) -> None:
        """On its own host, the host's root in SITE_BASE_URL's scheme."""
        settings.SITE_BASE_URL = "https://snowdesk.example.test"
        settings.WEATHER_SITE_AT_PATH = False
        settings.WEATHER_HOST = "weather.example.test"
        assert get_alps_week()["weather_url"] == "https://weather.example.test/"

    def test_a_repeat_call_is_served_from_the_cache(self, week_run: Any) -> None:
        """The story is read once; the second call reads the small payload."""
        first = get_alps_week(today=RUN)
        second = get_alps_week(today=RUN)
        assert week_run.call_count == 1
        assert first["days"] == second["days"]

    def test_no_run_yet(self) -> None:
        """Before any run lands: no days, and the page's link."""
        with mock.patch.object(weather_tools, "latest_complete_run", return_value=None):
            result = get_alps_week()
        assert result["run"] is None
        assert result["days"] == []
        assert "No weather forecast run" in result["summary"]


# ---------------------------------------------------------------------------
# get_place_forecast
# ---------------------------------------------------------------------------


def _week_rows(location: Any, first: dt.date, snow: float) -> None:
    """Write seven days of rows for a point, ``snow`` cm each day."""
    for n in range(7):
        WeatherFactory.create(
            location=location,
            observed_on=first + dt.timedelta(days=n),
            snowfall_sum=snow,
            wind_gusts_10m_max=55.0,
            wind_direction_10m_dominant=290.0,
            freezing_level_height=1800.0,
        )


def _set_height(resort: Resort, metres: int) -> None:
    """Give a resort's pin a height."""
    assert resort.location is not None
    resort.location.elevation_m = metres
    resort.location.save()


def _three_points() -> tuple[Resort, Any, Any]:
    """Return Verbier with a Base (its pin, 1,500 m), a Mid and a Top."""
    resort = _verbier()
    _set_height(resort, 1500)
    mid = LocationFactory.create(name="Les Ruinettes", elevation_m=2200)
    top = LocationFactory.create(name="Mont Fort", elevation_m=3300)
    ResortLocationFactory.create(
        resort=resort, location=mid, role=ResortLocation.ROLE.MID
    )
    ResortLocationFactory.create(
        resort=resort, location=top, role=ResortLocation.ROLE.TOP
    )
    return resort, mid, top


@pytest.mark.django_db
class TestGetPlaceForecast:
    """7 days at each of a place's points, in one call."""

    def test_three_points_of_seven_days(self) -> None:
        """Base, Mid and Top, each its own forecast: borrowed_from is null."""
        today = timezone.localdate()
        resort, mid, top = _three_points()
        for location, snow in ((resort.location, 2.0), (mid, 5.0), (top, 8.0)):
            _week_rows(location, today, snow)
        result = get_place_forecast("Verbier")
        assert result["place"]["name"] == "Verbier"
        assert result["place"]["country"] == "CH"
        assert result["place"]["url"].endswith(resort.get_absolute_url())
        points = result["points"]
        assert [p["role"] for p in points] == ["base", "mid", "top"]
        assert [p["name"] for p in points] == ["Verbier", "Les Ruinettes", "Mont Fort"]
        assert [p["elevation_m"] for p in points] == [1500, 2200, 3300]
        assert all(p["borrowed_from"] is None for p in points)
        assert [len(p["days"]) for p in points] == [7, 7, 7]
        assert points[2]["days"][0] == {
            "date": today.isoformat(),
            "snowfall_cm": 8.0,
            "temperature_max_c": 4.5,
            "temperature_min_c": -2.0,
            "gust_max_kmh": 55.0,
            "wind_direction_deg": 290.0,
            "freezing_level_m": 1800.0,
        }
        assert "Top (3,300 m) 56 cm of snow" in result["summary"]

    def test_a_missing_day_is_nulls(self) -> None:
        """A day with no row keeps its date and nothing else."""
        resort = _verbier()
        WeatherFactory.create(location=resort.location)
        days = get_place_forecast("Verbier")["points"][0]["days"]
        assert days[0]["snowfall_cm"] == 1.2
        assert days[1]["snowfall_cm"] is None
        assert (
            days[1]["date"] == (timezone.localdate() + dt.timedelta(days=1)).isoformat()
        )

    def test_a_borrowed_forecast_names_its_lender(self) -> None:
        """An uncurated resort's Base reads the nearest fetched point's week."""
        lender = ResortFactory.create(
            name="Lender", latitude=46.12, longitude=7.4, curated=True
        )
        _set_height(lender, 1800)
        _week_rows(lender.location, timezone.localdate(), 4.0)
        _verbier(curated=False)
        [point] = get_place_forecast("Verbier")["points"]
        assert point["role"] == "base"
        assert point["borrowed_from"] == {
            "label": "Lender",
            "distance_km": pytest.approx(2.2, abs=0.1),
            "elevation_m": 1800,
        }
        assert point["days"][0]["snowfall_cm"] == 4.0

    def test_a_short_id_a_resort_stands_at_gets_the_resorts_points(self) -> None:
        """The Top's short_id still answers for Base, Mid and Top."""
        _resort, _mid, top = _three_points()
        result = get_place_forecast(top.short_id)
        assert [p["role"] for p in result["points"]] == ["base", "mid", "top"]
        assert result["place"]["short_id"] == top.short_id

    def test_unknown_place(self) -> None:
        """Nothing matches: a tool error."""
        with pytest.raises(ToolError, match="No resort or location"):
            get_place_forecast("Nowhere at all")

    def test_region_only_match(self) -> None:
        """A region name points to list_locations_in_region."""
        MicroRegionFactory.create(region_id="CH-4115", name="Martigny-Verbier")
        with pytest.raises(ToolError, match="list_locations_in_region"):
            get_place_forecast("Martigny-Verbier")

    def test_private_pin_refused(self) -> None:
        """A favourite's pin is not public: it is never found."""
        private = LocationFactory.create(name="", kind="")
        with pytest.raises(ToolError):
            get_place_forecast(private.short_id)

    def test_the_handler_needs_a_place(self) -> None:
        """No place: a tool error naming the argument."""
        with pytest.raises(ToolError, match="'place' is required"):
            weather_tools._handle_get_place_forecast({})


# ---------------------------------------------------------------------------
# get_measured_snow
# ---------------------------------------------------------------------------


def _stations() -> tuple[SnowStation, SnowStation]:
    """Return a low IMIS station and a high study plot near Verbier."""
    low = SnowStationFactory.create(
        label="Les Ruinettes", latitude=46.11, longitude=7.4, elevation_m=1800
    )
    high = SnowStationFactory.create(
        label="Mont Gelé",
        network=SnowStation.Network.STUDY_PLOT,
        station_type="",
        latitude=46.12,
        longitude=7.41,
        elevation_m=2600,
    )
    return low, high


def _swiss_square() -> None:
    """Lay a Swiss region over 46.0–46.4 N, 7.0–7.6 E, for a point's country."""
    square = {
        "type": "Polygon",
        "coordinates": [
            [[7.0, 46.0], [7.6, 46.0], [7.6, 46.4], [7.0, 46.4], [7.0, 46.0]]
        ],
    }
    MicroRegionFactory.create(boundary=square, centre={"lon": 7.3, "lat": 46.2})


@pytest.mark.django_db
class TestGetMeasuredSnow:
    """Daily measured new snow and depth at the stations near a place."""

    def test_the_resort_pages_stations(self) -> None:
        """The same stations the resort page shows, labelled by network."""
        resort = _verbier()
        _stations()
        # Far away: not one of Verbier's.
        SnowStationFactory.create(label="Davos", latitude=46.8, longitude=9.8)
        result = get_measured_snow("Verbier", today=TODAY)
        names = [s["name"] for s in result["stations"]]
        assert names == [d.label for d in resort_snow_depths(resort, timezone.now())]
        assert names == ["Les Ruinettes", "Mont Gelé"]
        low, high = result["stations"]
        assert (low["network"], low["new_snow"]) == ("IMIS", "modelled")
        assert (high["network"], high["new_snow"]) == ("STUDY_PLOT", "observed")
        assert (low["elevation_m"], low["distance_km"]) == (1800, 1.1)

    def test_the_window_starts_at_the_record_with_gaps(self) -> None:
        """From the record's first day to today; a day with no reading is null."""
        _verbier()
        low, _high = _stations()
        SnowStationDayFactory.create(day=TODAY - dt.timedelta(days=5))
        SnowStationDayFactory.create(
            station=low, day=TODAY - dt.timedelta(days=1), new_snow_cm=9.0
        )
        SnowStationDayFactory.create(
            station=low, day=TODAY - dt.timedelta(days=3), new_snow_cm=14.0
        )
        result = get_measured_snow("Verbier", today=TODAY)
        assert result["record_starts"] == "2026-12-27"
        assert (result["from"], result["to"]) == ("2026-12-27", "2027-01-01")
        days = result["stations"][0]["days"]
        assert [d["new_snow_cm"] for d in days] == [None, None, 14.0, None, 9.0, None]
        assert days[4]["snow_depth_cm"] == 80.0
        assert "23 cm new snow (modelled) over 2 day(s) held" in result["summary"]

    def test_a_window_before_the_record_starts(self) -> None:
        """The record's first day is after the window: no days, no crash."""
        _verbier()
        low, _high = _stations()
        SnowStationDayFactory.create(station=low, day=TODAY)
        result = get_measured_snow("Verbier", 7, today=TODAY - dt.timedelta(days=1))
        assert [s["days"] for s in result["stations"]] == [[], []]
        assert result["summary"] == (
            "No measured days are held yet for the stations near Verbier; "
            "the record starts 2027-01-01."
        )

    def test_days_shortens_the_window(self) -> None:
        """``days`` keeps only the last N days."""
        _verbier()
        low, _high = _stations()
        SnowStationDayFactory.create(station=low, day=TODAY - dt.timedelta(days=5))
        result = get_measured_snow("Verbier", 2, today=TODAY)
        assert result["from"] == "2026-12-31"
        assert len(result["stations"][0]["days"]) == 2

    def test_outside_switzerland(self) -> None:
        """A resort abroad: no measurements are held, said so."""
        _verbier(region=non_swiss_micro_region())
        _stations()
        result = get_measured_snow("Verbier", today=TODAY)
        assert result["stations"] == []
        assert result["reason"] == "outside_switzerland"
        assert "only in Switzerland" in result["summary"]

    def test_no_station(self) -> None:
        """A Swiss resort with no station in range says that instead."""
        _verbier()
        result = get_measured_snow("Verbier", today=TODAY)
        assert result["reason"] == "no_station"
        assert "No SLF station" in result["summary"]

    def test_a_point_reads_its_linked_station(self) -> None:
        """A short_id that no resort stands at reads the station linked to it."""
        _swiss_square()
        point = LocationFactory.create(name="Champex", place=True, elevation_m=1470)
        station = SnowStationFactory.create(label="Champex", location=point)
        SnowStationDayFactory.create(station=station, day=TODAY)
        result = get_measured_snow(point.short_id, today=TODAY)
        assert [s["name"] for s in result["stations"]] == ["Champex"]

    def test_a_point_reads_the_nearest_station_at_its_height(self) -> None:
        """No linked station: the nearest within 12 km and 200 m of its height."""
        _swiss_square()
        point = LocationFactory.create(
            name="Champex", place=True, latitude=46.03, longitude=7.11, elevation_m=1500
        )
        SnowStationFactory.create(
            label="Too high", latitude=46.031, longitude=7.11, elevation_m=1800
        )
        SnowStationFactory.create(
            label="Further", latitude=46.08, longitude=7.11, elevation_m=1600
        )
        SnowStationFactory.create(
            label="Nearer", latitude=46.04, longitude=7.11, elevation_m=1400
        )
        result = get_measured_snow(point.short_id, today=TODAY)
        assert [s["name"] for s in result["stations"]] == ["Nearer"]

    def test_a_point_of_unknown_height_needs_a_linked_station(self) -> None:
        """No height and no link: no station."""
        _swiss_square()
        point = LocationFactory.create(name="Champex", place=True, latitude=46.03)
        SnowStationFactory.create(latitude=46.031, longitude=7.4)
        assert get_measured_snow(point.short_id, today=TODAY)["reason"] == (
            "no_station"
        )

    def test_days_beyond_the_record_returns_what_it_holds(self) -> None:
        """A huge ``days`` is not refused: the window stops at the record."""
        _verbier()
        low, _high = _stations()
        SnowStationDayFactory.create(station=low, day=TODAY - dt.timedelta(days=2))
        with mock.patch.object(weather_tools, "swiss_today", return_value=TODAY):
            result = weather_tools._handle_get_measured_snow(
                {"place": "Verbier", "days": 5000}
            )
        assert result["from"] == "2026-12-30"
        assert "the record starts 2026-12-30" in result["summary"]

    def test_a_station_with_no_days_says_none_is_held(self) -> None:
        """No reading in the window: said so, never "0 cm over 0 day(s)"."""
        _verbier()
        low, _high = _stations()
        SnowStationDayFactory.create(station=low, day=TODAY - dt.timedelta(days=1))
        summary = get_measured_snow("Verbier", today=TODAY)["summary"]
        assert "Mont Gelé (2,600 m, 2.4 km): no new snow measurement is held" in (
            summary
        )
        assert "over 0 day(s)" not in summary

    def test_the_handler_checks_days(self) -> None:
        """``days`` must be a whole number in range."""
        for bad in (0, "3", 1.5, True):
            with pytest.raises(ToolError, match="'days'"):
                weather_tools._handle_get_measured_snow(
                    {"place": "Verbier", "days": bad}
                )


# ---------------------------------------------------------------------------
# get_forecast_accuracy
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestGetForecastAccuracy:
    """Measured snow beside the forecasts made 1 to 6 days before."""

    def test_leads_beside_measured_missing_and_backfill(self) -> None:
        """Leads 1–6 from live records; a missing lead is null; backfill is not read."""
        _verbier()
        point = LocationFactory.create(name="Ruinettes point")
        low = SnowStationFactory.create(
            label="Les Ruinettes",
            latitude=46.11,
            longitude=7.4,
            elevation_m=1800,
            location=point,
        )
        yesterday = TODAY - dt.timedelta(days=1)
        SnowStationDayFactory.create(day=TODAY - dt.timedelta(days=30))
        SnowStationDayFactory.create(station=low, day=yesterday, new_snow_cm=23.0)
        for lead, cm in ((1, 20.0), (3, 22.0)):
            ForecastRecordFactory.create(
                location=point,
                forecast_on=yesterday - dt.timedelta(days=lead),
                observed_on=yesterday,
                snowfall_cm=cm,
            )
        ForecastRecordFactory.create(
            location=point,
            forecast_on=yesterday - dt.timedelta(days=2),
            observed_on=yesterday,
            snowfall_cm=99.0,
            source=ForecastRecord.Source.BACKFILL,
        )
        result = get_forecast_accuracy("Verbier", today=TODAY)
        assert (result["from"], result["to"]) == ("2026-12-25", "2026-12-31")
        [station] = result["stations"]
        assert len(station["days"]) == 7
        assert station["forecast_from"] == {
            "kind": "location",
            "location_id": point.pk,
            "label": "Ruinettes point",
        }
        last = station["days"][-1]
        assert last == {
            "date": "2026-12-31",
            "measured_cm": 23.0,
            "forecast_cm": {
                "1": 20.0,
                "2": None,
                "3": 22.0,
                "4": None,
                "5": None,
                "6": None,
            },
        }
        assert station["totals"]["3"] == {
            "measured_cm": 23.0,
            "forecast_cm": 22.0,
            "days": 1,
        }
        assert "23 cm measured" in result["summary"]
        assert "22 forecast 3 days out" in result["summary"]

    def test_a_window_past_the_record_says_where_it_starts(self) -> None:
        """Asking further back than the record returns what exists, and says so."""
        _verbier()
        low, _high = _stations()
        SnowStationDayFactory.create(station=low, day=TODAY - dt.timedelta(days=4))
        result = get_forecast_accuracy("Verbier", 60, today=TODAY)
        assert result["from"] == "2026-12-28"
        assert result["record_starts"] == "2026-12-28"
        assert len(result["stations"][0]["days"]) == 4
        assert "The record starts 2026-12-28" in result["summary"]

    def test_an_unlinked_station_reads_the_nearest_grid_point(self) -> None:
        """No weather point: the nearest grid point, named with its distance."""
        _verbier()
        low, _high = _stations()
        grid = GridPointFactory.create(latitude=46.11, longitude=7.41)
        yesterday = TODAY - dt.timedelta(days=1)
        SnowStationDayFactory.create(station=low, day=yesterday)
        ForecastRecordFactory.create(
            location=None,
            grid_point=grid,
            forecast_on=yesterday - dt.timedelta(days=2),
            observed_on=yesterday,
            snowfall_cm=11.0,
        )
        station = get_forecast_accuracy("Verbier", 1, today=TODAY)["stations"][0]
        assert station["forecast_from"]["kind"] == "grid_point"
        assert station["forecast_from"]["grid_point_id"] == grid.pk
        assert station["days"][0]["forecast_cm"]["2"] == 11.0

    def test_days_beyond_the_limit_stop_at_the_record(self) -> None:
        """A huge ``days`` is clamped, not refused, and names the record's start."""
        _verbier()
        low, _high = _stations()
        SnowStationDayFactory.create(station=low, day=TODAY - dt.timedelta(days=3))
        with mock.patch.object(weather_tools, "swiss_today", return_value=TODAY):
            result = weather_tools._handle_get_forecast_accuracy(
                {"place": "Verbier", "days": 5000}
            )
        assert result["from"] == "2026-12-29"
        assert "The record starts 2026-12-29" in result["summary"]

    def test_a_station_with_no_measurement_says_so(self) -> None:
        """No measured day: no "0 cm measured"."""
        _verbier()
        low, _high = _stations()
        SnowStationDayFactory.create(day=TODAY - dt.timedelta(days=20))
        summary = get_forecast_accuracy("Verbier", today=TODAY)["summary"]
        assert "no measurement is held for these days" in summary
        assert "0 cm measured" not in summary

    def test_no_station(self) -> None:
        """No station: the measured-snow answer."""
        _verbier(region=non_swiss_micro_region())
        assert get_forecast_accuracy("Verbier", today=TODAY)["reason"] == (
            "outside_switzerland"
        )

    def test_the_handler_defaults_to_seven_days(self) -> None:
        """No ``days``: seven."""
        with mock.patch.object(
            weather_tools, "get_forecast_accuracy", return_value={}
        ) as called:
            weather_tools._handle_get_forecast_accuracy({"place": "Verbier"})
        called.assert_called_once_with("Verbier", 7)


# ---------------------------------------------------------------------------
# get_forecast_changes
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestGetForecastChanges:
    """How the forecast for a coming day changed as it got closer."""

    def test_runs_in_order_at_the_point_in_the_ski_area(self) -> None:
        """At the Mid (2,200 m), earliest run first."""
        today = timezone.localdate()
        saturday = today + dt.timedelta(days=1)
        _resort, mid, top = _three_points()
        for lead, cm in ((1, 10.0), (5, 35.0), (3, 26.0)):
            ForecastRecordFactory.create(
                location=mid,
                forecast_on=saturday - dt.timedelta(days=lead),
                observed_on=saturday,
                snowfall_cm=cm,
            )
        ForecastRecordFactory.create(
            location=top, forecast_on=today, observed_on=saturday, snowfall_cm=50.0
        )
        result = get_forecast_changes("Verbier", saturday)
        assert result["point"]["role"] == "mid"
        assert result["point"]["name"] == "Les Ruinettes"
        [day] = result["days"]
        assert [(r["days_before"], r["snowfall_cm"]) for r in day["runs"]] == [
            (5, 35.0),
            (3, 26.0),
            (1, 10.0),
        ]
        assert "35, 26, then 10 cm at 5, 3 and 1 days out" in result["summary"]

    def test_every_coming_day_by_default(self) -> None:
        """No date: today and the six days after it."""
        _three_points()
        result = get_forecast_changes("Verbier")
        assert len(result["days"]) == 7
        assert result["days"][0]["date"] == timezone.localdate().isoformat()
        assert all(day["runs"] == [] for day in result["days"])

    @pytest.mark.parametrize("offset", [-1, 7])
    def test_a_day_out_of_range_is_refused(self, offset: int) -> None:
        """Only today to today + 6."""
        today = timezone.localdate()
        with pytest.raises(ToolError, match="must be a coming day"):
            get_forecast_changes("Verbier", today + dt.timedelta(days=offset))

    def test_a_short_id_is_that_exact_point(self) -> None:
        """The Top's short_id reads the Top, not the Mid."""
        _resort, _mid, top = _three_points()
        result = get_forecast_changes(top.short_id)
        assert result["point"]["role"] == "top"

    def test_the_handler_parses_the_date(self) -> None:
        """A malformed date is a tool error."""
        with pytest.raises(ToolError, match="YYYY-MM-DD"):
            weather_tools._handle_get_forecast_changes(
                {"place": "Verbier", "date": "Saturday"}
            )


# ---------------------------------------------------------------------------
# get_observations
# ---------------------------------------------------------------------------

# Keys that would identify a reporter, or a report beyond what the map shows.
_IDENTIFYING = (
    "user",
    "trip",
    "gps",
    "accuracy",
    "mine",
    "submission",
    "what3words",
)


@pytest.mark.django_db
class TestGetObservations:
    """Field reports near a place, as the public map shows them."""

    def test_window_radius_grouping_and_rounding(self) -> None:
        """Seven days within 12 km, one entry per report, coordinates to 3 dp."""
        today = timezone.localdate()
        noon = dt.datetime.combine(today, dt.time(12), tzinfo=dt.UTC)
        _verbier()
        submission = uuid.uuid4()
        for kind in (
            FieldObservation.OBSERVATION_TYPE.POWDER,
            FieldObservation.OBSERVATION_TYPE.WHUMPFING,
        ):
            FieldObservationFactory.create(
                submission=submission,
                observation_type=kind,
                latitude=46.101234,
                longitude=7.405678,
                observed_at=noon,
                gps_latitude=46.1012345,
                gps_longitude=7.4056789,
                accuracy_radius_km=0.01,
            )
        FieldObservationFactory.create(latitude=46.4, longitude=7.4, observed_at=noon)
        FieldObservationFactory.create(
            latitude=46.1, longitude=7.4, observed_at=noon - dt.timedelta(days=8)
        )
        result = get_observations("Verbier")
        assert result["count"] == 1
        [report] = result["reports"]
        assert report["types"] == ["WHUMPFING", "POWDER"]
        assert (report["latitude"], report["longitude"]) == (46.101, 7.406)
        assert report["observed_on"] == today.isoformat()
        assert report["distance_km"] == pytest.approx(0.5, abs=0.1)
        keys = json.dumps(sorted(report)).lower()
        for word in _IDENTIFYING:
            assert word not in keys, word
        assert "1 field report(s) within 12 km of Verbier" in result["summary"]

    def test_a_longer_window_reaches_further_back(self) -> None:
        """``days`` 14 reaches a report eight days back."""
        noon = dt.datetime.combine(timezone.localdate(), dt.time(12), tzinfo=dt.UTC)
        _verbier()
        FieldObservationFactory.create(
            latitude=46.1, longitude=7.4, observed_at=noon - dt.timedelta(days=8)
        )
        assert get_observations("Verbier", 14)["count"] == 1
        assert get_observations("Verbier")["count"] == 0
        assert "No field reports" in get_observations("Verbier")["summary"]

    def test_the_handler_caps_the_window(self) -> None:
        """More than 14 days is refused."""
        with pytest.raises(ToolError, match="from 1 to 14"):
            weather_tools._handle_get_observations({"place": "Verbier", "days": 15})
