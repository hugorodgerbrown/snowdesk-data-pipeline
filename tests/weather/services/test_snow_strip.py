"""
tests/weather/services/test_snow_strip.py — one place's last week of snowfall.

Covers ``apps.weather.services.snow_strip.build_snow_strip`` (SNOW-1574):
the eleven-day window and its today marker, the 7-day total over the days
before today plus today up to now, the 48 h total from the hours up to now (and from the
daily sum when a row has no hours), a gap against a zero, the four states,
the fixed bar scale, and a place with no rows at all (no centroid). And
``strip_rows`` (SNOW-1750), the one query that reads the window's rows.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import Any

import pytest

from apps.public import daily_read
from apps.weather.services.snow_strip import (
    NEW_SNOW_MIN_CM,
    SnowStrip,
    build_snow_strip,
    local_today,
    strip_rows,
)
from tests.factories import LocationFactory, WeatherFactory

TODAY = datetime.date(2026, 11, 27)
ZURICH = datetime.timezone(datetime.timedelta(hours=1))
# 10:30 on the 27th, Zurich time.
NOW = datetime.datetime(2026, 11, 27, 10, 30, tzinfo=ZURICH)


@dataclass
class Row:
    """A stand-in for a ``Weather`` row: the three fields the strip reads."""

    observed_on: datetime.date
    snowfall_sum: float | None
    hourly: Any = None


def _day(offset: int) -> datetime.date:
    """Return the day ``offset`` days from TODAY."""
    return TODAY + datetime.timedelta(days=offset)


def _week(*values: float | None) -> list[Row]:
    """Return rows for today-7 … today-1 holding ``values``, oldest first."""
    return [Row(_day(i - 7), v) for i, v in enumerate(values)]


def _hours(day: datetime.date, cm: float, *, offset: bool = False) -> list[dict]:
    """Return 24 hourly entries for ``day``, each with ``cm`` of snowfall."""
    suffix = "+01:00" if offset else ""
    return [
        {"time": f"{day.isoformat()}T{h:02d}:00{suffix}", "snowfall": cm}
        for h in range(24)
    ]


def _strip(rows: list[Row]) -> SnowStrip:
    """Build the strip for ``rows`` at TODAY / NOW."""
    return build_snow_strip(rows, TODAY, NOW)


class TestWindow:
    """Eleven days, today marked."""

    def test_eleven_days_from_a_week_ago(self) -> None:
        """today-7 … today+3, oldest first."""
        strip = _strip([])
        assert [d.date for d in strip.days] == [_day(i) for i in range(-7, 4)]

    def test_the_today_marker(self) -> None:
        """Seven past days, today, three ahead."""
        kinds = [d.kind for d in _strip([]).days]
        assert kinds == ["past"] * 7 + ["today"] + ["ahead"] * 3

    def test_two_letter_weekdays(self) -> None:
        """27 Nov 2026 is a Friday."""
        (today,) = [d for d in _strip([]).days if d.kind == "today"]
        assert today.weekday == "Fr"

    def test_rows_outside_the_window_are_ignored(self) -> None:
        """A row eight days back does not reach the 7-day total."""
        strip = _strip([Row(_day(-8), 50.0), *_week(1, 1, 1, 1, 1, 1, 1)])
        assert strip.total_7d == 7

    def test_to_string(self) -> None:
        """A one-line summary names the window and the state."""
        assert "no_data" in str(_strip([]))


class TestSevenDayTotal:
    """The seven completed days before today, plus today up to now."""

    def test_the_days_ahead_are_not_counted(self) -> None:
        """Today with no hours counts whole; the days ahead do not count."""
        rows = [*_week(1, 2, 3, 4, 5, 6, 7), Row(_day(0), 40.0), Row(_day(2), 9.0)]
        strip = _strip(rows)
        assert strip.total_7d == 28 + 40
        assert strip.total_7d_label == "68"
        assert strip.days[7].cm == 40.0
        assert strip.days[9].cm == 9.0

    def test_today_counts_only_the_hours_before_now(self) -> None:
        """00:00 … 10:00 today: 11 hours of 1 cm."""
        rows = [*_week(1, 1, 1, 1, 1, 1, 1), Row(_day(0), 24.0, _hours(_day(0), 1.0))]
        assert _strip(rows).total_7d == 7 + 11

    def test_no_row_today_adds_nothing(self) -> None:
        """A week and no today: the week alone."""
        assert _strip(_week(1, 1, 1, 1, 1, 1, 1)).total_7d == 7

    def test_a_null_today_adds_nothing(self) -> None:
        """Today's row with no figure is not snow."""
        assert _strip([*_week(1, 1, 1, 1, 1, 1, 1), Row(_day(0), None)]).total_7d == 7

    def test_the_week_always_holds_the_48_hours(self) -> None:
        """Both totals end now: 3 cm over the week can never sit beside +7 in 48 h."""
        rows = [
            *_week(0, 1, 0, 0, 0, 0, 2),
            Row(_day(0), 6.0, _hours(_day(0), 0.5)),
        ]
        strip = _strip(rows)
        assert strip.total_48h is not None and strip.total_7d is not None
        assert strip.total_7d >= strip.total_48h
        assert strip.total_7d == 1 + 2 + 11 * 0.5


class TestFortyEightHours:
    """The 48 hours up to now."""

    def test_hourly_excludes_the_hours_still_to_come(self) -> None:
        """[10:30 two days ago, 10:30 today): 13 + 24 + 11 hours of 1 cm."""
        rows = [
            Row(_day(-2), 24.0, _hours(_day(-2), 1.0)),
            Row(_day(-1), 24.0, _hours(_day(-1), 1.0)),
            Row(_day(0), 24.0, _hours(_day(0), 1.0)),
        ]
        strip = _strip(rows)
        assert strip.total_48h == 48
        assert strip.total_48h_label == "48"

    def test_today_alone_stops_at_now(self) -> None:
        """Only today's hours 00:00 … 10:00 count: 11 of them."""
        strip = _strip([Row(_day(0), 24.0, _hours(_day(0), 1.0, offset=True))])
        assert strip.total_48h == 11

    def test_falls_back_to_the_daily_sum(self) -> None:
        """Yesterday has no hours: its whole-day sum counts."""
        rows = [Row(_day(-1), 6.0), Row(_day(0), 24.0, _hours(_day(0), 1.0))]
        assert _strip(rows).total_48h == 6 + 11

    def test_two_days_ago_never_counts_whole(self) -> None:
        """Most of two days ago is before the window: no daily fallback."""
        assert _strip([Row(_day(-2), 30.0)]).total_48h is None

    def test_unreadable_hours_are_skipped(self) -> None:
        """A null snowfall, a bad time or a non-dict entry adds nothing."""
        hourly = [
            {"time": f"{TODAY.isoformat()}T01:00", "snowfall": None},
            {"time": "soon", "snowfall": 5.0},
            "junk",
            {"time": f"{TODAY.isoformat()}T02:00", "snowfall": 2.0},
        ]
        assert _strip([Row(_day(0), 9.0, hourly)]).total_48h == 2

    def test_nothing_to_read(self) -> None:
        """No row in the window: None, not zero."""
        assert _strip([]).total_48h is None


class TestAlpineLocalDates:
    """The 48 h window reads rows by Alpine local date, not the caller's date."""

    def test_after_zurich_midnight_before_utc_midnight(self) -> None:
        """23:30 UTC on the 27th is 00:30 on the 28th in Zurich: that hour counts."""
        now = datetime.datetime(2026, 11, 27, 23, 30, tzinfo=datetime.UTC)
        tomorrow = _day(1)
        rows = [
            Row(tomorrow, 4.0, [{"time": f"{tomorrow}T00:00", "snowfall": 4.0}]),
        ]
        strip = build_snow_strip(rows, local_today(now), now)
        assert local_today(now) == tomorrow
        assert strip.total_48h == 4.0

    def test_local_today(self) -> None:
        """Before Zurich midnight, the local date is still the UTC date."""
        now = datetime.datetime(2026, 11, 27, 22, 30, tzinfo=datetime.UTC)
        assert local_today(now) == TODAY


class TestRecentSnow:
    """Snow in the last 48 h, whatever the week before held."""

    def test_snow_today_after_a_dry_week(self) -> None:
        """A dry week, then snow this morning: no_snow, with recent snow."""
        rows = [*_week(0, 0, 0, 0, 0, 0, 0), Row(_day(0), 6.0, _hours(_day(0), 0.5))]
        strip = _strip(rows)
        assert strip.state == "no_snow"
        assert strip.has_recent_snow

    def test_under_a_centimetre_is_not_recent_snow(self) -> None:
        """Under ``NEW_SNOW_MIN_CM`` in 48 h is not new snow."""
        rows = [Row(_day(0), 0.5, [{"time": f"{TODAY}T01:00", "snowfall": 0.5}])]
        assert not _strip(rows).has_recent_snow

    def test_no_48h_figure(self) -> None:
        """No figure at all is not recent snow."""
        assert not _strip([]).has_recent_snow


class TestGaps:
    """A day we hold no figure for is a gap, not zero."""

    def test_a_gap_and_a_zero(self) -> None:
        """No row and a null sum are gaps; 0.0 is a figure with no bar."""
        strip = _strip([Row(_day(-7), 0.0), Row(_day(-6), None)])
        zero, null, missing = strip.days[0], strip.days[1], strip.days[2]
        assert zero.cm == 0.0 and not zero.is_gap and not zero.has_bar
        assert zero.cm_label == "0"
        assert missing.is_gap and missing.cm_label == ""
        assert null.is_gap


class TestStates:
    """snowy, no_snow, partial, no_data."""

    def test_snowy(self) -> None:
        """Every day known and 1 cm or more in total."""
        assert _strip(_week(0, 0, 0, 0, 0, 0, 1.0)).state == "snowy"

    def test_no_snow_just_under_a_centimetre(self) -> None:
        """Every day known, 0.9 cm in all."""
        strip = _strip(_week(0, 0, 0.3, 0, 0.3, 0, 0.3))
        assert strip.state == "no_snow"
        assert strip.past_known == 7

    def test_partly_missing_is_partial_never_no_snow(self) -> None:
        """One gap: partial, with the total over the days held."""
        strip = _strip(_week(0, 0, None, 0, 0, 0, 0))
        assert strip.state == "partial"
        assert strip.total_7d == 0
        assert strip.past_known == 6

    def test_entirely_missing_is_no_data(self) -> None:
        """Every past day a gap, even with today known."""
        strip = _strip([*_week(*[None] * 7), Row(_day(0), 5.0)])
        assert strip.state == "no_data"
        assert strip.total_7d is None
        assert strip.total_7d_label == ""

    def test_no_centroid_is_no_data(self) -> None:
        """No rows at all: no data, every day a gap, no 48 h total."""
        strip = _strip([])
        assert strip.state == "no_data"
        assert all(d.is_gap for d in strip.days)
        assert strip.total_48h_label == ""

    def test_the_threshold_is_the_daily_reads(self) -> None:
        """One figure for new snow across the site."""
        assert NEW_SNOW_MIN_CM == daily_read.NEW_SNOW_MIN_CM


class TestScale:
    """One fixed scale: 30 cm fills a bar."""

    @pytest.mark.parametrize(
        ("cm", "height", "capped"),
        [
            (15.0, "50%", False),
            (45.0, "100%", True),
            (30.0, "100%", True),
            (1.0, "8%", False),
            (2.5, "8.3%", False),
            (0.5, "", False),
            (0.0, "", False),
        ],
    )
    def test_heights(self, cm: float, height: str, capped: bool) -> None:
        """Proportional, capped at 30 cm, 8% from 1 cm, no bar below."""
        (day,) = [d for d in _strip([Row(_day(-1), cm)]).days if d.cm is not None]
        assert day.height == height
        assert day.capped is capped
        assert day.has_bar is bool(height)


@pytest.mark.django_db
def test_strip_rows_reads_the_window_for_each_location(
    django_assert_num_queries: Any,
) -> None:
    """Seven days back to three ahead, by location, in one query."""
    here, there, other = (LocationFactory.create() for _ in range(3))
    for offset in (-8, -7, 0, 3, 4):
        WeatherFactory.create(location=here, observed_on=_day(offset))
    WeatherFactory.create(location=other, observed_on=TODAY)
    with django_assert_num_queries(1):
        rows = strip_rows({here.pk, there.pk}, TODAY)
    assert list(rows) == [here.pk]
    assert sorted(row.observed_on for row in rows[here.pk]) == [
        _day(-7),
        TODAY,
        _day(3),
    ]


@pytest.mark.django_db
def test_strip_rows_asks_nothing_for_no_location(
    django_assert_num_queries: Any,
) -> None:
    """A card with no centroid costs no query."""
    with django_assert_num_queries(0):
        assert strip_rows([], TODAY) == {}
