"""
tests/weather_site/test_snowfall.py — the weather page's snowfall table.

Snow levels from a band's top tenth, at and either side of each threshold
(1, 5 and 20 cm); unknown is no data, never none; the table's rows in band
order, a cell per day, the shown day and the snow-alert days marked.
SNOW-1698: the past days' columns first, flagged past, never an alert.
"""

from __future__ import annotations

import datetime as dt

import pytest

from apps.weather.services.climate_bands import BAND_NAMES, BANDS, NORTH, SOUTH
from apps.weather_site.services import snowfall
from apps.weather_site.services.snowfall import Level
from apps.weather_site.services.story import BandStory, DaySummary, Story
from tests.factories import StormCandidateFactory

RUN = dt.date(2026, 12, 10)
DAYS = [RUN + dt.timedelta(days=n) for n in range(7)]


def _day(day: dt.date, top: float | None = 0.0, *, points: int = 10) -> DaySummary:
    """Return a band's summary for ``day`` with this top tenth of new snow."""
    return DaySummary(
        day=day,
        points=points,
        snow_mid=0.0 if top is not None else None,
        snow_top=top,
        freezing_m=None,
        temperature_c=None,
        gust_kmh=None,
        rain_share=0.0,
    )


def _story(tops: dict[str, dict[int, float | None]] | None = None) -> Story:
    """Return a run whose bands have these tops by day offset, else 0 cm."""
    tops = tops or {}
    bands = [
        BandStory(
            band=band,
            name=BAND_NAMES[band],
            days=[
                _day(day, tops.get(band, {}).get(n, 0.0)) for n, day in enumerate(DAYS)
            ],
        )
        for band in BANDS
    ]
    return Story(run=RUN, runs=[RUN], days=DAYS, points={}, snow={}, bands=bands)


@pytest.mark.parametrize(
    ("cm", "level"),
    [
        (None, Level.NO_DATA),
        (0.0, Level.NONE),
        (0.99, Level.NONE),
        (1.0, Level.LIGHT),
        (4.99, Level.LIGHT),
        (5.0, Level.MODERATE),
        (19.99, Level.MODERATE),
        (20.0, Level.HEAVY),
        (80.0, Level.HEAVY),
    ],
)
def test_level_for(cm: float | None, level: Level) -> None:
    """Each threshold is the first value of its level."""
    assert snowfall.level_for(cm) == level


def test_the_thresholds() -> None:
    """Light from the map's dry bound, moderate from 5 cm, heavy from 20 cm."""
    assert snowfall.LIGHT_FROM_CM == 1.0
    assert (snowfall.MODERATE_FROM_CM, snowfall.HEAVY_FROM_CM) == (5.0, 20.0)


def test_unknown_is_no_data() -> None:
    """No summary, no records or no snowfall reading: no data, never none."""
    assert snowfall.day_level(None) == Level.NO_DATA
    assert snowfall.day_level(_day(RUN, 30.0, points=0)) == Level.NO_DATA
    assert snowfall.day_level(_day(RUN, None)) == Level.NO_DATA
    assert snowfall.day_level(_day(RUN, 6.0)) == Level.MODERATE


class TestTable:
    """The table's rows, cells and days."""

    def test_rows_in_band_order_a_cell_a_day(self) -> None:
        """Northern, Inner, Southern Alps; seven cells each, short names too."""
        built = snowfall.table(_story(), DAYS[1])
        assert [row.name for row in built.rows] == [
            "Northern Alps",
            "Inner Alps",
            "Southern Alps",
        ]
        assert [row.short for row in built.rows] == ["Northern", "Inner", "Southern"]
        assert all(len(row.cells) == 7 for row in built.rows)
        assert [cell.day for cell in built.rows[0].cells] == DAYS

    def test_each_cell_has_its_level_and_symbol(self) -> None:
        """A band's top tenth picks the level; a snowy level carries its icon."""
        built = snowfall.table(
            _story({NORTH: {1: 25.0, 2: 6.0}, SOUTH: {1: 2.0, 3: None}}), None
        )
        north, _inner, south = built.rows
        assert [c.level for c in north.cells[:3]] == [
            Level.NONE,
            Level.HEAVY,
            Level.MODERATE,
        ]
        assert [c.icon for c in north.cells[:3]] == [
            "",
            "heavy_snow.svg",
            "moderate_snow.svg",
        ]
        assert south.cells[1].icon == "light_snow.svg"
        assert south.cells[3].level == Level.NO_DATA

    def test_a_day_the_band_lacks_is_no_data(self) -> None:
        """A band whose run is missing a day has no data that day."""
        story = _story()
        story.bands[0].days.pop(4)
        assert snowfall.table(story, None).rows[0].cells[4].level == Level.NO_DATA

    @pytest.mark.django_db
    def test_days_mark_the_shown_day_and_snow_alerts(self) -> None:
        """One day is shown; the storm's days are snow alerts; cells run down."""
        story = _story({NORTH: {1: 25.0}})
        story.storms = [
            StormCandidateFactory.create(
                forecast_on=RUN, first_day=DAYS[1], last_day=DAYS[2]
            )
        ]
        built = snowfall.table(story, DAYS[2])
        assert [d.selected for d in built.days] == [d == DAYS[2] for d in DAYS]
        assert [d.alert for d in built.days] == [
            False,
            True,
            True,
            False,
            False,
            False,
            False,
        ]
        assert [c.level for c in built.days[1].cells] == [
            Level.HEAVY,
            Level.NONE,
            Level.NONE,
        ]


@pytest.mark.django_db
def test_past_columns_come_first_and_are_flagged() -> None:
    """SNOW-1698: past days lead the table, flagged, their cells too."""
    story = _story({NORTH: {1: 25.0}})
    yesterday = RUN - dt.timedelta(days=1)
    story.past = [yesterday]
    for band in story.bands:
        band.days.insert(0, _day(yesterday, 8.0))
    story.storms = [
        StormCandidateFactory.create(forecast_on=RUN, first_day=yesterday, last_day=RUN)
    ]
    built = snowfall.table(story, yesterday)
    assert [d.day for d in built.days] == [yesterday, *DAYS]
    assert [d.past for d in built.days] == [True] + [False] * 7
    assert built.days[0].selected
    assert built.days[0].alert is False
    assert built.days[1].alert is True
    assert all(row.cells[0].past and not row.cells[1].past for row in built.rows)
    assert [c.level for c in built.days[0].cells] == [Level.MODERATE] * 3
