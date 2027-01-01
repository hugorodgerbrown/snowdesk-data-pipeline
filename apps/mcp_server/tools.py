"""
apps/mcp_server/tools.py — MCP tool registry and handlers.

Read-only tools, composed from services that already exist elsewhere in
the codebase (``apps.mcp_server.resolvers``, ``apps.public.views``,
``RegionDayRating.objects.for_region_range``, ``Bulletin.render_model``).
Every tool but ``get_bulletin_raw`` reads the render model, the
``RegionDayRating`` rows and the bulletin's own columns — never CAAML
(SNOW-1342). ``get_bulletin_raw`` reads the ingest service's stored CAAML
(``apps.ingest.public.source_caaml``, SNOW-1337), since a ``Bulletin``
keeps none:

* ``search_regions`` — fuzzy place-name search (``resolvers.search_places``).
* ``get_current_conditions`` — danger rating + forecaster prose for one
  region on one day.
* ``get_avalanche_problems`` — the structured avalanche-problem list
  (type, elevation, aspects, comment) for one region on one day.
* ``get_danger_history`` — per-day min/max ratings for one region over a
  date range, capped at 366 days ending no later than tomorrow.
* ``list_resorts_in_region`` — geocoded resorts within one region.
* ``get_bulletin_metadata`` — provenance (issued_at, source, source_url,
  language variants) for one region on one day.
* ``get_bulletin_raw`` — full CAAML v6 payload escape hatch for one
  region on one day.
* ``bulk_current_conditions`` — batched fan-out over
  ``get_current_conditions``, capped at 20 region_ids per call.
* ``find_regions_near`` — haversine reverse geolocation over
  ``MicroRegion.centre``; radius capped at 100 km per call.
* ``get_danger_trend`` — trailing-window danger series plus computed
  direction / change_point / current_streak layers.
* ``get_regional_snapshot`` — per-region peak-danger entries plus a
  scope-level summary for a whole country or major region, sourced from
  ``RegionDayRating`` (one indexed query, not an N-region fan-out).
* ``list_regions`` — every known micro-region, optionally filtered by
  country and/or provider (ANDed).
* ``region_info`` — per-region reference-data metadata: EAWS parents,
  provider, resorts, computed bbox, coverage window, static issue
  schedule.
* ``list_locations_in_region`` — the named public locations (villages,
  mid-stations, peaks) within one region, with the ``short_id`` each
  weather page and ``get_location_weather`` are keyed on (SNOW-799).
* ``show_danger_map`` — ``get_regional_snapshot`` with a bulletin URL per
  region and the Snowdesk map URL for the day, opening the MCP Apps
  danger-map view in a host that supports it.
* ``get_danger_map_geometry`` — region boundaries for that view; app-only
  (``visibility: ["app"]``), so the model never pays for the coordinates.
* ``get_location_weather`` — one location's daily weather row for one day:
  the weather page as data. The one location-scoped tool, and the reason
  ``list_locations_in_region`` exists: an LLM client cannot guess an
  eleven-character opaque id.

``list_regions`` and ``region_info`` deliberately emit UPPER CASE response
constants (``kind: "MICRO"``, provider values ``"SLF"``/``"ALBINA"``/
``"METEOFRANCE"`` — the ``Bulletin.Source`` enum *names*, never the raw
lowercase literals the other thirteen tools use) with case-insensitive input
normalisation — an approved SNOW-404 deviation from the rest of this
registry, not an oversight.

Each tool is implemented as a plain, typed Python function (the signature
a caller reasons about) plus a thin ``_handle_*`` adapter that unpacks the
JSON-RPC ``arguments`` dict and calls it — the adapter is what
``apps.mcp_server.protocol`` invokes via the ``TOOLS`` registry. Keeping the
two separate means the business-logic functions stay directly unit
testable (e.g. passing an explicit ``today`` to make the window cap
deterministic) without needing to fake a JSON-RPC arguments dict in every
test.
"""

from __future__ import annotations

import datetime as dt
import html
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.db.models import Max, Min
from django.db.models.functions import Upper
from django.urls import reverse
from django.utils import timezone

from apps.bulletins.models import Bulletin, RegionDayRating
from apps.bulletins.services.day_rating import trailing_streak
from apps.bulletins.services.selection import (
    select_bulletin_for_date,
    select_bulletins_for_regions,
)
from apps.ingest.public import caaml_envelope, source_caaml
from apps.locations.models import Location
from apps.mcp_server import resolvers
from apps.mcp_server.ui_resources import DANGER_MAP_URI
from apps.public.bulletin_panels import COUNTRY_NAMES
from apps.regions.models import MicroRegion, Resort
from apps.weather.models import Weather

# Rank order for "at or above" comparisons in get_danger_history. Mirrors
# apps/map/api.py's private _RATING_TO_INT, minus NO_RATING — duplicated
# rather than imported since that constant is a module-private
# implementation detail of a different app's choropleth encoding, not a
# shared public API. NO_RATING is deliberately excluded here (rather than
# ranked 0, as it is in _RATING_TO_INT): "at or above no_rating" is a null
# constraint that would match every day and helps no LLM caller, so
# min_rating="no_rating" is rejected as an invalid value instead of
# silently accepted (see the "min_rating" schema description below, which
# only ever advertised the five real ratings).
_RATING_RANK: dict[str, int] = {
    RegionDayRating.Rating.LOW: 1,
    RegionDayRating.Rating.MODERATE: 2,
    RegionDayRating.Rating.CONSIDERABLE: 3,
    RegionDayRating.Rating.HIGH: 4,
    RegionDayRating.Rating.VERY_HIGH: 5,
}

# The subset of Bulletin.render_model["prose"] the plan calls out as
# useful to an LLM client — excludes weather_review, tendency, and
# tendency_lead, which are template-specific rather than general-purpose
# prose.
_PROSE_FIELDS = ("snowpack_structure", "weather_forecast", "avalanche_activity")

# SNOW-1793: a block-level tag (opening or closing) or a <br> marks a break
# between two runs of prose. ``plain_text`` strips it to nothing, gluing
# "Snowpack</p><p>Weather" into "SnowpackWeather"; the MCP turns it into a
# space first.
_BLOCK_TAG = re.compile(
    r"<\s*/?\s*(?:p|br|div|h[1-6]|ul|ol|li|tr|td|th|table|section|blockquote)\b[^>]*>",
    re.IGNORECASE,
)
# A tag starts with a letter, "/" or "!" straight after "<", so "slopes
# <30°" is prose and survives; a comment goes whole.
_ANY_TAG = re.compile(r"<!--.*?-->|<[/!]?[A-Za-z][^>]*>", re.DOTALL)

# The gusts the get_location_weather summary mentions (SNOW-1793): at least
# this strong, and at least this much above the sustained wind.
_GUST_FLOOR_KMH = 40.0
_GUST_MARGIN_KMH = 20.0


class ToolError(Exception):
    """Raised by a tool's business logic for a domain-level failure.

    Caught by ``apps.mcp_server.protocol._handle_tools_call`` and turned into an
    MCP ``CallToolResult`` with ``isError: true`` — an unknown region_id
    or a malformed date is a normal, successfully-routed ``tools/call``
    that the tool itself couldn't satisfy, not a JSON-RPC protocol error.
    """


@dataclass(frozen=True)
class ToolSpec:
    """One entry in the MCP tool registry, as advertised by ``tools/list``."""

    name: str
    description: str
    input_schema: dict[str, Any]
    #: Called as ``handler(arguments)``, or ``handler(arguments, actor)``
    #: for a tool that ``writes`` or ``reads_actor`` — hence the loose
    #: signature.
    handler: Callable[..., dict[str, Any]]
    #: Tool ``_meta`` — for an MCP Apps tool, ``{"ui": {"resourceUri": ...}}``.
    meta: dict[str, Any] | None = None
    #: True for a tool that changes the environment (the ops waffle
    #: setters, the trip writes). It is called with the signed-in user as
    #: ``actor`` and advertised with MCP annotations that tell the client
    #: it writes.
    writes: bool = False
    #: True for a tool that reads the signed-in user's own data (their
    #: routes, their trips) and writes nothing. It is called with the
    #: ``actor`` too, and refused without one (SNOW-1512).
    reads_actor: bool = False
    #: For a tool that ``writes``: whether repeating the same call leaves
    #: the environment as one call did, advertised as MCP's
    #: ``idempotentHint``. False for a write that adds a row each time
    #: (``create_trip``), so a client does not retry it freely.
    idempotent: bool = True
    #: The OAuth scope the connection must hold beyond ``mcp``, or None.
    #: A call on a token without it is refused before the handler runs,
    #: so a read-only connection stays possible (SNOW-1512).
    required_scope: str | None = None
    #: The waffle flag the connected account must have on, or None
    #: (SNOW-1794). A call without it is refused before the handler runs,
    #: so a tool over a flag-gated page follows the page.
    required_flag: str | None = None


# ---------------------------------------------------------------------------
# Argument-parsing helpers shared by the _handle_* adapters
# ---------------------------------------------------------------------------


def _require_str(arguments: dict[str, Any], key: str) -> str:
    """Return ``arguments[key]`` as a non-blank string, or raise ToolError.

    Args:
        arguments: The raw JSON-RPC ``arguments`` dict.
        key: The required argument name.

    Returns:
        The argument value.

    """
    value = arguments.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ToolError(f"'{key}' is required and must be a non-empty string.")
    return value


def _parse_iso_date(value: str, key: str) -> dt.date:
    """Parse an ISO ``YYYY-MM-DD`` string, or raise ToolError.

    Args:
        value: The raw string to parse.
        key: The argument name, for the error message.

    Returns:
        The parsed date.

    """
    try:
        return dt.date.fromisoformat(value)
    except ValueError as exc:
        raise ToolError(f"'{key}' is not a valid YYYY-MM-DD date: {value!r}.") from exc


def _required_iso_date(arguments: dict[str, Any], key: str) -> dt.date:
    """Return ``arguments[key]`` parsed as a required ISO date.

    Args:
        arguments: The raw JSON-RPC ``arguments`` dict.
        key: The required argument name.

    Returns:
        The parsed date.

    """
    value = arguments.get(key)
    if not isinstance(value, str):
        raise ToolError(f"'{key}' is required and must be a YYYY-MM-DD string.")
    return _parse_iso_date(value, key)


def _optional_iso_date(arguments: dict[str, Any], key: str) -> dt.date | None:
    """Return ``arguments[key]`` parsed as an optional ISO date.

    Args:
        arguments: The raw JSON-RPC ``arguments`` dict.
        key: The optional argument name.

    Returns:
        The parsed date, or ``None`` when the argument is absent.

    """
    value = arguments.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ToolError(f"'{key}' must be a YYYY-MM-DD string when supplied.")
    return _parse_iso_date(value, key)


# ---------------------------------------------------------------------------
# search_regions
# ---------------------------------------------------------------------------


def search_regions(query: str) -> dict[str, Any]:
    """Fuzzy-search resorts and regions by a free-text place name.

    Args:
        query: A place name, possibly misspelled, accent-stripped, or
            differently punctuated — or an exact ``region_id``.

    Returns:
        ``{query, results, count, summary}`` — ``results`` is
        ``resolvers.search_places``'s candidate list, best match first.

    """
    results = resolvers.search_places(query)
    return {
        "query": query,
        "results": results,
        "count": len(results),
        "summary": _search_regions_summary(query, results),
    }


def _search_regions_summary(query: str, results: list[dict[str, Any]]) -> str:
    """Return a one-line, LLM-quotable summary of a search_regions result."""
    if not results:
        return f"No regions or resorts matched {query!r}."
    names = ", ".join(f"{r['name']} ({r['region_id']})" for r in results[:5])
    return f"{len(results)} match(es) for {query!r}: {names}."


def _handle_search_regions(arguments: dict[str, Any]) -> dict[str, Any]:
    """Adapt the ``search_regions`` JSON-RPC arguments to the tool function."""
    query = _require_str(arguments, "query")
    return search_regions(query)


def _prose_text(value: str | None) -> str | None:
    """Return a provider's HTML prose as plain text an assistant can show as is.

    Block tags become spaces, every other tag goes, entities (``&nbsp;``,
    ``&amp;``) are decoded and whitespace collapses to single spaces
    (SNOW-1793). MCP-only: the website's ``plain_text`` keeps its own
    behaviour.

    Args:
        value: The HTML string, or ``None``.

    Returns:
        The plain text, or ``None`` when nothing readable is left.

    """
    if not value:
        return None
    text = _ANY_TAG.sub("", _BLOCK_TAG.sub(" ", value))
    text = html.unescape(text).replace("\xa0", " ")
    return " ".join(text.split()) or None


def _prose_for_mcp(prose_full: dict[str, Any]) -> dict[str, Any]:
    """Return the render model's prose fields the MCP answers, as plain text.

    Args:
        prose_full: ``render_model["prose"]``.

    Returns:
        ``snowpack_structure`` and ``weather_forecast`` as plain text or
        ``None``; ``avalanche_activity`` as ``{highlights, comment}`` with
        each part cleaned the same way (a part with no text is ``None``).

    """
    prose: dict[str, Any] = {
        key: _prose_text(prose_full.get(key))
        for key in _PROSE_FIELDS
        if key != "avalanche_activity"
    }
    activity = prose_full.get("avalanche_activity")
    if isinstance(activity, dict):
        prose["avalanche_activity"] = {
            part: _prose_text(activity.get(part)) for part in ("highlights", "comment")
        }
    else:
        prose["avalanche_activity"] = (
            _prose_text(activity) if isinstance(activity, str) else None
        )
    return prose


# ---------------------------------------------------------------------------
# get_current_conditions
# ---------------------------------------------------------------------------


def get_current_conditions(
    region_id: str,
    date: dt.date | None = None,
    *,
    today: dt.date | None = None,
) -> dict[str, Any]:
    """Return the danger rating and forecaster prose for a region on a day.

    Args:
        region_id: Exact region identifier, e.g. ``"CH-4115"``.
        date: The day to look up. Defaults to ``today`` (or, if that is
            also unset, the real current date) when omitted.
        today: Overrides "today" for the default-date fallback — a
            settable-in-tests seam; production callers never pass this.

    Returns:
        A dict describing the day. When no bulletin covers ``date`` this
        is a structured "no data" result (``has_bulletin: False``), not
        an error — a quiet day with no forecast is a legitimate outcome.

    Raises:
        ToolError: ``region_id`` does not match any known region.

    """
    region = resolvers.resolve_region(region_id)
    if region is None:
        raise ToolError(f"Unknown region_id: {region_id!r}.")

    target_date = date or today or timezone.localdate()
    bulletin = select_bulletin_for_date(region, target_date)
    max_rating: str | None = None
    if bulletin is not None:
        max_rating = (
            RegionDayRating.objects.filter(region=region, date=target_date)
            .values_list("max_rating", flat=True)
            .first()
        )
    return _conditions_result(region, target_date, bulletin, max_rating)


def _conditions_result(
    region: MicroRegion,
    target_date: dt.date,
    bulletin: Bulletin | None,
    max_rating: str | None,
) -> dict[str, Any]:
    """Build one region's ``get_current_conditions`` result.

    Shared by the single and the bulk tool so the two answer alike.
    ``danger_level`` is the day's ``RegionDayRating.max_rating`` — the peak
    ``get_danger_history`` reports for the same day, so the two tools never
    disagree on a split AM/PM day — falling back to the render model's
    headline ``danger.key`` only when the day has no rating row yet.
    ``danger_ratings`` lists the render model's ``danger.ratings`` keys.

    Args:
        region: The region asked about.
        target_date: The day asked about.
        bulletin: The day's default bulletin, or ``None``.
        max_rating: The day's ``RegionDayRating.max_rating``, or ``None``.

    Returns:
        The tool's result dict.

    """
    if bulletin is None:
        return {
            "region_id": region.region_id,
            "region_name": region.name,
            "date": target_date.isoformat(),
            "has_bulletin": False,
            "summary": (
                f"No bulletin is available for {region.name} "
                f"({region.region_id}) on {target_date.isoformat()}."
            ),
        }

    render_model: dict[str, Any] = bulletin.render_model or {}
    danger = render_model.get("danger") or {}
    prose_full = render_model.get("prose") or {}
    prose = _prose_for_mcp(prose_full)
    danger_level = max_rating or danger.get("key")
    return {
        "region_id": region.region_id,
        "region_name": region.name,
        "date": target_date.isoformat(),
        "has_bulletin": True,
        "danger_level": danger_level,
        "danger_ratings": [
            r["key"] for r in danger.get("ratings") or [] if r.get("key")
        ],
        "prose": prose,
        "summary": _current_conditions_summary(
            region, target_date, danger_level, prose
        ),
    }


def _current_conditions_summary(
    region: Any,
    target_date: dt.date,
    danger_level: str | None,
    prose: dict[str, Any],
) -> str:
    """Return a one-line-plus-prose, LLM-quotable conditions summary."""
    level = (danger_level or "no_rating").replace("_", " ")
    parts = [
        f"{region.name} ({region.region_id}) on {target_date.isoformat()}: "
        f"danger level {level}."
    ]
    if prose.get("snowpack_structure"):
        parts.append(prose["snowpack_structure"])
    if prose.get("weather_forecast"):
        parts.append(prose["weather_forecast"])
    return " ".join(parts)


def _handle_get_current_conditions(arguments: dict[str, Any]) -> dict[str, Any]:
    """Adapt the ``get_current_conditions`` JSON-RPC arguments to the tool function."""
    region_id = _require_str(arguments, "region_id")
    parsed_date = _optional_iso_date(arguments, "date")
    return get_current_conditions(region_id, parsed_date)


# ---------------------------------------------------------------------------
# get_avalanche_problems
# ---------------------------------------------------------------------------


def get_avalanche_problems(
    region_id: str,
    date: dt.date | None = None,
    *,
    today: dt.date | None = None,
) -> dict[str, Any]:
    """Return the structured avalanche-problem list for a region on a day.

    The decision-support layer behind the scalar danger level returned by
    ``get_current_conditions`` — each problem carries its own type,
    elevation band, aspects, and forecaster comment.

    Args:
        region_id: Exact region identifier, e.g. ``"CH-4115"``.
        date: The day to look up. Defaults to ``today`` (or, if that is
            also unset, the real current date) when omitted.
        today: Overrides "today" for the default-date fallback — a
            settable-in-tests seam; production callers never pass this.

    Returns:
        A dict describing the day's problems. When no bulletin covers
        ``date`` this is a structured "no data" result (``has_bulletin:
        False``), not an error — a quiet day with no forecast is a
        legitimate outcome. A bulletin with no distinct problems (no
        problems in its render model's traits) is also a legitimate,
        non-error outcome, distinguished from the no-bulletin case by
        ``has_bulletin: True`` and a different summary wording.

    Raises:
        ToolError: ``region_id`` does not match any known region.

    """
    region = resolvers.resolve_region(region_id)
    if region is None:
        raise ToolError(f"Unknown region_id: {region_id!r}.")

    target_date = date or today or timezone.localdate()
    bulletin = select_bulletin_for_date(region, target_date)
    if bulletin is None:
        return {
            "region_id": region.region_id,
            "region_name": region.name,
            "date": target_date.isoformat(),
            "has_bulletin": False,
            "problems": [],
            "count": 0,
            "summary": (
                f"No bulletin is available for {region.name} "
                f"({region.region_id}) on {target_date.isoformat()}."
            ),
        }

    problems = _problems_from_render_model(bulletin.render_model or {})
    return {
        "region_id": region.region_id,
        "region_name": region.name,
        "date": target_date.isoformat(),
        "has_bulletin": True,
        "problems": problems,
        "count": len(problems),
        "summary": _avalanche_problems_summary(region, target_date, problems),
    }


def _problems_from_render_model(render_model: dict[str, Any]) -> list[dict[str, Any]]:
    """Return every problem in a render model's traits, serialised for the tool.

    Read from ``render_model.traits[].problems[]`` in trait order — the
    provider's editorial order — rather than the CAAML ``avalancheProblems``
    (SNOW-1342). A stale or failed model (the version-0 sentinel) carries
    no traits, so it answers no problems.

    Args:
        render_model: A bulletin's stored render model.

    Returns:
        One :func:`_serialise_problem` dict per problem.

    """
    problems: list[dict[str, Any]] = []
    for trait in render_model.get("traits") or []:
        for problem in trait.get("problems") or []:
            problems.append(_serialise_problem(problem, trait))
    return problems


def _caaml_bound(elevation: dict[str, Any], side: str) -> str | None:
    """Return one CAAML-shaped elevation bound from a projected elevation.

    The render model keeps the numeric bound and records which side carried
    the ``"treeline"`` token (``treeline_side``); this puts the token back,
    so the tool answers the strings CAAML published (``"2200"``,
    ``"treeline"``).

    Args:
        elevation: A render-model elevation ``{lower, upper, treeline,
            treeline_side}``.
        side: ``"lower"`` or ``"upper"``.

    Returns:
        The bound as a string, or ``None`` when that side is open.

    """
    if elevation.get("treeline_side") == side:
        return "treeline"
    value = elevation.get(side)
    return str(value) if value is not None else None


def _serialise_problem(
    problem: dict[str, Any], trait: dict[str, Any]
) -> dict[str, Any]:
    """Serialise one render-model problem to a JSON-friendly dict.

    Curated to the subset of fields useful to an LLM caller —
    ``problem_type``, ``danger_rating_value``, ``valid_time_period``,
    ``elevation``, ``aspects``, ``comment``, ``avalanche_size``.
    Provider-specific fields (``subdivision``, ``avalanche_type``,
    ``snowpack_stability``, ``frequency``) are deliberately omitted.
    ``valid_time_period`` is the trait's, the window the provider grouped
    the problem under; ``comment`` is the problem's ``comment_html`` as
    plain text.

    Args:
        problem: One entry of a trait's ``problems`` list.
        trait: The trait it belongs to.

    Returns:
        A dict with the curated field subset. ``elevation`` is ``None``
        when the problem has no elevation constraint, otherwise a
        ``{lower_bound, upper_bound}`` dict (either bound may be
        ``None``). ``aspects`` is always a list.

    """
    elevation: dict[str, str | None] | None = None
    rm_elevation: dict[str, Any] | None = problem.get("elevation")
    if rm_elevation:
        lower = _caaml_bound(rm_elevation, "lower")
        upper = _caaml_bound(rm_elevation, "upper")
        if lower is not None or upper is not None:
            elevation = {"lower_bound": lower, "upper_bound": upper}
    return {
        "problem_type": problem.get("problem_type") or None,
        "danger_rating_value": problem.get("danger_rating_value") or None,
        "valid_time_period": trait.get("time_period")
        or problem.get("time_period")
        or None,
        "elevation": elevation,
        "aspects": list(problem.get("aspects") or []),
        "comment": _prose_text(problem.get("comment_html")),
        "avalanche_size": problem.get("avalanche_size"),
    }


def _avalanche_problems_summary(
    region: Any,
    target_date: dt.date,
    problems: list[dict[str, Any]],
) -> str:
    """Return a one-line, LLM-quotable summary of a get_avalanche_problems result."""
    header = f"{region.name} ({region.region_id}) on {target_date.isoformat()}"
    if not problems:
        return f"{header}: 0 avalanche problems reported."
    noun = "avalanche problem" if len(problems) == 1 else "avalanche problems"
    # problem_type is None when the issuing service published a problem with
    # no CAAML problemType (SNOW-900) — describe it rather than printing None.
    described = ", ".join(
        f"{p['problem_type'] or 'unspecified'} ({p['danger_rating_value']})"
        if p["danger_rating_value"]
        else (p["problem_type"] or "unspecified")
        for p in problems
    )
    return f"{header}: {len(problems)} {noun} — {described}."


def _handle_get_avalanche_problems(arguments: dict[str, Any]) -> dict[str, Any]:
    """Adapt the ``get_avalanche_problems`` JSON-RPC arguments to the tool function."""
    region_id = _require_str(arguments, "region_id")
    parsed_date = _optional_iso_date(arguments, "date")
    return get_avalanche_problems(region_id, parsed_date)


# ---------------------------------------------------------------------------
# get_danger_history
# ---------------------------------------------------------------------------

# The cost cap on one get_danger_history call (SNOW-1431): a leap year's
# worth of days, so any twelve-month question fits in one call. It replaced
# a clamp to the 1 November – 31 May season, which refused October and
# summer bulletins and split every range that crossed 1 November.
_DANGER_HISTORY_MAX_DAYS = 366


def get_danger_history(
    region_id: str,
    from_date: dt.date,
    to_date: dt.date,
    min_rating: str | None = None,
    *,
    today: dt.date | None = None,
) -> dict[str, Any]:
    """Return per-day min/max danger ratings for a region over a date range.

    Cost-capped to a single region and at most
    :data:`_DANGER_HISTORY_MAX_DAYS` days (SNOW-1431): the window ends at
    the earlier of ``to_date`` and tomorrow (the latest day a bulletin can
    target) and reaches back no further than 366 days from there. A longer
    range is clamped from its start. There is no fixed season: a range that
    crosses 1 November or runs through the summer is answered as asked
    (docs/decisions/date-windows-follow-the-data.md).

    Args:
        region_id: Exact region identifier, e.g. ``"CH-4115"``.
        from_date: Requested range start (inclusive), before clamping.
        to_date: Requested range end (inclusive), before clamping.
        min_rating: Optional ``RegionDayRating.Rating`` value; when set,
            the response also counts days whose peak (``max_rating``)
            rating is at or above this threshold.
        today: Overrides "today" for the window cap — a
            settable-in-tests seam; production callers never pass this.

    Returns:
        A dict with the requested and effective date windows, the cap's
        bounds (``window_start`` / ``window_end``), whether clamping
        occurred, the per-day ratings, and (when ``min_rating`` is set) the
        qualifying-day count. A range that falls entirely outside the
        window returns ``days: []`` with ``clamped: True`` rather than an
        error.

    Raises:
        ToolError: ``region_id`` is unknown, or ``min_rating`` is not a
            recognised rating value.

    """
    region = resolvers.resolve_region(region_id)
    if region is None:
        raise ToolError(f"Unknown region_id: {region_id!r}.")
    if min_rating is not None and min_rating not in _RATING_RANK:
        raise ToolError(f"Invalid 'min_rating': {min_rating!r}.")

    resolved_today = today or timezone.localdate()
    window_end = min(to_date, resolved_today + dt.timedelta(days=1))
    window_start = window_end - dt.timedelta(days=_DANGER_HISTORY_MAX_DAYS - 1)
    effective_from = max(from_date, window_start)
    effective_to = window_end
    clamped = effective_from != from_date or effective_to != to_date

    days: list[dict[str, Any]] = []
    if effective_from <= effective_to:
        rows = RegionDayRating.objects.for_region_range(
            region, effective_from, effective_to
        ).order_by("date")
        days = [
            {
                "date": row.date.isoformat(),
                "min_rating": row.min_rating,
                "max_rating": row.max_rating,
            }
            for row in rows
        ]

    count_at_or_above_min_rating: int | None = None
    if min_rating is not None:
        threshold = _RATING_RANK[min_rating]
        count_at_or_above_min_rating = sum(
            1 for d in days if _RATING_RANK.get(d["max_rating"], -1) >= threshold
        )

    return {
        "region_id": region.region_id,
        "region_name": region.name,
        "requested_from": from_date.isoformat(),
        "requested_to": to_date.isoformat(),
        "effective_from": effective_from.isoformat(),
        "effective_to": effective_to.isoformat(),
        "window_start": window_start.isoformat(),
        "window_end": window_end.isoformat(),
        "clamped": clamped,
        "days": days,
        "count": len(days),
        "count_at_or_above_min_rating": count_at_or_above_min_rating,
        "summary": _danger_history_summary(
            region,
            effective_from,
            effective_to,
            clamped,
            days,
            min_rating,
            count_at_or_above_min_rating,
        ),
    }


def _danger_history_summary(
    region: Any,
    effective_from: dt.date,
    effective_to: dt.date,
    clamped: bool,
    days: list[dict[str, Any]],
    min_rating: str | None,
    count_at_or_above_min_rating: int | None,
) -> str:
    """Return a one-line, LLM-quotable summary of a get_danger_history result."""
    if not days:
        return (
            f"No RegionDayRating data for {region.name} ({region.region_id}) "
            "in the requested range."
        )
    parts = [
        f"{region.name} ({region.region_id}): {len(days)} day(s) rated from "
        f"{effective_from} to {effective_to}."
    ]
    if clamped:
        parts.append(
            f"Range clamped to at most {_DANGER_HISTORY_MAX_DAYS} days, "
            "ending no later than tomorrow."
        )
    if min_rating is not None:
        parts.append(
            f"{count_at_or_above_min_rating} day(s) at or above '{min_rating}'."
        )
    return " ".join(parts)


def _handle_get_danger_history(arguments: dict[str, Any]) -> dict[str, Any]:
    """Adapt the ``get_danger_history`` JSON-RPC arguments to the tool function."""
    region_id = _require_str(arguments, "region_id")
    from_date = _required_iso_date(arguments, "from_date")
    to_date = _required_iso_date(arguments, "to_date")
    min_rating = arguments.get("min_rating")
    if min_rating is not None and not isinstance(min_rating, str):
        raise ToolError("'min_rating' must be a string when supplied.")
    return get_danger_history(region_id, from_date, to_date, min_rating)


# ---------------------------------------------------------------------------
# list_resorts_in_region
# ---------------------------------------------------------------------------


def list_resorts_in_region(region_id: str) -> dict[str, Any]:
    """List the geocoded resorts within a single micro-region.

    Args:
        region_id: Exact region identifier, e.g. ``"CH-4115"``.

    Returns:
        A dict with the resort list (name, coordinates, canton), its
        count, and a plain-text summary.

    Raises:
        ToolError: ``region_id`` does not match any known region.

    """
    region = resolvers.resolve_region(region_id)
    if region is None:
        raise ToolError(f"Unknown region_id: {region_id!r}.")

    resorts = (
        # SNOW-544: kind=RESORT only — this tool answers "which resorts",
        # so touring terrain would be a wrong answer, not a fuller one.
        Resort.objects.resorts()
        .geocoded()
        .filter(region=region)
        .select_related("region", "location")
    )
    # SNOW-1144: the coordinate is the resort's pin, through the one
    # accessor (transitional fallback to the mirrored columns until
    # SNOW-1147).
    resort_list = [
        {
            "name": resort.name,
            "latitude": pin[0],
            "longitude": pin[1],
            "canton": resort.canton,
        }
        for resort in resorts
        if (pin := resort.pin_coordinates) is not None
    ]
    return {
        "region_id": region.region_id,
        "region_name": region.name,
        "resorts": resort_list,
        "count": len(resort_list),
        "summary": _list_resorts_summary(region, resort_list),
    }


def _list_resorts_summary(region: Any, resort_list: list[dict[str, Any]]) -> str:
    """Return a one-line, LLM-quotable summary of a list_resorts_in_region result."""
    if not resort_list:
        return f"No geocoded resorts found in {region.name} ({region.region_id})."
    names = ", ".join(r["name"] for r in resort_list[:10])
    return (
        f"{len(resort_list)} resort(s) in {region.name} ({region.region_id}): {names}."
    )


def _handle_list_resorts_in_region(arguments: dict[str, Any]) -> dict[str, Any]:
    """Adapt the ``list_resorts_in_region`` JSON-RPC arguments to the tool function."""
    region_id = _require_str(arguments, "region_id")
    return list_resorts_in_region(region_id)


# ---------------------------------------------------------------------------
# get_bulletin_metadata
# ---------------------------------------------------------------------------


# Canonical human-facing pages per provider, used when the bulletin row has
# no direct ``pdf_url`` recorded. An LLM caller quoting attribution wants a
# page a human can click through to, not a raw JSON endpoint.
_SOURCE_HOME_URL: dict[str, str] = {
    Bulletin.Source.SLF: "https://www.slf.ch/en/avalanche-bulletin-and-snow-situation/",
    Bulletin.Source.ALBINA: "https://avalanche.report/",
    Bulletin.Source.METEOFRANCE: (
        "https://meteofrance.com/meteo-montagne/risque-avalanche"
    ),
}


def _bulletin_source(bulletin: Bulletin) -> str | None:
    """Return the provider a bulletin was ingested from, or ``None``.

    Read from the row's own ``source`` column (SNOW-1342), so it answers
    even when the render model failed to build. ``None`` only for a row
    whose provider was never detected (blank ``source``) — reported as
    ``source_provider: null`` rather than a guess.
    """
    return bulletin.source or None


def get_bulletin_metadata(
    region_id: str,
    date: dt.date | None = None,
    *,
    today: dt.date | None = None,
) -> dict[str, Any]:
    """Return provenance metadata for a bulletin covering one region/day.

    Answers "when was this bulletin issued?", "when is the next update
    expected?", and "where's the canonical source I can cite?" — the
    fields a downstream LLM needs to avoid hallucinating attribution.

    Args:
        region_id: Exact region identifier, e.g. ``"CH-4115"``.
        date: The day to look up. Defaults to today.
        today: Overrides "today" for the default-date fallback — a
            settable-in-tests seam; production callers never pass this.

    Returns:
        A dict with ``region_id``, ``date``, ``has_bulletin`` and, when a
        bulletin is available, ``issued_at``, ``valid_from``, ``valid_to``,
        ``next_update_expected``, ``source_provider``, ``source_url``,
        ``language`` and ``language_variants_available``. A day with no
        covering bulletin is a structured empty result, not an error.

    Raises:
        ToolError: ``region_id`` does not match any known region.

    """
    region = resolvers.resolve_region(region_id)
    if region is None:
        raise ToolError(f"Unknown region_id: {region_id!r}.")

    target_date = date or today or timezone.localdate()
    bulletin = select_bulletin_for_date(region, target_date)
    if bulletin is None:
        return {
            "region_id": region.region_id,
            "region_name": region.name,
            "date": target_date.isoformat(),
            "has_bulletin": False,
            "summary": (
                f"No bulletin is available for {region.name} "
                f"({region.region_id}) on {target_date.isoformat()}."
            ),
        }

    source = _bulletin_source(bulletin)
    # bulletin_id is unique, so filtering by it can only ever return this
    # same row — language variants aren't stored side-by-side. Report the
    # single language the row was fetched in; other-language variants live
    # on the provider, not in the Snowdesk DB.
    language_variants = [bulletin.lang] if bulletin.lang else []
    source_url = bulletin.pdf_url or (_SOURCE_HOME_URL.get(source) if source else "")
    return {
        "region_id": region.region_id,
        "region_name": region.name,
        "date": target_date.isoformat(),
        "has_bulletin": True,
        "bulletin_id": bulletin.bulletin_id,
        "issued_at": bulletin.issued_at.isoformat(),
        "valid_from": bulletin.valid_from.isoformat(),
        "valid_to": bulletin.valid_to.isoformat(),
        "next_update_expected": (
            bulletin.next_update.isoformat() if bulletin.next_update else None
        ),
        "source_provider": source,
        "source_url": source_url,
        "language": bulletin.lang or None,
        "language_variants_available": language_variants,
        "summary": _bulletin_metadata_summary(region, target_date, bulletin, source),
    }


def _bulletin_metadata_summary(
    region: Any,
    target_date: dt.date,
    bulletin: Bulletin,
    source: str | None,
) -> str:
    """Return a one-line, LLM-quotable summary of a metadata result."""
    provider = source or "unknown provider"
    parts = [
        f"{region.name} ({region.region_id}) bulletin for {target_date.isoformat()}: "
        f"issued {bulletin.issued_at.isoformat()} by {provider}."
    ]
    if bulletin.next_update:
        parts.append(f"Next update expected {bulletin.next_update.isoformat()}.")
    return " ".join(parts)


def _handle_get_bulletin_metadata(arguments: dict[str, Any]) -> dict[str, Any]:
    """Adapt the ``get_bulletin_metadata`` JSON-RPC arguments to the tool function."""
    region_id = _require_str(arguments, "region_id")
    parsed_date = _optional_iso_date(arguments, "date")
    return get_bulletin_metadata(region_id, parsed_date)


# ---------------------------------------------------------------------------
# bulk_current_conditions
# ---------------------------------------------------------------------------

# Per-call cap on the region_ids batch. Sized to the "generous batch" tier
# the scoping comment established alongside get_danger_history's one-region
# ceiling: at 20 sequential ORM reads per call, worst-case cost stays well
# within the endpoint's 60/min rate-limit ceiling. Revisit against real
# usage before raising further.
_BULK_CURRENT_CONDITIONS_CAP = 20


def bulk_current_conditions(
    region_ids: list[str],
    date: dt.date | None = None,
    *,
    today: dt.date | None = None,
) -> dict[str, Any]:
    """Return current conditions for a batch of regions on one day.

    The batched form of :func:`get_current_conditions`, returning one
    entry per ``region_id`` in the input order. Batched, not fanned out:
    the regions, the day's bulletins and the day's ratings are one query
    each, so 20 regions cost what one does (SNOW-1342). Unknown region_ids
    come back as a per-item
    ``{region_id, has_bulletin: false, error: "unknown_region"}`` rather
    than failing the whole call — a client's stale region_id shouldn't
    wipe out the other 19.

    Args:
        region_ids: Up to :data:`_BULK_CURRENT_CONDITIONS_CAP` region_ids.
            Duplicates are allowed and return duplicate entries — the
            caller's own bug, not something for the tool to hide.
        date: The day to look up. Defaults to today.
        today: Overrides "today" for the default-date fallback — a
            settable-in-tests seam; production callers never pass this.

    Returns:
        ``{query, results, count, summary}`` — ``results`` is a list of
        per-region dicts matching :func:`get_current_conditions`'s
        response shape, or ``{region_id, has_bulletin: false, error:
        "unknown_region"}`` for stale/unknown region_ids.

    """
    # Batch shape validation lives in the JSON-RPC handler (raises
    # ProtocolError → -32602). The business-logic function trusts what
    # it's given so unit tests don't have to fake the JSON-RPC layer.
    resolved_today = today or timezone.localdate()
    target_date = date or resolved_today

    # resolve_region matches case-insensitively; so does this one query.
    regions = {
        region.region_id.upper(): region
        for region in MicroRegion.objects.select_related("subregion__major")
        .annotate(region_id_upper=Upper("region_id"))
        .filter(region_id_upper__in={rid.upper() for rid in region_ids})
    }
    bulletins = select_bulletins_for_regions(regions.values(), target_date)
    max_ratings: dict[int, str] = dict(
        RegionDayRating.objects.filter(
            region__in=list(regions.values()), date=target_date
        ).values_list("region_id", "max_rating")
    )

    results: list[dict[str, Any]] = []
    for region_id in region_ids:
        region = regions.get(region_id.upper())
        if region is None:
            results.append(
                {
                    "region_id": region_id,
                    "has_bulletin": False,
                    "error": "unknown_region",
                    "summary": f"Unknown region_id: {region_id!r}.",
                }
            )
            continue
        bulletin = bulletins.get(region.pk)
        results.append(
            _conditions_result(
                region,
                target_date,
                bulletin,
                max_ratings.get(region.pk) if bulletin is not None else None,
            )
        )

    return {
        "query": {
            "region_ids": list(region_ids),
            "date": target_date.isoformat(),
        },
        "results": results,
        "count": len(results),
        "summary": _bulk_current_conditions_summary(target_date, results),
    }


def _bulk_current_conditions_summary(
    target_date: dt.date, results: list[dict[str, Any]]
) -> str:
    """Return a one-line, LLM-quotable summary of a bulk_current_conditions result."""
    with_bulletin = sum(1 for r in results if r.get("has_bulletin"))
    unknown = sum(1 for r in results if r.get("error") == "unknown_region")
    parts = [
        f"{len(results)} region(s) queried for {target_date.isoformat()}: "
        f"{with_bulletin} with bulletin"
    ]
    if unknown:
        parts.append(f"{unknown} unknown region_id(s)")
    return ", ".join(parts) + "."


def _handle_bulk_current_conditions(arguments: dict[str, Any]) -> dict[str, Any]:
    """Adapt the ``bulk_current_conditions`` JSON-RPC arguments to the tool function.

    Enforces the batch-shape contract from the scoping comment: rejects an
    empty batch or one that exceeds the cap as JSON-RPC ``-32602``, rather
    than as a domain-level ``isError: true`` — batch shape is an input
    contract, not a domain failure the tool tried and couldn't satisfy.
    """
    # Local import — see the module-level import in apps.mcp_server.protocol; a
    # top-level import here would create a cycle (protocol imports tools).
    from apps.mcp_server.protocol import INVALID_PARAMS, ProtocolError

    raw = arguments.get("region_ids")
    if not isinstance(raw, list):
        raise ProtocolError(
            INVALID_PARAMS, "'region_ids' is required and must be an array of strings."
        )
    if not raw:
        raise ProtocolError(INVALID_PARAMS, "'region_ids' must not be empty.")
    if len(raw) > _BULK_CURRENT_CONDITIONS_CAP:
        raise ProtocolError(
            INVALID_PARAMS,
            f"'region_ids' has {len(raw)} entries; the cap is "
            f"{_BULK_CURRENT_CONDITIONS_CAP} per call.",
        )
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise ProtocolError(
                INVALID_PARAMS,
                "'region_ids' entries must be non-empty strings.",
            )
    parsed_date = _optional_iso_date(arguments, "date")
    return bulk_current_conditions(raw, parsed_date)


# ---------------------------------------------------------------------------
# get_bulletin_raw
# ---------------------------------------------------------------------------


def get_bulletin_raw(
    region_id: str,
    date: dt.date | None = None,
    *,
    today: dt.date | None = None,
) -> dict[str, Any]:
    """Return the full CAAML v6 payload for a region + day.

    Machine-readable escape hatch: when a flattened tool has dropped a
    field the caller needs, this returns the source-shape CAAML JSON
    (wrapped in the GeoJSON Feature envelope Snowdesk stores). Payload
    runs ~10-30 KB per bulletin; prefer the flattened tools for the
    common questions.

    Args:
        region_id: Exact region identifier, e.g. ``"CH-4115"``.
        date: The day to look up. Defaults to today.
        today: Overrides "today" for the default-date fallback — a
            settable-in-tests seam; production callers never pass this.

    Returns:
        A dict with the standard wrapping metadata (``region_id``,
        ``date``, ``has_bulletin``, ``provider``, ``issued_at``) and the
        raw ``caaml`` payload verbatim. When no bulletin covers ``date``
        the result carries ``has_bulletin: false`` and no ``caaml`` key —
        a quiet day is a legitimate empty result, not an error. When the
        service holds no CAAML for the bulletin (an instance that pulls its
        bulletins from another's feed), ``caaml`` is ``None`` and the
        summary says so.

    Raises:
        ToolError: ``region_id`` does not match any known region.

    """
    region = resolvers.resolve_region(region_id)
    if region is None:
        raise ToolError(f"Unknown region_id: {region_id!r}.")

    target_date = date or today or timezone.localdate()
    bulletin = select_bulletin_for_date(region, target_date)
    if bulletin is None:
        return {
            "region_id": region.region_id,
            "region_name": region.name,
            "date": target_date.isoformat(),
            "has_bulletin": False,
            "summary": (
                f"No bulletin is available for {region.name} "
                f"({region.region_id}) on {target_date.isoformat()}."
            ),
        }

    source = _bulletin_source(bulletin)
    caaml = source_caaml(bulletin.bulletin_id)
    return {
        "region_id": region.region_id,
        "region_name": region.name,
        "date": target_date.isoformat(),
        "has_bulletin": True,
        "provider": source,
        "issued_at": bulletin.issued_at.isoformat(),
        # The ingest service's stored CAAML (SNOW-1337): a Bulletin keeps
        # none. None on an instance whose service holds no such bulletin.
        "caaml": caaml_envelope(caaml) if caaml is not None else None,
        "summary": (
            f"Raw CAAML payload for {region.name} ({region.region_id}) on "
            f"{target_date.isoformat()} (issued {bulletin.issued_at.isoformat()})."
            if caaml is not None
            else f"No CAAML is held for the {region.name} ({region.region_id}) "
            f"bulletin on {target_date.isoformat()}."
        ),
    }


def _handle_get_bulletin_raw(arguments: dict[str, Any]) -> dict[str, Any]:
    """Adapt the ``get_bulletin_raw`` JSON-RPC arguments to the tool function."""
    region_id = _require_str(arguments, "region_id")
    parsed_date = _optional_iso_date(arguments, "date")
    return get_bulletin_raw(region_id, parsed_date)


# ---------------------------------------------------------------------------
# find_regions_near
# ---------------------------------------------------------------------------

# Hard cap on the radius input, in kilometres. 100 km is generous for a
# single trailhead-to-region lookup (roughly Verbier → Zurich) but keeps
# the loop from turning into a whole-Alps sweep, which is what
# search_regions and get_current_conditions are for.
_FIND_REGIONS_NEAR_RADIUS_CAP_KM = 100.0

# Default result count when the caller doesn't specify — same tier as
# search_regions.
_FIND_REGIONS_NEAR_DEFAULT_LIMIT = 10


def find_regions_near(
    lat: float, lon: float, radius_km: float, limit: int | None = None
) -> dict[str, Any]:
    """Return covered regions inside a radius of one point, nearest first.

    Reverse geolocation: skiers know their trailhead coordinates from a
    mapping app but not the SLF region slug. ``search_regions`` doesn't
    help when the place isn't named; this tool bridges that gap.

    Args:
        lat: Latitude in degrees, ``[-90, 90]``.
        lon: Longitude in degrees, ``[-180, 180]``.
        radius_km: Radius bound in kilometres.
        limit: Maximum results (nearest first). Defaults to 10.

    Returns:
        ``{query: {lat, lon, radius_km}, results, count, summary}`` —
        ``results`` is a list of ``{region_id, name, kind, distance_km,
        provider}`` dicts. Empty when no MicroRegion falls within the
        radius (e.g. a query point outside Snowdesk's coverage) — a
        legitimate empty result, not an error.

    """
    resolved_limit = limit if limit is not None else _FIND_REGIONS_NEAR_DEFAULT_LIMIT
    results = resolvers.find_places_near(lat, lon, radius_km, resolved_limit)
    return {
        "query": {"lat": lat, "lon": lon, "radius_km": radius_km},
        "results": results,
        "count": len(results),
        "summary": _find_regions_near_summary(lat, lon, radius_km, results),
    }


def _find_regions_near_summary(
    lat: float, lon: float, radius_km: float, results: list[dict[str, Any]]
) -> str:
    """Return a one-line, LLM-quotable summary of a find_regions_near result."""
    if not results:
        return f"No covered regions within {radius_km:g} km of ({lat:g}, {lon:g})."
    names = ", ".join(
        f"{r['name']} ({r['region_id']}, {r['distance_km']:g} km)" for r in results[:5]
    )
    return (
        f"{len(results)} region(s) within {radius_km:g} km of "
        f"({lat:g}, {lon:g}): {names}."
    )


def _handle_find_regions_near(arguments: dict[str, Any]) -> dict[str, Any]:
    """Adapt the ``find_regions_near`` JSON-RPC arguments to the tool function.

    Rejects invalid geographic inputs and over-cap radius as JSON-RPC
    ``-32602`` — these are input-contract failures, not domain-level
    outcomes the tool tried and couldn't satisfy.
    """
    from apps.mcp_server.protocol import INVALID_PARAMS, ProtocolError

    lat = arguments.get("lat")
    lon = arguments.get("lon")
    radius_km = arguments.get("radius_km")
    if not isinstance(lat, int | float) or not -90 <= lat <= 90:
        raise ProtocolError(INVALID_PARAMS, "'lat' must be a number in [-90, 90].")
    if not isinstance(lon, int | float) or not -180 <= lon <= 180:
        raise ProtocolError(INVALID_PARAMS, "'lon' must be a number in [-180, 180].")
    if not isinstance(radius_km, int | float) or radius_km <= 0:
        raise ProtocolError(INVALID_PARAMS, "'radius_km' must be a positive number.")
    if radius_km > _FIND_REGIONS_NEAR_RADIUS_CAP_KM:
        raise ProtocolError(
            INVALID_PARAMS,
            f"'radius_km' is {radius_km:g}; the cap is "
            f"{_FIND_REGIONS_NEAR_RADIUS_CAP_KM:g} km per call.",
        )
    limit = arguments.get("limit")
    if limit is not None and (not isinstance(limit, int) or limit <= 0):
        raise ProtocolError(
            INVALID_PARAMS, "'limit' must be a positive integer when supplied."
        )
    return find_regions_near(float(lat), float(lon), float(radius_km), limit)


# ---------------------------------------------------------------------------
# get_danger_trend
# ---------------------------------------------------------------------------

# Default trailing window in days when the caller doesn't specify. Two
# weeks is short enough to be a "trend" (recent snowpack story) rather
# than a "history" question — get_danger_history covers arbitrary
# ranges.
_TREND_DEFAULT_DAYS = 14

# Hard cap on the trend window. Same shape as get_danger_history: its
# 366-day cap already bounds cost, so the cap here is about semantics
# (a 200-day "trend" isn't a trend) rather than query cost.
_TREND_MAX_DAYS = 90

# Threshold, in rating rank steps, above which a mean-shift between the
# first and last third of the window is called a directional trend.
# Half a rating step means the shift must be at least the equivalent of
# half the population moving up one rating level; smaller shifts are
# noise.
_TREND_DIRECTION_THRESHOLD = 0.5


def get_danger_trend(
    region_id: str,
    days: int | None = None,
    *,
    today: dt.date | None = None,
) -> dict[str, Any]:
    """Return the danger rating series plus a computed trend layer.

    Answers "is danger rising or falling in Verbier?" in one call.
    Wraps :func:`get_danger_history` (so its window cap, region
    resolution, and DB reads are shared verbatim) and layers three
    pure-function helpers on top: ``direction`` (rising / stable /
    falling), ``change_point`` (most recent rating transition), and
    ``current_streak`` (trailing days at the current peak rating).

    Args:
        region_id: Exact region identifier, e.g. ``"CH-4115"``.
        days: Trailing window length in days. Defaults to
            :data:`_TREND_DEFAULT_DAYS`; cap :data:`_TREND_MAX_DAYS`.
        today: Overrides "today" for the trailing-window end — a
            settable-in-tests seam; production callers never pass this.

    Returns:
        The full :func:`get_danger_history` envelope with three added
        fields: ``direction``, ``change_point`` (nullable), and
        ``current_streak`` (nullable).

    Raises:
        ToolError: ``region_id`` is unknown, ``days`` is not a positive
            integer, or ``days`` exceeds :data:`_TREND_MAX_DAYS`.

    """
    resolved_days = _TREND_DEFAULT_DAYS if days is None else days
    if not isinstance(resolved_days, int) or resolved_days <= 0:
        raise ToolError("'days' must be a positive integer.")
    if resolved_days > _TREND_MAX_DAYS:
        raise ToolError(f"'days' is {resolved_days}; the cap is {_TREND_MAX_DAYS}.")

    resolved_today = today or timezone.localdate()
    to_date = resolved_today
    from_date = to_date - dt.timedelta(days=resolved_days - 1)

    envelope = get_danger_history(region_id, from_date, to_date, today=resolved_today)

    days_series = envelope["days"]
    direction = _direction(days_series)
    change_point = _change_point(days_series)
    current_streak = trailing_streak(days_series)

    envelope["direction"] = direction
    envelope["change_point"] = change_point
    envelope["current_streak"] = current_streak
    envelope["summary"] = _danger_trend_summary(
        envelope, direction, change_point, current_streak
    )
    return envelope


def _direction(days_series: list[dict[str, Any]]) -> str:
    """Classify a peak-rating series as rising, falling, or stable.

    Compares the mean rank of the first third of the window to the last
    third. A difference of :data:`_TREND_DIRECTION_THRESHOLD` rating
    steps or more classifies as ``"rising"`` / ``"falling"``; smaller
    shifts are ``"stable"``. Series with fewer than three data points
    are ``"stable"`` (nothing meaningful to infer from one or two rows).

    Args:
        days_series: A list of ``{date, min_rating, max_rating}`` dicts,
            ordered by date.

    Returns:
        ``"rising"``, ``"falling"``, or ``"stable"``.

    """
    ranks = [_RATING_RANK.get(d["max_rating"], 0) for d in days_series]
    ranks = [r for r in ranks if r > 0]
    if len(ranks) < 3:
        return "stable"
    third = max(1, len(ranks) // 3)
    first_mean = sum(ranks[:third]) / third
    last_mean = sum(ranks[-third:]) / third
    delta = last_mean - first_mean
    if delta >= _TREND_DIRECTION_THRESHOLD:
        return "rising"
    if delta <= -_TREND_DIRECTION_THRESHOLD:
        return "falling"
    return "stable"


def _change_point(days_series: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Return the most recent day whose peak rating differs from the prior day's.

    Args:
        days_series: A list of ``{date, min_rating, max_rating}`` dicts,
            ordered by date.

    Returns:
        ``{date, from_rating, to_rating}`` for the most recent transition,
        or ``None`` when the series is empty or flat.

    """
    for i in range(len(days_series) - 1, 0, -1):
        prev = days_series[i - 1]
        curr = days_series[i]
        if curr["max_rating"] != prev["max_rating"]:
            return {
                "date": curr["date"],
                "from_rating": prev["max_rating"],
                "to_rating": curr["max_rating"],
            }
    return None


def _danger_trend_summary(
    envelope: dict[str, Any],
    direction: str,
    change_point: dict[str, Any] | None,
    current_streak: dict[str, Any] | None,
) -> str:
    """Return a one-line, LLM-quotable summary of a get_danger_trend result."""
    days = envelope["days"]
    if not days:
        # Reuse the empty-window message from get_danger_history.
        # Cast to str — envelope is typed as dict[str, Any] so mypy would
        # otherwise complain about returning Any from a -> str function.
        return str(envelope["summary"])
    parts = [
        f"{envelope['region_name']} ({envelope['region_id']}) over "
        f"{envelope['count']} day(s): trend {direction}."
    ]
    if current_streak is not None:
        parts.append(
            f"Current streak: {current_streak['days']} day(s) at "
            f"'{current_streak['rating']}'."
        )
    if change_point is not None:
        parts.append(
            f"Last change on {change_point['date']}: "
            f"{change_point['from_rating']} → {change_point['to_rating']}."
        )
    return " ".join(parts)


def _handle_get_danger_trend(arguments: dict[str, Any]) -> dict[str, Any]:
    """Adapt the ``get_danger_trend`` JSON-RPC arguments to the tool function."""
    region_id = _require_str(arguments, "region_id")
    days = arguments.get("days")
    if days is not None and not isinstance(days, int):
        raise ToolError("'days' must be an integer when supplied.")
    return get_danger_trend(region_id, days)


# ---------------------------------------------------------------------------
# list_regions / region_info — shared constants
# ---------------------------------------------------------------------------
#
# Both tools emit UPPER CASE response constants (kind: "MICRO", provider
# values "SLF"/"ALBINA"/"METEOFRANCE" — the Bulletin.Source enum *names*)
# with case-insensitive input normalisation. This is a deliberate SNOW-404
# departure from the lowercase constants the other ten tools use.

# Valid provider names, matched case-insensitively against Bulletin.Source
# *names* (never the raw lowercase literal values used elsewhere).
_VALID_PROVIDER_NAMES: set[str] = {member.name for member in Bulletin.Source}

# Valid countries — the keys of resolvers._PROVIDER_BY_COUNTRY.
_VALID_COUNTRIES: set[str] = set(resolvers._PROVIDER_BY_COUNTRY.keys())

# Static published issue cadence per provider — general publication
# information (not computed from live bulletin data; no provider feed
# exposes a "next scheduled issue" field). Keyed by Bulletin.Source enum
# member, same pattern as _SOURCE_HOME_URL above — TextChoices members
# hash and compare equal to their raw string value, so lookups can pass
# either the member or the plain lowercase string.
_ISSUE_SCHEDULE: dict[str, str] = {
    Bulletin.Source.SLF: (
        "Published daily at 17:00 CET; updated at 08:00 CET during the "
        "main season (December-April) when conditions change."
    ),
    Bulletin.Source.ALBINA: (
        "Published daily at 17:00 for the following day; updated at "
        "08:00 the same day when conditions require it."
    ),
    Bulletin.Source.METEOFRANCE: (
        "Published daily at approximately 16:00 local time per massif "
        "during the avalanche season."
    ),
}


def _normalise_country(country: str) -> str:
    """Return ``country`` upper-cased and validated, or raise ToolError.

    Args:
        country: A country code in any casing, e.g. ``"ch"`` or ``"CH"``.

    Returns:
        The upper-cased country code.

    Raises:
        ToolError: ``country`` isn't one of :data:`_VALID_COUNTRIES`.

    """
    normalised = country.strip().upper()
    if normalised not in _VALID_COUNTRIES:
        raise ToolError(
            f"Unknown country: {country!r}. Valid values: "
            f"{', '.join(sorted(_VALID_COUNTRIES))}."
        )
    return normalised


def _normalise_provider(provider: str) -> str:
    """Return ``provider`` upper-cased and validated, or raise ToolError.

    Args:
        provider: A provider name in any casing, e.g. ``"slf"`` or
            ``"SLF"``.

    Returns:
        The upper-cased provider name (a ``Bulletin.Source`` enum name).

    Raises:
        ToolError: ``provider`` isn't a recognised ``Bulletin.Source`` name.

    """
    normalised = provider.strip().upper()
    if normalised not in _VALID_PROVIDER_NAMES:
        raise ToolError(
            f"Unknown provider: {provider!r}. Valid values: "
            f"{', '.join(sorted(_VALID_PROVIDER_NAMES))}."
        )
    return normalised


def _provider_name_for_country(country: str) -> str | None:
    """Return the ``Bulletin.Source`` *name* (e.g. ``"SLF"``) serving a country.

    Args:
        country: An upper-cased ISO-3166-1 alpha-2 country code.

    Returns:
        The provider's enum name, or ``None`` if the country isn't one
        Snowdesk fetches from (not expected in practice — every
        ``MajorRegion.country`` is fixture-backed against
        ``resolvers._PROVIDER_BY_COUNTRY`` — but handled defensively
        rather than assumed).

    """
    value = resolvers._PROVIDER_BY_COUNTRY.get(country)
    if value is None:
        return None
    return Bulletin.Source(value).name


# ---------------------------------------------------------------------------
# list_regions
# ---------------------------------------------------------------------------


def list_regions(
    country: str | None = None, provider: str | None = None
) -> dict[str, Any]:
    """List every known micro-region, optionally filtered by country/provider.

    Args:
        country: An ISO-3166-1 alpha-2 country code (CH/AT/IT/FR), matched
            case-insensitively. ``None`` applies no country filter.
        provider: A ``Bulletin.Source`` name (SLF/ALBINA/METEOFRANCE),
            matched case-insensitively. ``None`` applies no provider
            filter. ANDed with ``country`` when both are given.

    Returns:
        ``{filters, regions: [{region_id, name, kind: "MICRO", country,
        provider}], count, summary}``, ordered by ``region_id`` (the model
        default). Regions with no ``RegionDayRating`` coverage are
        included — an uncovered region is still a real, listable region.

    Raises:
        ToolError: ``country`` or ``provider`` is supplied but not a
            recognised value.

    """
    normalised_country = _normalise_country(country) if country is not None else None
    normalised_provider = (
        _normalise_provider(provider) if provider is not None else None
    )
    provider_value = (
        Bulletin.Source[normalised_provider].value
        if normalised_provider is not None
        else None
    )

    regions = resolvers.list_regions(
        country=normalised_country, provider=provider_value
    )
    region_list = [
        {
            "region_id": region.region_id,
            "name": region.name,
            "kind": "MICRO",
            "country": region.subregion.major.country,
            "provider": _provider_name_for_country(region.subregion.major.country),
        }
        for region in regions
    ]
    filters = {"country": normalised_country, "provider": normalised_provider}
    return {
        "filters": filters,
        "regions": region_list,
        "count": len(region_list),
        "summary": _list_regions_summary(filters, region_list),
    }


def _list_regions_summary(
    filters: dict[str, str | None], region_list: list[dict[str, Any]]
) -> str:
    """Return a one-line, LLM-quotable summary of a list_regions result."""
    applied = [f"{key}={value}" for key, value in filters.items() if value is not None]
    filter_text = f" ({', '.join(applied)})" if applied else ""
    if not region_list:
        return f"No regions match the given filters{filter_text}."
    return f"{len(region_list)} region(s){filter_text}."


def _handle_list_regions(arguments: dict[str, Any]) -> dict[str, Any]:
    """Adapt the ``list_regions`` JSON-RPC arguments to the tool function."""
    country = arguments.get("country")
    if country is not None and not isinstance(country, str):
        raise ToolError("'country' must be a string when supplied.")
    provider = arguments.get("provider")
    if provider is not None and not isinstance(provider, str):
        raise ToolError("'provider' must be a string when supplied.")
    return list_regions(country, provider)


# ---------------------------------------------------------------------------
# region_info
# ---------------------------------------------------------------------------


def _boundary_bbox(boundary: Any) -> dict[str, float] | None:
    """Compute a ``{min_lon, min_lat, max_lon, max_lat}`` bbox from GeoJSON.

    Pure-Python — no Shapely, no PostGIS — the same dependency-free
    precedent as ``track.geo``. Handles both ``Polygon`` and
    ``MultiPolygon`` geometry types.

    Args:
        boundary: ``MicroRegion.boundary`` — expected to be a GeoJSON
            ``Polygon`` or ``MultiPolygon`` dict, but not guaranteed (may
            be ``None`` or malformed).

    Returns:
        The computed bbox, or ``None`` when ``boundary`` is missing, not a
        recognised geometry type, or its coordinates can't be walked as
        nested ``[lon, lat, ...]`` pairs.

    """
    if not isinstance(boundary, dict):
        return None
    geometry_type = boundary.get("type")
    coordinates = boundary.get("coordinates")
    if geometry_type not in ("Polygon", "MultiPolygon") or not coordinates:
        return None

    if geometry_type == "Polygon":
        rings = coordinates
    else:  # MultiPolygon: one extra nesting level of polygons over rings.
        rings = [ring for polygon in coordinates for ring in polygon]

    lons: list[float] = []
    lats: list[float] = []
    try:
        for ring in rings:
            for point in ring:
                lons.append(float(point[0]))
                lats.append(float(point[1]))
    except TypeError, ValueError, IndexError:
        return None

    if not lons or not lats:
        return None
    return {
        "min_lon": min(lons),
        "min_lat": min(lats),
        "max_lon": max(lons),
        "max_lat": max(lats),
    }


def region_info(region_id: str) -> dict[str, Any]:
    """Return full reference-data metadata for one micro-region.

    Args:
        region_id: Exact region identifier, e.g. ``"CH-4115"``.

    Returns:
        ``{region_id, region_name, country, eaws_parent: {major_prefix,
        major_name, sub_prefix, sub_name}, source_provider, resorts,
        resort_count, bbox, coverage_first_date, coverage_last_date,
        issue_schedule, summary}``. ``resorts`` matches
        :func:`list_resorts_in_region`'s per-resort shape.
        ``coverage_first_date``/``coverage_last_date`` are both ``None``
        for a region with no ``RegionDayRating`` rows — a legitimate
        outcome for a region Snowdesk hasn't ingested data for, not an
        error.

    Raises:
        ToolError: ``region_id`` does not match any known region.

    """
    region = resolvers.resolve_region(region_id)
    if region is None:
        raise ToolError(f"Unknown region_id: {region_id!r}.")

    major = region.subregion.major
    sub = region.subregion
    country = major.country
    provider_value = resolvers._PROVIDER_BY_COUNTRY.get(country)
    provider_name = Bulletin.Source(provider_value).name if provider_value else None

    resorts = (
        # SNOW-544: kind=RESORT only — this tool answers "which resorts",
        # so touring terrain would be a wrong answer, not a fuller one.
        Resort.objects.resorts()
        .geocoded()
        .filter(region=region)
        .select_related("region", "location")
    )
    # SNOW-1144: the coordinate is the resort's pin, through the one
    # accessor (transitional fallback to the mirrored columns until
    # SNOW-1147).
    resort_list = [
        {
            "name": resort.name,
            "latitude": pin[0],
            "longitude": pin[1],
            "canton": resort.canton,
        }
        for resort in resorts
        if (pin := resort.pin_coordinates) is not None
    ]

    coverage = RegionDayRating.objects.filter(region=region).aggregate(
        first_date=Min("date"), last_date=Max("date")
    )
    coverage_first_date = coverage["first_date"]
    coverage_last_date = coverage["last_date"]

    bbox = _boundary_bbox(region.boundary)
    issue_schedule = _ISSUE_SCHEDULE.get(provider_value) if provider_value else None

    return {
        "region_id": region.region_id,
        "region_name": region.name,
        "country": country,
        "eaws_parent": {
            "major_prefix": major.prefix,
            "major_name": major.name_en or major.name_native,
            "sub_prefix": sub.prefix,
            "sub_name": sub.name_en or sub.name_native,
        },
        "source_provider": provider_name,
        "resorts": resort_list,
        "resort_count": len(resort_list),
        "bbox": bbox,
        "coverage_first_date": (
            coverage_first_date.isoformat() if coverage_first_date else None
        ),
        "coverage_last_date": (
            coverage_last_date.isoformat() if coverage_last_date else None
        ),
        "issue_schedule": issue_schedule,
        "summary": _region_info_summary(
            region,
            provider_name,
            resort_list,
            coverage_first_date,
            coverage_last_date,
        ),
    }


def _region_info_summary(
    region: MicroRegion,
    provider_name: str | None,
    resort_list: list[dict[str, Any]],
    coverage_first_date: dt.date | None,
    coverage_last_date: dt.date | None,
) -> str:
    """Return a one-line, LLM-quotable summary of a region_info result."""
    header = f"{region.name} ({region.region_id})"
    if provider_name:
        header += f", served by {provider_name}"
    parts = [f"{header}. {len(resort_list)} geocoded resort(s)."]
    if coverage_first_date and coverage_last_date:
        parts.append(
            f"Bulletin coverage {coverage_first_date.isoformat()} to "
            f"{coverage_last_date.isoformat()}."
        )
    else:
        parts.append("No bulletin coverage recorded yet.")
    return " ".join(parts)


def _handle_region_info(arguments: dict[str, Any]) -> dict[str, Any]:
    """Adapt the ``region_info`` JSON-RPC arguments to the tool function."""
    region_id = _require_str(arguments, "region_id")
    return region_info(region_id)


# ---------------------------------------------------------------------------
# get_regional_snapshot
# ---------------------------------------------------------------------------


def _scope_label(country: str | None, major_region_id: str | None) -> str:
    """Return a human-readable label for a get_regional_snapshot scope.

    Args:
        country: The normalised (upper-cased) country code, or ``None``.
        major_region_id: The normalised major-region prefix, or ``None``.

    Returns:
        The country's English name (e.g. ``"Switzerland"``) when scoped by
        country, else the major-region prefix itself — the tool doesn't
        look up the MajorRegion's own name, since a major-region scope may
        legitimately resolve to zero MicroRegions.

    """
    if country:
        return COUNTRY_NAMES.get(country, country)
    return major_region_id or "the requested scope"


def _peak_rating_population(
    region_entries: list[dict[str, Any]],
) -> tuple[str | None, int]:
    """Return the highest ``danger_level`` present and how many regions carry it.

    Args:
        region_entries: The per-region entries from
            :func:`get_regional_snapshot`, each carrying a
            ``danger_level`` that is ``None`` when ``has_bulletin`` is
            ``False``.

    Returns:
        ``(rating, count)`` for the highest-ranked ``danger_level`` value
        present, or ``(None, 0)`` when no entry carries a rating.

    """
    ranked = [
        (entry["danger_level"], _RATING_RANK.get(entry["danger_level"], 0))
        for entry in region_entries
        if entry["danger_level"] is not None
    ]
    if not ranked:
        return None, 0
    highest_rank = max(rank for _rating, rank in ranked)
    peak_rating = next(rating for rating, rank in ranked if rank == highest_rank)
    peak_count = sum(1 for _rating, rank in ranked if rank == highest_rank)
    return peak_rating, peak_count


def get_regional_snapshot(
    country: str | None = None,
    major_region_id: str | None = None,
    date: dt.date | None = None,
    *,
    today: dt.date | None = None,
) -> dict[str, Any]:
    """Return a per-region peak-danger snapshot for a country or major region.

    Answers "where should I go?" in one call: given a country (ISO-2) or a
    ``MajorRegion.prefix``, returns one entry per MicroRegion that gets a
    bulletin of its own on some day (SNOW-1793,
    ``resolvers.regions_for_scope``), with
    its peak (``max_rating``) and minimum (``min_rating``) danger rating
    for the day, plus a scope-level summary. A natural companion to
    :func:`bulk_current_conditions` for the case where the caller doesn't
    yet know which ``region_ids`` they want.

    Sourced from ``RegionDayRating`` — one indexed query per call rather
    than an N-region fan-out over :func:`get_current_conditions` — the
    same table :func:`get_danger_history` and :func:`get_danger_trend`
    already read from, and the peak-rating semantic already established
    for the choropleth, map tooltip, and season calendar
    (``docs/compressed-views-rating-rule.md``).

    Args:
        country: ISO-3166-1 alpha-2 country code, e.g. ``"CH"``. Mutually
            exclusive with ``major_region_id`` — exactly one is required.
        major_region_id: A ``MajorRegion.prefix``, e.g. ``"CH-4"``.
            Mutually exclusive with ``country``.
        date: The day to look up. Defaults to ``today`` (or, if that is
            also unset, the real current date) when omitted.
        today: Overrides "today" for the default-date fallback — a
            settable-in-tests seam; production callers never pass this.

    Returns:
        ``{scope, date, regions, count, count_with_bulletin, summary}``.
        ``regions`` is one entry per covered MicroRegion in scope, ordered
        by ``region_id``: ``{region_id, name, danger_level, min_rating,
        has_bulletin}``. ``has_bulletin`` is whether the day has a *rated*
        ``RegionDayRating`` row (``RegionDayRatingQuerySet.rated()``).
        ``danger_level`` (the peak, i.e. ``RegionDayRating.max_rating``)
        and ``min_rating`` are ``None`` when ``has_bulletin`` is ``False``
        — a covered region with no bulletin that day is a legitimate
        outcome, not an error.

    Raises:
        ToolError: neither or both of ``country`` / ``major_region_id``
            are supplied, ``country`` isn't a recognised ISO-2 code, or
            ``major_region_id`` doesn't match any known ``MajorRegion``.

    """
    try:
        regions = resolvers.regions_for_scope(country, major_region_id)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc

    target_date = date or today or timezone.localdate()

    # SNOW-1793: only a *rated* row is a bulletin (``rated()``, the test the
    # season ribbon uses). A stored ``no_rating`` row, or one with no source
    # bulletin, leaves the region listed with ``has_bulletin: False``.
    ratings_by_region_id = {
        row.region.region_id: row
        for row in RegionDayRating.objects.rated()
        .filter(region__in=regions, date=target_date)
        .select_related("region")
    }

    region_entries: list[dict[str, Any]] = []
    for region in regions:
        rating = ratings_by_region_id.get(region.region_id)
        if rating is None:
            region_entries.append(
                {
                    "region_id": region.region_id,
                    "name": region.name,
                    "danger_level": None,
                    "min_rating": None,
                    "has_bulletin": False,
                }
            )
        else:
            region_entries.append(
                {
                    "region_id": region.region_id,
                    "name": region.name,
                    "danger_level": rating.max_rating,
                    "min_rating": rating.min_rating,
                    "has_bulletin": True,
                }
            )

    count_with_bulletin = sum(1 for entry in region_entries if entry["has_bulletin"])
    scope = {
        "country": country.strip().upper() if country else None,
        "major_region_id": major_region_id.strip() if major_region_id else None,
    }
    return {
        "scope": scope,
        "date": target_date.isoformat(),
        "regions": region_entries,
        "count": len(region_entries),
        "count_with_bulletin": count_with_bulletin,
        "summary": _regional_snapshot_summary(
            _scope_label(scope["country"], scope["major_region_id"]),
            target_date,
            region_entries,
            count_with_bulletin,
        ),
    }


def _regional_snapshot_summary(
    scope_label: str,
    target_date: dt.date,
    region_entries: list[dict[str, Any]],
    count_with_bulletin: int,
) -> str:
    """Return a one-line, LLM-quotable summary of a get_regional_snapshot result.

    Args:
        scope_label: Human-readable label for the scope, e.g. ``"Switzerland"``
            or ``"CH-4"``, as returned by :func:`_scope_label`.
        target_date: The calendar date the snapshot covers.
        region_entries: The per-region entries returned by
            :func:`get_regional_snapshot`, one per MicroRegion in the scope.
        count_with_bulletin: Number of ``region_entries`` whose
            ``has_bulletin`` is True — precomputed by the caller to avoid a
            second pass over the list.

    Returns:
        A one-line summary safe for an LLM client to quote back.

    """
    parts = [
        f"{scope_label} on {target_date.isoformat()}: {count_with_bulletin}/"
        f"{len(region_entries)} regions with a bulletin."
    ]
    peak_rating, peak_count = _peak_rating_population(region_entries)
    if peak_rating is not None:
        region_word = "region" if peak_count == 1 else "regions"
        parts.append(
            f"Peak rating {peak_rating.replace('_', ' ')} ({peak_count} {region_word})."
        )
    return " ".join(parts)


def _handle_get_regional_snapshot(arguments: dict[str, Any]) -> dict[str, Any]:
    """Adapt the ``get_regional_snapshot`` JSON-RPC arguments to the tool function."""
    country = arguments.get("country")
    if country is not None and not isinstance(country, str):
        raise ToolError("'country' must be a string when supplied.")
    major_region_id = arguments.get("major_region_id")
    if major_region_id is not None and not isinstance(major_region_id, str):
        raise ToolError("'major_region_id' must be a string when supplied.")
    parsed_date = _optional_iso_date(arguments, "date")
    return get_regional_snapshot(country, major_region_id, parsed_date)


# ---------------------------------------------------------------------------
# list_locations_in_region / get_location_weather (SNOW-799)
# ---------------------------------------------------------------------------


def _weather_page_url(location: Location) -> str:
    """Return the absolute URL of a location's weather page."""
    return f"{settings.SITE_BASE_URL.rstrip('/')}{location.get_absolute_url()}"


def _location_label(location: Location) -> str:
    """Name a location the way its weather page does.

    A curated point names itself; an anonymous one is named by what it
    stands for — the resort it is pinned at, else the region whose centroid
    it is — and the coordinates are never a name.
    """
    if location.name:
        return location.name
    # SNOW-1144: a resort's pin first, then a resort linking it.
    resort = Resort.objects.standing_at(location).first()
    if resort is not None:
        return str(resort.name)
    region = location.micro_regions.first()
    if region is not None:
        return str(region.name)
    return "Weather station"


def _serialise_location(location: Location) -> dict[str, Any]:
    """Return one location as the two location tools describe it."""
    return {
        "short_id": location.short_id,
        "name": _location_label(location),
        "kind": location.kind.lower() if location.kind else None,
        "elevation_m": location.elevation_m,
        "latitude": location.latitude,
        "longitude": location.longitude,
        "weather_url": _weather_page_url(location),
    }


def list_locations_in_region(region_id: str) -> dict[str, Any]:
    """List the named public locations within one micro-region.

    The discovery half of the weather pair: ``get_location_weather`` is
    keyed on an opaque ``short_id`` no client can guess, so this is how one
    is found from a region.

    Args:
        region_id: Exact region identifier, e.g. ``"CH-4115"``.

    Returns:
        A dict with the location list (short_id, name, kind, elevation,
        coordinates, weather page URL), its count, and a plain-text summary.

    Raises:
        ToolError: ``region_id`` does not match any known region.

    """
    region = resolvers.resolve_region(region_id)
    if region is None:
        raise ToolError(f"Unknown region_id: {region_id!r}.")

    location_list = [
        _serialise_location(location)
        for location in resolvers.named_locations_in_region(region)
    ]
    return {
        "region_id": region.region_id,
        "region_name": region.name,
        "locations": location_list,
        "count": len(location_list),
        "summary": _list_locations_summary(region, location_list),
    }


def _list_locations_summary(region: Any, location_list: list[dict[str, Any]]) -> str:
    """Return a one-line, LLM-quotable summary of a list_locations_in_region result."""
    if not location_list:
        return f"No named locations found in {region.name} ({region.region_id})."
    names = ", ".join(entry["name"] for entry in location_list[:10])
    return (
        f"{len(location_list)} location(s) in {region.name} "
        f"({region.region_id}): {names}."
    )


def _handle_list_locations_in_region(arguments: dict[str, Any]) -> dict[str, Any]:
    """Adapt the ``list_locations_in_region`` JSON-RPC arguments to the tool."""
    region_id = _require_str(arguments, "region_id")
    return list_locations_in_region(region_id)


# The daily scalars the tool emits, in the order a reader scans them.
# ``hourly`` and ``forecast`` are deliberately not included: the tool
# answers for one day, and the hourly table alone is most of the row.
_WEATHER_FIELDS = (
    "weather_code",
    "temperature_2m_max",
    "temperature_2m_min",
    "apparent_temperature_max",
    "apparent_temperature_min",
    "precipitation_sum",
    "snowfall_sum",
    "precipitation_probability_max",
    "precipitation_hours",
    "wind_speed_10m_max",
    "wind_gusts_10m_max",
    "wind_direction_10m_dominant",
    "freezing_level_height",
    "uv_index_max",
    "sunshine_duration",
)


def get_location_weather(
    short_id: str,
    date: dt.date | None = None,
    *,
    today: dt.date | None = None,
) -> dict[str, Any]:
    """Return one location's daily weather for one day — the weather page as data.

    Args:
        short_id: The location's opaque short id, as listed by
            ``list_locations_in_region`` or carried in a ``/weather/<short_id>/``
            URL.
        date: The day to look up. Defaults to ``today`` (or, if that is also
            unset, the real current date) when omitted.
        today: Overrides "today" for the default-date fallback — a
            settable-in-tests seam; production callers never pass this.

    Returns:
        A dict describing the day. When no row covers ``date`` this is a
        structured "no data" result (``has_weather: False``), not an error —
        the ``get_current_conditions`` convention.

    Raises:
        ToolError: ``short_id`` does not match any public location.

    """
    location = resolvers.resolve_location(short_id)
    if location is None:
        raise ToolError(f"Unknown short_id: {short_id!r}.")

    target_date = date or today or timezone.localdate()
    label = _location_label(location)
    base = {
        **_serialise_location(location),
        "name": label,
        "date": target_date.isoformat(),
    }
    row = Weather.objects.filter(location=location, observed_on=target_date).first()
    if row is None:
        return {
            **base,
            "has_weather": False,
            "summary": (
                f"No weather is recorded for {label} on {target_date.isoformat()}."
            ),
        }

    weather = {field: getattr(row, field) for field in _WEATHER_FIELDS}
    weather["sunrise"] = row.sunrise.isoformat()
    weather["sunset"] = row.sunset.isoformat()
    return {
        **base,
        "has_weather": True,
        "fetched_at": row.fetched_at.isoformat(),
        "weather": weather,
        "summary": _location_weather_summary(label, target_date, row),
    }


def _gusts_worth_saying(wind_kmh: float | None, gusts_kmh: float | None) -> bool:
    """Return whether a day's gusts are much stronger than its wind (SNOW-1793).

    "Much stronger" is at least ``_GUST_FLOOR_KMH`` and at least
    ``_GUST_MARGIN_KMH`` above the sustained wind.

    Args:
        wind_kmh: The day's strongest sustained wind, or ``None``.
        gusts_kmh: The day's strongest gust, or ``None``.

    Returns:
        True when the summary should name the gusts.

    """
    if wind_kmh is None or gusts_kmh is None:
        return False
    return gusts_kmh >= _GUST_FLOOR_KMH and gusts_kmh - wind_kmh >= _GUST_MARGIN_KMH


def _location_weather_summary(label: str, target_date: dt.date, row: Weather) -> str:
    """Return a one-line, LLM-quotable summary of a get_location_weather result."""
    parts = [f"{label} on {target_date.isoformat()}:"]
    if row.temperature_2m_min is not None and row.temperature_2m_max is not None:
        parts.append(
            f"{row.temperature_2m_min:.0f} to {row.temperature_2m_max:.0f} °C,"
        )
    if row.snowfall_sum is not None:
        parts.append(f"{row.snowfall_sum:.0f} cm snow,")
    if row.wind_speed_10m_max is not None:
        wind = f"wind to {row.wind_speed_10m_max:.0f} km/h"
        if _gusts_worth_saying(row.wind_speed_10m_max, row.wind_gusts_10m_max):
            wind += f", gusts to {row.wind_gusts_10m_max:.0f} km/h"
        parts.append(wind + ",")
    if row.freezing_level_height is not None:
        parts.append(f"freezing level {row.freezing_level_height:.0f} m.")
    text = " ".join(parts)
    return text.rstrip(",") + ("" if text.endswith(".") else ".")


def _handle_get_location_weather(arguments: dict[str, Any]) -> dict[str, Any]:
    """Adapt the ``get_location_weather`` JSON-RPC arguments to the tool function."""
    short_id = _require_str(arguments, "short_id")
    parsed_date = _optional_iso_date(arguments, "date")
    return get_location_weather(short_id, parsed_date)


# ---------------------------------------------------------------------------
# Tool registry
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# show_danger_map / get_danger_map_geometry (MCP Apps spike)
# ---------------------------------------------------------------------------


def _scope_arguments(arguments: dict[str, Any]) -> tuple[str | None, str | None]:
    """Unpack and type-check the ``country`` / ``major_region_id`` pair.

    Args:
        arguments: The JSON-RPC ``arguments`` dict.

    Returns:
        ``(country, major_region_id)``, either of which may be ``None``.

    Raises:
        ToolError: either value is present but not a string.

    """
    country = arguments.get("country")
    if country is not None and not isinstance(country, str):
        raise ToolError("'country' must be a string when supplied.")
    major_region_id = arguments.get("major_region_id")
    if major_region_id is not None and not isinstance(major_region_id, str):
        raise ToolError("'major_region_id' must be a string when supplied.")
    return country, major_region_id


def show_danger_map(
    country: str | None = None,
    major_region_id: str | None = None,
    date: dt.date | None = None,
    *,
    today: dt.date | None = None,
) -> dict[str, Any]:
    """Return the regional snapshot the danger-map view draws.

    The ratings half of the view's data: :func:`get_regional_snapshot`
    plus each region's bulletin page URL for the day. The boundaries come
    separately from :func:`get_danger_map_geometry`, so the tool result
    the model reads stays the size of the snapshot.

    Args:
        country: ISO-3166-1 alpha-2 country code. Mutually exclusive with
            ``major_region_id``.
        major_region_id: A ``MajorRegion.prefix``. Mutually exclusive with
            ``country``.
        date: The day to show. Defaults to today.
        today: Overrides "today" — a test seam.

    Returns:
        The :func:`get_regional_snapshot` result with ``url`` on every
        region entry, ``scope_label`` beside ``scope``, and ``map_url`` —
        the Snowdesk map for the day, which the view links to because its
        own map cannot be zoomed or panned when it falls back to SVG.

    Raises:
        ToolError: as for :func:`get_regional_snapshot`.

    """
    snapshot = get_regional_snapshot(country, major_region_id, date, today=today)
    target_date = dt.date.fromisoformat(snapshot["date"])
    regions_by_id = {
        region.region_id: region
        for region in resolvers.regions_for_scope(country, major_region_id)
    }
    base_url = settings.SITE_BASE_URL.rstrip("/")
    for entry in snapshot["regions"]:
        region = regions_by_id[entry["region_id"]]
        entry["url"] = f"{base_url}{region.get_absolute_url(target_date)}"
    map_path = reverse("public:map")
    snapshot["map_url"] = f"{base_url}{map_path}?d={target_date.isoformat()}"
    snapshot["scope_label"] = _scope_label(
        snapshot["scope"]["country"], snapshot["scope"]["major_region_id"]
    )
    return snapshot


def _handle_show_danger_map(arguments: dict[str, Any]) -> dict[str, Any]:
    """Adapt the ``show_danger_map`` JSON-RPC arguments to the tool function."""
    country, major_region_id = _scope_arguments(arguments)
    return show_danger_map(
        country, major_region_id, _optional_iso_date(arguments, "date")
    )


def get_danger_map_geometry(
    country: str | None = None, major_region_id: str | None = None
) -> dict[str, Any]:
    """Return the micro-region boundaries in scope as a GeoJSON FeatureCollection.

    Args:
        country: ISO-3166-1 alpha-2 country code. Mutually exclusive with
            ``major_region_id``.
        major_region_id: A ``MajorRegion.prefix``. Mutually exclusive with
            ``country``.

    Returns:
        ``{type, features, bbox, count, summary}``. Each feature carries
        ``region_id`` and ``name`` properties; a region with no stored
        boundary is omitted. ``bbox`` is ``[min_lon, min_lat, max_lon,
        max_lat]`` over every feature, or ``None`` when there are none.

    Raises:
        ToolError: the scope is invalid, as for :func:`get_regional_snapshot`.

    """
    try:
        regions = resolvers.regions_for_scope(country, major_region_id)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc

    features: list[dict[str, Any]] = []
    boxes: list[dict[str, float]] = []
    for region in regions:
        box = _boundary_bbox(region.boundary)
        if box is None:
            continue
        boxes.append(box)
        features.append(
            {
                "type": "Feature",
                "id": region.region_id,
                "properties": {"region_id": region.region_id, "name": region.name},
                "geometry": region.boundary,
            }
        )

    bbox = (
        [
            min(box["min_lon"] for box in boxes),
            min(box["min_lat"] for box in boxes),
            max(box["max_lon"] for box in boxes),
            max(box["max_lat"] for box in boxes),
        ]
        if boxes
        else None
    )
    return {
        "type": "FeatureCollection",
        "features": features,
        "bbox": bbox,
        "count": len(features),
        "summary": f"{len(features)} region boundaries.",
    }


def _handle_get_danger_map_geometry(arguments: dict[str, Any]) -> dict[str, Any]:
    """Adapt the ``get_danger_map_geometry`` JSON-RPC arguments to the tool function."""
    return get_danger_map_geometry(*_scope_arguments(arguments))


_SCOPE_PROPERTIES: dict[str, Any] = {
    "country": {
        "type": "string",
        "description": (
            "ISO-3166-1 alpha-2 country code, e.g. 'CH'. Mutually exclusive "
            "with major_region_id."
        ),
    },
    "major_region_id": {
        "type": "string",
        "description": (
            "A MajorRegion prefix, e.g. 'CH-4'. Mutually exclusive with country."
        ),
    },
}


TOOLS: dict[str, ToolSpec] = {
    "search_regions": ToolSpec(
        name="search_regions",
        description=(
            "Fuzzy-search Snowdesk's ski resorts and avalanche-warning regions "
            "by a free-text place name. Tolerates missing accents, typos, and "
            "punctuation variance (e.g. 'Val d'Isere', 'Zermat', 'St Anton'). "
            "Returns up to 10 candidates ranked by match score. Call this "
            "first if you only have a place name rather than an exact "
            "region_id."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Place name to search for.",
                },
            },
            "required": ["query"],
        },
        handler=_handle_search_regions,
    ),
    "get_current_conditions": ToolSpec(
        name="get_current_conditions",
        description=(
            "Return the avalanche danger rating and forecaster prose "
            "(snowpack structure, weather forecast, avalanche activity) for "
            "one region on a given day. Defaults to today."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "region_id": {
                    "type": "string",
                    "description": (
                        "Exact region_id, e.g. 'CH-4115'. Use search_regions "
                        "first if you only have a place name."
                    ),
                },
                "date": {
                    "type": "string",
                    "description": "ISO date YYYY-MM-DD. Defaults to today.",
                },
            },
            "required": ["region_id"],
        },
        handler=_handle_get_current_conditions,
    ),
    "get_avalanche_problems": ToolSpec(
        name="get_avalanche_problems",
        description=(
            "Return the structured avalanche-problem list (type, elevation "
            "band, aspects, forecaster comment) for one region on a given "
            "day — the decision-support detail behind the scalar danger "
            "level from get_current_conditions. Defaults to today."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "region_id": {
                    "type": "string",
                    "description": (
                        "Exact region_id, e.g. 'CH-4115'. Use search_regions "
                        "first if you only have a place name."
                    ),
                },
                "date": {
                    "type": "string",
                    "description": "ISO date YYYY-MM-DD. Defaults to today.",
                },
            },
            "required": ["region_id"],
        },
        handler=_handle_get_avalanche_problems,
    ),
    "get_danger_history": ToolSpec(
        name="get_danger_history",
        description=(
            "Return per-day minimum/maximum danger ratings for one region "
            "over a date range. The range is capped at 366 days, ending no "
            "later than tomorrow, to bound query cost; a longer range is "
            "clamped from its start. The response reports the effective "
            "window and whether clamping occurred. "
            "Optionally counts days whose peak rating is at or above "
            "min_rating."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "region_id": {
                    "type": "string",
                    "description": "Exact region_id, e.g. 'CH-4115'.",
                },
                "from_date": {
                    "type": "string",
                    "description": "ISO date YYYY-MM-DD, inclusive.",
                },
                "to_date": {
                    "type": "string",
                    "description": "ISO date YYYY-MM-DD, inclusive.",
                },
                "min_rating": {
                    "type": "string",
                    "description": (
                        "Optional threshold: low|moderate|considerable|high|very_high."
                    ),
                },
            },
            "required": ["region_id", "from_date", "to_date"],
        },
        handler=_handle_get_danger_history,
    ),
    "list_resorts_in_region": ToolSpec(
        name="list_resorts_in_region",
        description=(
            "List the geocoded ski resorts within one avalanche-warning region."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "region_id": {
                    "type": "string",
                    "description": "Exact region_id, e.g. 'CH-4115'.",
                },
            },
            "required": ["region_id"],
        },
        handler=_handle_list_resorts_in_region,
    ),
    "list_locations_in_region": ToolSpec(
        name="list_locations_in_region",
        description=(
            "List the named weather locations (resort villages, mid-stations "
            "and peaks) within one avalanche-warning region, each with the "
            "short_id that get_location_weather and the /weather/<short_id>/ "
            "page are keyed on. Call this before get_location_weather when "
            "you only have a region."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "region_id": {
                    "type": "string",
                    "description": "Exact region_id, e.g. 'CH-4115'.",
                },
            },
            "required": ["region_id"],
        },
        handler=_handle_list_locations_in_region,
    ),
    "get_location_weather": ToolSpec(
        name="get_location_weather",
        description=(
            "Daily weather for one location on one day — temperature, "
            "precipitation and snowfall, wind, freezing level, sunshine — "
            "as recorded for that day. Keyed on the location's short_id from "
            "list_locations_in_region or a /weather/<short_id>/ URL."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "short_id": {
                    "type": "string",
                    "description": (
                        "The location's eleven-character short_id, e.g. 'Ab3dE_fGh1J'."
                    ),
                },
                "date": {
                    "type": "string",
                    "description": "ISO-8601 date (YYYY-MM-DD). Defaults to today.",
                },
            },
            "required": ["short_id"],
        },
        handler=_handle_get_location_weather,
    ),
    "get_bulletin_metadata": ToolSpec(
        name="get_bulletin_metadata",
        description=(
            "Return provenance metadata for the bulletin covering one region "
            "on one day: issued_at, valid_from/to, next_update_expected, "
            "source_provider (slf/albina/meteofrance), source_url for "
            "citation, and language variants. Call this when you need to "
            "quote the bulletin's freshness or attribute the source."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "region_id": {
                    "type": "string",
                    "description": (
                        "Exact region_id, e.g. 'CH-4115'. Use search_regions "
                        "first if you only have a place name."
                    ),
                },
                "date": {
                    "type": "string",
                    "description": "ISO date YYYY-MM-DD. Defaults to today.",
                },
            },
            "required": ["region_id"],
        },
        handler=_handle_get_bulletin_metadata,
    ),
    "get_bulletin_raw": ToolSpec(
        name="get_bulletin_raw",
        description=(
            "Escape hatch: return the full CAAML v6 payload (wrapped in a "
            "GeoJSON Feature envelope) for one region on one day. Use when "
            "the flattened tools have dropped a field you need — payload "
            "is ~10-30 KB per bulletin, so prefer get_current_conditions "
            "or get_avalanche_problems for the common questions."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "region_id": {
                    "type": "string",
                    "description": (
                        "Exact region_id, e.g. 'CH-4115'. Use search_regions "
                        "first if you only have a place name."
                    ),
                },
                "date": {
                    "type": "string",
                    "description": "ISO date YYYY-MM-DD. Defaults to today.",
                },
            },
            "required": ["region_id"],
        },
        handler=_handle_get_bulletin_raw,
    ),
    "bulk_current_conditions": ToolSpec(
        name="bulk_current_conditions",
        description=(
            "Batched fan-out over get_current_conditions. Prevents 'show me "
            "Valais today' from turning into 20+ sequential MCP round-trips. "
            "Capped at 20 region_ids per call; unknown region_ids come back "
            "per-item as {has_bulletin: false, error: 'unknown_region'} "
            "rather than failing the whole batch."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "region_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Up to 20 region_ids, e.g. ['CH-4115', 'CH-4114']."
                    ),
                    "minItems": 1,
                    "maxItems": _BULK_CURRENT_CONDITIONS_CAP,
                },
                "date": {
                    "type": "string",
                    "description": "ISO date YYYY-MM-DD. Defaults to today.",
                },
            },
            "required": ["region_ids"],
        },
        handler=_handle_bulk_current_conditions,
    ),
    "find_regions_near": ToolSpec(
        name="find_regions_near",
        description=(
            "Reverse geolocation: given (lat, lon, radius_km) return the "
            "covered avalanche-warning regions inside the radius, nearest "
            "first. Use when you have coordinates from a mapping app but "
            "don't know the SLF region slug — search_regions covers the "
            "opposite direction (place name → region). Radius is capped "
            "at 100 km per call."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "lat": {
                    "type": "number",
                    "description": "Latitude in degrees, [-90, 90].",
                    "minimum": -90,
                    "maximum": 90,
                },
                "lon": {
                    "type": "number",
                    "description": "Longitude in degrees, [-180, 180].",
                    "minimum": -180,
                    "maximum": 180,
                },
                "radius_km": {
                    "type": "number",
                    "description": ("Radius bound in kilometres. Capped at 100."),
                    "exclusiveMinimum": 0,
                    "maximum": _FIND_REGIONS_NEAR_RADIUS_CAP_KM,
                },
                "limit": {
                    "type": "integer",
                    "description": ("Maximum results (nearest first). Default 10."),
                    "minimum": 1,
                },
            },
            "required": ["lat", "lon", "radius_km"],
        },
        handler=_handle_find_regions_near,
    ),
    "get_danger_trend": ToolSpec(
        name="get_danger_trend",
        description=(
            "Return the danger rating series for one region over the "
            "trailing N days plus a computed trend layer: direction "
            "(rising / stable / falling), most recent change_point, and "
            "current_streak (trailing days at the current peak rating). "
            "Answers 'is danger rising or falling in Verbier?' in one "
            "call. Default window 14 days; cap 90 days."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "region_id": {
                    "type": "string",
                    "description": "Exact region_id, e.g. 'CH-4115'.",
                },
                "days": {
                    "type": "integer",
                    "description": (
                        "Trailing window length in days. Default 14, cap 90."
                    ),
                    "minimum": 1,
                    "maximum": _TREND_MAX_DAYS,
                },
            },
            "required": ["region_id"],
        },
        handler=_handle_get_danger_trend,
    ),
    "get_regional_snapshot": ToolSpec(
        name="get_regional_snapshot",
        description=(
            "Return a per-region peak-danger snapshot for every region in a "
            "country or major-region scope that gets a bulletin of its own, "
            "plus a scope-level summary — "
            "answers 'where should I go?' in one call instead of an N-region "
            "fan-out over get_current_conditions. Exactly one of 'country' "
            "or 'major_region_id' is required. Sourced from RegionDayRating "
            "(the same peak-rating table get_danger_history, "
            "get_danger_trend, and the map choropleth read from), not a "
            "per-region bulletin scan. A listed region with no bulletin "
            "today has has_bulletin false; count_with_bulletin counts the "
            "regions that have one."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "country": {
                    "type": "string",
                    "description": (
                        "ISO-3166-1 alpha-2 country code, e.g. 'CH'. Mutually "
                        "exclusive with major_region_id."
                    ),
                },
                "major_region_id": {
                    "type": "string",
                    "description": (
                        "A MajorRegion prefix, e.g. 'CH-4'. Mutually "
                        "exclusive with country."
                    ),
                },
                "date": {
                    "type": "string",
                    "description": "ISO date YYYY-MM-DD. Defaults to today.",
                },
            },
        },
        handler=_handle_get_regional_snapshot,
    ),
    "list_regions": ToolSpec(
        name="list_regions",
        description=(
            "List every avalanche-warning micro-region Snowdesk knows about, "
            "optionally filtered by country and/or provider (filters are "
            "ANDed). Runs with no arguments to return the full reference "
            "list (~150-300 rows). Response constants are UPPER CASE "
            "(kind: 'MICRO', provider: 'SLF'/'ALBINA'/'METEOFRANCE') — "
            "inputs are matched case-insensitively."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "country": {
                    "type": "string",
                    "description": (
                        "ISO-3166-1 alpha-2 country code: CH, AT, IT, or FR. "
                        "Matched case-insensitively."
                    ),
                },
                "provider": {
                    "type": "string",
                    "description": (
                        "Source provider: SLF, ALBINA, or METEOFRANCE. "
                        "Matched case-insensitively."
                    ),
                },
            },
        },
        handler=_handle_list_regions,
    ),
    "region_info": ToolSpec(
        name="region_info",
        description=(
            "Return full reference-data metadata for one micro-region: its "
            "EAWS parent hierarchy (major/sub region prefix and name), "
            "source provider, geocoded resorts, a computed bounding box, "
            "its RegionDayRating coverage window, and a static published "
            "issue schedule. Response constants are UPPER CASE (e.g. "
            "source_provider: 'SLF')."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "region_id": {
                    "type": "string",
                    "description": "Exact region_id, e.g. 'CH-4115'.",
                },
            },
            "required": ["region_id"],
        },
        handler=_handle_region_info,
    ),
    "show_danger_map": ToolSpec(
        name="show_danger_map",
        description=(
            "Show an interactive map of the day's peak avalanche danger "
            "rating for every warning region in a country or major region "
            "that gets a bulletin of its own. "
            "Use when the user wants to see conditions on a map. Exactly one "
            "of 'country' or 'major_region_id' is required. Returns the same "
            "per-region snapshot as get_regional_snapshot, with a bulletin "
            "page URL per region."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **_SCOPE_PROPERTIES,
                "date": {
                    "type": "string",
                    "description": "ISO date YYYY-MM-DD. Defaults to today.",
                },
            },
        },
        handler=_handle_show_danger_map,
        meta={"ui": {"resourceUri": DANGER_MAP_URI}},
    ),
    "get_danger_map_geometry": ToolSpec(
        name="get_danger_map_geometry",
        description=(
            "Return the warning-region boundaries for a country or major "
            "region as GeoJSON. Called by the danger-map view, not the model."
        ),
        input_schema={
            "type": "object",
            "properties": _SCOPE_PROPERTIES,
        },
        handler=_handle_get_danger_map_geometry,
        meta={"ui": {"resourceUri": DANGER_MAP_URI, "visibility": ["app"]}},
    ),
}
