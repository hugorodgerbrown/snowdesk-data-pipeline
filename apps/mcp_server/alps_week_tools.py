"""
apps/mcp_server/alps_week_tools.py — the Alps' week MCP App's tools (SNOW-1795).

Two tools behind the ``ui://snowdesk/alps-week.html`` view, the weather
page in a Claude chat:

* ``show_alps_week`` — the model-facing tool. It returns exactly what
  ``get_alps_week`` does (the week and its text ``summary``), and carries
  ``_meta.ui.resourceUri``, so an Apps-capable host draws the view and any
  other client reads the same week as text. It wraps ``get_alps_week`` the
  way ``show_danger_map`` wraps ``get_regional_snapshot``.
* ``get_alps_week_dots`` — app-only (``visibility: ["app"]``): the map's
  dots for the run, ``map_layers.dots(cached_story(run))`` unchanged, with
  the camera's ``bounds``, the bands' ``scale`` and the map key's labels
  (``map_layers.BANDS``). Thousands of rows, so the model never reads them.
  Only the latest complete run is served, as the page's JSON endpoints do
  (``apps.weather_site.views._json_run``).

Both follow the weather page: refused unless the ``weather_page`` flag is
on for the account, or the account is staff (``ToolSpec.required_flag``).
Merged into ``PUBLIC_SERVER`` by ``apps.mcp_server.protocol``.
"""

from __future__ import annotations

import datetime as dt
import logging
from typing import Any

from apps.mcp_server.tools import ToolError, ToolSpec, _require_str
from apps.mcp_server.ui_resources import ALPS_WEEK_URI
from apps.mcp_server.weather_tools import get_alps_week
from apps.public.map_shared import WEATHER_PAGE_FLAG
from apps.weather_site.services import map_layers
from apps.weather_site.services.story import cached_story, latest_complete_run

logger = logging.getLogger(__name__)


def show_alps_week(*, today: dt.date | None = None) -> dict[str, Any]:
    """Return the weather page's week, for the Alps' week view.

    The same result as :func:`get_alps_week`, so a client without MCP Apps
    reads the same days as text; the view draws the map from
    :func:`get_alps_week_dots`.

    Args:
        today: The UTC day the page would open on; the current one when
            None. A settable-in-tests seam.

    Returns:
        ``run``, ``opening_day``, ``days``, ``weather_url`` and ``summary``.

    """
    return get_alps_week(today=today)


def _handle_show_alps_week(arguments: dict[str, Any]) -> dict[str, Any]:  # noqa: ARG001 — the tool takes no arguments
    """Adapt the ``show_alps_week`` JSON-RPC arguments to the tool function."""
    return show_alps_week()


def map_key() -> list[dict[str, str]]:
    """Return the map key's snow bands, lowest first, as the page labels them.

    Returns:
        ``[{"key": "snow-1", "label": "1–5"}, ...]`` from ``map_layers.BANDS``.

    """
    return [{"key": band.key, "label": band.label} for band in map_layers.BANDS]


def get_alps_week_dots(run: dt.date) -> dict[str, Any]:
    """Return the weather map's dots for a run, for the Alps' week view.

    Args:
        run: The run's day, as ``show_alps_week`` returned it.

    Returns:
        ``run``; ``points`` and ``days`` as ``map_layers.dots`` builds them
        (``days`` keyed by ISO date, rows ``[i, cm, band, rain]``); the
        camera's ``bounds``; the bands' ``scale``; and the map ``key``.

    Raises:
        ToolError: the run is not the latest complete one, or no run is.

    """
    latest = latest_complete_run()
    if latest is None or run != latest:
        raise ToolError(
            f"The {run.isoformat()} run is no longer the latest forecast. "
            "Ask for the Alps' week again."
        )
    story = cached_story(run)
    dots = map_layers.dots(story)
    return {
        "run": run.isoformat(),
        "points": dots["points"],
        "days": dots["days"],
        "bounds": map_layers.bounds(story),
        "scale": map_layers.band_scale(),
        "key": map_key(),
        "summary": f"Map dots for the {run.isoformat()} run.",
    }


def _handle_get_alps_week_dots(arguments: dict[str, Any]) -> dict[str, Any]:
    """Adapt the ``get_alps_week_dots`` JSON-RPC arguments to the tool function."""
    raw = _require_str(arguments, "run")
    try:
        run = dt.date.fromisoformat(raw)
    except ValueError as exc:
        raise ToolError("'run' must be an ISO date, YYYY-MM-DD.") from exc
    return get_alps_week_dots(run)


ALPS_WEEK_TOOLS: dict[str, ToolSpec] = {
    "show_alps_week": ToolSpec(
        name="show_alps_week",
        description=(
            "Show the weather across the Alps this week as Snowdesk's weather "
            "page draws it: a map of each day's new snow, the day's headline, "
            "the snow by day in the Northern, Inner and Southern Alps and the "
            "wind at 3,000 m. Use when the user wants to see the week's "
            "weather. Returns the same days as get_alps_week. Only for "
            "accounts the weather page is open to."
        ),
        input_schema={"type": "object", "properties": {}},
        handler=_handle_show_alps_week,
        meta={"ui": {"resourceUri": ALPS_WEEK_URI}},
        required_flag=WEATHER_PAGE_FLAG,
    ),
    "get_alps_week_dots": ToolSpec(
        name="get_alps_week_dots",
        description=(
            "Return the weather map's new-snow dots for a forecast run. "
            "Called by the Alps' week view, not the model."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "run": {
                    "type": "string",
                    "description": "The run, YYYY-MM-DD, as show_alps_week gave it.",
                },
            },
            "required": ["run"],
        },
        handler=_handle_get_alps_week_dots,
        meta={"ui": {"resourceUri": ALPS_WEEK_URI, "visibility": ["app"]}},
        required_flag=WEATHER_PAGE_FLAG,
    ),
}
