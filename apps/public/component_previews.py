"""
apps/public/component_previews.py — synthetic contexts for the /help/ illustrations.

The help page explains sixteen surfaces and, until SNOW-744, showed none of
them. Each illustrated topic now renders the REAL partial for the thing it
describes, fed by a hand-built context from this module — a live mock, not a
screenshot. A screenshot of a component goes stale silently: there is no
linter for a PNG and no test that fails when the component moves on. Four
claims on that page had rotted exactly that way by the time it was reviewed.
A mock rendered from the partial inherits the design tokens, the theme and
the translations, and breaks loudly when the component changes.

WHY THIS IS NOT ``_component_fixtures.py``. That module serves the staff-only
component library at ``/_components/`` and says in its own docstring that
nothing in it is a public import surface; ``/help/`` is public, so importing
it here would break that contract for the sake of reuse. The reuse would also
have been thin: the library's season-calendar fixture is a hand-curated
thirteen-week grid covering every cell state including the ALBINA band splits,
because its job is exhaustive coverage for a designer. The help page's job is
to teach, so it wants a short grid a reader can take in at a glance. Different
data for a different purpose — what the two genuinely share is the
``SeasonGrid``/``SeasonCell`` dataclasses, and those already live in the public
``apps.public.season_calendar``. See
docs/decisions/help-illustrations-are-live-mocks.md.

Everything here is synthetic and constructed in memory. No database access —
``/help/`` issues no queries today and must keep issuing none.
"""

from __future__ import annotations

import dataclasses
import datetime
from typing import Any

from django.utils import formats
from django.utils.translation import gettext, gettext_lazy as _

from apps.public.season_calendar import (
    SeasonCell,
    SeasonGrid,
    build_season_months,
    summarise_season,
)
from apps.weather.services.weather_display import weather_icon_filename

# The illustrated grid's own calendar. Fixed dates rather than something
# derived from today: the point of the picture is the SHAPE of a season —
# a quiet opening, a rise, a spell at considerable — and a grid anchored to
# the real today would be empty in October and unreadable in May.
_GRID_START = datetime.date(2025, 12, 1)  # a Monday, so no leading padding
_GRID_TODAY = datetime.date(2026, 1, 11)

# Six weeks of ratings, Monday-first, one entry per day. A plain string is a
# uniform day; a (min, max) pair is a day whose rating varied across the
# region, which the template paints as a diagonal split. ``None`` is a day
# the provider published nothing for.
#
# The sequence is chosen to make the three things the copy talks about
# visible in one picture: the flat opening spell, the climb into
# considerable over the Christmas storm, and one split day.
_SCHEDULE: tuple[Any, ...] = (
    # Dec 1–7 — a settled opening
    "low",
    "low",
    "low",
    "low",
    "low",
    "moderate",
    "moderate",
    # Dec 8–14
    "moderate",
    "moderate",
    "low",
    "low",
    "low",
    "moderate",
    "moderate",
    # Dec 15–21 — building
    "moderate",
    "moderate",
    "considerable",
    "considerable",
    "moderate",
    "moderate",
    "moderate",
    # Dec 22–28 — the storm, and the one day that varied by region
    "considerable",
    "considerable",
    ("considerable", "high"),
    "high",
    "considerable",
    "considerable",
    "moderate",
    # Dec 29 – Jan 4 — settling again
    "moderate",
    "moderate",
    "moderate",
    "low",
    "low",
    "low",
    "moderate",
    # Jan 5–11 — a gap in what the provider published, then today
    "moderate",
    "moderate",
    None,
    None,
    "low",
    "low",
    "moderate",
)

_DAYS_PER_WEEK = 7


def _cell(index: int, entry: Any) -> SeasonCell:
    """
    Build one synthetic heatmap tile.

    Args:
        index: Offset in days from ``_GRID_START``.
        entry: A rating key, a ``(min, max)`` pair for a day that varied, or
            ``None`` for a day with no bulletin.

    Returns:
        The tile, with ``month_parity`` set so the template's month-boundary
        tint lands on the right day.

    """
    date = _GRID_START + datetime.timedelta(days=index)
    # December is the first dated month, so it takes parity 0 and January 1.
    parity = 0 if date.month == _GRID_START.month else 1

    if entry is None:
        return SeasonCell(
            date=date,
            min_rating_key="no_rating",
            max_rating_key="no_rating",
            subdivision="",
            has_bulletin=False,
            month_parity=parity,
        )

    minimum, maximum = entry if isinstance(entry, tuple) else (entry, entry)
    return SeasonCell(
        date=date,
        min_rating_key=minimum,
        max_rating_key=maximum,
        subdivision="",
        has_bulletin=True,
        is_today=date == _GRID_TODAY,
        month_parity=parity,
        source="SLF",
    )


def synthetic_season_grid() -> SeasonGrid:
    """
    Build the six-week heatmap shown in the "season calendar" help topic.

    Returns:
        A ``SeasonGrid`` of six week-columns with a month label on the first
        column of each calendar month, matching what ``build_season_grid``
        produces from real ``RegionDayRating`` rows.

    """
    cells = [_cell(index, entry) for index, entry in enumerate(_SCHEDULE)]
    columns: list[tuple[SeasonCell | None, ...]] = [
        tuple(cells[start : start + _DAYS_PER_WEEK])
        for start in range(0, len(cells), _DAYS_PER_WEEK)
    ]

    # One label per column, non-empty only where a calendar month opens.
    labels: list[str] = []
    seen: set[int] = set()
    for column in columns:
        label = ""
        for cell in column:
            if cell is not None and cell.date.month not in seen:
                seen.add(cell.date.month)
                label = cell.date.strftime("%b")
                break
        labels.append(label)

    return SeasonGrid(columns=columns, month_labels=labels)


def synthetic_season_calendar() -> dict[str, Any]:
    """
    Build the help topic's season calendar context (SNOW-1158).

    The six-week grid from :func:`synthetic_season_grid`, reshaped by the
    real ``build_season_months`` with the illustration's own today, so the
    picture draws December and January with today ringed and the rest of
    January "not yet" — exactly what the shared
    ``public/partials/_season_calendar.html`` draws on a resort page.

    Returns:
        ``season_months`` and ``season_summary`` for the partial.

    """
    grid = synthetic_season_grid()
    return {
        "season_months": build_season_months(grid, _GRID_TODAY, ring_date=_GRID_TODAY),
        "season_summary": summarise_season(grid),
    }


# Each entry feeds includes/_ugc_panel.html — the one shell behind the
# favourites, field-observation, routes and downloads panels. Rendering the
# same component four times with four contents is the point: the help page
# says these panels share a shape, and the illustrations show it.
#
# ``toggle_id`` is namespaced per illustration. The ids the real panels use
# (``#map-favourites-overlay-toggle`` and friends) are how
# static/js/map_panel_overlay_switch.js finds the switch it binds; a
# decoration must never answer to that name, and two illustrations on one
# page must not collide with each other either. (SNOW-904 dropped these with
# the switch; the two-capsule column restored both.)
_PANELS: dict[str, dict[str, Any]] = {
    "favourites": {
        "title": _("Places"),
        "icon_template": "includes/_icon_pin.html",
        "context_line": _("Places are private and not shared."),
        "section_label": _("Places"),
        "cta_label": _("Add a place"),
        "toggle_id": "help-illustration-toggle-favourites",
        "rows": (
            {"label": _("Cabane des Dix"), "meta": _("Val des Dix")},
            {"label": _("Col des Gentianes"), "meta": _("Martigny · Verbier")},
        ),
    },
    "observations": {
        "title": _("Observations"),
        "icon_template": "includes/_icon_observation.html",
        "context_line": _("Observations are shared with the community."),
        "section_label": _("Observations"),
        "cta_label": _("Add observation"),
        "toggle_id": "help-illustration-toggle-observations",
        "rows": (
            {"label": _("Whumpfing"), "meta": _("Arolla · 2 hours ago")},
            {"label": _("Shooting cracks"), "meta": _("Verbier · yesterday")},
        ),
    },
    "routes": {
        "title": _("Routes"),
        "icon_template": "includes/_icon_route.html",
        # SNOW-765: tracks the real panel's own wording, which SNOW-764
        # made conditional when it put a Share control on every row.
        "context_line": _("Routes are private unless you share one."),
        "section_label": _("Routes"),
        "cta_label": _("Add a route"),
        "toggle_id": "help-illustration-toggle-routes",
        "rows": (
            # Mirrors the real row's shape from routes/partials/_route.html
            # — four figures, both vertical words abbreviated, elapsed time
            # last (SNOW-830). A stale string here is not a stale mock: the
            # illustration renders the real partial, so /help/ would be
            # showing a reader a row that no longer exists.
            {
                "label": _("Rosablanche"),
                "meta": _("14.2km · 1,320m ↑ · 1,290m ↓ · 5h20m"),
            },
            {
                "label": _("Pigne d'Arolla"),
                "meta": _("11.8km · 1,540m ↑ · 1,510m ↓ · 6h05m"),
            },
        ),
    },
    "downloads": {
        # SNOW-749: both strings track the real sheet, which stopped saying
        # "Downloads on this device" and "Downloads and budget stay on this
        # device." when the AREAS started following the account. The
        # illustration renders the real partial, so a stale string here is
        # not a stale mock — it is /help/ showing a reader a panel that
        # does not exist. Identical msgids to _map_downloads_sheet.html's
        # own, so the catalogue carries one entry for each.
        "title": _("Downloads"),
        "icon_template": "includes/_icon_downloads.html",
        "context_line": _(
            "Your areas follow your account. The map data and the budget "
            "stay on this device."
        ),
        # SNOW-832: the real panel's headings name BASE MAPS now, not
        # kinds, and the kind moved down into the row's meta line beside
        # the size — which is also why neither row carries a `value` any
        # more. The illustration renders the real partials, so tracking
        # this is not tidiness: a reader would otherwise be shown a panel
        # laid out a way the product no longer is.
        "section_label": _("Winter map"),
        "cta_label": _("Download an area"),
        "toggle_id": "help-illustration-toggle-downloads",
        "rows": (
            {
                "label": _("Martigny · Verbier"),
                "meta": _("Region · 18.2 MB"),
            },
            {
                "label": _("Val d'Hérens"),
                "meta": _("Custom area · 9.4 MB"),
            },
        ),
    },
}


# ---------------------------------------------------------------------------
# Weather panel (SNOW-761)
#
# A hand-built ``WeatherDisplay``, not the output of
# ``build_weather_display`` against a real row: /help/ renders without
# touching the database, and the illustration is about the panel's layout
# rather than about the derivation, which is covered in
# ``tests/weather/services/test_weather_display.py``.
#
# ``weather`` is a plain dict here where a call site passes a model
# instance — the partial reads only ``weather_code`` off it, for a data
# attribute.
#
# The values describe a snowy day at altitude, because that is the case
# the topic's copy is about: the same forecast reads differently at the
# village and at the summit.
# ---------------------------------------------------------------------------

_WEATHER_PANEL: dict[str, Any] = {
    "location_label": "Mont Fort · 3328 m",
    "weather_display": {
        "weather": {"weather_code": 73},
        "bucket": "snow",
        "is_day": True,
        "time_of_day": "day",
        "sunrise_local": "07:48",
        "sunset_local": "17:12",
        "icon_bucket": "moderate_snow",
        "condition_label": "Snow",
        # Derived, not written out: only clear and partly_cloudy ship a
        # day/night pair, and a name not on disk raises under production's
        # manifest storage.
        "icon_filename": weather_icon_filename("moderate_snow", "day"),
        "temp_max": -4.0,
        "temp_min": -11.0,
        "snowfall_sum": 18.0,
        "freezing_level_height": 900.0,
    },
}


def _recording_save_line() -> dict[str, Any]:
    """Return Edit recording with one leg selected, for Help (SNOW-1743).

    The real includes/_recording_edit_panel.html, ``static``, as the map
    shows it with one descent selected: the selection bar's Lift · Combine
    · Hide and, under them, Save as line. Built per request with
    ``gettext`` so the legs' names and the day read in the reader's
    language. Its styles are all in output.css; nothing here is a link.

    Returns:
        The panel's ``static`` and ``sample`` context.

    """
    descent = gettext("Descent %(n)s")
    lift = gettext("Lift")
    rows = (
        {"kind": "lift", "label": lift, "figures": "529m ↑ · 1.5km", "start": "10:37"},
        {
            "kind": "descent",
            "label": descent % {"n": 5},
            "figures": "423m · 1.9km",
            "start": "10:52",
        },
        {"kind": "lift", "label": lift, "figures": "412m ↑ · 1.2km", "start": "11:10"},
        {
            "kind": "descent",
            "label": descent % {"n": 6},
            "figures": "503m · 2.5km",
            "start": "11:24",
            "selected": True,
        },
    )
    return {
        "static": True,
        "sample": {
            "name": "Verbier · "
            + formats.date_format(datetime.date(2026, 2, 18), "D j M"),
            "selected": 1,
            "rows": rows,
        },
    }


def help_illustrations() -> dict[str, Any]:
    """
    Build the illustration context for the /help/ page.

    Returns:
        A mapping consumed by ``public/help.html``: ``season_months`` and
        ``season_summary`` for the season calendar topic, ``panels`` keyed
        by topic for the four that share the UGC panel shell, and
        ``weather_panel`` for the weather topic. SNOW-1742: and
        ``your_season_row`` and ``your_season_key`` for the routes topic's
        Recordings and Your recordings section. SNOW-1743: and
        ``recording_save_line`` for the routes topic's Edit recording.

        The season scrubber is deliberately absent — its styles live in
        ``static/css/map.css``, which ``/help/`` does not load. See that
        topic's comment in ``public/help.html``.

    """
    context: dict[str, Any] = {
        "panels": _PANELS,
        "weather_panel": _WEATHER_PANEL,
        "recording_save_line": _recording_save_line(),
    }
    context.update(synthetic_season_calendar())
    context.update(_bulletin_illustrations())
    context.update(_your_season_illustrations())
    return context


# ---------------------------------------------------------------------------
# Your recordings (SNOW-1742)
#
# The routes topic's two pictures: the layers menu's Your recordings row,
# ticked, with its second line, under Observations; and the map's line key
# naming one day's recordings beside Planned and Other. Both are the real
# partials (public/partials/_map_layers_switch_row.html and
# _map_line_key.html), styled from output.css alone: the menu row's rules
# moved there from map.css for this, and the key's are utilities.
# ---------------------------------------------------------------------------

# A Sunday's two recordings, summed as the key sums them: 12.0 km and
# 10.8 km, 1,200 m and 1,122 m down.
_SEASON_DAY = datetime.date(2025, 12, 21)
_SEASON_KM = 22.8
_SEASON_DESCENT_M = 2322


def _your_season_illustrations() -> dict[str, Any]:
    """
    Build the routes topic's Your recordings pictures.

    Formatted at request time, in the reader's language, as the map
    formats them: the day as the date row writes it, the figures with the
    locale's separators.

    Returns:
        ``your_season_row``, the context of the Observations and Your
        recordings rows (``observations`` and ``season``), and
        ``your_season_key``, the line key's, with a ``help-illustration-``
        id so nothing answers to the live ``map-line-key``.

    """
    return {
        "your_season_row": {
            "observations": {
                "key": "community_reports",
                "label": _("Observations"),
                "icon": "observation",
                "checked": True,
            },
            "season": {
                "key": "your_season",
                "label": _("Your recordings"),
                "hint": _("GPX recordings for the selected day"),
                "icon": "route",
                "checked": True,
            },
        },
        "your_season_key": {
            "shown": True,
            "key_id": "help-illustration-map-line-key",
            "season_day": formats.date_format(_SEASON_DAY, "D j M"),
            "season_km": formats.number_format(_SEASON_KM, 1),
            "season_descent": formats.number_format(
                _SEASON_DESCENT_M, 0, force_grouping=True
            ),
        },
    }


# ---------------------------------------------------------------------------
# Bulletin-page illustrations (SNOW-744 follow-up)
#
# The two components a reader meets on a bulletin page, in the order the
# page stacks them: the day-risk panel and one problem card. Each is the
# REAL partial; only the context below is invented.
#
# Both are styled entirely from output.css — checked against the bulletin
# page, which loads that stylesheet and nothing else. That is what
# separates them from the season scrubber, whose rules live in map.css and
# which /help/ therefore cannot illustrate.
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class _ElevationBounds:
    """Minimal stand-in for ``apps.public.bulletin_panels.ElevationBounds``.

    The real dataclass cannot be imported here: ``views`` imports this
    module, so reaching back into it would close a cycle. Only the four
    fields the templates and the ``elevation_icon`` filter read are
    reproduced, and truthiness follows the real class — non-empty
    ``display`` means "there is a bound worth printing".
    """

    lower: str
    upper: str
    display: str
    bound_type: str

    def __bool__(self) -> bool:
        """Return True when there is a bound to render."""
        return bool(self.display)


def _day_window(period: str, level_key: str, number: str, pill: str) -> dict[str, Any]:
    """
    Build one row for the day-risk panel.

    Args:
        period: ``validTimePeriod`` value — ``all_day``, ``earlier``, ``later``.
        level_key: EAWS rating key, e.g. ``considerable``.
        number: The level's numeral, with any SLF subdivision suffix.
        pill: The time-window label shown in the row's pill.

    Returns:
        The row mapping ``includes/day_windows.html`` iterates.

    """
    return {
        "type": period,
        "level_key": level_key,
        "level_css": level_key.replace("_", "-"),
        "level_label": level_key.replace("_", " ").title(),
        "level_number": number,
        "caption": "",
        "pill_label": pill,
    }


def _bulletin_illustrations() -> dict[str, Any]:
    """
    Build the contexts for the two bulletin-page illustrations.

    Returns:
        ``day_windows`` for the day-risk topic, and ``card`` for the
        avalanche-problem topic.

    """
    return {
        "region_name": _("Martigny · Verbier"),
        "subregion_name": _("Valais"),
        "page_date": _GRID_TODAY,
        # A two-row day: considerable all day, rising later. That shape is
        # the one the copy has to explain, and a single-row day would not
        # show why the panel exists at all.
        "day_windows": [
            _day_window("all_day", "considerable", "3", str(_("All day"))),
            _day_window("later", "high", "4", str(_("Later"))),
        ],
        "card": {
            "category": "dry",
            "danger_level": 3,
            "danger_level_key": "considerable",
            "problem_type": "wind_slab",
            "time_period": "all_day",
            "panel_title": "",
            "title_time_suffix": str(_("all day")),
            "subdivision": "",
            "subdivision_label": "",
            # A contiguous lee-side set, as a south-westerly would build.
            # A scattered list would be a shape no real bulletin produces and
            # would not match the copy describing it.
            "aspects": ["N", "NE", "E", "SE"],
            "elevation": _ElevationBounds(
                lower="2200",
                upper="",
                display=str(_("above 2200m")),
                bound_type="LOWER",
            ),
            "comment_html": str(
                _(
                    "Fresh wind slabs have formed on lee slopes over the last two "
                    "days. They are most easily released at transitions from "
                    "shallow to deep snow, and can be triggered by one person."
                )
            ),
            "label": str(_("Wind slab")),
            "time_period_label": "",
            "hide_comment": False,
            "core_zone_text": str(_("North to south-east aspects, above 2200m")),
            "avalanche_type": None,
            "avalanche_size": 2,
            "frequency_label": None,
            "stability_label": None,
            "danger_patterns": [],
            "prose_mentions_spatial": False,
            "field_guidance": [],
        },
    }
