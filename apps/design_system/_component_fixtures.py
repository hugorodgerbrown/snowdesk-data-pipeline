"""
apps/design_system/_component_fixtures.py — Synthetic context for the component library.

Hand-curated variant fixtures consumed by ``kind="components"`` panels in
the design-system page at ``/_components/``. Each component gets a
``<COMPONENT>_VARIANTS`` tuple of context dicts (``BUTTON_VARIANTS``,
``CHIP_VARIANTS``, ``DAY_WINDOWS_VARIANTS``, …) ready to feed straight to its
partial via ``{% include partial with **variant.context %}``.

Lives outside ``design_tokens.py`` so the registry stays free of
data-construction logic — token panels iterate the registry, component
panels iterate these fixtures.

The leading underscore in the filename follows the project convention for
staff-only / internal modules, signalling that nothing in here is a public
import surface.
"""

from __future__ import annotations

import dataclasses
import datetime
import json
import math
import pathlib
from types import SimpleNamespace
from typing import Any

from django import forms
from django.utils.functional import lazy

from apps.bulletins.services.day_summary import summary_for
from apps.core.admin_urls import admin_url
from apps.public.daily_read import (
    LEVELS,
    CountryRead,
    DailyRead,
    DayColumn,
    present_daily_read,
)
from apps.public.guidance import load_field_guidance
from apps.public.templatetags.components import input_classes, select_classes
from apps.routes.models import Route
from apps.weather.services.day_strips import build_day_strips
from apps.weather.services.hourly_chart import build_hourly_chart
from apps.weather.services.snow_depth import SnowDepth
from apps.weather.services.snow_strip import SnowStrip, build_snow_strip
from apps.weather.services.snow_week import SnowWeek, WeekPointInput, build_snow_week
from apps.weather.services.weather_display import weather_icon_filename

# String constants for elevation bound type — mirror ``apps.public.views`` so the
# template filter (``elevation_icon``) sees the same strings without coupling
# this fixture module to the large ``views`` module.
_ELEVATION_LOWER = "LOWER"
_ELEVATION_UPPER = "UPPER"
_ELEVATION_BOTH = "BOTH"


@dataclasses.dataclass(frozen=True)
class _ElevationBounds:
    """Minimal elevation bounds stub for component-library fixtures.

    Mirrors the public-side :class:`~apps.public.bulletin_panels.ElevationBounds` just
    enough to satisfy the ``_rating_block.html`` template and the
    ``elevation_icon`` filter — without importing from the large
    ``apps.public.views`` module.

    Boolean-truthy when ``display`` is non-empty, matching the behaviour
    of the production dataclass.
    """

    lower: str
    upper: str
    display: str
    bound_type: str

    def __bool__(self) -> bool:
        """Return True when the bound has a displayable value."""
        return bool(self.display)


# Day-windows panel (SNOW-107) ---------------------------------------------
# Mirrors the dict shape produced by ``_build_day_windows`` in
# ``apps/public/bulletin_panels.py``. Labels and numbers below mirror
# ``DANGER_PANEL_META`` in the same module — copied verbatim so the fixture
# stays self-contained and doesn't reach into a non-public symbol. Pill labels
# mirror
# ``_DAY_WINDOW_PILL_LABELS`` (no rebadging here — we set them directly).

_DAY_WINDOW_LEVEL_META: dict[str, dict[str, str]] = {
    "low": {"label": "Low", "number": "1"},
    "moderate": {"label": "Moderate", "number": "2"},
    "considerable": {"label": "Considerable", "number": "3"},
    "high": {"label": "High", "number": "4"},
    "very_high": {"label": "Very high", "number": "5"},
}


def _make_window(
    period: str,
    level_key: str,
    pill_label: str,
    modifier: str = "",
    caption: str = "",
    bound_type: str = "",
) -> dict[str, Any]:
    """Build one day-window row dict for the component-library fixture.

    Pass ``bound_type`` (``"LOWER"`` = above a pivot, ``"UPPER"`` = below)
    for a banded row — it attaches an ``elevation_bounds`` namespace so the
    ``elevation_icon`` filter renders the mountain glyph (SNOW-298). Single
    rows leave it unset, matching ``_build_day_windows`` output.
    """
    meta = _DAY_WINDOW_LEVEL_META[level_key]
    row: dict[str, Any] = {
        "type": period,
        "level_key": level_key,
        "level_css": level_key.replace("_", "-"),
        "level_label": meta["label"],
        "level_number": f"{meta['number']}{modifier}",
        "caption": caption,
        "pill_label": pill_label,
    }
    if bound_type:
        # elevation_icon only reads .bound_type; a lightweight namespace
        # keeps the fixture self-contained (no import of the views dataclass).
        row["elevation_bounds"] = SimpleNamespace(bound_type=bound_type)
    return row


def _build_day_windows_variants() -> tuple[dict[str, Any], ...]:
    """Build the day-windows variant matrix.

    Seven stacked variants:

    * **All-day, level grid** — five synthetic ``all_day`` rows stepping
      ``low → very_high`` so tile + label contrast is reviewable across the
      whole EAWS scale on one screen.  Not a realistic bulletin (real
      bulletins have at most two windows) — a comparison harness.
    * **All-day with sublevel modifier** — one ``all_day`` row at
      considerable with a ``−`` modifier (badge reads ``3−``).
    * **Cross-category later** — ``all_day`` low + ``later`` moderate,
      the most common two-row shape in the bulletin sample.
    * **Within-category later** — ``all_day`` considerable−  + ``later``
      considerable (badge differential shows the intra-band rise).
    * **Numeric-pivot bands** — two ``all_day`` rows split by elevation,
      ``considerable`` below 2500 m and ``moderate`` above, each carrying the
      mountain elevation glyph. Represents Météo-France / ALBINA style
      banded bulletins (SNOW-298). Re-purposes the previous "MF elevation
      split" fixture.
    * **Treeline-pivot bands** — two ``all_day`` rows using "below treeline"
      and "above treeline" captions (ALBINA treeline-pivot style).
    * **Considerable below / high above bands** — higher-severity banded
      pair to exercise the orange → red tile colouring.
    """
    all_day_grid = [
        _make_window("all_day", "low", "All day"),
        _make_window("all_day", "moderate", "All day"),
        _make_window("all_day", "considerable", "All day"),
        _make_window("all_day", "high", "All day"),
        _make_window("all_day", "very_high", "All day"),
    ]
    all_day_sublevel = [
        _make_window("all_day", "considerable", "All day", modifier="-"),
    ]
    cross_category = [
        _make_window("all_day", "low", "All day"),
        _make_window("later", "moderate", "Later"),
    ]
    within_category = [
        _make_window("all_day", "considerable", "All day", modifier="-"),
        _make_window("later", "considerable", "Later"),
    ]
    # Numeric-pivot bands: considerable below 2500 m / moderate above 2500 m.
    # Re-purposed from the previous "MF elevation split" fixture. Lower band
    # first (below → UPPER bound), then upper band (above → LOWER bound).
    numeric_pivot_bands = [
        _make_window(
            "all_day",
            "considerable",
            "All day",
            caption="below 2500 m",
            bound_type="UPPER",
        ),
        _make_window(
            "all_day", "moderate", "All day", caption="above 2500 m", bound_type="LOWER"
        ),
    ]
    # Treeline-pivot bands: low below treeline / considerable above treeline.
    treeline_pivot_bands = [
        _make_window(
            "all_day", "low", "All day", caption="below treeline", bound_type="UPPER"
        ),
        _make_window(
            "all_day",
            "considerable",
            "All day",
            caption="above treeline",
            bound_type="LOWER",
        ),
    ]
    # Higher-severity pair: considerable below / high above.
    high_severity_bands = [
        _make_window(
            "all_day",
            "considerable",
            "All day",
            caption="below 2200 m",
            bound_type="UPPER",
        ),
        _make_window(
            "all_day", "high", "All day", caption="above 2200 m", bound_type="LOWER"
        ),
    ]
    return (
        {
            "caption": "All day · five EAWS levels",
            "context": {"day_windows": all_day_grid},
        },
        {
            "caption": "All day · sublevel modifier (3−)",
            "context": {"day_windows": all_day_sublevel},
        },
        {
            "caption": "Cross-category later · low → moderate",
            "context": {"day_windows": cross_category},
        },
        {
            "caption": "Within-category later · considerable− → considerable",
            "context": {"day_windows": within_category},
        },
        {
            "caption": "Numeric-pivot bands · considerable / moderate at 2500 m",
            "context": {"day_windows": numeric_pivot_bands},
        },
        {
            "caption": "Treeline bands · low below / considerable above treeline",
            "context": {"day_windows": treeline_pivot_bands},
        },
        {
            "caption": "High-severity bands · considerable below 2200 m / high above",
            "context": {"day_windows": high_severity_bands},
        },
    )


DAY_WINDOWS_VARIANTS: tuple[dict[str, Any], ...] = _build_day_windows_variants()


# Season calendar variants (SNOW-1158) --------------------------------------
# The one season calendar (public/partials/_season_calendar.html), drawn from
# synthetic SeasonGrids reshaped by the real build_season_months. The
# "season-calendar" entry shows the three ways the pages render it; the
# "season-cell" entry one month holding every cell state, unlinked and
# linked. No database access.

# The design board's season, one character per day: "-" no bulletin, "1"–"5"
# a level, "m" a moderate/considerable day. Nov 2025 – Apr 2026.
_SEASON_BOARD: tuple[str, ...] = (
    "-" + "2" * 4 + "-" * 10 + "1" + "2" * 7 + "3" * 6 + "2",
    "2" * 6 + "3" * 4 + "2" * 18 + "1" * 3,
    "1" * 2 + "2" * 5 + "3" + "4" * 3 + "3" * 20,
    "3" * 10 + "4" * 3 + "3" * 2 + "4" * 6 + "3" * 7,
    "2" * 14 + "3" + "2" * 10 + "3" * 3 + "2" * 3,
    "3" * 2
    + "2" * 3
    + "m" * 2
    + "3"
    + "m" * 4
    + "3" * 2
    + "m" * 5
    + "2" * 3
    + "3" * 3
    + "2" * 5,
)
_SEASON_BOARD_KEYS: dict[str, str] = {
    "1": "low",
    "2": "moderate",
    "3": "considerable",
    "4": "high",
    "5": "very_high",
}


def _synthetic_grid(cells: list[Any]) -> Any:
    """Pack synthetic cells into a ``SeasonGrid`` of Monday-first weeks."""
    from apps.public.season_calendar import SeasonGrid

    lead = cells[0].date.weekday()
    flat: list[Any] = [None] * lead + cells
    while len(flat) % 7:
        flat.append(None)
    columns = [tuple(flat[i : i + 7]) for i in range(0, len(flat), 7)]
    return SeasonGrid(columns=columns, month_labels=[""] * len(columns))


def _board_cell(date: datetime.date, char: str) -> Any:
    """Build one synthetic ``SeasonCell`` from a board character."""
    from apps.public.season_calendar import SeasonCell

    if char == "-":
        return SeasonCell(
            date=date,
            min_rating_key="no_rating",
            max_rating_key="no_rating",
            subdivision="",
            has_bulletin=False,
        )
    if char == "m":
        return SeasonCell(
            date=date,
            min_rating_key="moderate",
            max_rating_key="considerable",
            subdivision="",
            has_bulletin=True,
        )
    key = _SEASON_BOARD_KEYS[char]
    return SeasonCell(
        date=date,
        min_rating_key=key,
        max_rating_key=key,
        subdivision="",
        has_bulletin=True,
    )


def _build_season_calendar_variants() -> tuple[dict[str, Any], ...]:
    """Build the season calendar's three page variants for the library.

    A finished run of bulletins (today ringed, SNOW-1163), the same run so
    far (today ringed, the rest of the month "not yet") — both the unlinked
    calendar the help page draws — and the bulletin page's linked one.
    Grid-only since SNOW-1431: the months drawn run from the first bulletin
    to the later of the last bulletin and tomorrow.

    Returns:
        The variants, each a context for ``_season_calendar_demo.html``.

    """
    from apps.public.season_calendar import (
        build_season_months,
        summarise_season,
    )

    cells: list[Any] = []
    for offset, row in enumerate(_SEASON_BOARD):
        month = 11 + offset
        first = datetime.date(2025 + (month - 1) // 12, (month - 1) % 12 + 1, 1)
        cells += [
            _board_cell(first + datetime.timedelta(days=i), char)
            for i, char in enumerate(row)
        ]
    full = _synthetic_grid(cells)
    finished_today = datetime.date(2026, 4, 29)

    so_far_today = datetime.date(2026, 1, 14)
    so_far = _synthetic_grid([c for c in cells if c.date <= so_far_today])

    region = SimpleNamespace(canonical_region_id="CH-4115", name_slug="verbier")
    return (
        {
            "caption": "Not linked — a finished run, today ringed",
            "context": {
                "season_months": build_season_months(
                    full,
                    finished_today,
                    ring_date=finished_today,
                ),
                "season_summary": summarise_season(full),
                "linked": False,
            },
        },
        {
            "caption": "Not linked — the run so far, today ringed, rest not yet",
            "context": {
                "season_months": build_season_months(
                    so_far,
                    so_far_today,
                    ring_date=so_far_today,
                ),
                "season_summary": summarise_season(so_far),
                "linked": False,
            },
        },
        {
            "caption": "Bulletin page — linked days (JS rings the page's day)",
            "context": {
                "season_months": build_season_months(full, finished_today),
                "season_summary": summarise_season(full),
                "linked": True,
                "region": region,
            },
        },
    )


SEASON_CALENDAR_VARIANTS: tuple[dict[str, Any], ...] = _build_season_calendar_variants()


def _build_season_cell_variants() -> tuple[dict[str, Any], ...]:
    """Build one month holding every season-calendar cell state.

    No bulletin, the five levels, the three ways a day holds two levels
    (an afternoon rise in min/max, an AM/PM split, an ALBINA band split —
    all drawn as one "split" cell, peak on the right), the ring, and the
    days after today ("not yet"). Unlinked and linked.

    Returns:
        The two variants, each a context for ``_season_calendar_demo.html``.

    """
    from apps.public.season_calendar import (
        SeasonCell,
        build_season_months,
        summarise_season,
    )

    first = datetime.date(2026, 1, 1)
    today = datetime.date(2026, 1, 12)

    def day(n: int) -> datetime.date:
        return first + datetime.timedelta(days=n - 1)

    cells: list[Any] = [
        _board_cell(day(1), "-"),
        _board_cell(day(2), "1"),
        _board_cell(day(3), "2"),
        _board_cell(day(4), "3"),
        _board_cell(day(5), "4"),
        _board_cell(day(6), "5"),
        _board_cell(day(7), "m"),
        SeasonCell(
            date=day(8),
            min_rating_key="considerable",
            max_rating_key="high",
            subdivision="",
            has_bulletin=True,
            am_rating_key="considerable",
            pm_rating_key="high",
        ),
        SeasonCell(
            date=day(9),
            min_rating_key="low",
            max_rating_key="considerable",
            subdivision="",
            has_bulletin=True,
            source="ALBINA",
            bands=[
                {
                    "band_id": "above-2200",
                    "label": "Above 2200 m",
                    "rating_key": "considerable",
                    "time_period": "all_day",
                },
                {
                    "band_id": "below-2200",
                    "label": "Below 2200 m",
                    "rating_key": "low",
                    "time_period": "all_day",
                },
            ],
        ),
        _board_cell(day(10), "2"),
        _board_cell(day(11), "3"),
        _board_cell(day(12), "3"),
    ]
    grid = _synthetic_grid(cells)
    months = build_season_months(grid, today, ring_date=today)
    region = SimpleNamespace(canonical_region_id="CH-4115", name_slug="verbier")
    return (
        {
            "caption": "Every cell state — unlinked (role=img, short key)",
            "context": {
                "season_months": months,
                "season_summary": summarise_season(grid),
                "linked": False,
            },
        },
        {
            "caption": "Every cell state — linked (bulletin page, full key)",
            "context": {
                "season_months": months,
                "season_summary": summarise_season(grid),
                "linked": True,
                "region": region,
            },
        },
    )


SEASON_CELL_VARIANTS: tuple[dict[str, Any], ...] = _build_season_cell_variants()


# Button variants (SNOW-200) ------------------------------------------------
# Covers all three visual variants × both sizes, plus a full-width example.

BUTTON_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Primary · standard",
        "context": {
            "label": "View a sample bulletin →",
            "href": "#",
            "variant": "primary",
            "size": "standard",
        },
    },
    {
        "caption": "Primary · compact",
        "context": {
            "label": "Save route",
            "variant": "primary",
            "size": "compact",
        },
    },
    {
        "caption": "Secondary · standard",
        "context": {
            "label": "Explore the map →",
            "href": "#",
            "variant": "secondary",
            "size": "standard",
        },
    },
    {
        "caption": "Secondary · compact",
        "context": {
            "label": "Explore the map",
            "href": "#",
            "variant": "secondary",
            "size": "compact",
        },
    },
    {
        "caption": "Ghost · standard",
        "context": {
            "label": "Sign in with a passkey",
            "variant": "ghost",
            "size": "standard",
        },
    },
    {
        "caption": "Ghost · compact",
        "context": {
            "label": "Add a passkey for this device",
            "variant": "ghost",
            "size": "compact",
        },
    },
    {
        "caption": "Destructive · compact",
        "context": {
            "label": "Delete account",
            "variant": "destructive",
            "size": "compact",
        },
    },
    {
        "caption": "Accent · compact — saving somebody else's object",
        "context": {
            "label": "Join this trip",
            "variant": "accent",
            "size": "compact",
        },
    },
    {
        "caption": "Primary · full width",
        "context": {
            "label": "Yes, delete my account",
            "variant": "primary",
            "size": "standard",
            "full_width": True,
        },
    },
)


# Card variants (SNOW-200) ---------------------------------------------------
# One per real-world padding value used across the codebase.

CHIP_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Default — neutral filled (category label, EAWS matrix chips)",
        "context": {
            "text": "Wind slab",
            "data_testid": "category-pill",
        },
    },
    {
        "caption": "variant=time — outlined ghost pill for time-period labels",
        "context": {
            "text": "All day",
            "variant": "time",
            "data_testid": "day-window-pill",
        },
    },
    {
        "caption": "variant=time · Later",
        "context": {
            "text": "Later",
            "variant": "time",
        },
    },
    {
        "caption": "variant=time · Morning",
        "context": {
            "text": "Morning",
            "variant": "time",
        },
    },
    {
        "caption": "variant=fact — a measurement, with its unit as written",
        "context": {
            "text": "443 m above critical height",
            "variant": "fact",
        },
    },
)


CARD_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "p-4 — compact passkey card",
        "context": {
            "title": "My MacBook Pro",
            "body": "Last used 14 January 2026",
            "padding": "p-4",
        },
    },
    {
        "caption": "px-5 py-4 — info banner / welcome card",
        "context": {
            "title": "Your route is saved.",
            "body": "It is on the map's routes panel, and is yours alone.",
            "padding": "px-5 py-4",
        },
    },
    {
        "caption": "p-6 — register CTA card (default)",
        "context": {
            "title": "Create a Snowdesk account",
            "body": (
                "Enter your email address and we'll send you a link to verify it."
            ),
            "padding": "p-6",
        },
    },
    {
        "caption": "px-6 py-8 — empty-state card",
        "context": {
            "title": "You haven't saved any routes yet.",
            "body": "",
            "padding": "px-6 py-8",
            "center": True,
        },
    },
    {
        "caption": "p-8 — status page card (centred)",
        "context": {
            "title": "Check your inbox",
            "body": ("We've sent you a link to sign in. It expires in 24 hours."),
            "padding": "p-8",
            "center": True,
        },
    },
)


# Status page variants (SNOW-200) -------------------------------------------
# Rendered via the _status_page_demo.html wrapper template.


_CLOCKWISE = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")


# The shared aspect-and-elevation component (includes/_aspect_elevation.html):
# both layouts, and each branch of alert_wording.aspect_summary — a short
# list, a named gap, all aspects, and a band with no aspects.
def _band(display: str, bound_type: str, lower: str = "", upper: str = "") -> Any:
    """Return an elevation-bounds stub for the aspect-elevation fixtures."""
    return _ElevationBounds(
        lower=lower, upper=upper, display=display, bound_type=bound_type
    )


# SNOW-1606: one question to an assistant and its answer from Snowdesk, as
# the /claude/ page draws its examples. The body is a template path; these
# two use the page's own example bodies, one with a picture fed by figures
# (the week of danger tiles) and one with only an image.
_ASSISTANT_TREND_DAYS: list[dict[str, Any]] = [
    {
        "date": datetime.date(2026, 11, 25) + datetime.timedelta(days=offset),
        "rating": {"max_rating": level, "max_subdivision": None},
    }
    for offset, level in enumerate(
        ["considerable", "considerable"] + ["moderate"] * 5,
    )
]

ASSISTANT_EXCHANGE_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "An answer with a picture: the week's danger tiles",
        "context": {
            "question": "Is the danger rising or falling in Verbier?",
            "tools": "get_danger_trend",
            "body_template": "public/claude/_example_trend.html",
            "source": "SLF bulletins · Martigny–Verbier (CH-4115) · 25 Nov – 1 Dec",
            "trend_days": _ASSISTANT_TREND_DAYS,
        },
    },
    {
        "caption": "An answer drawn in the chat: the danger map",
        "context": {
            "question": "Show me the danger map for the Valais",
            "tools": "show_danger_map",
            "body_template": "public/claude/_example_map.html",
            "source": "Interactive map · SLF bulletins · Valais (CH-4) · 1 Dec",
        },
    },
)


ASPECT_ELEVATION_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Five to seven aspects name the gap; above a height",
        "context": {
            "aspects": ["N", "NE", "E", "SE", "W", "NW"],
            "elevation": _band("above 2,600 m", _ELEVATION_LOWER, lower="2600"),
        },
    },
    {
        "caption": "Up to four aspects are listed; between two heights",
        "context": {
            "aspects": ["SE", "S", "SW"],
            "elevation": _band(
                "1,800–2,400 m", _ELEVATION_BOTH, lower="1800", upper="2400"
            ),
        },
    },
    {
        "caption": "All eight; below a height",
        "context": {
            "aspects": list(_CLOCKWISE),
            "elevation": _band("below 2,200 m", _ELEVATION_UPPER, upper="2200"),
        },
    },
    {
        "caption": "A band with no aspects draws no rose",
        "context": {
            "aspects": [],
            "elevation": _band("above treeline", _ELEVATION_LOWER, lower="treeline"),
        },
    },
    {
        "caption": "Aspects with no band draw no mountain",
        "context": {"aspects": ["N", "NE"], "elevation": None},
    },
    {
        "caption": "Today card: with a title above",
        "context": {
            "aspects": ["W", "NW", "N", "NE", "E"],
            "elevation": _band("below 2,600 m", _ELEVATION_UPPER, upper="2600"),
            "title": "Wet snow",
        },
    },
)


# SNOW-1574: a place's last week of snowfall, as build_snow_strip makes it
# from a centroid's Weather rows. Each list is today-7 … today+3, one cm (or
# None for a day we hold no figure for) per day; today is the eighth.
_STRIP_TODAY = datetime.date(2026, 11, 16)
_STRIP_NOW = datetime.datetime(
    2026, 11, 16, 10, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=1))
)


def _snow_strip(cms: list[float | None]) -> SnowStrip:
    """Return the strip for eleven days of snowfall, today-7 first."""
    rows = [
        SimpleNamespace(
            observed_on=_STRIP_TODAY + datetime.timedelta(days=offset - 7),
            snowfall_sum=cm,
            hourly=None,
        )
        for offset, cm in enumerate(cms)
    ]
    return build_snow_strip(rows, _STRIP_TODAY, _STRIP_NOW)


_STRIP_SNOWY = _snow_strip([0, 2, 0, 0, 6, 12, 10, 4, 8, 15, 3])
_STRIP_CAPPED = _snow_strip([0, 0, 5, 42, 18, 0, 0, 0, 1, 0, 0])
_STRIP_NO_SNOW = _snow_strip([0, 0, 0.2, 0, 0, 0.3, 0, 0, 0, 2, 0])
_STRIP_PARTIAL = _snow_strip([3, None, None, 0, 7, 0, 1, 0, 0, None, None])
_STRIP_NO_DATA = _snow_strip([None] * 11)
_STRIP_FORECAST_ONLY = _snow_strip([None] * 7 + [0, 6, 14, 2])

SNOW_STRIP_VARIANTS: tuple[dict[str, Any], ...] = (
    {"caption": "Snowy: both totals, today marked", "context": {"strip": _STRIP_SNOWY}},
    {
        "caption": "30 cm or more fills the bar and carries a +",
        "context": {"strip": _STRIP_CAPPED},
    },
    {
        "caption": "Every day held, under 1 cm: no new snow",
        "context": {"strip": _STRIP_NO_SNOW},
    },
    {
        "caption": "Days with no figure are gaps, never no new snow",
        "context": {"strip": _STRIP_PARTIAL},
    },
    {"caption": "No figures at all", "context": {"strip": _STRIP_NO_DATA}},
    {
        "caption": "A new centroid: only the days ahead",
        "context": {"strip": _STRIP_FORECAST_ONLY},
    },
    {
        "caption": "In the map's place sheet: the point is named",
        "context": {"strip": _STRIP_SNOWY, "place": "Mont Fort, 3,300 m"},
    },
)


# SNOW-1636: a resort's snow this week, as build_snow_week makes it from its
# forecast points' Weather rows. Each list is yesterday … today+6, one cm (or
# None for a day we hold no figure for) per day; rain lists the days with
# rain at the point.
_WEEK_TODAY = datetime.date(2026, 12, 8)
_WEEK_NOW = datetime.datetime(
    2026, 12, 8, 13, 5, tzinfo=datetime.timezone(datetime.timedelta(hours=1))
)


def _spread_hourly(day: datetime.date, cm: float | None) -> list[dict[str, Any]] | None:
    """Return ``cm`` spread evenly over the day's hours, as Open-Meteo's series."""
    if cm is None:
        return None
    return [
        {"time": f"{day.isoformat()}T{hour:02d}:00", "snowfall": cm / 24}
        for hour in range(24)
    ]


def _snow_week(
    points: list[tuple[str, str, int, list[float | None], set[int]]],
) -> SnowWeek | None:
    """Return the week for (role, name, height, cms, rain days) points."""
    return build_snow_week(
        [
            WeekPointInput(
                role=role,
                name=name,
                elevation_m=height,
                url="/weather/verbier/",
                rows=[
                    SimpleNamespace(
                        observed_on=_WEEK_TODAY + datetime.timedelta(days=offset - 1),
                        snowfall_sum=cm,
                        precipitation_sum=4.0 if offset in rain else 0.0,
                        hourly=_spread_hourly(
                            _WEEK_TODAY + datetime.timedelta(days=offset - 1), cm
                        ),
                        fetched_at=_WEEK_NOW,
                    )
                    for offset, cm in enumerate(cms)
                ],
            )
            for role, name, height, cms, rain in points
        ],
        _WEEK_TODAY,
        _WEEK_NOW,
    )


_WEEK_SNOWY = _snow_week(
    [
        ("base", "Verbier village", 1494, [0, 0, 2, 10, 9, 0, 0, 0], {7}),
        ("mid", "Ruinettes", 2177, [1, 0, 3, 14, 19, 0, 2, 4], set()),
        ("top", "Mont Fort", 3292, [3, 0, 4, 18, 13, 0, 2, 15], set()),
    ]
)
_WEEK_CAPPED = _snow_week(
    [
        ("base", "Village", 1500, [0, 5, 12, 8, 0, 0, 0, 0], set()),
        ("top", "Summit", 3000, [0, 12, 35, 22, 4, 0, 0, 0], set()),
    ]
)
_WEEK_NO_SNOW = _snow_week(
    [
        ("base", "Village", 1500, [0, 0, 0, 0, 0.2, 0, 0, 0], {3, 4}),
        ("top", "Summit", 2800, [0, 0, 0, 0, 0.4, 0, 0, 0], set()),
    ]
)
_WEEK_PARTIAL = _snow_week(
    [
        ("base", "Village", 1500, [0, 2, 6, 3, None, None, None, None], set()),
        ("top", "Summit", 2800, [2, 4, 11, 7, None, None, None, None], set()),
    ]
)

SNOW_WEEK_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Snowy: the Top's total leads; rain in the village",
        "context": {"snow_week": _WEEK_SNOWY},
    },
    {
        "caption": "20 cm or more fills the bar and carries a +",
        "context": {"snow_week": _WEEK_CAPPED},
    },
    {
        "caption": "Under 1 cm everywhere: no snow forecast",
        "context": {"snow_week": _WEEK_NO_SNOW},
    },
    {
        "caption": "Days with no figure are gaps; the total is at least",
        "context": {"snow_week": _WEEK_PARTIAL},
    },
)

# SNOW-1507: one Today card, as apps.public.today_body.build_today_body hands
# it to includes/_today_card.html — on the Today page and in the map's Today
# card alike: a place with its bulletin, a place still waiting, a trip, and
# the same place over the map, whose header opens it in place.
_TODAY_CARD_ROW: dict[str, Any] = {
    "label": "Verbier",
    "url": "/map/?d=2026-11-16#CH-4115",
    "region_id": "CH-4115",
    "trip_url": "",
    "rating": {"max_rating": "considerable", "max_subdivision": "+"},
    "missing": "",
    "level": "Considerable",
    "trend": "up from Moderate",
    "problems": [
        {
            "name": "Wind slab",
            "aspects": ["N", "NE", "E"],
            "elevation": _band("above 2,200 m", _ELEVATION_LOWER, lower="2200"),
            "period": "",
        },
    ],
    "new_snow": "20 cm new snow forecast.",
    "snow_strip": _STRIP_SNOWY,
    "provenance": "SLF · released Sun 17:00 · valid to Mon 17:00",
}

TODAY_CARD_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "The only card: always open, no fold",
        "solo": True,
        "context": {"row": _TODAY_CARD_ROW},
    },
    {
        "caption": "One of several: folded to its header (SNOW-1577)",
        "solo": True,
        "context": {"row": _TODAY_CARD_ROW, "card_count": 3},
    },
    {
        "caption": "One of several, opened in place",
        "solo": True,
        "context": {"row": _TODAY_CARD_ROW, "card_count": 3, "is_open": True},
    },
    {
        "caption": "Still waiting for tomorrow's bulletin",
        "solo": True,
        "context": {
            "row": {
                "label": "Obere Leventina",
                "url": "/map/?d=2026-11-16#CH-2223",
                "region_id": "CH-2223",
                "trip_url": "",
                "rating": None,
                "missing": "Monday's bulletin isn't out yet.",
                "snow_strip": _STRIP_SNOWY,
            }
        },
    },
    {
        "caption": "A trip on the day opens the trip",
        "solo": True,
        "context": {
            "row": {
                **_TODAY_CARD_ROW,
                "label": "Mont Fort loop",
                "trip_url": "/trips/00000000-0000-0000-0000-000000000000/",
            }
        },
    },
    {
        "caption": "Over the map: the header opens the region in place",
        "solo": True,
        "context": {"row": _TODAY_CARD_ROW, "in_map": True},
    },
    *(
        {
            "caption": f"Snow strip: {caption}",
            "solo": True,
            "context": {"row": {**_TODAY_CARD_ROW, "snow_strip": strip}},
        }
        for caption, strip in (
            ("a big dump, capped", _STRIP_CAPPED),
            ("no new snow this week", _STRIP_NO_SNOW),
            ("some days missing", _STRIP_PARTIAL),
            ("no figures yet", _STRIP_NO_DATA),
            ("only the forecast ahead", _STRIP_FORECAST_ONLY),
        )
    ),
)


# SNOW-1454: the homepage's 3D card, as views.home hands it the map URL. It
# ships dark (only readers in map_3d see it), so this is where it can be
# seen before the flag turns on.
HOME_3D_CARD_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Under the hero, for a reader who can open the map in 3D",
        "solo": True,
        "context": {
            "map_3d_url": "/map/?mode=terrain&view=3d&at=7.748,46.012,10.9,72,197",
        },
    },
)


# SNOW-1357 / SNOW-1526: the homepage's daily read, built as present_daily_read()
# builds it, so the variants carry the real chart geometry. Off season there is
# no read and the homepage leaves the section out, so there is no empty variant.
def _daily_read_variant(
    day: datetime.date,
    countries: list[
        tuple[str, str, str | None, int, int, list[dict[str, int]], list[int]]
    ],
) -> dict[str, Any]:
    """
    Return one daily-read variant's ``daily_read`` context.

    Args:
        day: The read's day.
        countries: One ``(code, peak, problem, problem_count, total, days,
            snow)`` per country: ``days`` is 14 ``{level: regions}`` dicts,
            oldest first, and ``snow`` the 14 new-snow counts.

    Returns:
        present_daily_read()'s dict.

    """
    reads = []
    for code, peak, problem, problem_count, total, days, snow in countries:
        history = tuple(
            DayColumn(
                date=day - datetime.timedelta(days=13 - i),
                levels=tuple((k, levels[k]) for k in LEVELS if levels.get(k)),
                new_snow=snow[i],
            )
            for i, levels in enumerate(days)
        )
        today = history[-1]
        reads.append(
            CountryRead(
                country=code,
                rated_count=today.rated,
                peak_level=peak,
                peak_count=dict(today.levels).get(peak, 0),
                top_problem=problem,
                top_problem_count=problem_count,
                region_total=total,
                history=history,
                sources=(_FIXTURE_SOURCES.get(code, "SLF"),),
            )
        )
    stored = datetime.datetime.combine(day, datetime.time(6, 12), tzinfo=datetime.UTC)
    providers = tuple((source, stored) for source in ("SLF", "METEOFRANCE", "ALBINA"))
    return present_daily_read(  # type: ignore[return-value]
        DailyRead(day=day, countries=tuple(reads), providers=providers)
    )


# The provider each fixture country's chip names on its own panel.
_FIXTURE_SOURCES: dict[str, str] = {
    "CH": "SLF",
    "FR": "METEOFRANCE",
    "AT": "ALBINA",
    "IT": "ALBINA",
}


_EMPTY: dict[str, int] = {}
_CH_EARLY_SEASON = [_EMPTY] * 8 + [
    {"low": 33, "moderate": 61},
    {"moderate": 94},
    _EMPTY,
    _EMPTY,
    {"low": 35, "moderate": 71},
    {"low": 10, "moderate": 73, "considerable": 26},
]


DAILY_READ_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Early season — four days of bulletins in fourteen",
        "solo": True,
        "context": {
            "map_url": "/map/",
            "daily_read": _daily_read_variant(
                datetime.date(2026, 11, 17),
                [
                    (
                        "CH",
                        "considerable",
                        "persistent_weak_layers",
                        99,
                        149,
                        _CH_EARLY_SEASON,
                        [0, 0, 12, 38, 21, 0, 5, 47, 63, 18, 0, 34, 71, 58],
                    )
                ],
            ),
        },
    },
    {
        "caption": "Mid season, two countries, a High day",
        "solo": True,
        "context": {
            "map_url": "/map/",
            "daily_read": _daily_read_variant(
                datetime.date(2027, 1, 14),
                [
                    (
                        "CH",
                        "high",
                        "wind_slab",
                        88,
                        149,
                        [{"low": 20, "moderate": 60, "considerable": 30}] * 10
                        + [{"moderate": 40, "considerable": 60, "high": 12}] * 4,
                        [0, 0, 0, 10, 40, 90, 80, 20, 0, 0, 60, 110, 100, 30],
                    ),
                    (
                        "FR",
                        "moderate",
                        "wet_snow",
                        14,
                        35,
                        [{"low": 15, "moderate": 20}] * 14,
                        [0] * 14,
                    ),
                ],
            ),
        },
    },
)


STATUS_PAGE_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "With CTA — link expired",
        "context": {
            "heading": "This link has expired",
            "body": (
                "Account links are only valid for 24 hours."
                " This one has expired or is invalid."
            ),
            "cta_label": "Request a new link",
            "cta_href": "#",
        },
    },
    {
        "caption": "Without CTA — check inbox",
        "context": {
            "heading": "Check your inbox",
            "body": (
                "If that address is registered, we've sent you a link to sign"
                " in. It expires in 24 hours."
            ),
            "cta_label": None,
            "cta_href": None,
        },
    },
)


# Collapsible panel (SNOW-203) ------------------------------------------------
# Three variants exercising the _collapsible_panel.html partial:
#   1. Closed · single body — the default (closed) state with body_html.
#   2. Open · single body — same shape with is_open=True so the body
#      styling and slf-prose layout are visible without interaction.
#   3. Open · multi-entry tendency — body_template delegates to
#      _tendency_body.html; a synthetic ``prose`` dict with a two-entry
#      tendency list exercises the multi-day iteration path.
#
# The tendency_has_comment filter reads prose as a dict with a "tendency"
# key; each entry is a dict with a "comment" key.  The filter returns True
# when any entry has a non-empty comment, so both entries carry comment text.


def _build_collapsible_panel_variants() -> tuple[dict[str, Any], ...]:
    """Build the collapsible-panel variant matrix.

    Returns three variants: closed simple body, open simple body, and
    an open multi-entry tendency body rendered via ``_tendency_body.html``.
    """
    from django.utils.safestring import mark_safe

    simple_body = mark_safe(  # noqa: S308 — static fixture HTML, not user input
        "<p>Fresh snowfall overnight has loaded leeward slopes significantly. "
        "Weak layers from the cold spell earlier in the week remain buried "
        "beneath the new snow and are sensitive to additional loading.</p>"
    )

    tendency_prose = {
        "tendency": [
            {
                "comment": (
                    "<h1>Outlook for Friday</h1>"
                    "<p>Hazard will increase through the day as temperatures "
                    "rise above the freezing level. Wet-snow avalanches are "
                    "likely on solar aspects above 1800 m.</p>"
                )
            },
            {
                "comment": (
                    "<h1>Outlook for Saturday</h1>"
                    "<p>Conditions improve with a return to colder, clearer "
                    "weather. Danger will consolidate at Moderate (2) across "
                    "all elevations.</p>"
                )
            },
        ]
    }

    return (
        {
            "caption": "Closed · single body",
            "context": {
                "title": "Snowpack structure",
                "data_testid": "snowpack-panel",
                "body_html": simple_body,
                "is_open": False,
            },
        },
        {
            "caption": "Open · single body",
            "context": {
                "title": "Snowpack structure",
                "data_testid": "snowpack-panel",
                "body_html": simple_body,
                "is_open": True,
            },
        },
        {
            "caption": "Open · multi-entry tendency",
            "context": {
                "title": "Outlook for Friday",
                "data_testid": "tendency-panel",
                "body_template": "includes/_tendency_body.html",
                "is_open": True,
                "prose": tendency_prose,
            },
        },
    )


COLLAPSIBLE_PANEL_VARIANTS: tuple[dict[str, Any], ...] = (
    _build_collapsible_panel_variants()
)


# ── Glossary term in prose (SNOW-853) ──────────────────────────────────────
# The one component in this file with no partial of its own: the markup is
# spliced into provider prose by the ``snowdesk_html`` filter, not written in
# a template, so there is nothing to include directly. These variants go
# through ``_tendency_body.html`` — the smallest real surface that runs prose
# through that filter — which means the library renders the shipping code
# path rather than a hand-written imitation of it that could drift from it.
#
# The prose below is written for the library, not taken from a provider: it
# is arranged so each variant demonstrates one matching rule.

GLOSSARY_TERM_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "One term · tap to open the definition",
        "context": {
            "prose": {
                "tendency": [
                    {
                        "comment": (
                            "<p>Individual avalanche prone locations for dry "
                            "avalanches are to be found in particular on very "
                            "steep shady slopes at high altitudes.</p>"
                        )
                    }
                ]
            }
        },
    },
    {
        "caption": "Longest match wins · once per block · synonyms",
        "context": {
            "prose": {
                "tendency": [
                    {
                        "comment": (
                            "<p>A melt-freeze crust has formed on sunny slopes; "
                            "the crust is thick enough to bear weight. The weak "
                            "layer beneath it stays reactive, and that weak layer "
                            "is what the danger zone below the ridge is about.</p>"
                            "<p>Whumpfing was reported here too — the same weak "
                            "layer, a second block, so it is marked again.</p>"
                        )
                    }
                ]
            }
        },
    },
)


# ── Hint (SNOW-1649) ────────────────────────────────────────────────────────
HINT_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "A heading with its explanation · tap to open",
        "context": {
            "hint_id": "ds-hint-daily-read",
            "label": "Avalanche danger · 14 days",
            "label_short": "Avalanche danger · 7 days",
            "body": (
                "Each column is one day, and its height is all 149 regions. The "
                "colours show how many regions the provider rated at each danger "
                "level."
            ),
        },
    },
    {
        "caption": "A Munter rate · with a link to Help",
        "context": {
            "hint_id": "ds-hint-munter",
            "label": "M3.7",
            "body": (
                "Munter is the standard unit for moving in the mountains. One unit "
                "is 1 km along, or 100 m up or down. Your rate is units an hour: "
                "textbook 4 up and 10 down on skis."
            ),
            "link_url": "/help/#help-topic-munter",
            "link_label": "How Munter works",
        },
    },
)


# ── Form field (SNOW-672) ───────────────────────────────────────────────────
# A real Django form rather than a SimpleNamespace, because the partial
# renders the widget: ``{{ field }}`` has to produce an <input>, not a repr.
# The errored variant is bound to invalid data so the error list is the one
# Django actually produces.


class _DemoFieldForm(forms.Form):
    """Throwaway form supplying one rendered field to the component library."""

    email = forms.EmailField(
        label="Email address",
        widget=forms.EmailInput(
            attrs={"class": input_classes(), "placeholder": "your@email.com"}
        ),
    )
    elevation = forms.ChoiceField(
        label="Above",
        choices=[("", "Any"), ("2000", "2,000 m"), ("2500", "2,500 m")],
        widget=forms.Select(attrs={"class": select_classes()}),
    )


_DEMO_FIELD = _DemoFieldForm()["email"]
_DEMO_SELECT_FIELD = _DemoFieldForm()["elevation"]
_DEMO_FIELD_WITH_ERROR = _DemoFieldForm(data={"email": "not-an-email"})["email"]

FORM_FIELD_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Required field",
        "context": {"field": _DEMO_FIELD, "label": "Email address"},
    },
    {
        "caption": "Optional field",
        "context": {"field": _DEMO_FIELD, "label": "Name", "optional": True},
    },
    {
        "caption": "Select",
        "context": {"field": _DEMO_SELECT_FIELD, "label": "Above"},
    },
    {
        "caption": "With a validation error",
        "context": {"field": _DEMO_FIELD_WITH_ERROR, "label": "Email address"},
    },
)

PAGE_TITLE_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Default — body starts straight after",
        "context": {"text": "Colophon", "data_testid": "colophon-heading"},
    },
    {
        "caption": "Tighter — a subtitle line follows",
        "context": {"text": "Privacy Policy", "class_extra": "mb-2"},
    },
    {
        "caption": "No spacing — the wrapper owns it",
        "context": {"text": "Verbier", "class_extra": "mb-0"},
    },
)

# Danger tile for a day with no rating (SNOW-1161) -------------------------
DANGER_TILE_EMPTY_VARIANTS: tuple[dict[str, Any], ...] = (
    {"caption": "No rating", "context": {}},
)

NAV_WORDMARK_VARIANTS: tuple[dict[str, Any], ...] = (
    {"caption": "Text wordmark", "context": {}},
    {"caption": "Beside a back link", "context": {"back_url": "/"}},
    # SNOW-1540: the GPX Explorer's wordmark, "GPX by Snowdesk".
    {
        "caption": "GPX Explorer — GPX by Snowdesk",
        "context": {"brand_prefix": "GPX by", "brand_href": "/"},
    },
)

DATED_EYEBROW_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Today — a quiet day at the right",
        "context": {
            "text": "Avalanche bulletin • SLF",
            "day": datetime.date(2026, 10, 21),
            "another_day": False,
        },
    },
    {
        "caption": "Another day — the date in the info colours",
        "context": {
            "text": "Weather • Open-Meteo 06:00",
            "day": datetime.date(2026, 10, 17),
            "another_day": True,
        },
    },
    {
        "caption": "No day (a page): the plain eyebrow",
        "context": {"text": "Observations"},
    },
)

RESORT_TILE_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "A resort: the gondola cabin (SNOW-1177)",
        "context": {"kind": "resort"},
    },
    {"caption": "A saved pin: the placemark", "context": {"kind": "favourite"}},
    {
        "caption": "A route: the route line (SNOW-1524)",
        "context": {"kind": "route"},
    },
    {
        "caption": "A wildlife rest zone: the struck-through ring (SNOW-1524)",
        "context": {"kind": "rest_zone"},
    },
    {
        "caption": "A listed place: the village house (SNOW-1608)",
        "context": {"kind": "place"},
    },
)

PLACE_STATUS_LADDER_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "A listed place: Located lit (SNOW-1608)",
        "context": {"reached": 1},
    },
    {"caption": "Described: two steps lit", "context": {"reached": 2}},
    {"caption": "A curated resort: every step lit", "context": {"reached": 3}},
)

UNCHECKED_TAG_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Another reader's suggestion: From a skier (SNOW-1610)",
        "context": {"mine": False},
    },
    {"caption": "The reader's own suggestion: You", "context": {"mine": True}},
)

EYEBROW_VARIANTS: tuple[dict[str, Any], ...] = (
    {"caption": "Bulletin section heading", "context": {"text": "Day Risk Profile"}},
    {"caption": "Bulletin section heading", "context": {"text": "Avalanche Problems"}},
    {"caption": "Bulletin section heading", "context": {"text": "Snowpack & Weather"}},
    {
        "caption": "Library foundation label",
        "context": {"text": "foundation", "tag": "p"},
    },
    {"caption": "Light theme heading", "context": {"text": "Light", "tag": "h3"}},
    {"caption": "Dark theme heading", "context": {"text": "Dark", "tag": "h3"}},
    {
        "caption": "Staff design-system eyebrow",
        "context": {"text": "staff · design system", "tag": "p", "class_extra": "mb-1"},
    },
    {
        # SNOW-1562: a tour's page and route panel name the day it was skied.
        "caption": "Tour kind line",
        "context": {"text": "Tour · Fri 13 Mar", "tag": "p", "class_extra": "mb-1.5"},
    },
)

THREE_WORD_ADDRESS_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Resolved — links to the what3words map",
        "context": {
            "location": SimpleNamespace(latitude=46.080012, longitude=7.318197),
            "words": "filled.count.soap",
            "url": "https://what3words.com/filled.count.soap",
        },
    },
    {
        "caption": "Trip details grid (15px)",
        "context": {
            "location": SimpleNamespace(latitude=45.976589, longitude=7.658447),
            "words": "cornice.saddle.willow",
            "url": "https://what3words.com/cornice.saddle.willow",
            "size_class": "text-label",
        },
    },
    {
        # The state every surface has to survive: flag off, no key, upstream
        # down, or simply not resolved yet. There is never a blank where the
        # place was.
        "caption": "Unresolved — falls back to the coordinate pair",
        "context": {
            "location": SimpleNamespace(latitude=46.080012, longitude=7.318197),
            "words": None,
            "url": None,
        },
    },
    {
        # SNOW-1214. A trip's meeting point never shows its coordinate: it
        # falls back to the sentence placing it against the route, and a
        # link that opens the spot in a maps app.
        "caption": "Meeting point, unresolved — the route sentence and a maps link",
        "context": {
            "location": SimpleNamespace(latitude=46.080012, longitude=7.318197),
            "words": None,
            "url": None,
            "place": "On the route, 9 km in",
            "maps_url": "https://www.google.com/maps/search/?api=1&query=46.080012%2C7.318197",
        },
    },
)

# The pin a place is chosen under (SNOW-1214) ------------------------------
# The glyph only; the caller's wrapper sets its colour.
PLACE_PIN_VARIANTS: tuple[dict[str, Any], ...] = (
    {"caption": "Default (32px)", "context": {}},
    {"caption": "Small (24px)", "context": {"size": 24}},
)

# Route profile and meta line (SNOW-1215) -----------------------------------
# The profile is an empty lane that static/js/route_profile.js draws into, so
# the library shows its shell at the two heights; the meta line is text, shown
# with and without the figures that may be unknown.
ROUTE_PROFILE_VARIANTS: tuple[dict[str, Any], ...] = (
    {"caption": "Default (h-20, the route panel's)", "context": {}},
    {"caption": "Taller (h-28)", "context": {"height_class": "h-28"}},
    # SNOW-994: the key under a route that rode a lift; the teal band
    # itself is drawn by route_profile.js over the lane.
    {"caption": "With the Lift key (a lift ride drawn)", "context": {"lift_key": True}},
    # SNOW-1723: the keys under a route that crosses elevated and high-risk
    # ground on the day; the bands are drawn behind the outline by the script.
    {
        "caption": "With the risk keys (both classes crossed)",
        "context": {"risk_key": True},
    },
    # SNOW-1537: a recorded route's stops, a pause mark each on the outline;
    # route_profile.js places them by the stop's metres along the line.
    {
        "caption": "With pause marks (a recorded route's stops)",
        "context": {
            "pause_marks": [{"left": 28, "top": 40}, {"left": 71, "top": 62}],
        },
    },
)

# Route time line (SNOW-1537) ---------------------------------------------------
# The route panel's one line of time under the profile: a recorded route's
# total and moving time, a planned route's estimate, and nothing (hidden) on
# a route with no times. route_rail.js writes the same text on the map.
ROUTE_TIME_LINE_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Recorded — total and moving (pauses and lifts left out)",
        "context": {"total": "4h25m", "moving": "2h11m"},
    },
    {
        "caption": "Planned — the drawing tools' estimate, no rate",
        "context": {"estimate": "5h30m"},
    },
    {
        "caption": "No times — the line is hidden (nothing renders here)",
        "context": {},
    },
)


# SNOW-1545: the GPX Explorer's day summary and breakdown, with the
# Verbier day's shape (illustrative figures).
def _explorer_day(**figures: Any) -> SimpleNamespace:
    """Return a stand-in ``Analysis`` for the explorer's day header."""
    return SimpleNamespace(
        **{
            "name": "suuntoapp-DownhillSkiing-2026-03-13T09-18-26Z",
            "timed": True,
            "started_at": datetime.datetime(2026, 3, 13, 9, 18, tzinfo=datetime.UTC),
            "distance_km": 35.1,
            "outside_supported_area": False,
            "day": {"rides": 4, "total_hm": {"hours": "7", "minutes": "42"}},
            "key": [
                {"kind": "lift", "count": 4, "height_m": 1952, "speed": None},
                {"kind": "climb", "count": 5, "height_m": 863, "speed": 549.0},
                {"kind": "descent", "count": 7, "height_m": 3938, "speed": 11.2},
            ],
            **figures,
        }
    )


EXPLORER_DAY_HEADER_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Recorded — the file's track name, and the key with Munter",
        "context": {
            # SNOW-1649: Munter on this variant only, so the library page
            # holds each hint id once.
            "analysis": _explorer_day(
                key=[
                    {"kind": "lift", "count": 5, "height_m": 1952, "speed": None},
                    {
                        "kind": "climb",
                        "count": 5,
                        "height_m": 863,
                        "speed": 471.0,
                        "munter": 7.1,
                    },
                    {
                        "kind": "descent",
                        "count": 8,
                        "height_m": 3283,
                        "speed": 9.4,
                        "munter": 24.0,
                    },
                ]
            ),
            "file_name": "",
        },
    },
    {
        "caption": "No track name — the file's own name",
        "context": {"analysis": _explorer_day(name=""), "file_name": "bruson"},
    },
    {
        "caption": "No times — distance and heights, no speeds",
        "context": {
            "analysis": _explorer_day(
                timed=False,
                started_at=None,
                day=None,
                key=[
                    {"kind": "climb", "count": 2, "height_m": 640, "speed": None},
                    {"kind": "descent", "count": 3, "height_m": 1210, "speed": None},
                ],
            ),
            "file_name": "",
        },
    },
    {
        "caption": "Outside the supported area",
        "context": {
            "analysis": _explorer_day(name="Lyngen", outside_supported_area=True),
            "file_name": "",
        },
    },
    {
        "caption": "Trimmed — legs off the start and the end, with Undo (SNOW-1560)",
        "context": {
            "analysis": _explorer_day(),
            "file_name": "",
            "trim": {"start_legs": 2, "end_legs": 1, "trimmed": True},
        },
    },
    {
        "caption": "On a trip's page — read-only, no Start again (SNOW-1571)",
        "context": {
            "analysis": _explorer_day(name="Verbier · Fri 13 Mar"),
            "file_name": "",
            "review_readonly": True,
        },
    },
)


EXPLORER_STOP_CARD_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "A stop — how long, and when",
        "context": {
            "stop": {
                "duration_hm": {"hours": "0", "minutes": "46"},
                "started": "17:10",
                "ended": "17:56",
            },
            "index": 27,
            "shown": True,
        },
    },
)


def _leg(kind: str, number: int, **figures: Any) -> dict[str, Any]:
    """Return one leg row for the component library."""
    return {
        "kind": kind,
        "number": number,
        "distance_km": 0.0,
        "ascent_m": 0.0,
        "descent_m": 0.0,
        "duration_hm": None,
        "moving_hm": None,
        "leg_hm": None,
        "speed": None,
        "munter": None,
        **figures,
    }


EXPLORER_LEG_CARD_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "A descent — its drop, distance, leg time, speed and Munter",
        "context": {
            "row": _leg(
                "descent",
                1,
                distance_km=2.7,
                descent_m=466.0,
                leg_hm={"hours": "0", "minutes": "06"},
                speed=26.8,
                munter=73.0,
            ),
            "index": 0,
            "shown": True,
        },
    },
    {
        "caption": "A climb — its gain, vertical metres an hour and Munter",
        "context": {
            "row": _leg(
                "climb",
                3,
                distance_km=2.3,
                ascent_m=410.0,
                leg_hm={"hours": "1", "minutes": "05"},
                speed=378.0,
                munter=5.9,
            ),
            "index": 6,
            "shown": True,
        },
    },
    {
        "caption": "A lift — its gain and its ride, no speed",
        "context": {
            "row": _leg(
                "lift",
                1,
                distance_km=2.8,
                ascent_m=644.0,
                duration_hm={"hours": "0", "minutes": "07"},
            ),
            "index": 2,
            "shown": True,
        },
    },
    {
        "caption": "A lift ridden down — its drop, distance and ride (SNOW-1559)",
        "context": {
            "row": _leg(
                "lift",
                16,
                distance_km=2.5,
                descent_m=654.0,
                duration_hm={"hours": "0", "minutes": "08"},
            ),
            "index": 15,
            "shown": True,
        },
    },
    {
        "caption": "No times — the distance alone",
        "context": {
            "row": _leg("descent", 2, distance_km=3.1, descent_m=640.0),
            "index": 1,
            "shown": True,
        },
    },
    {
        "caption": "The day's first leg — Delete this leg, Delete all other legs",
        "context": {
            "row": _leg(
                "lift",
                1,
                distance_km=1.4,
                ascent_m=330.0,
                duration_hm={"hours": "0", "minutes": "07"},
            ),
            "index": 0,
            "shown": True,
            "trimmable": True,
            "first": True,
            "before": 0,
            "after": 17,
        },
    },
    {
        "caption": "A middle leg — Delete previous legs, Delete subsequent legs",
        "context": {
            "row": _leg(
                "descent",
                4,
                distance_km=2.7,
                descent_m=466.0,
                leg_hm={"hours": "0", "minutes": "06"},
                speed=26.8,
                munter=73.0,
            ),
            "index": 3,
            "shown": True,
            "trimmable": True,
            "before": 3,
            "after": 14,
        },
    },
)

ROUTE_META_LINE_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "All figures, with the elapsed time",
        "context": {
            "distance_km": 12.9,
            "ascent_m": 337,
            "descent_m": 1906,
            "duration_hm": {"hours": "2", "minutes": "51"},
        },
    },
    {
        "caption": "Ascent only, no time (a planned route)",
        "context": {"distance_km": 8.4, "ascent_m": 645, "descent_m": None},
    },
    {
        "caption": "Distance only",
        "context": {"distance_km": 3.2, "ascent_m": None, "descent_m": None},
    },
)

META_CELL_VARIANTS: tuple[dict[str, Any], ...] = (
    {"caption": "Issued", "context": {"text": "Issued"}},
    {"caption": "Valid until", "context": {"text": "Valid until"}},
    {"caption": "Next update", "context": {"text": "Next update"}},
)

# Resort "why it matters" line (SNOW-542) -------------------------------------
# The curated prose line, plus all three blank branches. The partial reads
# ``resort`` directly, so the fixtures pass a stand-in object rather than a
# flat context — ``SimpleNamespace`` is enough for the two attributes used.
RESORT_WHY_IT_MATTERS_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Curated line",
        "context": {
            "resort": SimpleNamespace(
                name="Tschiertschen",
                why_it_matters=(
                    "Nationally known freeride destination. Four lifts, "
                    "disproportionate avalanche relevance."
                ),
            ),
            "is_staff": False,
            "can_favourite": True,
        },
    },
    {
        # SNOW-1155: the resort page header draws the curated line as its
        # tagline, at body size. Only the curated branch reads the flag.
        "caption": "Curated line — resort page tagline",
        "context": {
            "resort": SimpleNamespace(
                name="Verbier",
                why_it_matters=(
                    "Home of the Freeride World Tour, lots of marked itineraries"
                ),
            ),
            "is_staff": False,
            "can_favourite": True,
            "tagline": True,
        },
    },
    {
        "caption": "Blank — staff curation hint",
        "context": {
            "resort": SimpleNamespace(name="Haldigrat", why_it_matters=""),
            "is_staff": True,
            "can_favourite": True,
        },
    },
    {
        "caption": "Blank — anonymous register prompt",
        "context": {
            "resort": SimpleNamespace(name="Haldigrat", why_it_matters=""),
            "is_staff": False,
            "can_favourite": False,
        },
    },
    {
        "caption": "Blank — signed in, renders nothing",
        "context": {
            "resort": SimpleNamespace(name="Haldigrat", why_it_matters=""),
            "is_staff": False,
            "can_favourite": True,
        },
    },
)


# Resort facts block (SNOW-695; a definition list since SNOW-1155) ------------
# The curated Resort columns the detail page stored but never rendered. The
# partial reads ``resort`` directly, so — like the why-it-matters fixtures
# above — a ``SimpleNamespace`` stand-in carries just the attributes used.
# Four variants cover the whole contract: fully curated (Verbier, the design
# board's own values, with notes as the full-width last row), fully curated
# with no notes (the board's exact shape), partially curated (including a
# base elevation with no top, and a season open with no close), and nothing
# curated at all, which must render no section rather than an empty one.
# ``class_extra`` gives each the resort page's own 320px sidebar width
# (``lg:w-80``, the class resort.html passes).
RESORT_FACTS_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Fully curated — notes as the full-width last row",
        "solo": True,
        "context": {
            "class_extra": "lg:w-80",
            "resort": SimpleNamespace(
                operator_name="Téléverbier",
                website="https://www.verbier.ch/",
                notes=(
                    "Lift-served access to Mont Fort; the Vallon d'Arbi and "
                    "Mont Gelée faces are marked itineraries, not pistes."
                ),
                num_lifts=34,
                num_runs=92,
                total_piste_km=210,
                base_elevation_m=1500,
                top_elevation_m=3330,
                typical_season_open="12-01",
                typical_season_close="04-30",
            ),
        },
    },
    {
        "caption": "Fully curated, no notes — the design board's shape",
        "solo": True,
        "context": {
            "class_extra": "lg:w-80",
            "resort": SimpleNamespace(
                operator_name="Zermatt Bergbahnen AG",
                website="https://www.zermatt.ch/",
                notes="",
                num_lifts=34,
                num_runs=53,
                total_piste_km=196.5,
                base_elevation_m=1620,
                top_elevation_m=3899,
                typical_season_open="11-23",
                typical_season_close="04-27",
            ),
        },
    },
    {
        "caption": "Partially curated — one-sided elevation and season",
        "solo": True,
        "context": {
            "class_extra": "lg:w-80",
            "resort": SimpleNamespace(
                operator_name="",
                website="",
                notes="",
                num_lifts=4,
                num_runs=None,
                total_piste_km=None,
                base_elevation_m=1343,
                top_elevation_m=None,
                typical_season_open="12-14",
                typical_season_close="",
            ),
        },
    },
    {
        "caption": "Nothing curated — renders no section at all",
        "solo": True,
        "context": {
            "resort": SimpleNamespace(
                operator_name="",
                website="",
                notes="",
                num_lifts=None,
                num_runs=None,
                total_piste_km=None,
                base_elevation_m=None,
                top_elevation_m=None,
                typical_season_open="",
                typical_season_close="",
            ),
        },
    },
)


# The resort page's own sections (SNOW-1627) ---------------------------------
# Each partial reads plain dicts or a ``SimpleNamespace`` stand-in for the
# resort, so no fixture needs the database. Values are the signed-off
# mockup's (Zermatt, Chamonix).
_ZERMATT = SimpleNamespace(
    name="Zermatt",
    slug="zermatt",
    why_it_matters="",
    get_absolute_url="/resorts/zermatt/",
)

RESORT_BREADCRUMB_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Resorts › country › area",
        "context": {
            "breadcrumb": [
                {"label": "Resorts", "href": "#"},
                {"label": "Switzerland", "href": "#country-ch"},
                {"label": "Valais", "href": "#area-ch-valais"},
            ]
        },
    },
    {
        "caption": "An unknown country is left out",
        "context": {
            "breadcrumb": [
                {"label": "Resorts", "href": "#"},
                {"label": "Alpes du Nord", "href": "#area-fr-alpes-du-nord"},
            ]
        },
    },
)

RESORT_GLANCE_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Every fact known",
        "solo": True,
        "context": {
            "glance_facts": [
                {"key": "elevation", "label": "Elevation", "value": "1,620–3,899 m"},
                {"key": "lifts", "label": "Lifts", "value": "51"},
                {"key": "piste", "label": "Pistes", "value": "322 km"},
                {"key": "season", "label": "Season", "value": "1 Nov – 30 Apr"},
            ]
        },
    },
    {
        "caption": "Nothing known — a dash in each cell",
        "solo": True,
        "context": {
            "glance_facts": [
                {"key": "elevation", "label": "Elevation", "value": None},
                {"key": "lifts", "label": "Lifts", "value": None},
                {"key": "piste", "label": "Pistes", "value": None},
                {"key": "season", "label": "Season", "value": None},
            ]
        },
    },
)

# The map itself is drawn by static/js/resort_map.js, which the component
# library does not load: the panel shows the card's frame and footer.
RESORT_MAP_CARD_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "A pinned resort (the map draws on the page)",
        "solo": True,
        "context": {
            "resort": _ZERMATT,
            "map_payload": {
                "center": [7.7491, 46.0207],
                "name": "Zermatt",
                "credits": {"swisstopo_winter": "swisstopo"},
            },
            "basemaps": {"swisstopo_winter": "https://example.invalid/style.json"},
            "default_basemap_key": "swisstopo_winter",
        },
    },
)

_RATED = {"max_rating": "considerable", "max_subdivision": ""}

# SNOW-1725: Verbier's two stations on 22 Dec 2026, low first.
_DEPTH_AT = datetime.datetime(2026, 12, 22, 6, 30, tzinfo=datetime.UTC)
RESORT_SNOW_DEPTH_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Two stations, low first",
        "solo": True,
        "context": {
            "snow_depths": [
                SnowDepth("Les Ruinettes", 2200, 72, _DEPTH_AT, 2.4),
                SnowDepth("Lac des Vaux", 2550, 96, _DEPTH_AT, 3.1),
            ]
        },
    },
    {
        "caption": "One station; a village reading 0 cm",
        "solo": True,
        "context": {"snow_depths": [SnowDepth("Engelberg", 1035, 0, _DEPTH_AT, 0.8)]},
    },
)

RESORT_NEARBY_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Four neighbours, one region with no bulletin today",
        "solo": True,
        "context": {
            "nearby": [
                {
                    "resort": SimpleNamespace(
                        name="Saas-Fee", get_absolute_url="#saas-fee"
                    ),
                    "distance_km": 14,
                    "area": "Valais",
                    "day_rating": _RATED,
                    "level_label": "Considerable",
                },
                {
                    "resort": SimpleNamespace(
                        name="Grächen", get_absolute_url="#graechen"
                    ),
                    "distance_km": 17,
                    "area": "Valais",
                    "day_rating": {"max_rating": "moderate", "max_subdivision": ""},
                    "level_label": "Moderate",
                },
                {
                    "resort": SimpleNamespace(
                        name="Cervinia", get_absolute_url="#cervinia"
                    ),
                    "distance_km": 9,
                    "area": "Aosta Valley",
                    "day_rating": None,
                    "level_label": "",
                },
                {
                    "resort": SimpleNamespace(
                        name="Saas-Grund", get_absolute_url="#saas-grund"
                    ),
                    "distance_km": 15,
                    "area": "Valais",
                    "day_rating": _RATED,
                    "level_label": "Considerable",
                },
            ]
        },
    },
    {
        "caption": "Nothing within 40 km — renders no section",
        "context": {"nearby": []},
    },
)

RESORT_CONDITIONS_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "A rated day: the region's level, no forecast",
        "solo": True,
        "context": {
            "region": SimpleNamespace(name="Zermatt", region_id="CH-4222"),
            "bulletin_url": "#",
            "day_rating": _RATED,
            "level_label": "Considerable",
            "bulletin_source_label": "SLF",
            "forecast_points": [],
        },
    },
    {
        "caption": "No bulletin on the day",
        "solo": True,
        "context": {
            "region": SimpleNamespace(name="Mont-Blanc", region_id="FR-01"),
            "bulletin_url": "#",
            "day_rating": None,
            "level_label": "",
            "bulletin_source_label": "Météo-France",
            "forecast_points": [],
        },
    },
)


# public/partials/_panel_back_pill.html — a map sheet's way back to its panel.
PANEL_BACK_PILL_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "To the phone's Terrain panel",
        "context": {
            "key": "terrain-panel:now",
            "name": "Terrain",
            "aria_label": "Back to Terrain",
        },
    },
    {
        "caption": "To a place, its long name cut to the sheet's width",
        "context": {
            "key": "region:CH-4115",
            "name": "Vallée de l'Arve – Aiguilles Rouges – Mont-Blanc",
            "aria_label": "Back to Vallée de l'Arve – Aiguilles Rouges – Mont-Blanc",
        },
    },
)


# Place link row (Hugo, 25 Oct 2026) ------------------------------------------
# ``includes/_place_link_row.html``: the row each map panel ends with, naming
# the neighbouring kind of place and opening it.

PLACE_LINK_ROW_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "A region — the square, no level",
        "context": {
            "kind": "region",
            "title": "Martigny–Verbier",
            "subtitle": "View region bulletin for 10 Apr 2026",
            "href": "#",
            "open_id": "CH-4115",
        },
    },
    {
        "caption": "A resort's bulletin callout — the region's level (27 Oct 2026)",
        "context": {
            "kind": "region",
            "title": "Considerable",
            "subtitle": "Martigny–Verbier · View bulletin",
            "href": "#",
            "open_id": "CH-4115",
            "day_rating": {"max_rating": "considerable", "max_subdivision": ""},
        },
    },
    {
        "caption": "A region's resort — the round cabin",
        "context": {
            "kind": "resort",
            "title": "Verbier",
            "subtitle": "1,500–3,330 m",
            "href": "#",
            "open_id": "verbier",
        },
    },
    {
        "caption": "No subtitle",
        "context": {
            "kind": "region",
            "title": "Conthey–Fully",
            "subtitle": "",
            "href": "#",
            "open_id": "CH-4116",
        },
    },
)

# Danger tile (SNOW-1422) ------------------------------------------------------
# ``includes/_danger_tile.html``: the square EAWS tile for a region's day.

DANGER_TILE_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "A rated day",
        "context": {
            "day_rating": {"max_rating": "considerable", "max_subdivision": ""},
        },
    },
    {
        "caption": "A subdivided level",
        "context": {"day_rating": {"max_rating": "moderate", "max_subdivision": "+"}},
    },
    {
        "caption": "No rating: the same square with a dash",
        "context": {"day_rating": None},
    },
)


# Overlay primitives (SNOW-486) -----------------------------------------------
# The four consolidated overlay shapes — banner, modal, sheet — each with a
# "static" context flag so the component library renders them inline rather
# than pinned to the real viewport edge. (Toast's own fixtures sit above,
# pre-dating this consolidation.)

# SNOW-1165: the "Showing … · Back to today" strip. The pages' only, since
# the map's sheets took their own date row (Hugo, 21 Oct).
ANOTHER_DAY_STRIP_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Page — full width under the nav, a link to the bare URL",
        "context": {"day": datetime.date(2026, 4, 8), "href": "#"},
    },
)


OVERLAY_BANNER_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Strip — off-season notice",
        "context": {
            "variant": "strip",
            "body": "Archive bulletins are shown outside the winter season.",
            "icon": "calendar",
            "static": True,
        },
    },
    {
        # SNOW-639: `dismissible` used to be honoured by the floating branch
        # only, so a strip caller passing it got no × and no complaint. Both
        # strip states are shown side by side here so that asymmetry cannot
        # come back unnoticed.
        "caption": "Strip — dismissible (off-season bar)",
        "context": {
            "variant": "strip",
            "body": "Archive bulletins are shown outside the winter season.",
            "icon": "calendar",
            "dismissible": True,
            "static": True,
        },
    },
    {
        "caption": "Floating — no dismiss, no CTA",
        "context": {
            "variant": "floating",
            "body": "Checking for updates…",
            "static": True,
        },
    },
    {
        "caption": "Floating — dismissible, no CTA",
        "context": {
            "variant": "floating",
            "icon": "refresh",
            "title": "You're offline",
            "body": "Showing the last cached bulletin.",
            "title_id": "component-library-banner-title-1",
            "dismissible": True,
            "static": True,
        },
    },
    {
        "caption": "Floating — dismissible with CTA (stuck service worker)",
        "context": {
            "variant": "floating",
            "icon": "refresh",
            # SNOW-1025: the one state the SW banner has — the worker is
            # stuck. Routine updates apply silently and show nothing.
            "title": "Snowdesk needs a refresh",
            "body": "It couldn't update itself. Reload to finish.",
            "title_id": "component-library-banner-title-2",
            # SNOW-586: body_id — a caller-writable hook for a body line JS
            # rewrites at runtime (the basemap-download whole-area-eviction
            # confirm banner injects a dynamic area-name list here).
            "body_id": "component-library-banner-body-2",
            "cta_id": "component-library-banner-cta",
            "cta_label": "Reload",
            "dismissible": True,
            "static": True,
        },
    },
    {
        # SNOW-1513: `dismiss_label` — a worded dismiss for a card that asks.
        "caption": "Floating — worded dismiss (first-launch 'Skip')",
        "context": {
            "variant": "floating",
            "title": "Turn on alerts?",
            "body": (
                "You follow 3 places. Snowdesk can tell you when their "
                "bulletins change."
            ),
            "title_id": "component-library-banner-title-5",
            "cta_id": "component-library-banner-cta-5",
            "cta_label": "Turn on",
            "dismissible": True,
            "dismiss_label": "Skip",
            "static": True,
        },
    },
    {
        "caption": "Floating — off-map nudge (top, dismissible)",
        "context": {
            "variant": "floating",
            "icon": "location-off",
            "position": "top",
            "title": "Off the map",
            "body": "Your location is outside the mapped regions.",
            "title_id": "component-library-banner-title-3",
            "dismissible": True,
            "static": True,
        },
    },
)


# SNOW-1589: the install card, once per foot.
PWA_INSTALL_CARD_VARIANTS: tuple[dict[str, Any], ...] = (
    {"caption": "iPhone in Safari", "context": {"static": True, "foot": "ios"}},
    {
        "caption": "Android, with the browser's prompt",
        "context": {"static": True, "foot": "prompt"},
    },
    {"caption": "Any other browser", "context": {"static": True, "foot": "generic"}},
)


# SNOW-1513: the installed app's first-launch card, with and without places.
PWA_FIRST_LAUNCH_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Three places followed",
        "context": {"places": 3, "static": True},
    },
    {
        "caption": "No places yet",
        "context": {"places": 0, "static": True},
    },
)


OVERLAY_MODAL_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Forced update (PWA shape)",
        "context": {
            "id": "component-library-overlay-modal",
            "title_id": "component-library-overlay-modal-title",
            "body_id": "component-library-overlay-modal-body",
            "title": "Update required",
            # SNOW-869: the real copy from includes/_pwa_update_modal.html.
            # The library had drifted to a paraphrase, which is the one thing
            # a component library must not do with the surface it documents.
            "body": (
                "This version of Snowdesk is no longer supported. Reload to continue."
            ),
            "cta_id": "component-library-overlay-modal-cta",
            "cta_label": "Reload",
            "static": True,
        },
    },
)


OVERLAY_SHEET_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Favourite / report sheet shell",
        "context": {
            "id": "component-library-overlay-sheet",
            "aria_label": "Places",
            "static": True,
        },
    },
    {
        # SNOW-1097: a sheet that declares detents. On a phone it rests at
        # peek, half or full and the handle drags it between them (or a
        # press steps it up); from `sm` up the handle is hidden and the
        # sheet is the inset panel above. Shown here with the handle
        # visible, since the library is read at desktop width.
        "caption": "Phone sheet with detents (peek, half, full)",
        "context": {
            "id": "component-library-overlay-sheet-detents",
            "aria_label": "Region",
            "static": True,
            "detents": "peek,half,full",
            "initial": "peek",
        },
    },
    {
        # SNOW-1486: the phone card the five Saved sheets are (``card``):
        # inset, at the shared peek, half or full (up to the date row),
        # dragged from its handle and header. In the static library render
        # the card mark is left off, so the shell shows as above with its
        # handle.
        "caption": "Phone card: Saved, half and full",
        "context": {
            "id": "component-library-overlay-sheet-card",
            "aria_label": "Saved",
            "static": True,
            "detents": "half,full",
            "initial": "half",
            "card": True,
        },
    },
)


# Sheet header (SNOW-474; the 44×44 × and title_class override SNOW-645
# review) --------------------------------------------------------------------
# Shared title + persistent × close control for the favourites/report/
# downloads map sheets. Both title and close_action are required — supplying
# them here keeps the include from erroring on a missing var.

SHEET_HEADER_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Report sheet",
        "context": {"title": "New observation", "close_action": "dismiss"},
    },
    {
        "caption": "Places sheet",
        "context": {"title": "Places", "close_action": "dismiss"},
    },
    {
        "caption": "Manage downloads sheet (title_class override)",
        "context": {
            "title": "Downloads",
            "close_action": "dismiss",
            "title_class": "text-lg font-bold",
        },
    },
    {
        # SNOW-1518: a Saved sheet's header, the same on every screen: the
        # star, "Saved" and × on one row, the five tabs and the + below.
        "caption": "Saved sheet (star, Saved and ×; tabs and + below)",
        "context": {
            "title": "Saved",
            "icon_template": "includes/_icon_favourite.html",
            "close_action": "dismiss",
            "title_class": "text-lg font-semibold",
            "lead_template": "includes/_saved_tabs.html",
            "actions_template": "includes/_saved_add_roundel.html",
            "saved_tab": "places",
            "cta_label": "Add a place",
        },
    },
    {
        # SNOW-1486: the "?" menu's phone header, with its grab handle.
        # The handle is phone-only, so the library shows the row alone.
        "caption": "Help, on a phone (handle, title, ×)",
        "context": {
            "title": "Help",
            "close_action": "help-menu-close",
            "title_class": "text-lg font-semibold",
            "handle": True,
        },
    },
    {
        "caption": "A panel's second view (back arrow in the glyph's place)",
        "context": {
            "title": "Your places",
            "back_label": "Back to Weather",
            "close_action": "dismiss",
            "title_class": "text-lg font-semibold",
        },
    },
)


# Switch (SNOW-645) -----------------------------------------------------------
# First use was the "Manage downloads" sheet's map-overlay control, which
# SNOW-904 removed with every other panel switch and the two-capsule control
# column restored (includes/_map_overlay_toggle.html, below). The "Offline
# mode" row on the /offline/ debug page (moved there from the network menu
# by SNOW-1415) and the account settings page are the other callers.
# Pure CSS (Tailwind's peer variant) — no JS runs on this page, so both
# states render correctly from the `checked` attribute alone.

SWITCH_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Off",
        "context": {"id": "component-library-switch-off"},
    },
    {
        "caption": "On",
        "context": {"id": "component-library-switch-on", "checked": True},
    },
    {
        # SNOW-645 review: includes/_switch.html's own wrapping <label>
        # carries has-[:disabled]:cursor-not-allowed/opacity-50, driven by
        # the :disabled pseudo-class on the real <input> nested inside it —
        # a state this fixture can render statically (unlike :focus-visible,
        # which needs real interaction) via the typed `disabled` boolean.
        "caption": "Disabled",
        "context": {
            "id": "component-library-switch-disabled",
            "disabled": True,
        },
    },
)


# Switch track (SNOW-1266) ----------------------------------------------------
# The drawn half of a switch, for a control that is already a button: the
# map layers menu's menuitemcheckbox rows. In the menu its state comes from
# the button's aria-checked; here there is no button, so `demo_checked`
# draws the on state.

SWITCH_TRACK_VARIANTS: tuple[dict[str, Any], ...] = (
    {"caption": "Off", "context": {}},
    {"caption": "On", "context": {"demo_checked": True}},
    # SNOW-1586: the tick box the layers menu's Conditions group draws.
    {"caption": "Tick, off", "context": {"tick": True}},
    {"caption": "Tick, on", "context": {"tick": True, "demo_checked": True}},
)


# Segmented option -------------------------------------------------------------
# SNOW-1073: one option of a segmented control. Each variant is a lone pill, so
# each carries its own radio name — two variants sharing one would let only one
# of them render checked.
SEGMENTED_OPTION_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Unselected",
        "context": {
            "name": "component-library-segmented-off",
            "value": "off",
            "label": "Light",
        },
    },
    {
        "caption": "Selected",
        "context": {
            "name": "component-library-segmented-on",
            "value": "on",
            "label": "Dark",
            "checked": True,
        },
    },
    # SNOW-1479: an icon option, as the Saved tabs draw them — the label is
    # visually hidden until the option is checked, and in the accessible
    # name either way.
    {
        "caption": "Icon, unselected (label for screen readers only)",
        "context": {
            "name": "component-library-segmented-icon-off",
            "value": "routes",
            "label": "Routes",
            "icon_template": "includes/_icon_route.html",
        },
    },
    {
        "caption": "Icon, selected (label shown)",
        "context": {
            "name": "component-library-segmented-icon-on",
            "value": "places",
            "label": "Places",
            "icon_template": "includes/_icon_pin.html",
            "checked": True,
        },
    },
    # SNOW-1497: a link option, as the Today page's Today · Tomorrow switch
    # draws them — a page per option, the selected one aria-current.
    {
        "caption": "Link, unselected",
        "context": {"href": "#", "label": "Today · Sat 14"},
    },
    {
        "caption": "Link, selected",
        "context": {"href": "#", "label": "Tomorrow · Sun 15", "checked": True},
    },
)


# Saved tabs ------------------------------------------------------------------
# SNOW-1479 (the Saved chips of SNOW-1476 before it): the Saved tab's Places /
# Routes / Trips / Observations / Downloads icons, the selected one named.
# Every reader sees all five since SNOW-1518.
SAVED_TABS_VARIANTS: tuple[dict[str, Any], ...] = (
    {"caption": "Places", "context": {"saved_tab": "places"}},
    {"caption": "Trips", "context": {"saved_tab": "trips"}},
    {"caption": "Downloads", "context": {"saved_tab": "downloads"}},
)


# Saved add roundel -----------------------------------------------------------
# SNOW-1479: the + beside the Saved tabs, on every screen since SNOW-1481.
SAVED_ADD_ROUNDEL_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Places, Routes, Observations, Downloads — the panel's own add",
        "context": {"cta_label": "Add a place"},
    },
)


# Trip route picker -----------------------------------------------------------
# The Trips tab's + (public/partials/_trip_route_picker.html): "Plan a trip
# from" and the reader's own routes, which trips_panel.js fills on the map.
# Here the menu holds its label alone.
TRIP_ROUTE_PICKER_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Trips — plan a trip from one of your routes",
        "context": {"cta_label": "Plan a trip"},
    },
)


# Card name field -------------------------------------------------------------
# The editable name under an upload card's title (includes/_card_name_field.html,
# SNOW-1734). On the map routes.js fills it; here the value is given.
CARD_NAME_FIELD_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Route saved! — the new route's name",
        "context": {"label": "Route name", "value": "Haute Route"},
    },
    {
        "caption": "Trip saved! — the new trip's name",
        "context": {"label": "Trip name", "value": "Verbier · Sat 28 Nov"},
    },
)


# Route add menu --------------------------------------------------------------
# The routes panel's + (public/partials/_route_add_menu.html): Find / Create /
# Upload behind a glass roundel. It needs no context; the menu opens on a tap,
# as overflow_menu.js does it on the map.
ROUTE_ADD_MENU_VARIANTS: tuple[dict[str, Any], ...] = (
    {"caption": "Routes — Find, Create or Upload a route", "context": {}},
)


# Places list -----------------------------------------------------------------
# SNOW-1479: favourites/partials/_places.html as build_places() hands it over
# (names and menus only since SNOW-1508) —
# a pinned region with a resort and a pin, a region listed only for its resort
# (no menu), and a pin in no region under "Elsewhere". A pin is a stand-in
# with the attributes the one saved-pin row reads.
def _places_pin(name: str, uuid_int: int, height: float | None) -> Any:
    """Build one Places pin for the library: a stand-in Favourite and its height."""
    import uuid as uuid_module

    from apps.favourites.today import TodayPin

    favourite = SimpleNamespace(
        uuid=uuid_module.UUID(int=uuid_int),
        name=name,
        created_at=datetime.datetime(2026, 2, 3, 9, 0, tzinfo=datetime.UTC),
        region=None,
        location=SimpleNamespace(latitude=46.1, longitude=7.2, get_absolute_url="#"),
        is_region_pin=False,
        is_retired_resort=False,
        w3w_share_text="",
    )
    return TodayPin(favourite=favourite, height=height)  # type: ignore[arg-type]


def _places_fixture() -> Any:
    """Build the library's Places list: names and menus, no day (SNOW-1508)."""
    from apps.favourites.today import PlaceRegion, PlaceResort, Places, PlacesRegion

    return Places(
        regions=[
            PlacesRegion(
                region=PlaceRegion(
                    region_id="CH-4115",
                    name="Martigny – Verbier",
                    url="#",
                    resorts=[
                        PlaceResort(
                            uuid="00000000-0000-0000-0000-000000000011",
                            name="Verbier",
                            slug="verbier",
                            url="#",
                        )
                    ],
                ),
                pin_uuid="00000000-0000-0000-0000-000000000010",
                pins=[_places_pin("Car park", 12, 1520.0)],
            ),
            PlacesRegion(
                region=PlaceRegion(
                    region_id="CH-2211",
                    name="Südliches Urseren",
                    url="#",
                    resorts=[
                        PlaceResort(
                            uuid="00000000-0000-0000-0000-000000000021",
                            name="Andermatt",
                            slug="andermatt",
                            url="#",
                        )
                    ],
                ),
            ),
        ],
        elsewhere=[_places_pin("Chamonix hut", 31, 2310.0)],
    )


PLACES_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Regions with their resorts and pins, then Elsewhere",
        "solo": True,
        "context": {"places": _places_fixture()},
    },
    {
        "caption": "Nothing saved yet",
        "solo": True,
        "context": {"places": SimpleNamespace(is_empty=True)},
    },
)


# Guest's places note -----------------------------------------------------------
# SNOW-1760: the foot of a guest's Places. It takes no context.

DEVICE_NOTE_VARIANTS: tuple[dict[str, Any], ...] = (
    {"caption": "Saved on this device only", "solo": True, "context": {}},
)


# Trips list ------------------------------------------------------------------
# SNOW-1479: the Saved tab's Trips rows — an organiser's row with its "…",
# a participant's tour with a "…" of View on the map, Add observation and
# Plan a trip, and a participant's plan with a "…" of View on the map and
# Add observation (SNOW-1570).
def _panel_trip(
    name: str,
    uuid_int: int,
    organises: bool,
    day: int,
    *,
    tour: bool = False,
) -> Any:
    """Build one trip stand-in for the library's Trips list."""
    import uuid as uuid_module

    return SimpleNamespace(
        uuid=uuid_module.UUID(int=uuid_int),
        display_name=name,
        date=datetime.date(2026, 11, day),
        start_time=datetime.time(8, 0),
        viewer_organises=organises,
        # SNOW-1569: a trip that has happened.
        has_happened=tour,
        # SNOW-1568: a recorded line.
        started_at=(
            datetime.datetime(2026, 11, day, 8, tzinfo=datetime.UTC) if tour else None
        ),
    )


TRIP_PANEL_ROWS_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Coming up, soonest first, then Earlier, most recent first",
        "solo": True,
        "context": {
            "upcoming": [
                _panel_trip("Rosablanche", 41, True, 14),
                _panel_trip("Mont Fort with Anna", 42, False, 21),
            ],
            "earlier": [
                _panel_trip("Arolla · Sun 8 Nov", 43, True, 8, tour=True),
                _panel_trip("Verbier · Fri 6 Nov", 45, True, 6, tour=True),
                _panel_trip("Col de Balme with Ben", 44, False, 2, tour=True),
            ],
        },
    },
    {
        "caption": "No trips yet",
        "solo": True,
        "context": {"upcoming": [], "earlier": []},
    },
)


# Line sample and the map's line key (SNOW-1731) ------------------------------
# Every line on the map at rest is Planned, Recorded or Other; the sample
# draws a few pixels of each look, and the key names the three.
LINE_SAMPLE_VARIANTS: tuple[dict[str, Any], ...] = (
    {"caption": "Planned — dashed blue", "context": {"kind": "planned"}},
    {"caption": "Recorded — solid green", "context": {"kind": "recorded"}},
    {"caption": "Other — a route with no plan", "context": {"kind": "other"}},
)

MAP_LINE_KEY_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Planned and Other on the map, no recording on the day",
        "context": {"shown": True, "key_id": "component-library-map-line-key"},
    },
    {
        # SNOW-1742: the day's recordings, summed, beside Planned and Other.
        "caption": "Season day — Your season with the day's figures",
        "context": {
            "shown": True,
            "key_id": "component-library-map-line-key-season",
            "season_day": "Sun 21 Dec",
            "season_km": "22.8",
            "season_descent": "2,322",
        },
    },
)


# Layers menu switch row (SNOW-1266; SNOW-1742) -------------------------------
# One on/off row of the map's layers menu: an icon and switch at level one,
# or a tick inside the Conditions group, with an optional second line.
MAP_LAYERS_SWITCH_ROW_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Switch row — Routes, on",
        "context": {
            "key": "routes",
            "label": "Routes",
            "icon": "route",
            "sync": True,
            "checked": True,
        },
    },
    {
        "caption": "Tick row with a hint — Your season, in Conditions",
        "context": {
            "key": "your_season",
            "label": "Your season",
            "hint": "Your recording on the day",
            "icon": "route",
            "sync": True,
            "tick": True,
            "checked": True,
        },
    },
    {
        "caption": "Tick row, off — Observations",
        "context": {
            "key": "community_reports",
            "label": "Observations",
            "icon": "observation",
            "sync": True,
            "tick": True,
        },
    },
)


# Trip section heading ---------------------------------------------------------
# SNOW-1568: the Trips list's two headings, by when, in the eyebrow's colour.
TRIP_SECTION_HEADING_VARIANTS: tuple[dict[str, Any], ...] = (
    {"caption": "Coming up", "context": {"kind": "upcoming", "text": "Coming up"}},
    {"caption": "Earlier", "context": {"kind": "earlier", "text": "Earlier"}},
)


# Add to ----------------------------------------------------------------------
# SNOW-1568: an action on a recorded trip, on the upload's result card.
_RECORDED_TRIP = _panel_trip("Verbier · Fri 13 Mar", 61, True, 13, tour=True)

TRIP_ADD_TO_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Result card — add the upload's trip to a same-day trip",
        "context": {
            "target": _panel_trip("Mont Fort", 62, True, 13),
            "source": _RECORDED_TRIP,
        },
    },
)


# Suunto (SNOW-1535) ----------------------------------------------------------
# The Settings row in both states, and the three toasts Send to Suunto answers.
# ``static`` keeps the toasts in the panel's flow rather than fixed at the
# viewport's foot (includes/_toast.html).
SUUNTO_DEVICES_ROW_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Not connected — Connect goes to Suunto's sign-in",
        "context": {"suunto_connection": None},
    },
    {
        "caption": "Connected — the Suunto username and a disconnect icon",
        "context": {"suunto_connection": SimpleNamespace(username="hugo.rb")},
    },
    {
        "caption": (
            "Connected, with the import — Import new trips and Import old trips"
        ),
        "context": {
            "suunto_connection": SimpleNamespace(
                username="hugo.rb", import_enabled=True, last_imported_at=None
            ),
            "suunto_import_offered": True,
            "suunto_zone": "Europe/Zurich",
        },
    },
)

SUUNTO_SEND_TOAST_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Sent",
        "context": {"outcome": "sent", "static": True},
    },
    {
        "caption": "Not sent — Suunto refused or could not be reached",
        "context": {"outcome": "failed", "static": True},
    },
    {
        "caption": "Not sent — the Suunto sign-in has expired",
        "context": {
            "outcome": "expired",
            "devices_url": "/account/settings/#devices",
            "static": True,
        },
    },
)

# SNOW-1670: one workout in "Import old trips", free to tick and already in.
SUUNTO_OLDER_ROW_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "A workout to choose — the day, its figures and the sport",
        "context": {
            "row": SimpleNamespace(
                key="fixture-free",
                value="fixture-signed-key",
                day=datetime.date(2026, 12, 6),
                figures="14.2km · 1610m ↑ · 6h05m",
                sport="Downhill skiing",
                in_snowdesk=False,
            )
        },
    },
    {
        "caption": "Already in Snowdesk — muted, and its box cannot be ticked",
        "context": {
            "row": SimpleNamespace(
                key="fixture-in",
                value="fixture-signed-key",
                day=datetime.date(2026, 12, 12),
                figures="9.8km · 1240m ↑ · 4h40m",
                sport="Ski touring",
                in_snowdesk=True,
            )
        },
    },
)

# SNOW-1717: what opens under that row when there is no map to draw. The map
# itself is left out: the library loads no MapLibre.
SUUNTO_OLDER_ROUTE_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "No GPS track — an indoor session",
        "context": {},
    },
    {
        "caption": "Suunto failed, or its file could not be read",
        "context": {"route_error": True},
    },
)

# SNOW-1717: the notice under a small map whose basemap painted nothing.
BASEMAP_BLANK_NOTICE_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Revealed — a national basemap outside its own country",
        "context": {"notice_id": "component-library-basemap-blank", "shown": True},
    },
)

# Trip notes ------------------------------------------------------------------
# SNOW-1563: the Trip notes sheet and its observation row.
_TRIP_NOTES_OBSERVATIONS = [
    {"label": "Fresh wind slab · 3,050 m", "latitude": 46.1, "longitude": 7.4},
    {"label": "Whumpfing · 2,780 m", "latitude": 46.11, "longitude": 7.41},
]


def _notes_trip(notes: str) -> Any:
    """Build the trip stand-in the library's Trip notes sheet is on."""
    import uuid as uuid_module

    return SimpleNamespace(
        uuid=uuid_module.UUID(int=51),
        display_name="Pigne d'Arolla",
        date=datetime.date(2026, 11, 8),
        notes=notes,
    )


TRIP_NOTES_SHEET_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "On the day: Notes, two observations, Upload GPX",
        "solo": True,
        "context": {
            "trip": _notes_trip("Cold, wind-packed above 2,800 m."),
            "observations": _TRIP_NOTES_OBSERVATIONS,
            "notes_max_length": 5000,
        },
    },
    {
        "caption": "Nothing filled in yet",
        "solo": True,
        "context": {
            "trip": _notes_trip(""),
            "observations": [],
            "notes_max_length": 5000,
        },
    },
)

TRIP_OBSERVATION_ROW_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "With its elevation",
        "context": {"observation": _TRIP_NOTES_OBSERVATIONS[0]},
    },
    {
        "caption": "Elevation not known yet",
        "context": {
            "observation": {
                "label": "Shooting cracks",
                "latitude": 46.1,
                "longitude": 7.4,
            }
        },
    },
)


# The trip's own page --------------------------------------------------------
# SNOW-1570: the in-page notes form, the trip's notes and observations cards,
# and the recap card a trip that happened shows. SNOW-1584: the title row and
# its "…", which took over the action row's buttons.
def _page_trip(*, tour: bool = False, notes: str = "", description: str = "") -> Any:
    """Build the trip stand-in the library's trip-page parts are on."""
    import uuid as uuid_module

    return SimpleNamespace(
        uuid=uuid_module.UUID(int=71),
        display_name="Dawn patrol",
        date=datetime.date(2026, 12, 4),
        start_time=datetime.time(7, 30),
        notes=notes,
        description=description,
        has_happened=tour,
        meeting_point=SimpleNamespace(latitude=46.0961, longitude=7.2286),
    )


def _page_title_row(*, organiser: bool, tour: bool = False) -> dict[str, Any]:
    """Build the title row's context, its "…" menu drawn open."""
    trip = _page_trip(tour=tour)
    return {
        "trip": trip,
        "is_organiser": organiser,
        "organiser_label": "marta",
        "trip_eyebrow": "Trip \u00b7 Fri 4 Dec"
        if tour
        else "Planned trip \u00b7 Fri 4 Dec",
        "can_edit": organiser,
        "plan_again_url": "#",
        "menu_open": True,
    }


TRIP_ACTIONS_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": (
            "The organiser's plan: Plan again, Share line, Share trip, Upload GPX,"
            " Rename, Delete"
        ),
        "solo": True,
        "context": _page_title_row(organiser=True),
    },
    {
        "caption": "The organiser's recorded trip: Edit recording too",
        "solo": True,
        "context": _page_title_row(organiser=True, tour=True),
    },
    {
        "caption": "A participant: whose trip it is, and Plan again in the \u2026",
        "solo": True,
        "context": _page_title_row(organiser=False),
    },
)

TRIP_NOTES_PAGE_FORM_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Add trip notes, nothing written yet",
        "context": {"trip": _page_trip(), "notes_max_length": 5000},
    },
    {
        "caption": "Edit trip notes",
        "context": {
            "trip": _page_trip(tour=True, notes="Great snow off the Col de la Chaux."),
            "notes_max_length": 5000,
        },
    },
)

TRIP_PAGE_NOTES_CARDS_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "The organiser's: trip notes with Edit, two observations",
        "solo": True,
        "context": {
            "trip": _page_trip(
                tour=True,
                notes="Great snow off the Col de la Chaux, wind crust above 3,000 m.",
            ),
            "trip_has_notes": True,
            "trip_observations": _TRIP_NOTES_OBSERVATIONS,
            "can_edit": True,
            "observe_url": "#",
        },
    },
    {
        "caption": "The organiser's plan: + Add notes and + Add observation",
        "solo": True,
        "context": {
            "trip": _page_trip(),
            "trip_has_notes": False,
            "trip_observations": [],
            "can_edit": True,
            "observe_url": "#",
        },
    },
    {
        "caption": "The share page: no controls, and no empty card",
        "solo": True,
        "context": {
            "trip": _page_trip(tour=True),
            "trip_has_notes": False,
            "trip_observations": _TRIP_NOTES_OBSERVATIONS[:1],
            "public_view": True,
        },
    },
)

TRIP_RECAP_CARD_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": (
            "Meeting place, Planned and the meeting note; no bulletin or "
            "forecast reached the day"
        ),
        "context": {
            "trip": _page_trip(tour=True, description="Meet at the Médran car park."),
            "meeting_point_place": {"place": "At the route's start", "maps_url": "#"},
            "trip_dangers": [],
            "trip_weather": None,
            "trip_estimate": "~5h00m, 3h20m moving",
        },
    },
    {
        "caption": "No estimate: Planned is left out",
        "context": {
            "trip": _page_trip(tour=True),
            "meeting_point_place": {"place": "At the route's start", "maps_url": "#"},
            "trip_dangers": [],
            "trip_weather": None,
            "trip_estimate": "",
        },
    },
)


# Shared trip band --------------------------------------------------------------
# SNOW-1596: the band above the trip page, a row per live link; SNOW-1733's
# line row shows to anyone on the trip.
# No "neither live" variant: the band renders hidden then, so it would show
# an empty panel.
TRIP_SHARE_BAND_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "The trip's link is live",
        "context": {
            "trip": _page_trip(),
            "trip_share_live": True,
            "line_share_live": False,
        },
    },
    {
        "caption": "The trip's and the line's links are both live",
        "context": {
            "trip": _page_trip(tour=True),
            "trip_share_live": True,
            "line_share_live": True,
        },
    },
    {
        "caption": "The line's link alone is live",
        "context": {
            "trip": _page_trip(tour=True),
            "trip_share_live": False,
            "line_share_live": True,
        },
    },
)

# Since strip -----------------------------------------------------------------
# SNOW-1328: what moved in a region's bulletin since the day before.
SINCE_STRIP_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Up, problems came and went",
        "context": {
            "heading": "Since Tuesday",
            "direction": "up",
            "summary": "Up from Considerable (3−).",
            "previous_tile": {"max_rating": "considerable", "max_subdivision": "-"},
            "current_tile": {"max_rating": "considerable", "max_subdivision": "="},
            "rows": [
                {
                    "problem_type": "new_snow",
                    "name": "New snow",
                    "status": "new",
                    "tag": "New",
                },
                {
                    "problem_type": "persistent_weak_layers",
                    "name": "Persistent weak layers",
                    "status": "changed",
                    "tag": "Conditions changed",
                },
                {
                    "problem_type": "wet_snow",
                    "name": "Wet snow",
                    "status": "gone",
                    "tag": "Gone",
                },
                {
                    "problem_type": "wind_slab",
                    "name": "Wind slab",
                    "status": "gone",
                    "tag": "Gone",
                },
            ],
        },
    },
    {
        "caption": "Down, level only",
        "context": {
            "heading": "Since Monday",
            "direction": "down",
            "summary": "Down from Considerable (3+).",
            "previous_tile": {"max_rating": "considerable", "max_subdivision": "+"},
            "current_tile": {"max_rating": "considerable", "max_subdivision": "="},
            "rows": [],
            "quiet_text": "No change to the problems.",
        },
    },
    {
        "caption": "Held, one problem changed",
        "context": {
            "heading": "Since Wednesday",
            "direction": "held",
            "summary": "Level held at Considerable (3).",
            "previous_tile": {"max_rating": "considerable", "max_subdivision": "="},
            "current_tile": {"max_rating": "considerable", "max_subdivision": "="},
            "rows": [
                {
                    "problem_type": "persistent_weak_layers",
                    "name": "Persistent weak layers",
                    "status": "changed",
                    "tag": "Conditions changed",
                },
            ],
        },
    },
    {
        "caption": "Quiet",
        "context": {
            "heading": "Since Friday",
            "direction": "held",
            "summary": "Level held at Moderate (2).",
            "previous_tile": {"max_rating": "moderate", "max_subdivision": "+"},
            "current_tile": {"max_rating": "moderate", "max_subdivision": "+"},
            "rows": [],
            "quiet_text": "No change to the level or the problems.",
        },
    },
)


# Terrain filter key ----------------------------------------------------------
# SNOW-978: the map's terrain-filter colour key. No parameters — one variant.
TERRAIN_FILTER_KEY_VARIANTS: tuple[dict[str, Any], ...] = (
    {"caption": "Default", "context": {}},
)


# Theme preference -------------------------------------------------------------
# The settings page's light/dark/system radio group. It takes no parameters, so
# there is exactly one variant — the library entry exists to make the control
# discoverable ("reuse first"), not to show off states.
#
# The rendered variant always shows "System" selected, because that is what the
# server sends: the real preference is in localStorage and
# static/js/theme_preference.js checks the matching radio on load. The library
# renders the partial without that script, so what appears here is the
# no-JavaScript state, which is the honest thing to show.
THEME_PREFERENCE_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Default",
        "context": {},
    },
)


# Map overlay toggle -----------------------------------------------------------
# The "Show on the map" footer strip of the four map panels. SNOW-658 built
# it, SNOW-904 deleted it, and the two-capsule control column restored it —
# bound to the layers-menu row for the same layer rather than replacing it.
# Pure markup: static/js/map_panel_overlay_switch.js binds the four real ids,
# and these namespaced ids are never among them.

MAP_OVERLAY_TOGGLE_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "As every map panel renders it",
        "context": {
            "id": "component-library-map-overlay-toggle-panel",
            "label": "Show on the map",
        },
    },
    {
        "caption": "A longer label, to check the switch holds its size",
        "context": {
            "id": "component-library-map-overlay-toggle-long",
            "label": "Show the community's field observations on the map",
        },
    },
)


# Region alerts switch (SNOW-1498) ---------------------------------------------
# The "Alerts for this region" switch at the foot of a region's bulletin.
# Namespaced switch ids, so map_region_sheet.js never mistakes one for the
# sheet's own; "#" for the post, so a flip here writes nothing.

REGION_ALERTS_SWITCH_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "On: a place in the region has its alerts on",
        "context": {
            "switch_id": "component-library-region-alerts-on",
            "alert_switch": {"on": True, "account_off": False, "url": "#"},
        },
    },
    {
        "caption": "Off, with the account's alerts off",
        "context": {
            "switch_id": "component-library-region-alerts-account-off",
            "alert_switch": {"on": False, "account_off": True, "url": "#"},
        },
    },
    {
        "caption": "Turned on at the saved-pin limit",
        "context": {
            "switch_id": "component-library-region-alerts-limit",
            "alert_switch": {"on": False, "account_off": False, "url": "#"},
            "limit_reached": True,
        },
    },
)

# Overflow menu (SNOW-645) -----------------------------------------------------
# First use: the "Manage downloads" sheet's per-row Rename/Remove actions.
# `open=True` on one variant so the menu's contents are visible without
# overflow_menu.js running — the component library page loads no
# interaction JS for any partial (see that module's own header).

OVERFLOW_MENU_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Closed",
        "context": {
            "trigger_id": "component-library-overflow-trigger-closed",
            "menu_id": "component-library-overflow-menu-closed",
            "trigger_label": "More actions",
            "items": [
                {"label": "Rename"},
                {"label": "Remove"},
            ],
        },
    },
    {
        "caption": "Open — custom area (Rename + Remove)",
        "context": {
            "trigger_id": "component-library-overflow-trigger-open",
            "menu_id": "component-library-overflow-menu-open",
            "trigger_label": "More actions",
            "items": [
                {"label": "Rename"},
                {"label": "Remove"},
            ],
            "open": True,
        },
    },
    {
        "caption": "Open — region (Remove only)",
        "context": {
            "trigger_id": "component-library-overflow-trigger-region",
            "menu_id": "component-library-overflow-menu-region",
            "trigger_label": "More actions",
            "items": [
                {"label": "Remove"},
            ],
            "open": True,
        },
    },
    {
        # The routes panel's add menu (8 Nov 2026): a + in a glass roundel
        # beside the panel's ×, and a wide menu whose items carry a line of
        # description each.
        "caption": "Open — roundel + trigger, wide (routes panel's add menu)",
        "context": {
            "trigger_id": "component-library-overflow-trigger-add",
            "menu_id": "component-library-overflow-menu-add",
            "trigger_label": "Add a route",
            "trigger_icon": "includes/_icon_plus.html",
            "roundel": True,
            "wide": True,
            "items_template": "public/partials/_route_add_menu_items.html",
            "open": True,
        },
    },
    {
        # SNOW-1572: a labelled trigger, for one action with a choice under
        # it — Share on a recorded trip, offering Share trip and Share track.
        "caption": "Open — a labelled trigger (Share on a recorded trip)",
        "context": {
            "trigger_id": "component-library-overflow-trigger-share",
            "menu_id": "component-library-overflow-menu-share",
            "trigger_label": "Share this trip or its track",
            "trigger_text": "Share",
            "items_template": "trips/partials/_trip_share_menu_items.html",
            "trip": SimpleNamespace(uuid="00000000-0000-0000-0000-000000000072"),
            "open": True,
        },
    },
    {
        # SNOW-1479: a field observation's row — a menu of one, the recorded
        # exception to "one action is a bare icon", so every Saved list's
        # rows carry the same "…".
        "caption": "Open — a menu of one (observation row)",
        "context": {
            "trigger_id": "component-library-overflow-trigger-observation",
            "menu_id": "component-library-overflow-menu-observation",
            "trigger_label": "Actions for Avalanche",
            "items_template": "observations/partials/_observation_row_menu_items.html",
            "observation": SimpleNamespace(uuid="00000000-0000-0000-0000-000000000051"),
            "label": "Avalanche",
            "open": True,
        },
    },
)


# Route rail (SNOW-1018) -------------------------------------------------------
# The route rail is rendered once, empty and hidden, and filled by
# static/js/route_rail.js for whichever route is open — this page runs no
# interaction JS, so the one variant shows the empty shell: the eyebrow,
# the actions menu (every item, as an owned route has them), the ×, the
# (blank) title and meta line, the (blank) lane, the hint and the point
# header, rendered `static` — visible and in
# normal flow rather than hidden and docked over a map that is not here.
# The URL templates are placeholders; nothing here posts.

_ROUTE_RAIL_SHELL: dict[str, Any] = {
    "route_rename_url_template": "/routes/partials/__UUID__/rename/",
    "route_share_url_template": "/l/route/__UUID__/share/",
    "route_stop_url_template": "/l/route/__UUID__/stop/",
    "route_delete_url_template": "/routes/partials/__UUID__/delete/",
    "route_name_max_length": Route._meta.get_field("name").max_length,
    # Every item: Download GPX and Send to Suunto, as an owned route has
    # them for a connected reader inside both flags.
    "gpx_download_enabled": True,
    "suunto_send_enabled": True,
    "suunto_connected": True,
    "static": True,
}

ROUTE_RAIL_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Empty shell — filled by route_rail.js when a route opens",
        "context": _ROUTE_RAIL_SHELL,
    },
    # SNOW-1537, SNOW-1568: the kind line, by where the route came from —
    # route_rail_core.js ``eyebrow`` writes these on the map from the
    # feature's provenance. A route is a line, so none says "Planned".
    {
        "caption": "Eyebrow — a route saved from a recorded trip",
        "context": {**_ROUTE_RAIL_SHELL, "eyebrow": "Route · Skied Fri 13 Mar"},
    },
    {
        "caption": "Eyebrow — an uploaded GPX with no times",
        "context": {**_ROUTE_RAIL_SHELL, "eyebrow": "Route · Uploaded"},
    },
    {
        "caption": "Eyebrow — a copy of an SAC ski tour",
        "context": {**_ROUTE_RAIL_SHELL, "eyebrow": "Route · SAC"},
    },
    {
        "caption": "Eyebrow — a route drawn on the map",
        "context": {**_ROUTE_RAIL_SHELL, "eyebrow": "Route · Drawn"},
    },
)


# Route edit panel (SNOW-1536) -------------------------------------------------
# Edit route's panel, rendered once, empty and hidden inside the route rail
# and filled by static/js/route_edit.js. This page runs no interaction JS,
# so the one variant shows the shell `static`: the header, the toggle, the
# (blank) lane, the hint and the Removing / Keeping table with no figures.

ROUTE_EDIT_PANEL_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Empty shell — filled by route_edit.js when Edit route opens",
        "context": {"static": True},
    },
)

# The chip under the edit panel's profile once the cut has snapped to a
# changeover; the map writes one of the two below.

ROUTE_EDIT_SNAP_CHIP_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Snapped to the top of a climb",
        "context": {"static": True, "text": "Snapped to the top of the climb"},
    },
    {
        "caption": "Snapped to the bottom of a descent",
        "context": {"static": True, "text": "Snapped to the bottom of the descent"},
    },
)

# Edit recording (SNOW-1741) -------------------------------------------------
# The panel, rendered once, empty and hidden inside the route rail and filled
# by static/js/recording_edit.js. Shown ``static`` with what the script would
# write for the Verbier day of Hugo's mockup: a lift, a descent selected with
# the climb after it, a hidden descent, and a new lift tinted until Save. A
# selection shows Save as line under the bar (SNOW-1743), and a saved line
# its notice.

_RECORDING_EDIT_ROWS: tuple[dict[str, Any], ...] = (
    {
        "kind": "lift",
        "label": "Lift",
        "figures": "529m ↑ · 1.5km",
        "start": "10:37",
    },
    {
        "kind": "descent",
        "label": "Descent 1",
        "figures": "71m · 0.4km",
        "start": "10:52",
        "selected": True,
    },
    {
        "kind": "climb",
        "label": "Climb 1",
        "figures": "332m · 0.5km",
        "start": "10:54",
        "selected": True,
    },
    {
        "kind": "descent",
        "label": "Descent 2",
        "figures": "423m · 1.9km",
        "start": "10:54",
    },
    {
        "kind": "descent",
        "label": "Descent 5",
        "figures": "503m · 2.5km",
        "start": "12:34",
        "hidden_leg": True,
    },
)

RECORDING_EDIT_PANEL_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Two legs selected — Lift · Combine · Hide, then Save as line",
        "context": {
            "static": True,
            "sample": {
                "name": "Verbier · Tue 15 Dec",
                "count": "8 runs · 14 legs · 1 hidden",
                "figures": "2,931m ↓ · 18.3km",
                "selected": 2,
                "rows": _RECORDING_EDIT_ROWS,
            },
        },
    },
    {
        "caption": "Nothing selected — the totals, Cancel and Save",
        "context": {
            "static": True,
            "sample": {
                "name": "Verbier · Tue 15 Dec",
                "count": "8 runs · 14 legs · 1 hidden",
                "figures": "2,931m ↓ · 18.3km",
                "rows": tuple(
                    {**row, "selected": False} for row in _RECORDING_EDIT_ROWS
                ),
            },
        },
    },
    {
        "caption": "A hidden leg selected — Hide becomes Show",
        "context": {
            "static": True,
            "sample": {
                "name": "Verbier · Tue 15 Dec",
                "count": "5 runs · 11 legs · 1 hidden",
                "figures": "2,428m ↓ · 15.4km",
                "selected": 1,
                "show": True,
                "rows": (
                    {**_RECORDING_EDIT_ROWS[0], "selected": False},
                    {**_RECORDING_EDIT_ROWS[4], "selected": True},
                ),
            },
        },
    },
    {
        "caption": "Line saved — Save as line's notice, with View (SNOW-1743)",
        "context": {
            "static": True,
            "sample": {
                "name": "Verbier · Tue 15 Dec",
                "count": "8 runs · 14 legs · 1 hidden",
                "figures": "2,931m ↓ · 18.3km",
                "notice": "Line saved",
                "view": True,
                "rows": tuple(
                    {**row, "selected": False} for row in _RECORDING_EDIT_ROWS
                ),
            },
        },
    },
    {
        "caption": "One lift selected — Lift becomes Run",
        "context": {
            "static": True,
            "sample": {
                "name": "Verbier · Tue 15 Dec",
                "count": "8 runs · 14 legs",
                "figures": "2,931m ↓ · 18.3km",
                "selected": 1,
                "run": True,
                "rows": ({**_RECORDING_EDIT_ROWS[0], "selected": True},),
            },
        },
    },
)

# One row of the panel: a lift, a selected descent, a hidden leg, a new lift.

RECORDING_EDIT_ROW_VARIANTS: tuple[dict[str, Any], ...] = (
    {"caption": "Lift — the cabin, its rise", "context": _RECORDING_EDIT_ROWS[0]},
    {"caption": "Selected descent", "context": _RECORDING_EDIT_ROWS[1]},
    {
        "caption": "Hidden descent — faint, the eye, no label",
        "context": _RECORDING_EDIT_ROWS[4],
    },
    {
        "caption": "A new lift, tinted until Save",
        "context": {
            "kind": "lift",
            "label": "Lift",
            "figures": "403m ↑ · 0.9km",
            "start": "10:50",
            "fresh": True,
        },
    },
    {
        "caption": "Untimed climb — no start time",
        "context": {**_RECORDING_EDIT_ROWS[2], "selected": False, "start": ""},
    },
)

# Aspect wheel (SNOW-1063) -----------------------------------------------------
# One route segment's heading (inner ring) and the way the ground under it
# faces (outer ring), drawn client-side by static/js/aspect_wheel.js from
# the state below — ``wheelState``'s shape in static/js/aspect_wheel_core.js.
# Sectors run 0 (N) to 7 (NW); ``gradeDeg`` is the track's own gradient,
# positive climbing. Eight states at 48 px, then the first again at 120 px.


def _aspect_wheel_variant(
    caption: str, state: dict[str, Any], size: int = 48
) -> dict[str, Any]:
    """Return one aspect-wheel variant with its state JSON-encoded."""
    return {
        "caption": caption,
        "context": {"state_json": json.dumps(state), "size": size},
    }


_FALL_LINE_DESCENT: dict[str, Any] = {
    "track": [4],
    "gradeDeg": -31,
    "prev": {"sector": 3, "gradeDeg": -28},
    "next": {"sector": 5, "gradeDeg": -33},
    "terrain": {"kind": "faces", "sector": 4, "slopeDeg": 34},
}

ASPECT_WHEEL_VARIANTS: tuple[dict[str, Any], ...] = (
    _aspect_wheel_variant(
        "Fall-line descent — heading S down a 34° S face", _FALL_LINE_DESCENT
    ),
    _aspect_wheel_variant(
        "Traverse — heading E across a 36° S face, level (under 5°)",
        {
            "track": [2],
            "gradeDeg": -4,
            "prev": {"sector": 1, "gradeDeg": -5},
            "next": {"sector": 3, "gradeDeg": -3},
            "terrain": {"kind": "faces", "sector": 4, "slopeDeg": 36},
        },
    ),
    _aspect_wheel_variant(
        "Climbing the fall line — heading N up a 31° S face",
        {
            "track": [0],
            "gradeDeg": 27,
            "prev": {"sector": 7, "gradeDeg": 24},
            "next": {"sector": 1, "gradeDeg": 26},
            "terrain": {"kind": "faces", "sector": 4, "slopeDeg": 31},
        },
    ),
    _aspect_wheel_variant(
        "Turn inside the segment — NW then NE, both sectors lit",
        {
            "track": [7, 1],
            "gradeDeg": 12,
            "prev": {"sector": 6, "gradeDeg": 10},
            "next": {"sector": 2, "gradeDeg": 14},
            "terrain": {"kind": "faces", "sector": 4, "slopeDeg": 33},
        },
    ),
    _aspect_wheel_variant(
        "Flat ground — outer ring unlit",
        {
            "track": [2],
            "gradeDeg": -4,
            "prev": None,
            "next": {"sector": 3, "gradeDeg": -3},
            "terrain": {"kind": "flat"},
        },
    ),
    _aspect_wheel_variant(
        "No terrain data — outer ring grey",
        {
            "track": [5],
            "gradeDeg": -14,
            "prev": {"sector": 4, "gradeDeg": -12},
            "next": None,
            "terrain": {"kind": "unknown"},
        },
    ),
    _aspect_wheel_variant(
        "Level track — a bar, not a triangle",
        {
            "track": [6],
            "gradeDeg": 0.8,
            "prev": {"sector": 5, "gradeDeg": 1.2},
            "next": {"sector": 7, "gradeDeg": -0.5},
            "terrain": {"kind": "faces", "sector": 0, "slopeDeg": 28},
        },
    ),
    _aspect_wheel_variant(
        "Route start — no previous segment",
        {
            "track": [3],
            "gradeDeg": 8,
            "prev": None,
            "next": {"sector": 4, "gradeDeg": 9},
            "terrain": {"kind": "faces", "sector": 6, "slopeDeg": 22},
        },
    ),
    _aspect_wheel_variant("Fall-line descent at 120 px", _FALL_LINE_DESCENT, size=120),
)


# Point header (SNOW-1064; the route panel's point header since SNOW-1068) -----
# One point on the open route, read in words: the aspect wheel at 48 px and
# two labelled lines (SNOW-1094) — Track (heading · the track's steepness
# on its own scale and how it lies on the slope, as one phrase) and Slope
# (the ground in the EAWS words, with the side it falls on a traverse or a
# turn, or both sides where a turn crosses the fall line). There is no
# turn or switchback kind: the heading pair and the two sides already say
# it. The lines here are what route_point_card_core.js's
# ``reading`` writes for each state; on the map the header is filled
# client-side from the route cursor, and hidden while no point is placed.


def _point_card_variant(
    caption: str,
    state: dict[str, Any],
    headline: str = "",
    ground: str = "",
) -> dict[str, Any]:
    """Return one point-header variant."""
    return {
        "caption": caption,
        "context": {
            "static": True,
            "state_json": json.dumps(state),
            "headline": headline,
            "ground": ground,
        },
    }


# The wheel under a lift card: nothing lit, as route_point_card.js leaves it.
_UNLIT_POINT_STATE: dict[str, Any] = {
    "track": [],
    "gradeDeg": None,
    "prev": None,
    "next": None,
    "terrain": {"kind": "flat"},
}

POINT_CARD_VARIANTS: tuple[dict[str, Any], ...] = (
    _point_card_variant(
        "Fall line descent — 37° down a 42° face",
        {
            "track": [2],
            "gradeDeg": -37,
            "prev": {"sector": 2, "gradeDeg": -37},
            "next": {"sector": 4, "gradeDeg": -26},
            "terrain": {"kind": "faces", "sector": 2, "slopeDeg": 42},
        },
        "E · Fall line · 35°+",
        "Extremely steep · 40°+",
    ),
    _point_card_variant(
        "Fall line climb — 22° up a 31° face",
        {
            "track": [0],
            "gradeDeg": 22,
            "prev": {"sector": 7, "gradeDeg": 20},
            "next": {"sector": 1, "gradeDeg": 23},
            "terrain": {"kind": "faces", "sector": 4, "slopeDeg": 31},
        },
        "N · Fall line · 20°+",
        "Steep · 30–35°",
    ),
    _point_card_variant(
        "Rising traverse — 13° across a 33° north face",
        {
            "track": [3],
            "gradeDeg": 13,
            "prev": {"sector": 2, "gradeDeg": 6},
            "next": {"sector": 4, "gradeDeg": 3},
            "terrain": {"kind": "faces", "sector": 0, "slopeDeg": 33},
        },
        "SE · Traverse · 10–15°",
        "Steep · 30–35°, falling skier's left",
    ),
    _point_card_variant(
        "Descending traverse — 9° across a 28° face",
        {
            "track": [2],
            "gradeDeg": -9,
            "prev": {"sector": 1, "gradeDeg": -8},
            "next": None,
            "terrain": {"kind": "faces", "sector": 4, "slopeDeg": 28},
        },
        "E · Traverse · 5–15°",
        "Moderate · 5–30°, falling skier's right",
    ),
    _point_card_variant(
        "Level traverse — under 5° across a 36° face",
        {
            "track": [6],
            "gradeDeg": 2,
            "prev": None,
            "next": {"sector": 6, "gradeDeg": 1},
            "terrain": {"kind": "faces", "sector": 0, "slopeDeg": 36},
        },
        "W · Traverse · under 5°",
        "Very steep · 35–40°, falling skier's right",
    ),
    _point_card_variant(
        "Climb across the fall line — Col de la Chaux, 13° up through a kick turn",
        {
            "track": [4, 1],
            "gradeDeg": 13.28,
            "prev": None,
            "next": None,
            "terrain": {"kind": "faces", "sector": 7, "slopeDeg": 35},
        },
        "S → NE · Ascent · 10–15°",
        "Very steep · 35–40°, falling skier's right, then left",
    ),
    _point_card_variant(
        "Climb that turns on one side — Col de la Chaux, the side from both ends",
        {
            "track": [1, 2],
            "gradeDeg": 13.29,
            "prev": None,
            "next": None,
            "terrain": {"kind": "faces", "sector": 7, "slopeDeg": 31.8},
        },
        "NE → E · Ascent · 10–15°",
        "Steep · 30–35°, falling skier's left",
    ),
    _point_card_variant(
        "Fall line while turning — Backside, one end heads straight down",
        {
            "track": [0, 1],
            "gradeDeg": -24.04,
            "prev": None,
            "next": None,
            "terrain": {"kind": "faces", "sector": 0, "slopeDeg": 30.8},
        },
        "N → NE · Fall line · 15–25°",
        "Steep · 30–35°",
    ),
    _point_card_variant(
        "Climbing while heading downhill — the gradient overrules the chord",
        {
            "track": [2],
            "gradeDeg": 6,
            "prev": {"sector": 1, "gradeDeg": 9},
            "next": None,
            "terrain": {"kind": "faces", "sector": 2, "slopeDeg": 31},
        },
        "E · Ascent · 5–10°",
        "Steep · 30–35°",
    ),
    _point_card_variant(
        "Flat ground — the track alone",
        {
            "track": [2],
            "gradeDeg": -8,
            "prev": None,
            "next": None,
            "terrain": {"kind": "flat"},
        },
        "E · Descent · 5–15°",
        "Flat · under 5°",
    ),
    _point_card_variant(
        "No terrain data — the ground was not sampled",
        {
            "track": [5],
            "gradeDeg": 1,
            "prev": None,
            "next": None,
            "terrain": {"kind": "unknown"},
        },
        "SW · Level",
        "No terrain data",
    ),
)

# SNOW-994: a point on a lift ride shows the lift card over the terrain
# parts, which keep their height; the words are route_point_card_core.js's
# ``liftReading``. The registry lists them after the terrain states.
LIFT_POINT_CARD_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "On a lift ride — the kind named by the map",
        "context": {
            "static": True,
            "state_json": json.dumps(_UNLIT_POINT_STATE),
            "lift_title": "Lift · Gondola",
            "lift_detail": "1,520 m → 2,210 m · 0h06m",
        },
    },
    {
        "caption": "On a lift ride — the kind not known",
        "context": {
            "static": True,
            "state_json": json.dumps(_UNLIT_POINT_STATE),
            "lift_title": "Lift",
            "lift_detail": "2,270 m → 2,914 m · 0h07m",
        },
    },
)

# SNOW-1537: a stop selected by its pause mark on the profile shows the stop
# card in the same slot, over the invisible terrain parts: "Stop" and how
# long it lasted, in the shared duration rule.
STOP_POINT_CARD_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "A stop selected on the profile",
        "context": {
            "static": True,
            "state_json": json.dumps(_UNLIT_POINT_STATE),
            "stop_detail": "0h20m",
        },
    },
)


# UGC panel + row (SNOW-658) ---------------------------------------------------
# The skeleton and row shape shared by the three map panels that manage a
# user's own data — downloads, favourites, field observations. Hugo's "Map
# panels — common format" design: five shell parts in a fixed order, one
# row anatomy of five slots.
#
# `rows_template`, `icon_template` and `actions_template` all take a
# template PATH because Django has no slot mechanism (see
# includes/_ugc_panel.html's own header). The library hands the panel a
# demo template rendering two static rows — every real caller's list
# either loads over HTMX or is filled by JS, and this page runs neither.
#
# There is no `toggle_label`: the footer switch reads "Show on the map" on
# every panel, so the shared partial owns the string. `toggle_id` is
# namespaced so the real switch module never finds the library's copy.

UGC_PANEL_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Places panel (no header extra)",
        "context": {
            "title": "Places",
            "icon_template": "includes/_icon_pin.html",
            "context_line": "Places are private and not shared.",
            "section_label": "Places",
            "rows_template": "public/partials/_ugc_panel_demo_rows.html",
            "cta_label": "Add a place",
            "toggle_id": "component-library-ugc-panel-toggle-favourites",
        },
    },
    {
        "caption": "Downloads panel (budget block in the foot)",
        "context": {
            "title": "Downloads",
            "icon_template": "includes/_icon_downloads.html",
            "context_line": (
                "Your areas follow your account. The map data and the budget "
                "stay on this device."
            ),
            # No section_label: this panel groups its rows under two
            # headings of its own, rendered from its rows template.
            "foot_template": "public/partials/_map_downloads_budget.html",
            "rows_template": "public/partials/_ugc_panel_demo_rows.html",
            "cta_label": "Download an area",
            "toggle_id": "component-library-ugc-panel-toggle-downloads",
        },
    },
)


# UGC panel group (SNOW-832) ---------------------------------------------------
# One titled group of rows, headed by the value of whatever axis the panel
# groups along. The downloads panel is the one caller: its groups are
# BASEMAPS, so each heading carries that basemap's identity colour as a
# swatch and a rule, and its own total for this device.
#
# The variants below cover the three states the heading has: a named
# group, the group whose basemap cannot be named (bg-sync-off, never
# .basemap-identity-fill's keyless green), and a named group with rows in
# it — which is what shows the heading against the list it heads, and the
# reason the first row draws no hairline of its own.

UGC_PANEL_GROUP_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Named group — swatch, label, this device's total",
        "context": {
            "label": "IGN (FR)",
            "label_hook": "group-label",
            "total": "58.2 MB",
            "basemap_key": "ign_plan",
        },
    },
    {
        "caption": "Named group, with its rows",
        "context": {
            "label": "Winter map",
            "total": "18.2 MB",
            "basemap_key": "swisstopo_winter",
            "rows_template": "public/partials/_ugc_panel_group_demo_rows.html",
        },
    },
    {
        # A record written before the basemap was stored with a download,
        # an orphaned bucket, or a key the picker no longer offers. Named
        # rather than left blank — an unlabelled heading over real rows
        # reads as a rendering fault — and neutral rather than green.
        "caption": "Unnamed group — the basemap this device cannot resolve",
        "context": {
            "label": "Unknown basemap",
            "total": "5.1 MB",
            "unknown": True,
        },
    },
)


UGC_PANEL_ROW_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        # SNOW-1731: Saved → Routes leads every row with its line's look.
        "caption": "Row led by its line's sample (Saved → Routes)",
        "context": {
            "label": "Dawn patrol",
            "meta": "Wed 30 Dec · 07:30 · 3.4km · 840m ↑",
            "line_sample": "planned",
            "focus_target": "7.231800,46.089100,7.290300,46.120400",
            "focus_label": "Open Dawn patrol",
        },
    },
    {
        # Every variant here takes the downloads panel's actions template,
        # which is the only one that renders without a model instance in
        # context. It is also the fullest: a pencil and a trash. A panel
        # with one action renders the same row minus the pencil.
        "caption": "Plain row — label, meta line, actions",
        "context": {
            "label": "Arolla ridge",
            "meta": "Val d'Hérens",
            "actions_template": "includes/_map_downloads_row_actions.html",
        },
    },
    {
        # The caption said "the label itself is the edit target" until the
        # label grew a job of its own (below). It never was: SNOW-658 took
        # rename off the label and left it on the pencil, which is the
        # control this variant actually renders.
        "caption": "Renameable row — the pencil opens an editor over the label",
        "context": {
            "label": "Cabane des Dix",
            "meta": "Val des Dix",
            "renameable": True,
            "rename_label": "Favourite name",
            "actions_template": "includes/_map_downloads_row_actions.html",
        },
    },
    {
        # The map panels' rows only. Pressing the name frames that place —
        # a route's bbox, a pin's coordinates — which is why the name is a
        # real button here and inert text in every variant above: the
        # difference is visible at rest as the hover fill and the focus
        # ring a `<span>` cannot take.
        "caption": "Row whose name frames its place on the map",
        "context": {
            "label": "Lac de Vaux hike",
            "meta": "8.4km · 645m ↑ · 525m ↓ · 3h10m",
            "focus_target": "7.231800,46.089100,7.290300,46.120400",
            "focus_label": "Zoom to Lac de Vaux hike",
            "actions_template": "includes/_map_downloads_row_actions.html",
        },
    },
    {
        # SNOW-832: the downloads row lost its coloured left-edge rule
        # (basemap identity is a GROUP heading now) and its trailing mono
        # size column (folded into the meta line, beside the kind). What
        # is left is the same anatomy every other panel's row has.
        "caption": "Downloads row — kind and size on one meta line",
        "context": {
            "label": "Verbier",
            "meta": "Region · 18.2 MB",
            "actions_template": "includes/_map_downloads_row_actions.html",
        },
    },
    {
        # SNOW-1420: the downloads sheet is the home for offline, so each
        # row it holds leads with the area's verdict as a dot. The markup
        # renders it neutral; map_downloads_manager.js paints the colour
        # and the reason line from the stored record.
        "caption": "Downloads row with its offline answer — a verdict dot",
        "context": {
            "label": "Zermatt",
            "meta": "Region · 24.6 MB",
            "status_dot": True,
            "actions_template": "includes/_map_downloads_row_actions.html",
        },
    },
    {
        # SNOW-711. The account page's favourite row is the only one with
        # a disclosure: the map panels reach a pin's detail by tapping the
        # pin, which is a control they already have and this page has not.
        "caption": "Row with a trailing disclosure — expands under itself",
        "context": {
            "label": "Cabane des Dix",
            "meta": "Val des Dix · saved 3 Feb 2026",
            "actions_template": "includes/_map_downloads_row_actions.html",
            "disclosure_template": "includes/_row_disclosure.html",
            "disclosure_href": "#",
            "disclosure_panel_id": "component-library-row-disclosure-panel",
            "disclosure_label": "Show details for Cabane des Dix",
        },
    },
)


# Downloads inventory (SNOW-1418) ---------------------------------------------
# What one area holds, as map_downloads_manager.js paints it under the row:
# Hugo's mockup frame "Downloads · what's in Zermatt", with yesterday's
# bulletin, and the same list signed out. SNOW-1583: each part is on the
# device (green, with its date where it has one) or "Missing" (amber; red
# for the map), and the region boundaries have their own row.
_INVENTORY_HELD = "bg-sync-ok"
_INVENTORY_MISSING = "bg-sync-partial"
_INVENTORY_BOUNDARIES = {
    "label": "Region boundaries",
    "value": "",
    "dot": _INVENTORY_HELD,
    "status": "Works offline",
}

DOWNLOADS_INVENTORY_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Signed in, bulletin from yesterday",
        "context": {
            "label": "What's in Zermatt",
            "items": [
                {
                    "label": "Map",
                    "value": "61.0 MB",
                    "dot": _INVENTORY_HELD,
                    "status": "Works offline",
                },
                {
                    "label": "Terrain",
                    "value": "11.0 MB",
                    "dot": _INVENTORY_HELD,
                    "status": "Works offline",
                },
                _INVENTORY_BOUNDARIES,
                {
                    "label": "Avalanche bulletin",
                    "value": "2 Nov",
                    "dot": _INVENTORY_HELD,
                    "status": "Works offline",
                },
                {
                    "label": "Weather",
                    "value": "2 Nov 10:40",
                    "dot": _INVENTORY_HELD,
                    "status": "Works offline",
                },
                {
                    "label": "Your routes",
                    "value": "3",
                    "dot": _INVENTORY_HELD,
                    "status": "Works offline",
                },
                {
                    "label": "Trips",
                    "value": "1",
                    "dot": _INVENTORY_HELD,
                    "status": "Works offline",
                },
                {
                    "label": "SAC tours",
                    "value": "41",
                    "dot": _INVENTORY_HELD,
                    "status": "Works offline",
                },
                {
                    "label": "Ski resorts",
                    "value": "6",
                    "dot": _INVENTORY_HELD,
                    "status": "Works offline",
                },
                {
                    "label": "Community observations",
                    "value": "12",
                    "dot": _INVENTORY_HELD,
                    "status": "Works offline",
                },
            ],
        },
    },
    {
        # Signed out, the reader's own rows are absent, not zero.
        "caption": "Signed out, saved without terrain — no routes, trips or places",
        "context": {
            "label": "What's in Verbier",
            "items": [
                {
                    "label": "Map",
                    "value": "96.0 MB",
                    "dot": _INVENTORY_HELD,
                    "status": "Works offline",
                },
                {
                    "label": "Terrain",
                    "value": "Missing",
                    "dot": _INVENTORY_MISSING,
                    "status": "Missing",
                },
                _INVENTORY_BOUNDARIES,
                {
                    "label": "Avalanche bulletin",
                    "value": "Today",
                    "dot": _INVENTORY_HELD,
                    "status": "Works offline",
                },
                {
                    "label": "Weather",
                    "value": "Today 07:15",
                    "dot": _INVENTORY_HELD,
                    "status": "Works offline",
                },
                {
                    "label": "SAC tours",
                    "value": "28",
                    "dot": _INVENTORY_HELD,
                    "status": "Works offline",
                },
                {
                    "label": "Community observations",
                    "value": "4",
                    "dot": _INVENTORY_HELD,
                    "status": "Works offline",
                },
            ],
        },
    },
)


# Row disclosure (SNOW-711) ----------------------------------------------------
# The UGC row's trailing expand control, rendered on its own so the glyph
# and its 44×44 target are visible outside a row. Both states are shown:
# `aria-expanded` is flipped by the owning surface's module, and the
# chevron's rotation is a `group-aria-expanded:` variant of that one
# attribute, so a broken rotation is a broken state read.

# SNOW-1414: a UGC panel's outlined "add" button, extracted from
# includes/_ugc_panel.html. It carries `data-panel-add`, which the owning
# module binds; the library binds nothing.
PANEL_ADD_BUTTON_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "The panel's own add (data-panel-add)",
        "context": {"label": "Add a place"},
    },
)

# SNOW-1485: the hold bar's body. It takes no context — every string is the
# partial's own — so one variant shows it as the map renders it inside
# #map-hold-bar.
MAP_HOLD_BAR_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "After a hold on the map: fine-tune, then Save pin or Report",
        "context": {},
    },
    {
        "caption": "The placing step a panel's + starts with: Place pin or Cancel",
        "context": {"mode": "place"},
    },
)

ROW_DISCLOSURE_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Collapsed — the state every row renders in",
        "context": {
            "disclosure_href": "#",
            "disclosure_hx_get": "#",
            "disclosure_panel_id": "component-library-disclosure-collapsed",
            "disclosure_label": "Show details for Cabane des Dix",
        },
    },
    {
        # Rendered by the library only. A real row starts collapsed and is
        # expanded by its module, which this page does not load.
        "caption": "Expanded — chevron rotated by aria-expanded",
        "context": {
            "disclosure_href": "#",
            "disclosure_hx_get": "#",
            "disclosure_panel_id": "component-library-disclosure-expanded",
            "disclosure_label": "Hide details for Cabane des Dix",
            "disclosure_expanded": True,
        },
    },
)


# SNOW-1423: the ingest report's run strip. Cells oldest first; the admin
# links are placeholders, since a fixture names no real run.
def _strip(states: str) -> list[dict[str, Any]]:
    """Return run-strip cells for ``states``: . none, o ok, r running, x failed."""
    names = {".": "none", "o": "ok", "r": "running", "x": "failed"}
    started = datetime.datetime(2026, 11, 5, 10, 7, tzinfo=datetime.UTC)
    return [
        {"state": "none", "url": ""}
        if char == "."
        else {"state": names[char], "url": "#", "started_at": started}
        for char in states
    ]


RUN_STRIP_VARIANTS: tuple[dict[str, Any], ...] = (
    {"caption": "Hourly, all green", "context": {"strip": _strip("o" * 24)}},
    {
        "caption": "One failed run",
        "context": {"strip": _strip("o" * 17 + "x" + "o" * 6)},
    },
    {
        "caption": "Every six hours, one running",
        "context": {"strip": _strip(".o....." + "o....." + "o....." + "r....")},
    },
)


TOAST_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Error (HTMX banner shape) — no CTA, not dismissible",
        "context": {
            "kind": "error",
            "body": "Something went wrong.",
            "dismissible": False,
            "static": True,
        },
    },
    {
        "caption": "Info (SW-update shape) — CTA + dismiss",
        "context": {
            "kind": "info",
            "body": "An updated version is available.",
            "cta_label": "Reload",
            "cta_href": "#",
            "dismissible": True,
            "static": True,
        },
    },
    {
        "caption": "Warning with CTA",
        "context": {
            "kind": "warning",
            "body": "Your session is about to expire.",
            "cta_label": "Extend",
            "cta_href": "#",
            "dismissible": True,
            "static": True,
        },
    },
    {
        # SNOW-1582: a plain link after the body — the map's failed
        # download, whose View log opens that download's log on /offline/.
        "caption": "Error with a link (failed download) — link + dismiss",
        "context": {
            "kind": "error",
            "body": "Download failed",
            "link_label": "View log",
            "link_href": "#",
            "dismissible": True,
            "static": True,
        },
    },
    {
        "caption": "Success — dismissible only",
        "context": {
            "kind": "success",
            "body": "Route saved.",
            "dismissible": True,
            "static": True,
        },
    },
    {
        "caption": "Info — non-dismissible",
        "context": {
            "kind": "info",
            "body": "Read-only mode is active.",
            "dismissible": False,
            "static": True,
        },
    },
)


TOAST_BANNER_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Default copy",
        "context": {"static": True},
    },
    {
        "caption": "Custom body",
        "context": {
            "body": "3 changes couldn't be saved and won't be retried.",
            "static": True,
        },
    },
)


# The callout's "Inspect in admin →" link. Lazy, because this module is
# imported while the URL confs are still loading, and reversing then would
# recurse into them.
_lazy_admin_url = lazy(admin_url, str)

CALLOUT_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Warning",
        "context": {
            "kind": "warning",
            "heading": "We couldn't process this bulletin.",
            "body": (
                "We are sorry for the inconvenience. Please try again later"
                " or check back for an updated bulletin."
            ),
        },
    },
    {
        "caption": "Error",
        "context": {
            "kind": "error",
            "heading": "Something went wrong.",
            "body": "An unexpected error occurred. Please try again.",
        },
    },
    {
        "caption": "Success",
        "context": {
            "kind": "success",
            "heading": "Bulletin processed successfully.",
            "body": "The bulletin has been ingested and is ready to view.",
        },
    },
    {
        "caption": "Info",
        "context": {
            "kind": "info",
            "heading": "Bulletin updated.",
            "body": "A revised bulletin has been issued for this region.",
        },
    },
    {
        # SNOW-1368: the body above a bulletin shown because a newer issue
        # for the same day did not build.
        "caption": "Info — a later update could not be processed",
        "context": {
            "kind": "info",
            "heading": "The 24 Oct 06:00 UTC update couldn’t be processed.",
            "body": "Showing the bulletin issued 23 Oct 15:00 UTC.",
        },
    },
    {
        "caption": "Warning with diagnostic",
        "context": {
            "kind": "warning",
            "heading": "We couldn't process this bulletin.",
            "body": (
                'Bulletin ID: <span class="font-mono">'
                "CH-1234.2026-02-14T00:00:00+00:00</span>"
            ),
            "code_block": (
                "RenderModelBuildError: missing required field"
                " 'dangerRatings' at path $.properties"
            ),
            "cta_label": "Inspect in admin →",
            # SNOW-1612: wherever the admin is served — its own host on
            # production — resolved per render, not at import.
            "cta_href": _lazy_admin_url("admin:bulletins_bulletin_change", 42),
        },
    },
)


# One variant per movement in the day-summary matrix, so the component
# library shows the real range rather than three static days. The explainer
# is generated by ``summary_for`` rather than transcribed, so a copy edit in
# the matrix can never leave this page quoting text the site no longer says.

DAY_CHARACTER_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Static day — buried problem",
        "context": {
            "day_character": {
                "label": "Hard-to-read day",
                "explainer": summary_for("static", 3, ["persistent_weak_layers"]),
            }
        },
    },
    {
        "caption": "Static day — surface problem",
        "context": {
            "day_character": {
                "label": "Manageable day",
                "explainer": summary_for("static", 2, ["wind_slab"]),
            }
        },
    },
    {
        "caption": "Deteriorating day",
        "context": {
            "day_character": {
                "label": "Hard-to-read day",
                "explainer": summary_for(
                    "rising",
                    3,
                    ["persistent_weak_layers", "wet_snow"],
                    from_level=2,
                ),
            }
        },
    },
    {
        "caption": "Easing day — the problem swaps",
        "context": {
            "day_character": {
                "label": "Hard-to-read day",
                "explainer": summary_for(
                    "easing",
                    2,
                    ["persistent_weak_layers", "wet_snow"],
                    from_level=3,
                ),
            }
        },
    },
    {
        "caption": "Level holds, problem shifts",
        "context": {
            "day_character": {
                "label": "Manageable day",
                "explainer": summary_for("shifting", 2, ["wind_slab", "wet_snow"]),
            }
        },
    },
    {
        "caption": "Quiet day — no problem named",
        "context": {
            "day_character": {
                "label": "Stable day",
                "explainer": summary_for("static", 1, []),
            }
        },
    },
)


# ── Tendency outlook (SNOW-296) ─────────────────────────────────────────────
# One variant per canonical tendency_type (steady / increasing / decreasing),
# plus one neutral fallback variant (unknown type).  Each context dict
# contains an ``outlook`` key shaped like a TendencyOutlook instance —
# matching the ``with outlook=panel.tendency_outlook only`` include call.

TENDENCY_OUTLOOK_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Steady — constant danger",
        "context": {
            "outlook": SimpleNamespace(
                tendency_type="steady",
                arrow="→",
                label="Constant avalanche danger",
                valid_until="2026-04-16T23:59:59+00:00",
                highlights="Conditions remain broadly stable.",
            ),
        },
    },
    {
        "caption": "Increasing danger",
        "context": {
            "outlook": SimpleNamespace(
                tendency_type="increasing",
                arrow="↗",
                label="Increasing avalanche danger",
                valid_until="2026-04-16T23:59:59+00:00",
                highlights="Fresh snow and wind will increase the hazard tomorrow.",
            ),
        },
    },
    {
        "caption": "Decreasing danger",
        "context": {
            "outlook": SimpleNamespace(
                tendency_type="decreasing",
                arrow="↘",
                label="Decreasing avalanche danger",
                valid_until="2026-04-16T23:59:59+00:00",
                highlights="",
            ),
        },
    },
    {
        "caption": "Neutral fallback — unknown tendency_type",
        "context": {
            "outlook": SimpleNamespace(
                tendency_type="unknown_future_value",
                arrow="",
                label="Avalanche danger outlook",
                valid_until="2026-04-16T23:59:59+00:00",
                highlights="",
            ),
        },
    },
)


# ── Nav (SNOW-201) ──────────────────────────────────────────────────────────
# Covers the four meaningful states of the persistent top bar:
# bare logo, back-link variant, season-trigger variant, and authed subscriber.
# ``request.user`` is overridden via SimpleNamespace so the partial's
# auth-area branches can be exercised without a real request.

NAV_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Bare — logo only, unauthenticated",
        "context": {
            "request": SimpleNamespace(
                user=SimpleNamespace(
                    is_authenticated=False,
                    is_staff=False,
                    email="",
                ),
                csp_nonce="",
            ),
        },
    },
    # SNOW-1540: the GPX Explorer's header — the same row, the prefixed
    # wordmark. SNOW-1541 gave it the account area alone: Sign in, or the
    # avatar menu below, linking back to snowdesk.info.
    {
        "caption": "GPX Explorer — signed out, Sign in only",
        "context": {
            "explorer": True,
            "explorer_href": "/",
            "request": SimpleNamespace(
                user=SimpleNamespace(
                    is_authenticated=False,
                    is_staff=False,
                    email="",
                ),
                csp_nonce="",
            ),
        },
    },
    {
        "caption": "GPX Explorer — signed in, the account menu alone",
        "context": {
            "explorer": True,
            "explorer_href": "/",
            "request": SimpleNamespace(
                user=SimpleNamespace(
                    is_authenticated=True,
                    is_staff=True,
                    email="alice@example.com",
                ),
                csp_nonce="",
            ),
        },
    },
    {
        "caption": "With back link",
        "context": {
            "back_url": "/regions/CH-VS-3431/",
            "back_label": "Back to bulletin",
            "request": SimpleNamespace(
                user=SimpleNamespace(
                    is_authenticated=False,
                    is_staff=False,
                    email="",
                ),
                csp_nonce="",
            ),
        },
    },
    {
        "caption": "With calendar trigger",
        "context": {
            "season_trigger": {"first_date": datetime.date(2025, 11, 20)},
            "request": SimpleNamespace(
                user=SimpleNamespace(
                    is_authenticated=False,
                    is_staff=False,
                    email="",
                ),
                csp_nonce="",
            ),
        },
    },
    {
        "caption": "Authenticated",
        "context": {
            "request": SimpleNamespace(
                user=SimpleNamespace(
                    is_authenticated=True,
                    is_staff=False,
                    email="alice@example.com",
                ),
                csp_nonce="",
            ),
        },
    },
)


# ── Site footer (SNOW-201) ──────────────────────────────────────────────────
# The footer reverses URLs internally and reads no context variables, so a
# single empty-context variant covers all states.

# ── App tab bar (SNOW-1476) ─────────────────────────────────────────────────
# The installed phone app's bottom bar. ``preview`` draws it outside the
# standalone display mode, which the component library never runs in.


def _tabbar_request(
    *, signed_in: bool, url_name: str, path: str = "/"
) -> SimpleNamespace:
    """Build the slim request the tab bar and its state tag read.

    Args:
        signed_in: Whether the visitor is signed in.
        url_name: The ``public`` URL name the page resolves to.
        path: The request path.

    Returns:
        A stand-in request carrying a user and a resolver match.

    """
    return SimpleNamespace(
        user=SimpleNamespace(
            is_authenticated=signed_in,
            is_staff=False,
            email="dev@snowdesk.dev" if signed_in else "",
        ),
        resolver_match=SimpleNamespace(namespace="public", url_name=url_name),
        path=path,
        csp_nonce="",
    )


APP_TABBAR_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "On the map, signed in — tabs are buttons",
        "context": {
            "preview": True,
            "request": _tabbar_request(signed_in=True, url_name="map", path="/map/"),
        },
    },
    {
        "caption": "Off the map, signed out — tabs are links",
        "context": {
            "preview": True,
            "request": _tabbar_request(signed_in=False, url_name="resorts"),
        },
    },
    {
        "caption": "On a legal page — Help lit",
        "context": {
            "preview": True,
            "request": _tabbar_request(
                signed_in=True, url_name="privacy", path="/privacy/"
            ),
        },
    },
)


# ── Phone tab bar (SNOW-1754) ───────────────────────────────────────────────
PHONE_TABBAR_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "On the map — tabs are buttons",
        "context": {
            "preview": True,
            "request": _tabbar_request(signed_in=True, url_name="map", path="/map/"),
        },
    },
    {
        "caption": "Off the map — tabs are links",
        "context": {
            "preview": True,
            "request": _tabbar_request(signed_in=False, url_name="resorts"),
        },
    },
)

_PHONE_TAB: dict[str, Any] = {
    "tab": "avalanche",
    "label": "Avalanche",
    "icon": "danger",
    "on_map": True,
}
PHONE_TAB_VARIANTS: tuple[dict[str, Any], ...] = (
    {"caption": "At rest", "context": _PHONE_TAB},
    {"caption": "Layers on", "context": {**_PHONE_TAB, "layers_on": True}},
    {"caption": "Panel open", "context": {**_PHONE_TAB, "expanded": True}},
    {
        "caption": "Panel open, layers on",
        "context": {**_PHONE_TAB, "expanded": True, "layers_on": True},
    },
    {"caption": "An unread alert", "context": {**_PHONE_TAB, "dot": True}},
)

# SNOW-1750: a followed place in the Weather panel, one per kind it opens.
_PLACE_WEATHER_ROW = {
    "kind": "resort",
    "name": "Andermatt",
    "open_id": "andermatt",
    "url": "/resorts/andermatt/",
    "point": (46.6357, 8.5939),
    "height_m": 1444.0,
    "day": {
        "icon_filename": "snow.png",
        "condition_label": "Snow",
        "temp_max": -3.0,
        "snowfall_sum": 14.0,
    },
}

PLACE_WEATHER_ROW_VARIANTS: tuple[dict[str, Any], ...] = (
    {"caption": "A resort, with snow", "context": {"row": _PLACE_WEATHER_ROW}},
    {
        "caption": "An unnamed pin, no snow",
        "context": {
            "row": {
                **_PLACE_WEATHER_ROW,
                "kind": "pin",
                "name": "",
                "open_id": "component-library-pin",
                "url": "",
                "height_m": 2310.0,
                "day": {
                    "icon_filename": "sunny.png",
                    "condition_label": "Clear",
                    "temp_max": 2.0,
                    "snowfall_sum": 0.0,
                },
            }
        },
    },
    {
        "caption": "No forecast for the day",
        "context": {"row": {**_PLACE_WEATHER_ROW, "day": None}},
    },
)

# SNOW-1751: a followed region in the Avalanche panel.
_REGION_DANGER_ROW = {
    "label": "Martigny-Verbier",
    "names": "La Tzoumaz, Verbier",
    "region_id": "CH-4115",
    "url": "/map/",
    "rating": {
        "max_rating": "considerable",
        "max_subdivision": "+",
        "get_max_rating_display": "Considerable",
    },
    "message": "",
}

REGION_DANGER_ROW_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Rated, followed for two resorts",
        "context": {"row": _REGION_DANGER_ROW},
    },
    {
        "caption": "Followed itself",
        "context": {"row": {**_REGION_DANGER_ROW, "names": ""}},
    },
    {
        "caption": "No bulletin yet",
        "context": {
            "row": {
                **_REGION_DANGER_ROW,
                "rating": None,
                "message": "Monday's bulletin isn't out yet.",
            }
        },
    },
)

PANEL_LAYER_ROW_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Switch row, on",
        "context": {
            "switch": "danger",
            "label": "Danger level (EAWS)",
            "icon": "danger",
            "checked": True,
        },
    },
    {
        "caption": "Switch row with a second line, off",
        "context": {
            "switch": "your_season",
            "label": "Your season",
            "detail": "Your recording on the day",
            "icon": "calendar",
        },
    },
    {
        "caption": "Row that leads on",
        "context": {
            "lead": "avalanche-settings",
            "label": "Display settings",
            "icon": "layers",
        },
    },
    {
        "caption": "A setting's switch, on",
        "context": {
            "toggle": "terrain-sync",
            "label": "Sync with bulletin",
            "detail": "Bulletin for Sun 27 Dec",
            "icon": "calendar",
            "checked": True,
        },
    },
    {
        "caption": "A line that opens a tab",
        "context": {
            "tab": "terrain",
            "label": "Terrain",
            "detail": "Steep slopes, and the ones the bulletin names.",
            "icon": "slope",
        },
    },
)


# ── A panel's help side (SNOW-1757) ─────────────────────────────────────────
PANEL_HELP_BUTTON_VARIANTS: tuple[dict[str, Any], ...] = (
    {"caption": "On the front", "context": {}},
    {"caption": "On the back, lit", "context": {"turned": True}},
)
PANEL_HELP_ENTRY_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "One row",
        "context": {
            "icon": "danger",
            "label": "Danger level",
            "text": (
                "Colours the map according to the daily bulletin (levels 1–5). "
                "Use Display settings to change opacity."
            ),
            "covers": "danger",
        },
    },
    {
        "caption": "A row with its own part of the Help page",
        "context": {
            "icon": "calendar",
            "label": "Sync with bulletin",
            "text": (
                "Matches aspect and elevation to the current avalanche bulletin "
                "(if specified)."
            ),
            "covers": "terrain-sync",
            "more": "help-terrain-filter-sync",
        },
    },
    {
        "caption": "A row and the one that adds to it",
        "context": {
            "icon": "observation",
            "label": "Observations",
            "text": (
                "What people saw out there: cracks, powder, a busy trail. Anyone "
                "can read them. To add yours, sign in and tap New observation."
            ),
            "covers": "community_reports new-observation",
        },
    },
)


# ── Panel setting row (SNOW-1749) ───────────────────────────────────────────
PANEL_SETTING_ROW_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Set by the reader",
        "context": {"setting": "aspect", "label": "Aspect", "value": "N, NE, NW"},
    },
    {
        "caption": "Locked, its value known",
        "context": {
            "setting": "slope",
            "label": "Slope",
            "value": "30° and above",
            "locked": True,
        },
    },
    {
        "caption": "Locked, set by the bulletin",
        "context": {"setting": "elevation", "label": "Elevation", "locked": True},
    },
)


# ── Account menu items (SNOW-1476) ──────────────────────────────────────────
# The avatar dropdown's entries: Trips, Settings, Sign out.
ACCOUNT_MENU_ITEMS_VARIANTS: tuple[dict[str, Any], ...] = (
    {"caption": "Dropdown", "context": {}},
    # SNOW-1541: on gpx.snowdesk.info — every link absolute on
    # SITE_BASE_URL, and no Install the app.
    {"caption": "GPX Explorer — absolute links", "context": {"explorer": True}},
)


SITE_FOOTER_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Default",
        "context": {},
    },
)


# ── Rating block (SNOW-201) ─────────────────────────────────────────────────
# Seven cards: one per EAWS problem type at a representative danger level,
# plus a prose-only card exercising the no-core-zone branch.
# Shapes match the dict built from the render model traits
# (``_problem_cards_from_render_model_traits``) — keys consumed by
# ``_rating_block.html``.


def _make_rating_card(
    category: str,
    danger_level: int,
    danger_level_key: str,
    problem_type: str,
    time_period: str,
    aspects: list[str],
    elevation: _ElevationBounds,
    label: str,
    time_period_label: str,
    core_zone_text: str,
    comment_html: str = "",
    panel_title: str = "",
    title_time_suffix: str = "",
    subdivision: str = "",
    subdivision_label: str = "",
    avalanche_type: str | None = None,
    avalanche_size: int | None = None,
    frequency_label: str | None = None,
    stability_label: str | None = None,
    danger_patterns: list[dict[str, str]] | None = None,
    prose_mentions_spatial: bool = False,
    field_guidance: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Build one rating-block card dict in the shape ``_rating_block.html`` expects."""
    return {
        "category": category,
        "danger_level": danger_level,
        "danger_level_key": danger_level_key,
        "problem_type": problem_type,
        "time_period": time_period,
        "panel_title": panel_title,
        "title_time_suffix": title_time_suffix,
        "subdivision": subdivision,
        "subdivision_label": subdivision_label,
        "aspects": aspects,
        "elevation": elevation,
        "comment_html": comment_html,
        "label": label,
        "time_period_label": time_period_label,
        "hide_comment": False,
        "core_zone_text": core_zone_text,
        "avalanche_type": avalanche_type,
        "avalanche_size": avalanche_size,
        "frequency_label": frequency_label,
        "stability_label": stability_label,
        "danger_patterns": danger_patterns or [],
        "prose_mentions_spatial": prose_mentions_spatial,
        # SNOW-673. Empty on most variants on purpose: the library should
        # show the with-guidance and without-guidance cards side by side,
        # because "renders nothing when the problem type has no entry" is
        # half of the behaviour.
        "field_guidance": field_guidance or [],
    }


# Read the shipped notes rather than restating them, so the library cannot
# show copy the page does not (SNOW-673). ``cornices`` deliberately has no
# entry — that variant is the "renders nothing" half of the behaviour.
_FIELD_GUIDANCE = load_field_guidance()

RATING_BLOCK_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "New snow · moderate",
        "context": {
            "card": _make_rating_card(
                category="dry",
                danger_level=2,
                danger_level_key="moderate",
                problem_type="new_snow",
                time_period="all_day",
                aspects=["N", "NE", "E", "SE", "S", "SW", "W", "NW"],
                elevation=_ElevationBounds(
                    lower="1600",
                    upper="",
                    display="above 1,600 m",
                    bound_type=_ELEVATION_LOWER,
                ),
                label="New snow",
                time_period_label="",
                title_time_suffix="all day",
                core_zone_text="All aspects, above 1600m",
            ),
        },
    },
    {
        "caption": "Wind slab · considerable",
        "context": {
            "card": _make_rating_card(
                category="dry",
                danger_level=3,
                danger_level_key="considerable",
                problem_type="wind_slab",
                time_period="all_day",
                aspects=["N", "NE", "NW"],
                elevation=_ElevationBounds(
                    lower="2400",
                    upper="",
                    display="above 2,400 m",
                    bound_type=_ELEVATION_LOWER,
                ),
                label="Wind slab",
                time_period_label="",
                core_zone_text="N to NW aspects, above 2400m",
            ),
        },
    },
    {
        "caption": "Persistent weak layers · considerable",
        "context": {
            "card": _make_rating_card(
                category="dry",
                danger_level=3,
                danger_level_key="considerable",
                problem_type="persistent_weak_layers",
                time_period="all_day",
                aspects=["N", "NE", "NW", "E"],
                elevation=_ElevationBounds(
                    lower="2600",
                    upper="",
                    display="above 2,600 m",
                    bound_type=_ELEVATION_LOWER,
                ),
                label="Persistent weak layers",
                time_period_label="",
                core_zone_text="N to E aspects, above 2600m",
                field_guidance=[
                    {
                        "label": "Persistent weak layers",
                        "text": _FIELD_GUIDANCE["persistent_weak_layers"],
                    }
                ],
            ),
        },
    },
    {
        "caption": "Cornices · moderate",
        "context": {
            "card": _make_rating_card(
                category="dry",
                danger_level=2,
                danger_level_key="moderate",
                problem_type="cornices",
                time_period="all_day",
                aspects=["N", "NE", "E", "NW"],
                elevation=_ElevationBounds(
                    lower="2200",
                    upper="",
                    display="above 2,200 m",
                    bound_type=_ELEVATION_LOWER,
                ),
                label="Cornices",
                time_period_label="",
                core_zone_text="N to E and NW aspects, above 2200m",
            ),
        },
    },
    {
        "caption": "Wet snow · moderate · later",
        "context": {
            "card": _make_rating_card(
                category="wet",
                danger_level=2,
                danger_level_key="moderate",
                problem_type="wet_snow",
                time_period="later",
                aspects=["E", "SE", "S", "SW", "W"],
                elevation=_ElevationBounds(
                    lower="",
                    upper="2200",
                    display="below 2,200 m",
                    bound_type=_ELEVATION_UPPER,
                ),
                label="Wet snow",
                time_period_label="Later",
                core_zone_text="E to W aspects, below 2200m",
                field_guidance=[
                    {"label": "Wet snow", "text": _FIELD_GUIDANCE["wet_snow"]}
                ],
            ),
        },
    },
    {
        "caption": "Gliding snow · moderate",
        "context": {
            "card": _make_rating_card(
                category="wet",
                danger_level=2,
                danger_level_key="moderate",
                problem_type="gliding_snow",
                time_period="all_day",
                aspects=["S", "SE", "SW"],
                elevation=_ElevationBounds(
                    lower="",
                    upper="1800",
                    display="below 1,800 m",
                    bound_type=_ELEVATION_UPPER,
                ),
                label="Gliding snow",
                time_period_label="",
                core_zone_text="S-facing aspects, below 1800m",
            ),
        },
    },
    {
        "caption": "Wet snow · prose mentions scope",
        "context": {
            "card": _make_rating_card(
                category="wet",
                danger_level=2,
                danger_level_key="moderate",
                problem_type="wet_snow",
                time_period="all_day",
                aspects=[],
                elevation=_ElevationBounds(
                    lower="",
                    upper="",
                    display="",
                    bound_type="",
                ),
                label="Wet snow",
                time_period_label="",
                core_zone_text="",
                prose_mentions_spatial=True,
                comment_html=(
                    "<p>Wet-snow slides likely on steep north-facing slopes "
                    "between approximately 2000 and 2400 m.</p>"
                ),
            ),
        },
    },
    {
        "caption": "Wet snow · no spatial scope",
        "context": {
            "card": _make_rating_card(
                category="wet",
                danger_level=2,
                danger_level_key="moderate",
                problem_type="wet_snow",
                time_period="all_day",
                aspects=[],
                elevation=_ElevationBounds(
                    lower="",
                    upper="",
                    display="",
                    bound_type="",
                ),
                label="Wet snow",
                time_period_label="",
                core_zone_text="",
                prose_mentions_spatial=False,
                comment_html="<p>Moist snow slides expected as the day warms.</p>",
            ),
        },
    },
    # ── SNOW-254: EUREGIO/ALBINA richer per-problem fields ──────────────────
    {
        "caption": "ALBINA — wind slab with EAWS matrix + danger patterns",
        "context": {
            "card": _make_rating_card(
                category="dry",
                danger_level=3,
                danger_level_key="considerable",
                problem_type="wind_slab",
                time_period="all_day",
                aspects=["N", "NE", "NW"],
                elevation=_ElevationBounds(
                    lower="2200",
                    upper="",
                    display="above 2,200 m",
                    bound_type=_ELEVATION_LOWER,
                ),
                label="Wind slab",
                time_period_label="",
                core_zone_text="",
                avalanche_type="slab",
                avalanche_size=3,
                frequency_label="Some",
                stability_label="Poor",
                danger_patterns=[
                    {"label": "GM.6", "title": "Loose snow and warming"},
                    {"label": "GM.4", "title": "Cold, loose snow and wind"},
                ],
            ),
        },
    },
    {
        "caption": "SLF — persistent weak layers, no EAWS extras",
        "context": {
            "card": _make_rating_card(
                category="dry",
                danger_level=3,
                danger_level_key="considerable",
                problem_type="persistent_weak_layers",
                time_period="all_day",
                aspects=["N", "NE", "E", "NW"],
                elevation=_ElevationBounds(
                    lower="2600",
                    upper="",
                    display="above 2,600 m",
                    bound_type=_ELEVATION_LOWER,
                ),
                label="Persistent weak layers",
                time_period_label="",
                core_zone_text="N to E and NW aspects, above 2600m",
                comment_html=(
                    "<p>Persistent weak layers remain buried in the snowpack. "
                    "Triggering is possible even from low additional loads.</p>"
                ),
            ),
        },
    },
    # SNOW-291 — SLF split-day variants: editorial panel_title + subdivision
    {
        "caption": "SLF split-day — constant (dry, panel title, no subdivision)",
        "context": {
            "card": _make_rating_card(
                category="dry",
                danger_level=2,
                danger_level_key="moderate",
                problem_type="wind_slab",
                time_period="all_day",
                aspects=["N", "NE", "NW"],
                elevation=_ElevationBounds(
                    lower="2200",
                    upper="",
                    display="above 2,200 m",
                    bound_type=_ELEVATION_LOWER,
                ),
                label="Wind slab",
                time_period_label="",
                core_zone_text="N to NW aspects, above 2200m",
                panel_title="Dry avalanches, whole day",
                subdivision="",
                comment_html=(
                    "<p>Wind slabs on north-facing slopes remain easily triggered.</p>"
                ),
            ),
        },
    },
    {
        "caption": "SLF split-day — escalating-temporal (dry 2-, whole day)",
        "context": {
            "card": _make_rating_card(
                category="dry",
                danger_level=2,
                danger_level_key="moderate",
                problem_type="wind_slab",
                time_period="all_day",
                aspects=["N", "NE", "E"],
                elevation=_ElevationBounds(
                    lower="2400",
                    upper="",
                    display="above 2,400 m",
                    bound_type=_ELEVATION_LOWER,
                ),
                label="Wind slab",
                time_period_label="",
                core_zone_text="N to E aspects, above 2400m",
                panel_title="Dry avalanches, whole day",
                subdivision="-",
                subdivision_label="lower end of the band",
                comment_html="<p>Fresh wind slabs at altitude on shaded slopes.</p>",
            ),
        },
    },
    {
        "caption": "SLF split-day — flat-temporal (wet 2, as the day progresses)",
        "context": {
            "card": _make_rating_card(
                category="wet",
                danger_level=2,
                danger_level_key="moderate",
                problem_type="wet_snow",
                time_period="later",
                aspects=["S", "SW", "SE", "W", "E"],
                elevation=_ElevationBounds(
                    lower="",
                    upper="2400",
                    display="below 2,400 m",
                    bound_type=_ELEVATION_UPPER,
                ),
                label="Wet snow",
                time_period_label="Afternoon",
                core_zone_text="S to W aspects, below 2400m",
                panel_title="Wet-snow avalanches, as the day progresses",
                subdivision="",
                comment_html=(
                    "<p>As temperatures rise, wet-snow slides become "
                    "more frequent on sunny slopes.</p>"
                ),
            ),
        },
    },
)


# ── Region tooltip (SNOW-201) ───────────────────────────────────────────────
# Three variants covering the two rating states (rating chip present vs absent)
# and a band of danger levels.  Fixtures use SimpleNamespace so no DB access
# is needed at library load time.

_TOOLTIP_REGION = SimpleNamespace(
    region_id="CH-VS-3431",
    name="Bex–Villars",
    subregion=SimpleNamespace(
        major=SimpleNamespace(name_en="Valais", name_native="Valais"),
        name_en="Lower Valais",
        name_native="Bas-Valais",
    ),
)
_TOOLTIP_DATE = datetime.date(2026, 2, 14)

REGION_TOOLTIP_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Considerable · no subdivision",
        "context": {
            "region": _TOOLTIP_REGION,
            "day_rating": SimpleNamespace(max_rating=3, max_subdivision=None),
            "bulletin_url": "/CH-VS-3431/",
            "country_name": "Switzerland",
            "target_date": _TOOLTIP_DATE,
        },
    },
    {
        "caption": "High · upper subdivision (+)",
        "context": {
            "region": _TOOLTIP_REGION,
            "day_rating": SimpleNamespace(max_rating=4, max_subdivision="+"),
            "bulletin_url": "/CH-VS-3431/",
            "country_name": "Switzerland",
            "target_date": _TOOLTIP_DATE,
        },
    },
    {
        "caption": "No bulletin",
        "context": {
            "region": _TOOLTIP_REGION,
            "day_rating": None,
            "bulletin_url": "",
            "country_name": "Switzerland",
            "target_date": _TOOLTIP_DATE,
            "covered": True,
            "provider_name": "SLF",
        },
    },
    {
        # SNOW-54: permanently-uncovered region (e.g. Swiss Lowlands / Jura).
        # The pipeline has no RegionDayRating rows for this area, so the tooltip
        # explains the upstream gap rather than showing the generic "no bulletin" label.
        "caption": "Permanently uncovered (SLF — Swiss Lowlands)",
        "context": {
            "region": _TOOLTIP_REGION,
            "day_rating": None,
            "bulletin_url": "",
            "country_name": "Switzerland",
            "target_date": _TOOLTIP_DATE,
            "covered": False,
            "provider_name": "SLF",
        },
    },
)


# ── No-data-supplied (SNOW-201) ─────────────────────────────────────────────
# Single variant; the partial carries no context variables.

NO_DATA_SUPPLIED_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Default",
        "context": {},
    },
)


# Season scrubber transport demo (SNOW-230). Each variant pins the static
# thumb position at a different point in the season so the library shows
# the pill at season start, mid-season, and season end. The buttons are
# not wired to JS on the library page — pressing them is a no-op.
#
# SNOW-794 moved the calendar button out of this row and into the map's
# bottom-left stack, so what the library shows here is the transport alone.
# The pill's own width comes from the flex line it sits on over the map;
# the demo wrapper gives it one of its own.
SEASON_SCRUBBER_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Season start — thumb at 0%",
        "context": {
            "today": datetime.date(2025, 12, 1),
            "today_pct": 0,
        },
    },
    {
        "caption": "Mid-season — thumb at 50%",
        "context": {
            "today": datetime.date(2026, 2, 14),
            "today_pct": 50,
        },
    },
    {
        "caption": "Season end — thumb at 100%",
        "context": {
            "today": datetime.date(2026, 4, 30),
            "today_pct": 100,
        },
    },
    {
        "caption": "Loading state",
        "context": {
            "loading": True,
            "today": datetime.date(2026, 2, 14),
            "today_pct": 50,
        },
    },
)


# ── Map zoom control (SNOW-1077) ────────────────────────────────────────────
# The roundel at the top of the map's bottom-left stack and the flyout it
# opens. On /map/ static/js/map_zoom_control.js fills every value from the
# map; here each variant sets them, across the map's range of z4 to z18.
# The gates are the ones window.pwaZoomGates publishes on a page with every
# layer: the ski-touring routes from z9, the region selector at z10 and
# below, the rest zones from z10, the terrain overlay from z11 and the
# route slope angle from z14. All five are named on every variant, bold
# where the camera's zoom makes them available — switched on or not — in
# the label column, each tied to its level by a curve. The labels are
# placed by the same rule as zoom_control_core.labelRows, in the px
# map.css sets on .map-zoom-flyout.

_MAP_MIN_ZOOM = 4
_MAP_MAX_ZOOM = 18
# map.css .map-zoom-flyout: --zoom-scale-h, --zoom-track-x, --zoom-label-x,
# --zoom-label-pitch.
_ZOOM_SCALE_H = 280.0
_ZOOM_TRACK_X = 44.0
_ZOOM_LABEL_X = 104.0
_ZOOM_LABEL_PITCH = 30.0


def _zoom_pct(zoom: float) -> float:
    """Return how far down the vertical scale ``zoom`` sits, 0..100 (top = z18)."""
    return round((_MAP_MAX_ZOOM - zoom) / (_MAP_MAX_ZOOM - _MAP_MIN_ZOOM) * 100, 2)


def _zoom_level_y(zoom: float) -> float:
    """Return how far down the scale ``zoom`` sits, in px."""
    return (_MAP_MAX_ZOOM - zoom) / (_MAP_MAX_ZOOM - _MAP_MIN_ZOOM) * _ZOOM_SCALE_H


def _zoom_label_rows(levels: list[float]) -> list[float]:
    """Return each label's centre in px, spread so no two overlap.

    The Python twin of ``zoom_control_core.labelRows``: overlapping labels
    merge into one group spaced a pitch apart, centred on where its members
    want to be and kept inside the scale. ``levels`` are px, in tick order.
    """
    pitch, low, high = _ZOOM_LABEL_PITCH, _ZOOM_LABEL_PITCH / 2, _ZOOM_SCALE_H
    high -= _ZOOM_LABEL_PITCH / 2
    order = sorted(range(len(levels)), key=lambda i: (levels[i], i))
    groups: list[dict[str, Any]] = []

    def place(group: dict[str, Any]) -> None:
        """Centre ``group`` on its members' mean, inside the scale."""
        span = (len(group["members"]) - 1) * pitch
        centred = group["sum"] / len(group["members"]) - span / 2
        group["top"] = max(low, min(high - span, centred))

    for index in order:
        group: dict[str, Any] = {"members": [index], "sum": levels[index]}
        place(group)
        groups.append(group)
        while len(groups) > 1:
            last, prev = groups[-1], groups[-2]
            if prev["top"] + len(prev["members"]) * pitch <= last["top"] + 0.001:
                break
            prev["members"] += last["members"]
            prev["sum"] += last["sum"]
            groups.pop()
            place(prev)
    rows = [0.0] * len(levels)
    for group in groups:
        for k, index in enumerate(group["members"]):
            rows[index] = round(group["top"] + k * pitch, 2)
    return rows


def _zoom_connector_path(y0: float, y1: float) -> str:
    """Return the curve from the axis at ``y0`` to a label at ``y1`` (connectorPath)."""
    x0, x1 = _ZOOM_TRACK_X, _ZOOM_LABEL_X
    mid = round(x0 + (x1 - x0) * 0.55, 2)
    y0, y1 = round(y0, 2), round(y1, 2)
    return f"M{x0:g} {y0:g} C{mid:g} {y0:g} {mid:g} {y1:g} {x1:g} {y1:g}"


def _zoom_tick(
    key: str,
    label: str,
    gate: int,
    camera: float,
    *,
    up_to: bool = False,
) -> dict[str, Any]:
    """Return one tick, reached when ``camera`` is where the feature works."""
    return {
        "key": key,
        "label": label,
        "zoom": gate,
        "threshold": f"≤{gate}" if up_to else f"≥{gate}",
        "reached": int(camera) <= gate if up_to else camera >= gate,
    }


_ZOOM_LEVELS = tuple(
    {"zoom": z, "pct": _zoom_pct(z)} for z in range(_MAP_MIN_ZOOM, _MAP_MAX_ZOOM + 1)
)


# The default basemap's (the Winter map) last tile zoom: map.js reads each
# basemap's own off its style; the library shows the one /map/ opens on.
_ZOOM_TILE_MAX = 14


def _zoom_variant(
    caption: str,
    camera: float,
    *,
    is_open: bool = True,
    debug: bool = False,
    tile_max: int | None = _ZOOM_TILE_MAX,
) -> dict[str, Any]:
    """Return one zoom-control variant at a camera zoom.

    ``tile_max`` is the basemap's last tile zoom (14 on the default
    Winter map); past it the map only enlarges, and the control
    says so. None stands for a style with no vector source.
    """
    enlarged_from = (
        tile_max + 1 if tile_max is not None and tile_max + 1 <= _MAP_MAX_ZOOM else None
    )
    ticks = [
        _zoom_tick("ski_routes", "SAC ski touring", 9, camera),
        _zoom_tick("region_select", "Region selector", 10, camera, up_to=True),
        _zoom_tick("rest_zones", "Wildlife rest zones", 10, camera),
        _zoom_tick("terrain_filter", "Steep terrain", 11, camera),
        _zoom_tick("route_slopes", "Route slope angle", 14, camera),
    ]
    level_ys = [_zoom_level_y(tick["zoom"]) for tick in ticks]
    rows = _zoom_label_rows(level_ys)
    connectors = []
    for tick, level_y, row in zip(ticks, level_ys, rows, strict=True):
        tick["row"] = row
        connectors.append(
            {
                "key": tick["key"],
                "d": _zoom_connector_path(level_y, row),
                "node_x": f"{_ZOOM_TRACK_X:g}",
                "node_y": f"{level_y:g}",
                "reached": tick["reached"],
            }
        )
    return {
        "caption": caption,
        "context": {
            "zoom_face": int(camera),
            # zoom_control_core.isEnlarged / enlargedFrom.
            "zoom_enlarged": enlarged_from is not None and int(camera) >= enlarged_from,
            "zoom_enlarged_pct": (
                None if enlarged_from is None else _zoom_pct(enlarged_from)
            ),
            "zoom_open": is_open,
            "zoom_marker_pct": _zoom_pct(camera),
            # zoom_control_core.markerZoom: one decimal, rounded down.
            "zoom_marker_value": math.floor((camera + 0.001) * 10) / 10,
            "zoom_levels": _ZOOM_LEVELS,
            "zoom_ticks": ticks,
            "zoom_connectors": connectors,
            "zoom_out_disabled": camera <= _MAP_MIN_ZOOM,
            "zoom_in_disabled": camera >= _MAP_MAX_ZOOM,
            "zoom_camera_visible": debug,
            "zoom_camera": f"Camera zoom {camera:.2f}",
        },
    }


MAP_ZOOM_CONTROL_VARIANTS: tuple[dict[str, Any], ...] = (
    _zoom_variant("Closed — the roundel at z10", 10.4, is_open=False),
    _zoom_variant("At z8 — only the region selector is available", 8.3),
    _zoom_variant("At z12 — the terrain overlay is available", 12.4),
    _zoom_variant("At z14 — the terrain overlay and route slope angle", 14.6),
    _zoom_variant("At z15 — past the basemap's z14 tiles, enlarged", 15.6),
    _zoom_variant("At the maximum zoom (z18) — + disabled", 18),
    _zoom_variant("At the minimum zoom (z4) — − disabled", 4),
    _zoom_variant("DEBUG — with the camera zoom line", 12.47, debug=True),
)

# ── Map Saved rail (SNOW-1520) ──────────────────────────────────────────────
# One roundel per Saved tab down the map's left side, or, on a viewport 600px
# high or less, one star that opens them as a row. On /map/
# static/js/saved_flyout.js sets the mode; here each variant does.
MAP_SAVED_RAIL_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Rail — the five where they fit, Places to Downloads",
        "context": {"saved_rail_mode": "rail"},
    },
    {
        "caption": "Flyout, folded — the star alone on a short viewport",
        "context": {"saved_rail_mode": "flyout"},
    },
    {
        "caption": "Flyout, open — the star inverted and the five as a row",
        "context": {"saved_rail_mode": "flyout", "saved_rail_open": True},
    },
)

# ── Map compass (SNOW-1449) ─────────────────────────────────────────────────
# The roundel under the zoom roundel at the top of the map's bottom-left
# stack, always shown. On /map/ static/js/map_compass.js turns the needle
# against the bearing; here each variant sets it.


def _compass_variant(caption: str, bearing: float) -> dict[str, Any]:
    """Return one compass variant for a map turned to ``bearing`` degrees."""
    return {
        "caption": caption,
        "context": {
            "compass_needle": -bearing,
        },
    }


# ── Map header controls (SNOW-1597) ─────────────────────────────────────────
# The full map roundels at the head of the map's header. No script runs in
# the library, so each variant says which state to draw.

MAP_HEADER_CONTROLS_VARIANTS: tuple[dict[str, Any], ...] = (
    {"caption": "Controls on show — the toggle alone", "context": {}},
    {
        "caption": "Full map on, north up — Locate me and the pressed toggle",
        "context": {"full_map_on": True},
    },
    {
        "caption": "Full map on, turned 40° — the compass joins them",
        "context": {"full_map_on": True, "rotated": True, "compass_needle": -40},
    },
    # SNOW-1624: the reload roundel, hidden in every state above.
    {
        "caption": "Reload always on — the map_reload_roundel switch, no pulse",
        "context": {"reload_roundel_always": True},
    },
    {
        "caption": "Map not started after 10 s — the reload roundel pulses",
        "context": {"reload_stalled": True},
    },
)


# ── 3D test panel (SNOW-1456) ───────────────────────────────────────────────
# The panel's states, rendered static: the partial shows the one ``state``
# names, and each pass's status from ``pass_0`` / ``pass_1``.


def _map_3d_test_variant(
    caption: str, state: str, pass_0: str = "", pass_1: str = ""
) -> dict[str, Any]:
    """Return one 3D test panel variant in ``state``."""
    return {
        "caption": caption,
        "context": {
            "static": True,
            "state": state,
            "pass_0": pass_0,
            "pass_1": pass_1,
        },
    }


MAP_3D_TEST_PANEL_VARIANTS: tuple[dict[str, Any], ...] = (
    _map_3d_test_variant("Running — the × stops the test", "running"),
    _map_3d_test_variant("Smooth — both passes keep up", "smooth", "keeps", "keeps"),
    _map_3d_test_variant(
        "May stutter — only zoomed out falls behind", "stutter", "keeps", "behind"
    ),
    _map_3d_test_variant("Too slow", "slow", "behind", "behind"),
    _map_3d_test_variant("Unmeasured — never sent", "unmeasured"),
    _map_3d_test_variant("Not available on this device", "unavailable"),
)


# The staff panel that tunes the relief past the border: one state, the
# defaults (alpine_relief_core.TUNING_DEFAULTS), as a panel opens unsaved.
MAP_RELIEF_TUNING_PANEL_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "The defaults every reader sees — staff only",
        "context": {"static": True},
    },
)


MAP_LAYER_TUNING_PANEL_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "The map as drawn, every slider at its default — staff only",
        "context": {"static": True},
    },
)


# ── The first-launch intro (SNOW-1729) ──────────────────────────────────────
#
# The intro's cards as apps/public/map_shared.py's intro_cards hands them over:
# every card, each Show me available (a popular resort and an example
# route), then the set a reader sees without the weather page.
_INTRO_CARDS_ALL: list[dict[str, str]] = [
    {"key": "bulletins", "image": "img/intro/bulletins.webp", "show_me": "region"},
    {"key": "forecasts", "image": "img/intro/forecasts.webp", "show_me": "resort"},
    {"key": "weather-map", "image": "img/intro/weather-map.webp", "show_me": ""},
    {"key": "terrain", "image": "img/intro/terrain.webp", "show_me": ""},
    {"key": "routes", "image": "img/intro/routes.webp", "show_me": "example"},
    {"key": "alerts", "image": "img/intro/alerts.webp", "show_me": ""},
    {"key": "offline", "image": "img/intro/offline.webp", "show_me": ""},
    {"key": "ai", "image": "img/intro/ai.webp", "show_me": ""},
]

MAP_INTRO_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Eight cards, every Show me — the weather page open to the reader",
        "context": {
            "static": True,
            "intro_cards": _INTRO_CARDS_ALL,
            "example_route_url": "/routes/example/",
        },
    },
    {
        "caption": "Seven cards — no weather page, no example route, no popular resort",
        "context": {
            "static": True,
            "intro_cards": [
                {**card, "show_me": "resort" if card["key"] == "forecasts" else ""}
                for card in _INTRO_CARDS_ALL
                if card["key"] != "weather-map"
            ],
            "example_route_url": "",
        },
    },
    {
        "caption": "The phone homepage (SNOW-1730) — page mode: links and Sign in",
        "context": {
            "static": True,
            "mode": "page",
            "intro_cards": [
                {
                    **card,
                    "href": {
                        "region": "/map/#CH-4115",
                        "resort": "/map/?weather=vtPEc23P-_0",
                        "example": "/routes/example/",
                    }.get(card["show_me"], ""),
                }
                for card in _INTRO_CARDS_ALL
            ],
        },
    },
)


# ── Place sheet risk explainer (SNOW-1721) ──────────────────────────────────

PLACE_SHEET_RISK_EXPLAINER_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "High — the crimson the map paints",
        "context": {
            "risk": {
                "cls": "high",
                "title": "High risk",
                "multiple": "About 7× average risk",
                "facts": [
                    "35–40° slope",
                    "Danger level 3",
                    "210 m above critical height",
                    "NE, critical direction",
                ],
            }
        },
    },
    {
        "caption": "Elevated — outside the critical directions",
        "context": {
            "risk": {
                "cls": "elevated",
                "title": "Elevated risk",
                "multiple": "About 4× average risk",
                "facts": [
                    "35–40° slope",
                    "Danger level 3",
                    "960 m above critical height",
                    "S, not a critical direction",
                ],
            }
        },
    },
    {
        "caption": "Slight — clear on the map, so no swatch, and a reminder",
        "context": {
            "risk": {
                "cls": "slight",
                "title": "Slight risk",
                "multiple": "Less than 0.1× average risk",
                "facts": [
                    "30–35° slope",
                    "Danger level 2−",
                    "300 m below critical height",
                    "W, not a critical direction",
                ],
            }
        },
    },
    {
        "caption": (
            "High, by the steepest ground within 40 m — and clear on this map, "
            "whose reader leaves ground under 30° uncoloured (SNOW-1728)"
        ),
        "context": {
            "risk": {
                "cls": "high",
                "title": "High risk",
                "multiple": "About 7× average risk",
                "facts": [
                    "38.5° within 40 m",
                    "Danger level 3",
                    "210 m above critical height",
                    "NE, critical direction",
                ],
                "left_clear": True,
            }
        },
    },
)


# ── Map place review (SNOW-1616) ────────────────────────────────────────────
# The sheet a place candidate's dot opens on /map/?edit=places (superusers
# only): one candidate likely to be a resort already, whose resort has a pin,
# and one possibly a resort with no pin on the map.

EDIT_PLACE_SHEET_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Likely already a resort — its resort has a pin",
        "context": {
            "static": True,
            "name": "Le Châble",
            "name_input_id": "edit-place-name-le-chable",
            "band_label": "Likely already Verbier",
            "settlement": "Village",
            "region": "Martigny-Verbier (CH-4115)",
            "nearest_lift": "Le Châble – Verbier, 120 m",
            "alt_names": "Chable",
            "matched_resort": "Verbier, score 72",
        },
    },
    {
        "caption": "Possibly a resort — no pin on the map, so no leader line",
        "context": {
            "static": True,
            "name": "Bruson",
            "name_input_id": "edit-place-name-bruson",
            "band_label": "Possibly Bruson",
            "settlement": "Hamlet",
            "region": "Martigny-Verbier (CH-4115)",
            "nearest_lift": "Bruson, 340 m",
            "alt_names": "None",
            "matched_resort": "Bruson, score 41",
            "no_pin": True,
        },
    },
)


MAP_COMPASS_VARIANTS: tuple[dict[str, Any], ...] = (
    _compass_variant("North-up, as the map boots", 0),
    _compass_variant("Turned 40° east — the needle swings back west", 40),
    _compass_variant("The 3-D view's opening heading (215°)", 215),
    _compass_variant("Turned 90° west", -90),
)

# ── Map 3D switch (SNOW-1449, SNOW-1543) ────────────────────────────────────
# The 3D | 2D switch in its glass capsule. On a map a script drives
# aria-pressed and aria-disabled; here each variant sets them.

MAP_VIEW_TOGGLE_VARIANTS: tuple[dict[str, Any], ...] = (
    {"caption": "Flat — 2D raised, as every map boots", "context": {}},
    {"caption": "In 3D — 3D raised", "context": {"view_pressed": True}},
    {
        "caption": "Unavailable — dimmed; a tap says why",
        "context": {"view_disabled": True},
    },
)

# ── Bulletin headline (SNOW-249) ────────────────────────────────────────────
# Four representative cells from the variant matrix — enough to review the
# copy and verify the data-testid attribute is present without wiring all 12.

BULLETIN_HEADLINE_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Cell 4 — considerable, slab (most common SLF pattern)",
        "context": {
            "headline": (
                "Reactive snowpack. Considerable danger — avoid wind-loaded steeps."
            ),
        },
    },
    {
        "caption": "Cell 9 — temporal rise to considerable, wet snow",
        "context": {
            "headline": (
                "Touchy morning, dangerous afternoon"
                " — wet snow cycle developing as the day progresses."
            ),
        },
    },
    {
        "caption": "Cell 6c — high danger 4+, road-high slab",
        "context": {
            "headline": (
                "Widespread instability. High danger"
                " — road and infrastructure exposure;"
                " backcountry travel inadvisable."
            ),
        },
    },
    {
        "caption": "Generic fallback — considerable, no matrix match",
        "context": {
            "headline": ("Danger level 3 considerable. Read the bulletin carefully."),
        },
    },
)


# ALBINA band-heading rating-block variants (SNOW-292) -----------------------
# Exercises the new band_label and time_subheader fields on the card dict.
# These are set only on the first card of each ALBINA elevation band and are
# rendered by _rating_block.html above the card via data-testid="band-heading"
# and data-testid="band-time-subheader" elements.

RATING_BLOCK_ALBINA_BAND_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "ALBINA · above-2200m band heading (first card in band)",
        "context": {
            "card": {
                **_make_rating_card(
                    category="dry",
                    danger_level=3,
                    danger_level_key="considerable",
                    problem_type="persistent_weak_layers",
                    time_period="all_day",
                    aspects=["N", "NE", "E", "NW", "W"],
                    elevation=_ElevationBounds(
                        lower="2200",
                        upper="",
                        display="above 2,200 m",
                        bound_type=_ELEVATION_LOWER,
                    ),
                    label="Persistent weak layers",
                    time_period_label="",
                    core_zone_text="N to W aspects, above 2200m",
                    avalanche_size=3,
                    frequency_label="Some",
                    stability_label="Poor",
                ),
                "band_id": "above-2200",
                "band_label": "Above 2200 m",
            },
        },
    },
    {
        "caption": "ALBINA · below-2200m band heading (second band, first card)",
        "context": {
            "card": {
                **_make_rating_card(
                    category="dry",
                    danger_level=1,
                    danger_level_key="low",
                    problem_type="persistent_weak_layers",
                    time_period="all_day",
                    aspects=["N", "NE", "E"],
                    elevation=_ElevationBounds(
                        lower="",
                        upper="2200",
                        display="below 2,200 m",
                        bound_type=_ELEVATION_UPPER,
                    ),
                    label="Persistent weak layers",
                    time_period_label="",
                    core_zone_text="N to E aspects, below 2200m",
                    avalanche_size=1,
                    frequency_label="Few",
                    stability_label="Fair",
                ),
                "band_id": "below-2200",
                "band_label": "Below 2200 m",
            },
        },
    },
    {
        "caption": "ALBINA · band heading + pivot-migration subheader",
        "context": {
            "card": {
                **_make_rating_card(
                    category="wet",
                    danger_level=3,
                    danger_level_key="considerable",
                    problem_type="wet_snow",
                    time_period="earlier",
                    aspects=["E", "SE", "S", "SW", "W"],
                    elevation=_ElevationBounds(
                        lower="2500",
                        upper="",
                        display="above 2,500 m",
                        bound_type=_ELEVATION_LOWER,
                    ),
                    label="Wet snow",
                    time_period_label="Earlier",
                    core_zone_text="Solar aspects, above 2500m",
                    avalanche_size=3,
                    frequency_label="Some",
                    stability_label="Poor",
                ),
                "band_id": "above-2500",
                "band_label": "Above 2500 m",
                "time_subheader": "Wet line at 2500 m earlier, 2800 m later",
            },
        },
    },
)


# Favourite problem card (SNOW-422) -------------------------------------------
# Four variants — one per altitude verdict apps.favourites.relevance can produce
# (APPLIES / ABOVE / BELOW / unannotated). Reuses _make_rating_card for the
# underlying _rating_block.html shape (same helper the rating-block entry
# above uses) and layers on the altitude_relevance key
# apps.favourites.relevance.annotate_problem_relevance adds at render time — the
# only thing _favourite_problem.html itself reads before delegating to the
# shared card partial.


def _build_favourite_problem_variants() -> tuple[dict[str, Any], ...]:
    """Build one favourite-problem card fixture per altitude verdict."""
    banded_card = _make_rating_card(
        category="dry",
        danger_level=3,
        danger_level_key="considerable",
        problem_type="wind_slab",
        time_period="all_day",
        aspects=["N", "NE", "E"],
        elevation=_ElevationBounds(
            lower="2200",
            upper="",
            display="above 2,200 m",
            bound_type=_ELEVATION_LOWER,
        ),
        label="Wind slab",
        time_period_label="",
        core_zone_text="N to E aspects, above 2200m",
        comment_html="<p>Fresh wind slabs on N to E aspects above 2200m.</p>",
    )
    unannotated_card = _make_rating_card(
        category="wet",
        danger_level=2,
        danger_level_key="moderate",
        problem_type="wet_snow",
        time_period="all_day",
        aspects=[],
        elevation=_ElevationBounds(lower="", upper="", display="", bound_type=""),
        label="Wet snow",
        time_period_label="",
        core_zone_text="",
        comment_html=(
            "<p>Isolated wet-snow instability with no clear elevation band.</p>"
        ),
    )
    return (
        {
            "caption": "Applies at this altitude",
            "context": {"card": {**banded_card, "altitude_relevance": "APPLIES"}},
        },
        {
            "caption": "Above this location",
            "context": {"card": {**banded_card, "altitude_relevance": "ABOVE"}},
        },
        {
            "caption": "Below this location",
            "context": {"card": {**banded_card, "altitude_relevance": "BELOW"}},
        },
        {
            "caption": "Unannotated (no band / treeline)",
            "context": {"card": {**unannotated_card, "altitude_relevance": None}},
        },
    )


FAVOURITE_PROBLEM_VARIANTS: tuple[dict[str, Any], ...] = (
    _build_favourite_problem_variants()
)


# ---------------------------------------------------------------------------
# Weather panel + day picker (SNOW-761, rebuilt by SNOW-789)
# ---------------------------------------------------------------------------

# Contexts here are hand-built ``WeatherDisplay`` / ``ForecastPanel`` dicts
# rather than the output of ``build_weather_display`` against a real row: the
# component library renders without a database, and the point of the panel is
# its layout under each combination of present and absent fields. The
# derivation itself is covered in
# ``tests/weather/services/test_weather_display.py``.
#
# ``weather`` inside a WeatherDisplay is a model instance at call sites; here
# it is a plain dict, because the only thing the partial reads off it is
# ``weather_code`` for a data attribute.


def _weather_display(**overrides: Any) -> dict[str, Any]:
    """Build one WeatherDisplay-shaped context for the library.

    Args:
        **overrides: Any key to replace on the fully-populated default.

    Returns:
        The context dict.

    """
    display: dict[str, Any] = {
        "weather": {"weather_code": 73},
        "bucket": "snow",
        "is_day": True,
        "time_of_day": "day",
        "sunrise_local": "06:32",
        "sunset_local": "20:14",
        "icon_bucket": "moderate_snow",
        "condition_label": "Snow",
        "icon_filename": weather_icon_filename("moderate_snow", "day"),
        "temp_max": -1.0,
        "temp_min": -8.0,
        "snowfall_sum": 22.0,
        "freezing_level_height": 1200.0,
    }
    display.update(overrides)
    return display


WEATHER_PANEL_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "Every field present, no location label (bulletin masthead)",
        "context": {
            "weather_display": _weather_display(),
            "testid_prefix": "component-library-weather",
        },
    },
    {
        "caption": "Labelled with its location and elevation (resort page)",
        "context": {
            "weather_display": _weather_display(
                weather={"weather_code": 0},
                bucket="clear",
                icon_bucket="clear",
                condition_label="Clear",
                icon_filename=weather_icon_filename("clear", "day"),
                temp_max=6.0,
                temp_min=-2.0,
                snowfall_sum=0.0,
                freezing_level_height=2600.0,
            ),
            "location_label": "Mont Fort · 3328 m",
            "testid_prefix": "component-library-weather-labelled",
        },
    },
    {
        # Open-Meteo drops variables depending on which model backs the
        # coordinates, so a partially-populated row is ordinary. Each group
        # renders independently of the others rather than all-or-nothing.
        "caption": "Partial row — no temperatures, no freezing level",
        "context": {
            "weather_display": _weather_display(
                temp_max=None,
                temp_min=None,
                snowfall_sum=None,
                freezing_level_height=None,
            ),
            "testid_prefix": "component-library-weather-partial",
        },
    },
    {
        # Night is not a variant of the panel's chrome — it is a different
        # icon file, which is the whole visual difference.
        #
        # CLEAR, not the fixture's default snow: the icon set draws a night
        # variant only where a sun or a moon appears (SNOW-791), so a snowy
        # night renders the identical file and this variant would sit in the
        # library demonstrating nothing.
        "caption": "Night",
        "context": {
            "weather_display": _weather_display(
                weather={"weather_code": 0},
                bucket="clear",
                is_day=False,
                time_of_day="night",
                icon_bucket="clear",
                condition_label="Clear",
                icon_filename=weather_icon_filename("clear", "night"),
                temp_max=-4.0,
                temp_min=-9.0,
                snowfall_sum=0.0,
                freezing_level_height=900.0,
            ),
            "testid_prefix": "component-library-weather-night",
        },
    },
)


def _forecast_panel_day(
    *,
    date: datetime.date,
    icon_bucket: str,
    condition_label: str,
    temp_max: float | None,
    temp_min: float | None,
    snowfall_sum: float | None,
    freezing_level_height: float | None,
    sunrise_local: str = "07:12",
    sunset_local: str = "17:04",
    hourly: tuple[dict[str, Any], ...] = (),
) -> dict[str, Any]:
    """Build one ForecastPanelDay-shaped context column.

    Args:
        date: The column's calendar day.
        icon_bucket: The day's icon bucket.
        condition_label: The day's En-GB condition label.
        temp_max: Daily max air temperature, °C, or None.
        temp_min: Daily min air temperature, °C, or None.
        snowfall_sum: Daily snowfall total, cm, or None.
        freezing_level_height: Day's freezing level, m, or None.
        sunrise_local: Sunrise as "HH:MM" in the day's own offset.
        sunset_local: Sunset as "HH:MM" in the day's own offset.
        hourly: That day's hourly rows. Empty for a day past the horizon
            that carries no series — which is most of the week.

    Returns:
        The context dict.

    """
    return {
        "date": date,
        "weekday_label": date.strftime("%a"),
        "icon_bucket": icon_bucket,
        # Through the real helper, not an f-string that rebuilds its logic:
        # ``cloudy`` is the one bucket shipping a single file rather than a
        # day/night pair, so ``f"{bucket}-day.svg"`` asked for a
        # ``cloudy-day.svg`` that has never existed and the library rendered
        # a broken image for the Overcast column (SNOW-781).
        "icon_filename": weather_icon_filename(icon_bucket, "day"),
        "condition_label": condition_label,
        "temp_max": temp_max,
        "temp_min": temp_min,
        "snowfall_sum": snowfall_sum,
        "freezing_level_height": freezing_level_height,
        "precipitation_probability_max": None,
        "sunrise_local": sunrise_local,
        "sunset_local": sunset_local,
        "hourly": list(hourly),
        # SNOW-789: every cell in the picker is a control, so this decides
        # only whether the day has a meteogram — presence of a series. The
        # library renders the picker and the day line separately, so
        # nothing here reveals anything; the flag is carried so the fixture
        # stays the same shape as the real ForecastPanelDay.
        "selectable": bool(hourly),
    }


def _build_weather_masthead_variants() -> tuple[dict[str, Any], ...]:
    """Build the weather-masthead variants.

    One per container, because the containers are what the variants are
    FOR since the page became the map's sheet (Hugo, 25 Oct 2026): the
    page's ``<h1>``, the sheet's truncating ``<h2>`` with its ×, and a
    point with no height and no row, which has no symbol to draw.

    Returns:
        The variant tuple.

    """
    day = _forecast_panel_day(
        date=datetime.date(2026, 1, 12),
        icon_bucket="moderate_snow",
        condition_label="Snow",
        temp_max=-1.0,
        temp_min=-8.0,
        snowfall_sum=22.0,
        freezing_level_height=1200.0,
        sunrise_local="08:14",
        sunset_local="17:02",
    )
    return (
        {
            "caption": "On the forecast page — the name is the page's heading",
            "solo": True,
            "context": {
                "heading": "Mont Fort",
                "location": {"elevation_m": 3328.0},
                "day": day,
                "testid_prefix": "component-library-masthead",
            },
        },
        {
            "caption": "In the map's weather sheet — truncates, ends in its ×",
            "solo": True,
            "context": {
                "heading": "Martigny-Verbier",
                "location": {"elevation_m": 2031.0},
                "day": day,
                "in_map": True,
                "testid_prefix": "component-library-masthead-sheet",
            },
        },
        {
            "caption": "No height, no row — no symbol",
            "solo": True,
            "context": {
                "heading": "Weather station",
                "location": {"elevation_m": None},
                "day": None,
                "testid_prefix": "component-library-masthead-bare",
            },
        },
    )


def _build_weather_day_summary_variants() -> tuple[dict[str, Any], ...]:
    """Build the weather-day-summary variants.

    A recorded day, a forward day (which opens with "Forecast"), and the
    two sentences a day with no figures says instead.

    Returns:
        The variant tuple.

    """
    day = _forecast_panel_day(
        date=datetime.date(2026, 1, 12),
        icon_bucket="moderate_snow",
        condition_label="Snow",
        temp_max=-3.0,
        temp_min=-10.0,
        snowfall_sum=8.0,
        freezing_level_height=1630.0,
        sunrise_local="07:25",
        sunset_local="18:40",
    )
    return (
        {
            "caption": "A day's high and low, new snow and wind",
            "solo": True,
            "context": {"day": day, "testid_prefix": "component-library-summary"},
        },
        {
            "caption": "Dated, on the page, which has no date row",
            "solo": True,
            "context": {
                "day": day,
                "dated": True,
                "testid_prefix": "component-library-summary-dated",
            },
        },
        {
            "caption": "A day after today is a forecast",
            "solo": True,
            "context": {
                "day": day,
                "is_forecast": True,
                "testid_prefix": "component-library-summary-forecast",
            },
        },
        {
            "caption": "A forward day the forecast does not reach",
            "solo": True,
            "context": {
                "day": None,
                "is_forecast": True,
                "testid_prefix": "component-library-summary-none",
            },
        },
        {
            "caption": "A past day with no row",
            "solo": True,
            "context": {
                "day": None,
                "testid_prefix": "component-library-summary-empty",
            },
        },
    )


WEATHER_DAY_SUMMARY_VARIANTS: tuple[dict[str, Any], ...] = (
    _build_weather_day_summary_variants()
)


WEATHER_MASTHEAD_VARIANTS: tuple[dict[str, Any], ...] = (
    _build_weather_masthead_variants()
)


def _build_weather_day_picker_variants() -> tuple[dict[str, Any], ...]:
    """Build the weather-day-picker variants.

    A full seven-day week, because seven is the grid the picker is built
    on (``FORECAST_DAYS``) and a shorter fixture would leave the library
    showing empty cells the real page never has. The second variant is the
    same week with the temperatures missing, which is Open-Meteo dropping
    a variable for the model backing those coordinates — the cells fall
    back to em-dashes rather than collapsing.

    Every cell is a control, so each library variant needs its own
    ``selector_name``: two pickers sharing a group name would let a click
    in one deselect the other.

    Returns:
        The variant tuple.

    """
    anchor = datetime.date(2026, 1, 12)
    conditions = (
        ("moderate_snow", "Snow", -1.0, -8.0),
        ("light_snow", "Light snow", -2.0, -9.0),
        ("cloudy", "Overcast", 0.0, -6.0),
        ("clear", "Clear", 3.0, -4.0),
        ("light_rain", "Light rain", 6.0, 1.0),
        ("thunder", "Thunderstorm", 8.0, 2.0),
        ("fog", "Fog", 4.0, -1.0),
    )
    week = [
        _forecast_panel_day(
            date=anchor + datetime.timedelta(days=index),
            icon_bucket=bucket,
            condition_label=label,
            temp_max=temp_max,
            temp_min=temp_min,
            snowfall_sum=None,
            freezing_level_height=1200.0,
            # Every day carries a series — the real shape since SNOW-1337,
            # and what decides which cells have a meteogram behind them.
            # It changes nothing here: every cell is a control regardless
            # (SNOW-789).
            hourly=({"time": "2026-01-12T09:00"},),
        )
        for index, (bucket, label, temp_max, temp_min) in enumerate(conditions)
    ]
    return (
        {
            "caption": "A full week — the first cell opens selected",
            "solo": True,
            "context": {
                "panel": {"days": week},
                "testid_prefix": "component-library-day-picker",
                "selector_name": "component-library-day-picker",
            },
        },
        {
            "caption": "No temperatures — Open-Meteo dropped the variable",
            "solo": True,
            "context": {
                "panel": {
                    "days": [
                        {**day, "temp_max": None, "temp_min": None} for day in week
                    ]
                },
                "testid_prefix": "component-library-day-picker-sparse",
                "selector_name": "component-library-day-picker-sparse",
            },
        },
    )


WEATHER_DAY_PICKER_VARIANTS: tuple[dict[str, Any], ...] = (
    _build_weather_day_picker_variants()
)


def _build_weather_day_line_variants() -> tuple[dict[str, Any], ...]:
    """Build the weather-day-line variants.

    Neither variant passes ``reveal_index``: the library has no picker, so
    a row that opted into the hiding class would render as a blank panel.
    That is the same shape the backfilled one-day page uses.

    The second variant drops the freezing level, which Open-Meteo does
    per model. It is tested ``is not None`` rather than for truthiness on
    the page, so a genuine 0 m still prints — that is a reading, not a
    gap.

    Returns:
        The variant tuple.

    """
    anchor = datetime.date(2026, 1, 12)
    return (
        {
            "caption": "Freezing level and daylight",
            "solo": True,
            "context": {
                "day": _forecast_panel_day(
                    date=anchor,
                    icon_bucket="moderate_snow",
                    condition_label="Snow",
                    temp_max=-1.0,
                    temp_min=-8.0,
                    snowfall_sum=22.0,
                    freezing_level_height=1200.0,
                    sunrise_local="08:14",
                    sunset_local="17:02",
                ),
                "testid_prefix": "component-library-day-line",
            },
        },
        {
            "caption": "No freezing level — daylight alone",
            "solo": True,
            "context": {
                "day": _forecast_panel_day(
                    date=anchor + datetime.timedelta(days=3),
                    icon_bucket="clear",
                    condition_label="Clear",
                    temp_max=3.0,
                    temp_min=-4.0,
                    snowfall_sum=None,
                    freezing_level_height=None,
                    sunrise_local="08:11",
                    sunset_local="17:07",
                ),
                "testid_prefix": "component-library-day-line-sparse",
            },
        },
    )


WEATHER_DAY_LINE_VARIANTS: tuple[dict[str, Any], ...] = (
    _build_weather_day_line_variants()
)


# ``weather`` is a plain dict rather than a model instance: the partial
# reads one field off it, and the library renders without a database.
WEATHER_PROVENANCE_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "The last of four daily fetches",
        "solo": True,
        "context": {
            "weather": {
                "fetched_at": datetime.datetime(2026, 1, 12, 18, 5, tzinfo=datetime.UTC)
            },
            "testid_prefix": "component-library-provenance",
        },
    },
    {
        "caption": "A card footer with its onward link (SNOW-1157)",
        "solo": True,
        "context": {
            "weather": {
                "fetched_at": datetime.datetime(2026, 1, 12, 11, 0, tzinfo=datetime.UTC)
            },
            "testid_prefix": "component-library-provenance-linked",
            "link_url": "#",
            "link_text": "View hourly forecast →",
        },
    },
)


# Forecast source (2026-10-28) ---------------------------------------------
# Plain dicts in the shape ``includes/_forecast_source.html`` reads from a
# NearestForecast or a TripWeather.
FORECAST_SOURCE_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "A saved pin borrows the nearest curated point",
        "solo": True,
        "context": {
            "source": {
                "label": "Mont Fort",
                "elevation_m": 3329,
                "distance_km": 2.13,
                "is_same_place": False,
            },
            "anchor": "pin",
        },
    },
    {
        "caption": "A trip, from its meeting point; no height known",
        "solo": True,
        "context": {
            "source": {
                "label": "Val de Bagnes",
                "elevation_m": None,
                "distance_km": 23.4,
                "is_same_place": False,
            },
            "anchor": "meeting",
        },
    },
    {
        "caption": "The place IS the point (a saved resort's own pin)",
        "solo": True,
        "context": {
            "source": {
                "label": "Verbier",
                "elevation_m": 1500,
                "distance_km": 0.0,
                "is_same_place": True,
            },
            "anchor": "pin",
        },
    },
)


# Resort forecast strip (SNOW-1157) -----------------------------------------
# Mirrors ``apps.public.bulletin_panels._resort_forecast_points``: one dict per point
# with its role, label, rounded elevation, URL, today's row (a plain dict —
# the provenance line reads only ``fetched_at``) and its ForecastPanel, built
# from ``_forecast_panel_day`` so the tiles read the real column shape.

# One week per point: (icon bucket, label, max, min, new snow) per day.
_ForecastWeek = tuple[tuple[str, str, float | None, float | None, float | None], ...]

_SNOW_WEEK: _ForecastWeek = (
    ("moderate_snow", "Snow", -1.0, -6.0, 8.0),
    ("moderate_snow", "Snow", -2.0, -7.0, 12.0),
    ("cloudy", "Overcast", 0.0, -5.0, 0.0),
    ("clear", "Clear", 2.0, -4.0, 0.0),
    ("clear", "Clear", 3.0, -3.0, 0.0),
    ("cloudy", "Overcast", 1.0, -4.0, 0.0),
    ("light_snow", "Light snow", -1.0, -6.0, 5.0),
)

_RAIN_WEEK: _ForecastWeek = (
    ("light_rain", "Light rain", 13.0, 8.0, 0.0),
    ("moderate_rain", "Rain", 16.0, 7.0, 0.0),
    ("light_rain", "Light rain", 12.0, 2.0, 0.0),
    ("cloudy", "Overcast", 15.0, 7.0, 0.0),
    ("drizzle", "Drizzle", 9.0, 4.0, 0.0),
    ("light_rain", "Light rain", 14.0, 6.0, 0.0),
    ("cloudy", "Overcast", 12.0, 5.0, 0.0),
)


def _forecast_point(
    role: str,
    label: str,
    elevation_m: int | None,
    week: _ForecastWeek | None,
    *,
    anchor: datetime.date,
    shift: float = 0.0,
) -> dict[str, Any]:
    """Build one point of the resort forecast strip.

    Args:
        role: ``"base"`` / ``"mid"`` / ``"top"``.
        label: The chip's role label.
        elevation_m: The chip's elevation, or None.
        week: The point's days, or None for a point with no row today.
        anchor: Today — the first tile's date.
        shift: Degrees added to every temperature, so higher points read
            colder than the base without a second table.

    Returns:
        The point dict.

    """
    panel = None
    if week is not None:
        panel = {
            "days": [
                _forecast_panel_day(
                    date=anchor + datetime.timedelta(days=index),
                    icon_bucket=bucket,
                    condition_label=condition,
                    temp_max=None if high is None else high + shift,
                    temp_min=None if low is None else low + shift,
                    snowfall_sum=snow,
                    freezing_level_height=None,
                )
                for index, (bucket, condition, high, low, snow) in enumerate(week)
            ]
        }
    return {
        "role": role,
        "label": label,
        "elevation_m": elevation_m,
        "url": "#",
        "weather": (
            {"fetched_at": datetime.datetime(2026, 1, 14, 11, 0, tzinfo=datetime.UTC)}
            if week is not None
            else None
        ),
        "panel": panel,
    }


def _build_resort_forecast_variants() -> tuple[dict[str, Any], ...]:
    """Build the resort-forecast-strip variants.

    Each variant names its own ``selector_name``: the chips are radios, and
    two strips sharing a group on one library page would deselect each
    other.

    Returns:
        The variant tuple.

    """
    winter = datetime.date(2026, 1, 14)
    autumn = datetime.date(2026, 10, 20)

    def points(week: _ForecastWeek, anchor: datetime.date) -> list[dict[str, Any]]:
        """Return Base / Mid / Top, each colder than the one below."""
        return [
            _forecast_point("base", "Base", 1494, week, anchor=anchor),
            _forecast_point("mid", "Mid", 2200, week, anchor=anchor, shift=-3.0),
            _forecast_point("top", "Top", 3330, week, anchor=anchor, shift=-8.0),
        ]

    sparse_week: _ForecastWeek = (
        ("light_snow", "Light snow", -3.0, None, None),
        ("moderate_snow", "Snow", None, None, 14.0),
        ("cloudy", "Overcast", -4.0, -9.0, 0.0),
    )
    return (
        {
            "caption": "Snow week — the design board, three points, Base checked",
            "solo": True,
            "context": {
                "forecast_points": points(_SNOW_WEEK, winter),
                "target_date": winter,
                "is_today": True,
                "forecast_available": True,
                "forecast_updated_at": datetime.datetime(
                    2026, 1, 15, 6, 1, tzinfo=datetime.UTC
                ),
                "selector_name": "component-library-forecast-snow",
            },
        },
        {
            "caption": "Rain week out of season — zero new snow reads 0 cm",
            "solo": True,
            "context": {
                "forecast_points": points(_RAIN_WEEK, autumn),
                "target_date": autumn,
                "is_today": True,
                "forecast_available": True,
                "forecast_updated_at": datetime.datetime(
                    2026, 1, 15, 6, 1, tzinfo=datetime.UTC
                ),
                "selector_name": "component-library-forecast-rain",
            },
        },
        {
            "caption": "Single point — the resort's pin standing in for Base",
            "solo": True,
            "context": {
                "forecast_points": [
                    _forecast_point("base", "Base", None, _SNOW_WEEK, anchor=winter)
                ],
                "target_date": winter,
                "is_today": True,
                "forecast_available": True,
                "forecast_updated_at": datetime.datetime(
                    2026, 1, 15, 6, 1, tzinfo=datetime.UTC
                ),
                "selector_name": "component-library-forecast-single",
            },
        },
        {
            "caption": (
                "Missing data — a three-day window with dropped values, and a "
                "Top with no row today"
            ),
            "solo": True,
            "context": {
                "forecast_points": [
                    _forecast_point("base", "Base", 1494, sparse_week, anchor=winter),
                    _forecast_point("top", "Top", 3330, None, anchor=winter),
                ],
                "target_date": winter,
                "is_today": True,
                "forecast_available": True,
                "forecast_updated_at": datetime.datetime(
                    2026, 1, 15, 6, 1, tzinfo=datetime.UTC
                ),
                "selector_name": "component-library-forecast-sparse",
            },
        },
        {
            "caption": "No forecast at all — one line stands in for the card",
            "solo": True,
            "context": {
                "forecast_points": [
                    _forecast_point("base", "Base", 1620, None, anchor=winter),
                ],
                "target_date": winter,
                "is_today": True,
                "forecast_available": False,
                "selector_name": "component-library-forecast-none",
            },
        },
    )


RESORT_FORECAST_VARIANTS: tuple[dict[str, Any], ...] = _build_resort_forecast_variants()


# ── Hourly chart (SNOW-723) ──────────────────────────────────────────────

# The three real days committed under ``apps/weather/sample_days/``. Real
# observed weather rather than a generated series, because a chart fixture
# has to be shaped like weather or it cannot show whether the chart works:
# SNOW-776's meteogram fixture was an arithmetic ramp, every band rendered
# as a straight diagonal, and it was impossible to tell which of the visual
# problems were real ones. See that directory's README for what each day is
# and why these three.
_SAMPLE_DAYS_DIR = (
    pathlib.Path(__file__).resolve().parent.parent / "weather" / "sample_days"
)

# Each entry is (file, caption, cursor hour). The cursor hour renders the
# time-of-day line, which only draws when the chart's day IS the current
# day — so the library pins a "now" onto each sample day rather than
# leaving every variant without the mark. Different hours across the three
# so the line is visible against different parts of the shape.
_HOURLY_CHART_CAPTIONS: tuple[tuple[str, str, tuple[int, int]], ...] = (
    (
        "2026-02-16-verbier-storm.json",
        "Storm day — 15.7 cm of snow, temperature crossing zero, gusts to 53",
        (14, 20),
    ),
    (
        "2026-01-05-verbier-cold-clear.json",
        "Cold clear day — no precipitation at all, so both bands collapse",
        (9, 45),
    ),
    (
        "2026-04-11-verbier-spring-thaw.json",
        "Spring thaw — never near freezing, so no 0 °C line and no station mark",
        (17, 0),
    ),
)


def _load_sample_day(filename: str) -> dict[str, Any]:
    """
    Read one committed sample day off disk.

    Args:
        filename: The file's name within ``apps/weather/sample_days/``.

    Returns:
        The day, in the provider's own shape.

    """
    day: dict[str, Any] = json.loads(
        (_SAMPLE_DAYS_DIR / filename).read_text(encoding="utf-8")
    )
    return day


def _build_hourly_chart_variants() -> tuple[dict[str, Any], ...]:
    """
    Build the hourly-chart variants from the three committed sample days.

    The three disagree on every axis the chart draws, which is the point:
    between them they exercise the empty bar bands, a temperature domain
    that never reaches zero, and a freezing level too far from the station
    for the elevation line to be worth drawing.

    Returns:
        The variant tuple.

    """
    variants: list[dict[str, Any]] = []
    for filename, caption, (hour, minute) in _HOURLY_CHART_CAPTIONS:
        day = _load_sample_day(filename)
        location = day["location"]
        # The sample days are local time and carry their own UTC offset, so
        # the cursor's clock is built in that offset rather than in UTC —
        # a "now" of 14:20 has to mean 14:20 at the location, not 14:20 in
        # a timezone the chart never mentions.
        at_location = datetime.timezone(
            datetime.timedelta(seconds=location["utc_offset_seconds"])
        )
        chart = build_hourly_chart(
            day,
            elevation=location["elevation"],
            location_label=location["name"],
            now=datetime.datetime.fromisoformat(day["date"]).replace(
                hour=hour, minute=minute, tzinfo=at_location
            ),
        )
        variants.append(
            {
                "caption": caption,
                "solo": True,
                "context": {
                    "chart": chart,
                    "testid_prefix": f"component-library-chart-{day['slug']}",
                    # Provenance as we can actually state it. The design
                    # handoff's copy said the freezing level is "derived
                    # using atmospheric lapse rate"; it is not — it is a
                    # variable the forecast model publishes and we request
                    # directly (see apps.weather.services.fetch).
                    "about": {
                        "elevation": f"{location['elevation']:,.0f} m",
                        "freezing": "Published by the forecast model",
                        "updated": f"{day['date']} · 06:00 {location['timezone']}",
                        "source": day["source"]["provider"],
                    },
                },
            }
        )
    return tuple(variants)


HOURLY_CHART_VARIANTS: tuple[dict[str, Any], ...] = _build_hourly_chart_variants()


def _build_day_strips_variants() -> tuple[dict[str, Any], ...]:
    """
    Build the day-strips variants (SNOW-1219) from the committed sample days.

    The same three days as the meteogram, each opened at the clock its
    caption names, so the selected block differs between them: the storm's
    afternoon, the cold day's morning, the thaw's evening.

    Returns:
        The variant tuple.

    """
    variants: list[dict[str, Any]] = []
    for filename, caption, (hour, minute) in _HOURLY_CHART_CAPTIONS:
        day = _load_sample_day(filename)
        location = day["location"]
        at_location = datetime.timezone(
            datetime.timedelta(seconds=location["utc_offset_seconds"])
        )
        strips = build_day_strips(
            day,
            elevation=location["elevation"],
            now=datetime.datetime.fromisoformat(day["date"]).replace(
                hour=hour, minute=minute, tzinfo=at_location
            ),
        )
        variants.append(
            {
                "caption": caption,
                "solo": True,
                "context": {
                    "strips": strips,
                    "testid_prefix": f"component-library-strips-{day['slug']}",
                },
            }
        )
    return tuple(variants)


DAY_STRIPS_VARIANTS: tuple[dict[str, Any], ...] = _build_day_strips_variants()


DAY_FIGURES_VARIANTS: tuple[dict[str, Any], ...] = (
    {
        "caption": "A day with no hourly series — one figure a row",
        "context": {
            "day": {
                "temp_max": -1.0,
                "temp_min": -8.0,
                "freezing_level_height": 1900.0,
                "snowfall_sum": 0.0,
                "wind_speed_max": 18.0,
                "wind_bearing": 315.0,
                "sunrise_local": "07:38",
                "sunset_local": "17:52",
            },
            "testid_prefix": "component-library-day-figures",
        },
    },
    {
        "caption": "A snowy later day",
        "context": {
            "day": {
                "temp_max": 0.0,
                "temp_min": -6.0,
                "freezing_level_height": 1400.0,
                "snowfall_sum": 11.0,
                "wind_speed_max": 34.0,
                "wind_bearing": 260.0,
                "sunrise_local": "07:41",
                "sunset_local": "17:49",
            },
            "testid_prefix": "component-library-day-figures-snow",
        },
    },
)


# Social briefing slides (SNOW-1630) -------------------------------------------
# ``public/social/_slide_*.html``: the daily Instagram carousel's four
# 1080 × 1350 slides, drawn here scaled down (``thumb``). One frozen
# ``Briefing`` per variant, built by hand rather than from the database.


_BRIEFING_WEEKS: dict[str, SnowWeek | None] = {
    # 22 cm fell on Mont Fort yesterday: with a sunny Base, a bluebird lead.
    "fallen": _snow_week(
        [
            ("base", "Verbier", 1494, [8, 0, 0, 2, 5, 0, 0, 0], {6}),
            ("mid", "Ruinettes", 2177, [15, 0, 1, 4, 9, 0, 1, 3], set()),
            ("top", "Mont Fort", 3292, [22, 0, 2, 6, 14, 0, 2, 8], set()),
        ]
    ),
    # About 30 cm due on Mont Fort in the next 48 hours: a "due" lead.
    "due": _snow_week(
        [
            ("base", "Verbier", 1494, [0, 2, 8, 10, 3, 0, 0, 0], set()),
            ("mid", "Ruinettes", 2177, [0, 4, 14, 15, 5, 0, 1, 2], set()),
            ("top", "Mont Fort", 3292, [0, 6, 18, 16, 6, 0, 2, 4], set()),
        ]
    ),
    # A quiet week under the lead threshold: the cover carries the week chip.
    "quiet": _snow_week(
        [
            ("base", "Verbier", 1494, [0, 0, 0, 0, 1, 0, 0, 0], set()),
            ("mid", "Ruinettes", 2177, [0, 0, 0, 1, 2, 0, 0, 1], set()),
            ("top", "Mont Fort", 3292, [0, 0, 1, 2, 3, 0, 0, 1], set()),
        ]
    ),
}


def _briefing_fixture(
    *, weather: bool = True, prose: bool = True, snow: str = "fallen"
) -> Any:
    """Return a Verbier ``Briefing`` for the slide variants.

    Args:
        weather: False for a day with no forecast rows (every value "–"),
            and so no snow week.
        prose: False for a bulletin with no snowpack text or notes.
        snow: The key of the week in ``_BRIEFING_WEEKS``.

    Returns:
        The ``Briefing``.

    """
    from apps.public.bulletin_panels import rm_elevation_bounds
    from apps.public.social_briefing import (
        MISSING,
        Briefing,
        BriefingLevel,
        BriefingPoint,
        BriefingProblem,
        Sky,
        _snow_lead,
    )

    glide = rm_elevation_bounds({"lower": None, "upper": 2600})
    quiet = rm_elevation_bounds({"lower": 2200, "upper": None})
    problems = (
        BriefingProblem(
            problem_type="gliding_snow",
            name="Gliding snow",
            icon="icons/eaws/avalanche_problems/Gliding-Snow.svg",
            aspects=("E", "SE", "S", "SW", "W"),
            aspect_text="All but N, NE, NW",
            elevation=glide,
            note=(
                "On steep grassy slopes individual gliding avalanches are "
                "possible. These can reach large size."
            )
            if prose
            else "",
            sentence="Gliding snow on all but N, NE, NW, below 2,600 m.",
        ),
        BriefingProblem(
            problem_type="no_distinct_avalanche_problem",
            name="No distinct problem",
            icon="icons/eaws/avalanche_problems/No-Distinct-Avalanche-Problem.svg",
            aspects=("N", "NE", "E", "W", "NW"),
            aspect_text="All but SE, S, SW",
            elevation=quiet,
            note=(
                "Dry avalanches can in very isolated cases be released in "
                "near-surface layers."
            )
            if prose
            else "",
            sentence="No distinct problem on all but SE, S, SW, above 2,200 m.",
        ),
    )
    sky = (
        Sky(key="sunny", word="Sunny", icon="icons/weather/snowdesk/clear-day.svg")
        if weather
        else None
    )
    snow_week = _BRIEFING_WEEKS[snow] if weather else None
    rows = (
        ("top", "Mont Fort", "3,292 m", "−5°", "−7°", "26"),
        ("mid", "Ruinettes", "2,177 m", "2°", "−1°", "27"),
        ("base", "Verbier", "1,494 m", "4°", "−1°", "10"),
    )
    points = tuple(
        BriefingPoint(
            role=role,
            name=name,
            elevation=height,
            high=high if weather else MISSING,
            low=low if weather else MISSING,
            wind=(
                f"Gusts to {gust} km/h, from the E"
                if weather
                else "Gusts to – km/h, from the –"
            ),
            sky=sky if role == "base" else None,
            has_weather=weather,
        )
        for role, name, height, high, low, gust in rows
    )
    return Briefing(
        resort_name="Verbier",
        resort_slug="verbier",
        region_name="Martigny-Verbier",
        day=datetime.date(2026, 12, 7),
        day_label="Mon 7 Dec",
        provider="SLF",
        issued_at=datetime.datetime(2026, 12, 6, 16, 0, tzinfo=datetime.UTC),
        issued_label="Sun 6 Dec 17:00",
        valid_to_label="Mon 7 Dec 17:00",
        level=BriefingLevel("moderate", "", "Moderate", "2"),
        streak_days=11,
        problems=problems,
        headline=problems[0].sentence,
        snowpack=(
            "At elevated altitudes, snow depths are well above average for "
            "the time of year. The snow layering is mostly favourable."
        )
        if prose
        else "",
        points=points,
        sky=sky,
        weather_sentence="Sunny, 4° in Verbier and −5° on Mont Fort."
        if weather
        else "",
        sunshine="8 h" if weather else MISSING,
        freezing_level="2,900 m" if weather else MISSING,
        new_snow="0 cm" if weather else MISSING,
        hero="social/briefing/verbier.jpg",
        site_link="snowdesk.info/resorts/verbier",
        snow_week=snow_week,
        snow_lead=_snow_lead(snow_week, sky),
    )


def _briefing_variants(
    no_data_caption: str, **no_data: Any
) -> tuple[dict[str, Any], ...]:
    """Return a slide's two variants: a full day, and one with data missing."""
    return (
        {
            "caption": "A Moderate day at Verbier, sunny after 22 cm of snow",
            "context": {"briefing": _briefing_fixture(), "thumb": True},
        },
        {
            "caption": no_data_caption,
            "context": {"briefing": _briefing_fixture(**no_data), "thumb": True},
        },
    )


BRIEFING_COVER_VARIANTS = (
    *_briefing_variants(
        "No forecast for the day: the weather line goes, the stats show –",
        weather=False,
    ),
    {
        "caption": "Snow due: 10 cm or more in the next 48 hours leads the cover",
        "context": {"briefing": _briefing_fixture(snow="due"), "thumb": True},
    },
    {
        "caption": "A quiet week: no lead, the week's total is the last chip",
        "context": {"briefing": _briefing_fixture(snow="quiet"), "thumb": True},
    },
)
BRIEFING_SNOW_VARIANTS = _briefing_variants(
    "No forecast rows: the slide says so", weather=False
)
BRIEFING_PROBLEMS_VARIANTS = _briefing_variants(
    "No provider notes: each card keeps its name and where", prose=False
)
BRIEFING_WEATHER_VARIANTS = _briefing_variants(
    "No forecast rows: every point keeps its row with –", weather=False
)
BRIEFING_SNOWPACK_VARIANTS = _briefing_variants(
    "No snowpack text: the quote is left out", prose=False
)
