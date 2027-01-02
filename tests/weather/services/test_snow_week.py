"""
tests/weather/services/test_snow_week.py — Tests for the resort snow week.

Covers ``apps.weather.services.snow_week`` (SNOW-1636):
  - The window runs yesterday … today + 6; yesterday is ``fallen``, today
    and after ``forecast``; today is marked; weekdays are short names.
  - A point's total is today … +6, yesterday left out; gaps are not zero.
  - Rain: under 1 cm of snow with at least 1 mm of precipitation.
  - Bars: 20 cm fills a bar and caps it; under 1 cm draws none; a light
    snowfall is never under the minimum height.
  - The lead is Top, else the highest point, else the first.
  - States: snowy, no_snow (every point under 1 cm), partial (some days
    missing), no_data (none held: the card does not draw).
  - The 48-hour totals agree with the snow strip and the powder outlook.
  - Rows come out highest first; fetched_at is the newest row's.
"""

from __future__ import annotations

import datetime
from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any

import pytest

from apps.weather.services.snow_outlook import outlook_from_rows
from apps.weather.services.snow_strip import MIN_BAR_PCT, build_snow_strip
from apps.weather.services.snow_week import (
    LEAD_FILLS,
    WEEK_FULL_CM,
    SnowWeek,
    WeekPointInput,
    build_snow_week,
)

TODAY = datetime.date(2026, 12, 8)  # a Tuesday
NOW = datetime.datetime(2026, 12, 8, 12, 0, tzinfo=datetime.UTC)
FETCHED = datetime.datetime(2026, 12, 8, 11, 5, tzinfo=datetime.UTC)


def _rows(
    cms: Sequence[float | None], *, rain: set[int] | None = None, **extra: Any
) -> list[Any]:
    """Return rows for yesterday … today+6, one cm per day (None: no row)."""
    rows = []
    for offset, cm in enumerate(cms):
        if cm is None:
            continue
        rows.append(
            SimpleNamespace(
                observed_on=TODAY + datetime.timedelta(days=offset - 1),
                snowfall_sum=cm,
                precipitation_sum=5.0 if offset in (rain or set()) else 0.0,
                hourly=None,
                fetched_at=extra.get("fetched_at", FETCHED),
            )
        )
    return rows


def _point(
    role: str,
    cms: Sequence[float | None],
    *,
    name: str = "",
    elevation_m: int | None = 2000,
    rain: set[int] | None = None,
) -> WeekPointInput:
    """Return one point's input."""
    return WeekPointInput(
        role=role,
        name=name or role.title(),
        elevation_m=elevation_m,
        url=f"/weather/{role}/",
        rows=_rows(cms, rain=rain),
    )


def _week(*points: WeekPointInput) -> SnowWeek:
    """Build the week and assert there is one."""
    week = build_snow_week(points, TODAY, NOW)
    assert week is not None
    return week


SNOWY = [3, 0, 4, 18, 13, 0, 2, 15]


class TestWindow:
    """Yesterday … today + 6, the days' kinds and labels."""

    def test_eight_days_from_yesterday(self) -> None:
        """The days run yesterday to six days ahead."""
        week = _week(_point("top", SNOWY))
        dates = [day.date for day in week.days]
        assert dates[0] == TODAY - datetime.timedelta(days=1)
        assert dates[-1] == TODAY + datetime.timedelta(days=6)
        assert len(dates) == 8
        assert week.last_day == dates[-1]

    def test_yesterday_has_fallen_and_the_rest_is_forecast(self) -> None:
        """Only yesterday is ``fallen``; today alone is marked today."""
        days = _week(_point("top", SNOWY)).days
        assert [day.kind for day in days] == ["fallen"] + ["forecast"] * 7
        assert [day.is_today for day in days] == [False, True] + [False] * 6

    def test_lead_counts_days_after_today(self) -> None:
        """SNOW-1797: yesterday has no lead, today is 0, then 1 to 6."""
        days = _week(_point("top", SNOWY)).days
        assert [day.lead for day in days] == [None, 0, 1, 2, 3, 4, 5, 6]

    def test_only_tomorrow_onwards_is_uncertain(self) -> None:
        """The dashed outline starts tomorrow; yesterday and today are firm."""
        days = _week(_point("top", SNOWY)).days
        assert [day.is_uncertain for day in days] == [False, False] + [True] * 6

    def test_the_fill_pales_with_the_lead(self) -> None:
        """Each day's fill is its lead's step, palest six days out."""
        days = _week(_point("top", SNOWY)).days
        assert days[0].forecast_fill == ""
        assert [day.forecast_fill for day in days[1:]] == list(LEAD_FILLS)
        assert LEAD_FILLS[0] == "bg-accent/40"
        assert LEAD_FILLS[-1] == "bg-accent/10"
        opacities = [int(fill.rsplit("/", 1)[1]) for fill in LEAD_FILLS]
        assert opacities == sorted(opacities, reverse=True)

    def test_weekdays_are_short_names(self) -> None:
        """The axis reads Mon, Tue … from yesterday."""
        days = _week(_point("top", SNOWY)).days
        assert [day.weekday for day in days][:3] == ["Mon", "Tue", "Wed"]

    def test_rows_outside_the_window_are_ignored(self) -> None:
        """A row two days ago does not reach the week."""
        point = _point("top", SNOWY)
        old = SimpleNamespace(
            observed_on=TODAY - datetime.timedelta(days=2),
            snowfall_sum=50.0,
            precipitation_sum=0.0,
            hourly=None,
        )
        week = _week(WeekPointInput("top", "Top", 3000, "", [old, *point.rows]))
        assert week.lead.total == 52.0


class TestTotals:
    """A point's week is today … +6, over the days held."""

    def test_yesterday_is_not_in_the_total(self) -> None:
        """3 cm yesterday, 52 cm from today: the total is 52."""
        week = _week(_point("top", SNOWY))
        assert week.lead.total == 52.0
        assert week.lead.total_label == "52"
        assert week.lead.known_days == 7

    def test_a_gap_is_not_zero(self) -> None:
        """A day with no row is a gap, and the total sums the days held."""
        week = _week(_point("top", [0, 5, None, 10, None, None, None, None]))
        gaps = [day.is_gap for day in week.lead.days]
        assert gaps == [False, False, True, False, True, True, True, True]
        assert week.lead.total == 15.0
        assert week.lead.known_days == 2

    def test_a_null_snowfall_is_a_gap(self) -> None:
        """A row whose snowfall_sum is None holds no figure."""
        week = _week(_point("top", [0, None, 1, 1, 1, 1, 1, 1]))
        point = WeekPointInput(
            "top",
            "Top",
            3000,
            "",
            [
                *_rows([0, None, 1, 1, 1, 1, 1, 1]),
                SimpleNamespace(
                    observed_on=TODAY,
                    snowfall_sum=None,
                    precipitation_sum=None,
                    hourly=None,
                ),
            ],
        )
        assert _week(point).lead.days[1].is_gap
        assert week.lead.known_days == 6

    def test_no_day_held_has_no_total(self) -> None:
        """A point with no rows has no total, and an empty label."""
        week = _week(_point("top", [None] * 8))
        assert week.lead.total is None
        assert week.lead.total_label == ""


class TestRain:
    """A snowless day with precipitation is rain at that point."""

    def test_rain_under_a_centimetre_of_snow(self) -> None:
        """0 cm and 5 mm reads rain."""
        week = _week(_point("base", [0] * 8, rain={7}))
        assert [day.rain for day in week.lead.days] == [False] * 7 + [True]

    def test_snow_is_never_rain(self) -> None:
        """A day with snow is not rain, whatever fell besides."""
        week = _week(_point("base", [0, 0, 0, 0, 0, 0, 0, 4], rain={7}))
        assert not week.lead.days[-1].rain

    def test_a_dry_day_is_not_rain(self) -> None:
        """No precipitation, no rain."""
        week = _week(_point("base", [0] * 8))
        assert not any(day.rain for day in week.lead.days)


class TestBars:
    """One fixed scale: 20 cm fills a bar."""

    def test_heights_are_on_the_fixed_scale(self) -> None:
        """10 cm is half a bar; 20 cm or more is full and capped."""
        days = _week(_point("top", [0, 10, WEEK_FULL_CM, 35, 0, 0, 0, 0])).days
        assert days[1].height == "50%"
        assert not days[1].capped
        assert days[2].height == "100%"
        assert days[2].capped
        assert days[3].height == "100%"
        assert days[3].capped

    def test_under_a_centimetre_draws_no_bar(self) -> None:
        """0.4 cm has no bar and no label."""
        day = _week(_point("top", [0, 0.4, 0, 0, 0, 0, 0, 0])).days[1]
        assert not day.has_bar
        assert day.cm_label == ""

    def test_light_snow_is_never_a_sliver(self) -> None:
        """1 cm is drawn at the minimum height, and labelled."""
        day = _week(_point("top", [0, 1, 0, 0, 0, 0, 0, 0])).days[1]
        assert day.height == f"{MIN_BAR_PCT:g}%"
        assert day.cm_label == "1"


class TestLead:
    """The ski area's band, else Top, else the highest, else the first."""

    def test_the_ski_area_band_leads(self) -> None:
        """A point in 2,000-3,000 m leads over a Top above it."""
        week = _week(
            _point("base", SNOWY, elevation_m=1500),
            _point("mid", SNOWY, name="Ruinettes", elevation_m=2177),
            _point("top", SNOWY, name="Mont Fort", elevation_m=3292),
        )
        assert week.lead.name == "Ruinettes"

    def test_the_highest_in_the_band_leads(self) -> None:
        """Two points in the band: the higher."""
        week = _week(
            _point("mid", SNOWY, name="Mid", elevation_m=2100),
            _point("top", SNOWY, name="Top", elevation_m=2800),
        )
        assert week.lead.name == "Top"

    def test_top_leads(self) -> None:
        """Nothing in the band: the Top point leads even when lower in the list."""
        week = _week(
            _point("base", SNOWY, elevation_m=1500),
            _point("top", SNOWY, name="Mont Fort", elevation_m=3292),
        )
        assert week.lead.name == "Mont Fort"

    def test_the_highest_leads_without_a_top(self) -> None:
        """No Top: the highest point with a height."""
        week = _week(
            _point("base", SNOWY, elevation_m=1500),
            _point("mid", SNOWY, name="Ruinettes", elevation_m=2177),
        )
        assert week.lead.name == "Ruinettes"

    def test_the_first_leads_without_heights(self) -> None:
        """No heights at all: the first point."""
        week = _week(
            _point("base", SNOWY, name="Village", elevation_m=None),
            _point("mid", SNOWY, elevation_m=None),
        )
        assert week.lead.name == "Village"

    def test_rows_are_highest_first(self) -> None:
        """The card draws Top, Mid, Base."""
        week = _week(
            _point("base", SNOWY, elevation_m=1500),
            _point("mid", SNOWY, elevation_m=2177),
            _point("top", SNOWY, elevation_m=3292),
        )
        assert [point.role for point in week.rows] == ["top", "mid", "base"]

    def test_no_points_is_no_week(self) -> None:
        """A resort with no points has no week."""
        assert build_snow_week([], TODAY, NOW) is None


class TestState:
    """Of the lead's week, and every point for no snow."""

    def test_snowy(self) -> None:
        """Seven days held with snow."""
        week = _week(_point("top", SNOWY))
        assert week.state == "snowy"
        assert week.shows

    def test_no_snow_when_every_point_is_under_a_centimetre(self) -> None:
        """Every point under 1 cm over the week."""
        week = _week(
            _point("base", [5, 0, 0, 0.3, 0, 0, 0, 0]),
            _point("top", [5, 0, 0, 0.5, 0, 0, 0, 0]),
        )
        assert week.state == "no_snow"
        assert week.shows

    def test_a_gap_at_any_point_is_not_no_snow(self) -> None:
        """A dry Top with a gap lower down cannot claim a dry resort."""
        week = _week(
            _point("base", [0, 0, 0, None, 0, 0, 0, 0], elevation_m=1500),
            _point("top", [0] * 8, elevation_m=3000),
        )
        assert week.state == "snowy"
        assert week.lead.total_label == "0"

    def test_snow_at_a_lower_point_is_not_no_snow(self) -> None:
        """One point's snow keeps the week snowy."""
        week = _week(
            _point("base", [0, 0, 0, 4, 0, 0, 0, 0], elevation_m=1500),
            _point("top", [0] * 8, elevation_m=3000),
        )
        assert week.state == "snowy"

    def test_partial(self) -> None:
        """Some of the seven days missing at the lead."""
        week = _week(_point("top", [2, 4, 11, 7, None, None, None, None]))
        assert week.state == "partial"
        assert week.lead.known_days == 3
        assert week.ahead_days == 7

    def test_no_data_does_not_draw(self) -> None:
        """Only yesterday held: no day of the week, no card."""
        week = _week(_point("top", [5, None, None, None, None, None, None, None]))
        assert week.state == "no_data"
        assert not week.shows


class TestFortyEightHours:
    """The lead's 48-hour totals agree with the other surfaces."""

    def test_the_totals_match_the_strip_and_the_outlook(self) -> None:
        """last_48h is the snow strip's; next_48h the powder outlook's."""
        rows = []
        for offset in range(-1, 7):
            day = TODAY + datetime.timedelta(days=offset)
            rows.append(
                SimpleNamespace(
                    observed_on=day,
                    snowfall_sum=12.0,
                    precipitation_sum=0.0,
                    hourly=[
                        {"time": f"{day.isoformat()}T{hour:02d}:00", "snowfall": 0.5}
                        for hour in range(24)
                    ],
                    fetched_at=FETCHED,
                )
            )
        point = WeekPointInput("top", "Top", 3000, "", rows)
        week = _week(_point("base", [9] * 8, elevation_m=1500), point)
        assert week.last_48h_cm is not None
        assert week.next_48h_cm is not None
        assert week.last_48h_cm == build_snow_strip(rows, TODAY, NOW).total_48h
        assert week.next_48h_cm == outlook_from_rows(rows, NOW).total_48h_cm


class TestProvenance:
    """fetched_at and the one-line form."""

    def test_fetched_at_is_the_newest_row(self) -> None:
        """The latest fetch across every point's rows."""
        later = FETCHED + datetime.timedelta(hours=3)
        base = WeekPointInput(
            "base", "Base", 1500, "", _rows([1] * 8, fetched_at=later)
        )
        week = _week(base, _point("top", SNOWY))
        assert week.fetched_at == later

    def test_rows_without_fetched_at_have_none(self) -> None:
        """Rows that carry no fetch time give None."""
        row = SimpleNamespace(
            observed_on=TODAY, snowfall_sum=4.0, precipitation_sum=0.0, hourly=None
        )
        week = _week(WeekPointInput("top", "Top", 3000, "", [row]))
        assert week.fetched_at is None

    @pytest.mark.parametrize("method", [str, SnowWeek.to_string])
    def test_to_string(self, method: Any) -> None:
        """One line naming the last day, state and lead total."""
        week = _week(_point("top", SNOWY, name="Mont Fort"))
        assert method(week) == "snow week to 2026-12-14 snowy: Mont Fort=52"
