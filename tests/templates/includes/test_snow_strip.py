"""
tests/templates/includes/test_snow_strip.py — the Today card's snow strip,
``includes/_snow_strip.html`` (SNOW-1574).

Renders the component library's own strips (``SNOW_STRIP_VARIANTS``) and
checks each state's words and its screen-reader list: the two totals on a
snowy week, "No new snow this week" only when every day is held, the
partial week's count of days, "No snowfall figures yet", the capped "+",
gaps as dotted slots, today marked, and the past read as "forecast" to a screen reader only
(the visible label went on 1 Jan 2027).
"""

from __future__ import annotations

import re
from typing import Any

from django.template.loader import render_to_string

from apps.design_system._component_fixtures import (
    _STRIP_CAPPED,
    _STRIP_FORECAST_ONLY,
    _STRIP_NO_DATA,
    _STRIP_NO_SNOW,
    _STRIP_PARTIAL,
    _STRIP_SNOWY,
    SNOW_STRIP_VARIANTS,
    TODAY_CARD_VARIANTS,
)
from apps.weather.services.snow_strip import SnowStrip

PARTIAL = "includes/_snow_strip.html"


def render(strip: SnowStrip) -> str:
    """Render the strip, spaces collapsed."""
    return " ".join(render_to_string(PARTIAL, {"strip": strip}).split())


def totals(html: str) -> str:
    """Return the totals line's text, tags stripped."""
    match = re.search(r'data-testid="snow-strip-totals">(.*?)</p>', html)
    assert match is not None
    return " ".join(re.sub(r"<[^>]+>", " ", match.group(1)).split())


def days(html: str) -> list[str]:
    """Return each day column's opening tag."""
    return re.findall(r'<li[^>]*data-testid="snow-strip-day"[^>]*>', html)


class TestStates:
    """The words each state says."""

    def test_snowy(self) -> None:
        """Both totals: the last 48 h and the 7 days before today."""
        html = render(_STRIP_SNOWY)
        assert 'data-state="snowy"' in html
        assert totals(html) == "+14 cm last 48 h · 34 cm last 7 days"

    def test_no_snow(self) -> None:
        """Every day held and under 1 cm."""
        html = render(_STRIP_NO_SNOW)
        assert totals(html) == "No new snow this week"
        assert len(days(html)) == 11

    def test_partial_never_says_no_snow(self) -> None:
        """Gaps: the total over the days held, and how many those are."""
        html = render(_STRIP_PARTIAL)
        assert "No new snow" not in html
        assert totals(html) == "+1 cm last 48 h · 11 cm over 5 of the last 7 days"

    def test_no_data(self) -> None:
        """No figure at all: said, and the strip still draws its slots."""
        html = render(_STRIP_NO_DATA)
        assert totals(html) == "No snowfall figures yet"
        assert len(days(html)) == 11
        assert all("data-gap" in d for d in days(html))

    def test_forecast_only(self) -> None:
        """A new centroid: no data, with bars for the days ahead."""
        html = render(_STRIP_FORECAST_ONLY)
        assert totals(html) == "No snowfall figures yet"
        assert html.count('data-testid="snow-strip-bar"') == 3
        assert "bg-accent/40" in html


class TestBarColour:
    """Solid bars for the days that have passed, a lighter tint for those ahead."""

    def test_past_and_today_are_solid(self) -> None:
        """A snowy week draws solid accent bars, and none lighter."""
        html = render(_STRIP_SNOWY)
        bars = re.findall(r'class="([^"]*)"[^>]*data-testid="snow-strip-bar"', html)
        assert bars
        solid = [c for c in bars if "bg-accent " in c + " " and "bg-accent/40" not in c]
        assert solid

    def test_days_ahead_are_lighter(self) -> None:
        """Forecast-only: every bar is the lighter tint."""
        html = render(_STRIP_FORECAST_ONLY)
        bars = re.findall(r'class="([^"]*)"[^>]*data-testid="snow-strip-bar"', html)
        assert bars and all("bg-accent/40" in c for c in bars)


class TestMarkup:
    """The columns and their screen-reader list."""

    def test_today_is_marked(self) -> None:
        """One today column, eighth of eleven, shaded."""
        cols = days(render(_STRIP_SNOWY))
        assert [i for i, d in enumerate(cols) if 'data-kind="today"' in d] == [7]
        assert "bg-tag" in cols[7]

    def test_the_capped_marker(self) -> None:
        """42 cm fills its bar and carries a "+"; the reader hears why."""
        html = render(_STRIP_CAPPED)
        assert html.count('data-testid="snow-strip-capped"') == 1
        assert 'style="height: 100%"' in html
        assert "42 cm, off the scale" in html

    def test_a_gap_is_dotted_and_read_as_no_figure(self) -> None:
        """A day with no figure: a dotted baseline, "no figure" aloud."""
        html = render(_STRIP_PARTIAL)
        gaps = [d for d in days(html) if "data-gap" in d]
        assert len(gaps) == 4
        assert "border-dotted" in html
        assert html.count("no figure") == 4

    def test_the_past_is_forecast_to_a_screen_reader_only(self) -> None:
        """No visible "forecast" label; the hidden list still says so."""
        html = render(_STRIP_SNOWY)
        assert 'data-testid="snow-strip-forecast"' not in html
        assert html.count("(forecast)") == 7
        assert html.count("(today)") == 1

    def test_columns_are_hidden_from_screen_readers(self) -> None:
        """The bars are aria-hidden; a visually hidden list reads them."""
        html = render(_STRIP_SNOWY)
        assert 'class="mt-2 grid grid-cols-11' in html
        assert '<ol class="sr-only">' in html


class TestFixtures:
    """The component library shows every state, on the strip and the card."""

    def test_every_state_is_a_variant(self) -> None:
        """snowy, no_snow, partial and no_data all appear."""
        states = {v["context"]["strip"].state for v in SNOW_STRIP_VARIANTS}
        assert states == {"snowy", "no_snow", "partial", "no_data"}

    def test_every_today_card_variant_carries_a_strip(self) -> None:
        """Each Today card variant draws the strip, the waiting card too."""
        for variant in TODAY_CARD_VARIANTS:
            context: dict[str, Any] = variant["context"]
            html = render_to_string("includes/_today_card.html", context)
            assert 'data-testid="snow-strip"' in html, variant["caption"]


def test_a_dry_48_hours_has_no_plus() -> None:
    """Snow earlier in the week, none in the last 48 h: "0 cm", no "+"."""
    from apps.design_system._component_fixtures import _snow_strip

    html = render(_snow_strip([5, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]))
    assert totals(html) == "0 cm last 48 h · 5 cm last 7 days"


class TestRecentSnowAfterAQuietWeek:
    """A 48 h total is shown even when the week before says nothing."""

    def test_after_a_dry_week(self) -> None:
        """Snow since this morning after a dry week: the 48 h total, not "No new snow"."""
        import datetime

        from apps.weather.services.snow_strip import build_snow_strip

        today = datetime.date(2026, 11, 27)
        now = datetime.datetime(2026, 11, 27, 10, 0, tzinfo=datetime.UTC)
        rows = [_StubRow(today - datetime.timedelta(days=i), 0.0) for i in range(1, 8)]
        rows.append(
            _StubRow(
                today,
                8.0,
                [{"time": f"{today}T0{h}:00", "snowfall": 1.0} for h in range(4)],
            )
        )
        html = render(build_snow_strip(rows, today, now))
        assert "No new snow" not in html
        assert totals(html) == "+4 cm last 48 h · 4 cm last 7 days"

    def test_with_no_figures_for_the_week(self) -> None:
        """Snow today and no history: the 48 h total alone."""
        import datetime

        from apps.weather.services.snow_strip import build_snow_strip

        today = datetime.date(2026, 11, 27)
        now = datetime.datetime(2026, 11, 27, 10, 0, tzinfo=datetime.UTC)
        rows = [
            _StubRow(
                today,
                8.0,
                [{"time": f"{today}T0{h}:00", "snowfall": 1.0} for h in range(4)],
            )
        ]
        html = render(build_snow_strip(rows, today, now))
        assert totals(html) == "+4 cm last 48 h"


class _StubRow:
    """A stand-in for a ``Weather`` row: the three fields the strip reads."""

    def __init__(
        self, observed_on: Any, snowfall_sum: float | None, hourly: Any = None
    ) -> None:
        """Hold the row's fields."""
        self.observed_on = observed_on
        self.snowfall_sum = snowfall_sum
        self.hourly = hourly
