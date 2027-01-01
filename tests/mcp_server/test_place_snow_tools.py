"""
tests/mcp_server/test_place_snow_tools.py — the place's snow MCP App's tool (SNOW-1796).

* the pure rules: the default point (in 2,000–3,000 m, else Top, else the
  highest), the paired totals with gaps, the forecasts a coming day is
  compared at, the "changed a lot" rule at its 10 cm and one-half
  boundaries for a rise and a fall, too few leads, two qualifying days and
  a tie, and the headline total's day count;
* ``show_place_snow`` over the database: each point carries its own title,
  forecast bars, 3-days-before dashes, gust and change strip, while the
  station part is shared; the depth (latest in the window, none in it);
  outside Switzerland, no station, an unknown place;
* the text ``summary`` carries the card's figures; the tool's description
  names forecast accuracy and changes.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from typing import Any

import pytest

from apps.locations.models import Location, ResortLocation
from apps.mcp_server import place_snow_tools
from apps.mcp_server.place_snow_tools import (
    PLACE_SNOW_TOOLS,
    changed_a_lot,
    day_forecasts,
    default_point_index,
    forecast_shift,
    forecast_title,
    paired_totals,
    show_place_snow,
)
from apps.mcp_server.tools import ToolError
from apps.mcp_server.ui_resources import PLACE_SNOW_URI
from apps.regions.models import Resort
from apps.weather.models import ForecastRecord, SnowStation
from tests.factories import (
    ForecastRecordFactory,
    LocationFactory,
    MicroRegionFactory,
    ResortFactory,
    ResortLocationFactory,
    SnowStationDayFactory,
    SnowStationFactory,
    WeatherFactory,
    non_swiss_micro_region,
)

# Friday 1 January 2027: the mockup's day.
TODAY = dt.date(2027, 1, 1)
PAST = [TODAY - dt.timedelta(days=n) for n in range(7, 0, -1)]
COMING = [TODAY + dt.timedelta(days=n) for n in range(7)]

MEASURED = [0.0, 0.0, 4.0, 0.0, 0.0, 5.0, 14.0]
THEN_MID = [0.1, 0.0, 6.9, 0.2, 0.0, 0.0, 15.3]
COMING_MID = [10.4, 10.4, 1.6, 0.0, 0.4, 8.2, 21.6]


# ---------------------------------------------------------------------------
# The pure rules
# ---------------------------------------------------------------------------


def _pt(role: str, height: int | None) -> dict[str, Any]:
    """Return a point as the rules read it."""
    return {"role": role, "elevation_m": height}


class TestDefaultPoint:
    """The point the card opens on."""

    def test_the_highest_in_the_band(self) -> None:
        """Mid at 2,177 m and Top at 2,900 m: the Top, highest in 2,000–3,000 m."""
        points = [_pt("base", 1500), _pt("mid", 2177), _pt("top", 2900)]
        assert default_point_index(points) == 2

    def test_the_band_over_top(self) -> None:
        """Top above the band: the Mid inside it."""
        points = [_pt("base", 1500), _pt("mid", 2177), _pt("top", 3300)]
        assert default_point_index(points) == 1

    def test_top_with_none_in_the_band(self) -> None:
        """Nothing in 2,000–3,000 m: Top, even if lower than another."""
        points = [_pt("base", 3100), _pt("top", 1900)]
        assert default_point_index(points) == 1

    def test_the_highest_with_no_top(self) -> None:
        """No band, no Top: the highest."""
        points = [_pt("base", 1200), _pt("mid", 1800)]
        assert default_point_index(points) == 1

    def test_the_first_with_no_heights(self) -> None:
        """No height at all: the first."""
        assert default_point_index([_pt("point", None)]) == 0


class TestPairedTotals:
    """Measured against forecast, over the days that have both."""

    def test_every_day_paired(self) -> None:
        """The mockup's week: 23 measured, 22.5 forecast, rounded half up."""
        assert paired_totals(MEASURED, THEN_MID) == {
            "measured_cm": 23,
            "forecast_cm": 23,
            "days": 7,
        }

    def test_gaps_on_either_side_are_left_out(self) -> None:
        """A day missing a measurement or a forecast counts on neither side."""
        measured = [None, 2.0, 10.0, 4.0]
        forecast = [5.0, None, 12.0, 3.0]
        assert paired_totals(measured, forecast) == {
            "measured_cm": 14,
            "forecast_cm": 15,
            "days": 2,
        }


class TestTheChangeRule:
    """A forecast changed a lot at ≥ 10 cm and ≥ half the larger value."""

    @pytest.mark.parametrize(
        ("first", "latest", "expected"),
        [
            (10.0, 20.0, True),  # a rise of exactly 10, exactly half of 20
            (10.1, 20.0, False),  # a rise of 9.9
            (20.0, 10.0, True),  # a fall of exactly 10, exactly half of 20
            (30.0, 20.0, False),  # a fall of 10, under half of 30
            (30.0, 15.0, True),  # a fall of 15, exactly half of 30
            (22.0, 41.0, False),  # a rise of 19, under half of 41
            (0.0, 10.0, True),
        ],
    )
    def test_the_boundaries(self, first: float, latest: float, expected: bool) -> None:
        """Both thresholds hold inclusively; a rise and a fall both count."""
        assert changed_a_lot(first, latest) is expected

    def test_the_current_forecast_joins_when_not_among_the_leads(self) -> None:
        """Leads 5 and 3 held; the current one, 2 days out, is added last."""
        assert day_forecasts({5: 30.0, 3: 20.0}, (2, 8.0)) == [
            {"lead_days": 5, "snowfall_cm": 30.0},
            {"lead_days": 3, "snowfall_cm": 20.0},
            {"lead_days": 2, "snowfall_cm": 8.0},
        ]

    def test_the_current_forecast_is_not_counted_twice(self) -> None:
        """The current forecast made 1 day out is the lead-1 record already."""
        assert day_forecasts({5: 35.0, 3: 26.0, 1: 10.0}, (1, 10.0)) == [
            {"lead_days": 5, "snowfall_cm": 35.0},
            {"lead_days": 3, "snowfall_cm": 26.0},
            {"lead_days": 1, "snowfall_cm": 10.0},
        ]

    def test_too_few_leads_is_no_change(self) -> None:
        """One forecast, however large, changes nothing."""
        days = [{"date": "2027-01-06", "forecasts": day_forecasts({}, (5, 40.0))}]
        assert forecast_shift(days) is None

    def test_a_fall_is_shown_with_its_words(self) -> None:
        """The mockup's Saturday: 35, 26, then 10 cm."""
        days = [
            {
                "date": "2027-01-02",
                "forecasts": day_forecasts({5: 35.0, 3: 26.0, 1: 10.0}, (1, 10.0)),
            }
        ]
        shift = forecast_shift(days)
        assert shift is not None
        assert shift["weekday"] == "Saturday"
        assert shift["direction"] == "fell"
        assert shift["change_cm"] == -25.0
        assert shift["text"] == "Saturday: 35, 26, then 10 cm at 5, 3 and 1 days out"

    def test_of_two_qualifying_days_the_bigger_change(self) -> None:
        """A rise of 12 and a fall of 20: the fall."""
        days = [
            {"date": "2027-01-02", "forecasts": day_forecasts({5: 2.0}, (1, 14.0))},
            {"date": "2027-01-03", "forecasts": day_forecasts({5: 30.0}, (2, 10.0))},
        ]
        shift = forecast_shift(days)
        assert shift is not None
        assert shift["date"] == "2027-01-03"
        assert shift["direction"] == "fell"

    def test_a_tie_shows_the_earlier_day(self) -> None:
        """Two changes of 12 cm: the earlier day."""
        days = [
            {"date": "2027-01-04", "forecasts": day_forecasts({5: 2.0}, (3, 14.0))},
            {"date": "2027-01-05", "forecasts": day_forecasts({5: 14.0}, (4, 2.0))},
        ]
        shift = forecast_shift(days)
        assert shift is not None
        assert shift["date"] == "2027-01-04"
        assert shift["direction"] == "rose"


class TestForecastTitle:
    """The headline total, over the coming days with a value."""

    def test_every_day(self) -> None:
        """Seven days: "over the next 7 days"."""
        days = [{"snowfall_cm": cm} for cm in COMING_MID]
        assert forecast_title(days)["text"] == "53 cm forecast over the next 7 days"

    def test_a_missing_day_is_left_out_and_counted(self) -> None:
        """A day with no value is no zero: "over 6 of the next 7 days"."""
        days = [{"snowfall_cm": cm} for cm in COMING_MID[:-1]] + [{"snowfall_cm": None}]
        title = forecast_title(days)
        assert (title["cm"], title["days"]) == (31, 6)
        assert title["text"] == "31 cm forecast over 6 of the next 7 days"

    def test_no_value_at_all(self) -> None:
        """Nothing held: said so, no number."""
        title = forecast_title([{"snowfall_cm": None}] * 7)
        assert title["cm"] is None
        assert title["text"] == "No forecast held for the next 7 days"


# ---------------------------------------------------------------------------
# show_place_snow
# ---------------------------------------------------------------------------


def _verbier(**kwargs: Any) -> Resort:
    """Return a Swiss Verbier pinned at 46.1 N 7.4 E, its Base at 1,500 m."""
    values: dict[str, Any] = {
        "name": "Verbier",
        "geocoded": True,
        "base_elevation_m": 1500,
        "top_elevation_m": 3300,
    }
    values.update(kwargs)
    resort = ResortFactory.create(**values)
    assert resort.location is not None
    resort.location.elevation_m = 1500
    resort.location.save()
    return resort


def _points(resort: Resort) -> tuple[Location, Location]:
    """Give Verbier a Mid (Ruinettes, 2,177 m) and a Top (Mont Fort, 3,300 m)."""
    mid = LocationFactory.create(name="Ruinettes", elevation_m=2177)
    top = LocationFactory.create(name="Mont Fort", elevation_m=3300)
    ResortLocationFactory.create(
        resort=resort, location=mid, role=ResortLocation.ROLE.MID
    )
    ResortLocationFactory.create(
        resort=resort, location=top, role=ResortLocation.ROLE.TOP
    )
    return mid, top


def _coming(
    location: Location, snow: Sequence[float | None], gust: float, direction: float
) -> None:
    """Write a point's 7 coming days, made today; a None day has no row."""
    for day, cm in zip(COMING, snow, strict=True):
        if cm is None:
            continue
        WeatherFactory.create(
            location=location,
            observed_on=day,
            forecast_on=TODAY,
            snowfall_sum=cm,
            wind_gusts_10m_max=gust if day == TODAY else 30.0,
            wind_direction_10m_dominant=direction,
        )


def _then(location: Location, snow: list[float]) -> None:
    """Write what a point's forecast said 3 days before each past day."""
    for day, cm in zip(PAST, snow, strict=True):
        ForecastRecordFactory.create(
            location=location,
            forecast_on=day - dt.timedelta(days=3),
            observed_on=day,
            snowfall_cm=cm,
        )


def _record(location: Location, day: dt.date, lead: int, cm: float) -> None:
    """Write one forecast made ``lead`` days before ``day``."""
    ForecastRecordFactory.create(
        location=location,
        forecast_on=day - dt.timedelta(days=lead),
        observed_on=day,
        snowfall_cm=cm,
    )


def _station(**kwargs: Any) -> SnowStation:
    """Return the Ruinettes IMIS station, 1.1 km from Verbier's pin."""
    values: dict[str, Any] = {
        "label": "Ruinettes",
        "latitude": 46.11,
        "longitude": 7.4,
        "elevation_m": 2200,
    }
    values.update(kwargs)
    return SnowStationFactory.create(**values)


def _measured(station: SnowStation, depths: Sequence[float | None]) -> None:
    """Write the station's past week: MEASURED new snow on these depths."""
    for day, cm, depth in zip(PAST, MEASURED, depths, strict=True):
        SnowStationDayFactory.create(
            station=station, day=day, new_snow_cm=cm, snow_depth_cm=depth
        )


@pytest.fixture
def verbier() -> dict[str, Any]:
    """Verbier's three points, the station's week and each point's forecasts.

    The Mid has the mockup's week and Saturday shrinking 35, 26, 10; the
    Top has more snow, other dashes, its own gust and no big change; the
    Base has a missing day.
    """
    resort = _verbier()
    mid, top = _points(resort)
    assert resort.location is not None
    base = resort.location
    _coming(mid, COMING_MID, 92.0, 270.0)
    _coming(top, [20.0, 12.0, 2.0, 0.0, 1.0, 10.0, 25.0], 120.0, 225.0)
    _coming(base, [5.0, 4.0, None, 0.0, 0.0, 3.0, 9.0], 50.0, 180.0)
    _then(mid, THEN_MID)
    _then(top, [1.0, 0.0, 9.0, 1.0, 0.0, 2.0, 20.0])
    _then(base, [0.0, 0.0, 2.0, 0.0, 0.0, 0.0, 8.0])
    saturday = TODAY + dt.timedelta(days=1)
    for lead, cm in ((5, 35.0), (3, 26.0), (1, 10.4)):
        _record(mid, saturday, lead, cm)
    for lead, cm in ((5, 14.0), (3, 13.0), (1, 12.0)):
        _record(top, saturday, lead, cm)
    station = _station()
    _measured(station, [60.0, 60.0, 64.0, 63.0, 62.0, 67.0, 80.0])
    return {"resort": resort, "base": base, "mid": mid, "top": top}


@pytest.mark.django_db
class TestShowPlaceSnow:
    """The card's data: a part per point, and the station's shared part."""

    def test_the_default_point_and_its_title(self, verbier: dict[str, Any]) -> None:
        """The Mid, in 2,000–3,000 m, with the week's total as its title."""
        result = show_place_snow("Verbier", today=TODAY)
        assert [p["label"] for p in result["points"]] == ["Base", "Mid", "Top"]
        mid = result["points"][result["default_point"]]
        assert (mid["name"], mid["elevation_m"]) == ("Ruinettes", 2177)
        assert mid["title"]["text"] == "53 cm forecast over the next 7 days"
        assert result["today"] == "2027-01-01"
        assert result["past_dates"][0] == "2026-12-25"
        assert result["place"]["url"].endswith(verbier["resort"].get_absolute_url())

    def test_each_point_carries_its_own_switchable_part(
        self, verbier: dict[str, Any]
    ) -> None:
        """Title, forecast bars, dashes, gust and strip differ point by point."""
        base, mid, top = show_place_snow("Verbier", today=TODAY)["points"]
        assert [d["snowfall_cm"] for d in mid["forecast"]] == COMING_MID
        assert [d["snowfall_cm"] for d in top["forecast"]][0] == 20.0
        assert [d["snowfall_cm"] for d in mid["forecast_3_days_before"]] == THEN_MID
        assert top["forecast_3_days_before"][-1]["snowfall_cm"] == 20.0
        assert mid["paired"] == {"measured_cm": 23, "forecast_cm": 23, "days": 7}
        assert top["paired"]["forecast_cm"] == 33
        assert mid["gust"] == {
            "kmh": 92,
            "wind_direction_deg": 270.0,
            "compass": "W",
            "text": "92 km/h gusts, W wind",
        }
        assert top["gust"]["text"] == "120 km/h gusts, SW wind"
        assert mid["shift"]["text"] == (
            "Saturday: 35, 26, then 10 cm at 5, 3 and 1 days out"
        )
        assert top["shift"] is None
        assert base["title"]["text"] == "21 cm forecast over 6 of the next 7 days"

    def test_the_station_part_is_shared(self, verbier: dict[str, Any]) -> None:
        """One station, its measured bars, total and depth, outside the points."""
        result = show_place_snow("Verbier", today=TODAY)
        measured = result["measured"]
        assert measured["station"]["name"] == "Ruinettes"
        assert measured["station"]["network"] == "IMIS"
        assert measured["station"]["new_snow"] == "modelled"
        assert [d["new_snow_cm"] for d in measured["days"]] == MEASURED
        assert measured["total"] == {"cm": 23, "days": 7}
        for point in result["points"]:
            assert "station" not in point
            assert "depth" not in point

    def test_depth_is_the_latest_in_the_window(self, verbier: dict[str, Any]) -> None:
        """80 cm on 31 Dec; today's row is outside the measured window."""
        station = SnowStation.objects.get(label="Ruinettes")
        SnowStationDayFactory.create(station=station, day=TODAY, snow_depth_cm=99.0)
        depth = show_place_snow("Verbier", today=TODAY)["measured"]["depth"]
        assert depth == {"cm": 80, "date": "2026-12-31"}

    def test_a_gap_in_depth_reads_the_day_before(self) -> None:
        """No depth on the last day: the latest day that has one."""
        _verbier()
        _measured(_station(), [60.0, 60.0, 64.0, 63.0, 62.0, 67.0, None])
        depth = show_place_snow("Verbier", today=TODAY)["measured"]["depth"]
        assert depth == {"cm": 67, "date": "2026-12-30"}

    def test_no_depth_in_the_window(self) -> None:
        """A station with no depth in the week: none, and the summary says so."""
        _verbier()
        station = _station()
        SnowStationDayFactory.create(
            station=station, day=TODAY - dt.timedelta(days=20), snow_depth_cm=50.0
        )
        result = show_place_snow("Verbier", today=TODAY)
        assert result["measured"]["depth"] is None
        assert result["measured"]["total"] is None
        assert "Snow depth: no recent depth." in result["summary"]

    def test_outside_switzerland(self) -> None:
        """A resort abroad: no station, the reason and its message."""
        resort = _verbier(region=non_swiss_micro_region())
        _station()
        _coming(resort.location, COMING_MID, 60.0, 270.0)  # type: ignore[arg-type]
        result = show_place_snow("Verbier", today=TODAY)
        measured = result["measured"]
        assert measured["station"] is None
        assert measured["days"] == []
        assert measured["reason"] == "outside_switzerland"
        assert "only in Switzerland" in measured["message"]
        assert measured["message"] in result["summary"]
        [point] = result["points"]
        assert point["paired"]["days"] == 0

    def test_no_station(self) -> None:
        """A Swiss resort with no station in range says that instead."""
        _verbier()
        result = show_place_snow("Verbier", today=TODAY)
        assert result["measured"]["reason"] == "no_station"
        assert "No SLF station" in result["measured"]["message"]
        assert "No SLF station" in result["summary"]

    def test_unknown_place(self) -> None:
        """Nothing matches: a tool error."""
        with pytest.raises(ToolError, match="No resort or location"):
            show_place_snow("Nowhere at all", today=TODAY)

    def test_the_handler_needs_a_place(self) -> None:
        """No place: a tool error naming the argument."""
        with pytest.raises(ToolError, match="'place' is required"):
            place_snow_tools._handle_show_place_snow({})

    def test_the_handler_passes_the_place(self, verbier: dict[str, Any]) -> None:
        """The handler reads the ``place`` argument."""
        result = place_snow_tools._handle_show_place_snow({"place": "Verbier"})
        assert result["place"]["name"] == "Verbier"


@pytest.mark.django_db
class TestSummary:
    """The text summary carries the card's figures."""

    def test_the_cards_figures(self, verbier: dict[str, Any]) -> None:
        """Total and day count, paired figures, depth, gust, change, others."""
        summary = show_place_snow("Verbier", today=TODAY)["summary"]
        assert (
            "Verbier, Mid: Ruinettes, 2,177 m: 53 cm forecast over the next 7 days."
            in summary
        )
        assert "23 cm measured last week; 23 forecast at Mid 3 days out." in summary
        assert "Snow depth: 80 cm, 31 Dec." in summary
        assert "Today's strongest gust: 92 km/h gusts, W wind" in summary
        assert "the gust's own direction is not held" in summary
        assert "Saturday: 35, 26, then 10 cm at 5, 3 and 1 days out" in summary
        assert "Base, 1,500 m: 21 cm forecast over 6 of the next 7 days" in summary
        assert "Measured at SLF Ruinettes (2,200 m" in summary
        assert "modelled from the measured depth" in summary

    def test_a_borrowed_forecast_names_its_lender(
        self, verbier: dict[str, Any]
    ) -> None:
        """A borrowed forecast: the summary names the lender, its height and distance."""
        result = show_place_snow("Verbier", today=TODAY)
        point = result["points"][result["default_point"]]
        point["borrowed_from"] = {
            "label": "Mont Fort",
            "elevation_m": 3329,
            "distance_km": 6.4,
        }
        summary = place_snow_tools.place_snow_summary(result)
        assert "The forecast is borrowed from Mont Fort, 3,329 m, 6.4 km away." in (
            summary
        )

    def test_an_own_forecast_names_no_lender(self, verbier: dict[str, Any]) -> None:
        """A point with its own forecast: no borrowed line."""
        assert "borrowed" not in show_place_snow("Verbier", today=TODAY)["summary"]

    def test_fewer_paired_days_are_named(self) -> None:
        """A measurement with no 3-day-out forecast: the pair says how many."""
        resort = _verbier()
        assert resort.location is not None
        _measured(_station(), [60.0] * 7)
        _then(resort.location, THEN_MID)
        ForecastRecord.objects.filter(observed_on__in=PAST[:2]).delete()
        summary = show_place_snow("Verbier", today=TODAY)["summary"]
        assert (
            "23 cm measured last week; on the 5 day(s) with a 3-day-out "
            "forecast at Base, 23 measured against 22 forecast." in summary
        )

    def test_no_forecast_kept_for_the_measured_days(self) -> None:
        """Measurements, but no 3-day-out forecast at all."""
        _verbier()
        _measured(_station(), [60.0] * 7)
        summary = show_place_snow("Verbier", today=TODAY)["summary"]
        assert "no 3-day-out forecast at Base was kept for those days" in summary

    def test_a_partial_measured_week(self) -> None:
        """Measured on fewer days: how many."""
        _verbier()
        station = _station()
        SnowStationDayFactory.create(station=station, day=PAST[-1], new_snow_cm=9.0)
        summary = show_place_snow("Verbier", today=TODAY)["summary"]
        assert "9 cm measured on 1 of the last 7 days" in summary

    def test_no_point(self) -> None:
        """A place with no weather point says so."""
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(
                place_snow_tools, "_forecast_points", lambda *a, **k: ([], {})
            )
            _verbier()
            result = show_place_snow("Verbier", today=TODAY)
        assert result["points"] == []
        assert result["default_point"] is None
        assert "Verbier has no weather point." in result["summary"]


@pytest.mark.django_db
class TestEdges:
    """A point that is not a resort's, and a record that starts today."""

    def test_a_lone_point_names_no_role(self) -> None:
        """A public point no resort stands at: "Champex, 1,470 m", no "Point"."""
        square = {
            "type": "Polygon",
            "coordinates": [
                [[7.0, 46.0], [7.6, 46.0], [7.6, 46.4], [7.0, 46.4], [7.0, 46.0]]
            ],
        }
        MicroRegionFactory.create(boundary=square, centre={"lon": 7.3, "lat": 46.2})
        champex = LocationFactory.create(name="Champex", place=True, elevation_m=1470)
        _coming(champex, COMING_MID, 40.0, 270.0)
        station = SnowStationFactory.create(label="Champex", location=champex)
        _measured(station, [60.0] * 7)
        _then(champex, THEN_MID)
        result = show_place_snow(champex.short_id, today=TODAY)
        [point] = result["points"]
        assert point["role"] == "point"
        summary = result["summary"]
        assert summary.startswith(
            "Champex, 1,470 m: 53 cm forecast over the next 7 days."
        )
        assert "Point" not in summary
        assert "23 forecast at Champex 3 days out" in summary

    def test_a_record_that_starts_today(self) -> None:
        """The station's first day is today: an empty week, no crash."""
        _verbier()
        SnowStationDayFactory.create(station=_station(), day=TODAY)
        result = show_place_snow("Verbier", today=TODAY)
        measured = result["measured"]
        assert measured["station"]["name"] == "Ruinettes"
        assert [d["new_snow_cm"] for d in measured["days"]] == [None] * 7
        assert measured["total"] is None
        assert measured["depth"] is None


def test_the_tool_spec() -> None:
    """The view's URI in _meta; the description names accuracy and changes."""
    spec = PLACE_SNOW_TOOLS["show_place_snow"]
    assert spec.meta == {"ui": {"resourceUri": PLACE_SNOW_URI}}
    assert spec.input_schema["required"] == ["place"]
    assert spec.required_flag is None
    description = spec.description
    assert "forecast accuracy" in description
    assert "forecast changes" in description
    assert "measured new snow" in description
    assert "how much snow a place has had or is getting" in description
    assert "not at the station's own forecast point" in description
