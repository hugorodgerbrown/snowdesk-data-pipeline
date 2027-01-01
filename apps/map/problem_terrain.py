"""
apps/map/problem_terrain.py — every region's problem-terrain rules (SNOW-1194).

SNOW-979 painted one region's steep ground by its bulletin, with the rules
carried in that region's sheet. Clicking from region to region repainted
one at a time, and Hugo found it choppy (22 Oct), so the layer — the
layers menu's "Highlight problem terrain" row — paints every region at
once, and this feed is where the map gets every region's rules from:

    GET /api/problem-terrain/?d=2026-04-27

    {
      "date": "2026-04-27",
      "bulletins": {"<bulletin_id>": [rule, …], …},
      "regions": {"CH-4115": "<bulletin_id>", …},
      "core_zones": {"<bulletin_id>": {"level": 2.333, "aspects": [7, 0, 1],
                                       "elevation": 2200, "above": true,
                                       "source": "bulletin"}, …}
    }

The rules are grouped by bulletin, because one Swiss bulletin covers many
micro-regions: a day is a few dozen rule lists, not 149. Each region gets
the issue its own page and sheet show — the latest forecasting the day,
the pick the shared rule (``apps.bulletins.services.selection``) makes —
so the map and the text cannot describe different issues. That is almost
always the issue that rated the day (``RegionDayRating.source_bulletin``,
whose render model comes with the rating); a newer issue whose build
failed is never rated, so there the page's pick is used instead. The rules
themselves are the service's, stored with the render model
(``derived.terrain_rules``, SNOW-1341), so the feed computes nothing. A
region with a bulletin but no rules (a low day, a favourable situation) is
still listed, with an empty list: the client classes its steep ground as
undescribed and leaves it clear. A region with no bulletin that day, or none that
built (SNOW-1368: a failed build describes nothing, so classing its steep
ground as undescribed would claim the bulletin named nothing there), is
left out, and keeps its danger colour.

``core_zones`` (SNOW-1719) gives each bulletin's danger as a continuous
number with its one critical height and set of critical aspects (an empty
list is every aspect), stored as ``derived.core_zone``. A bulletin with no
zone — wet or gliding snow at its worst, or a zone that cannot be placed —
has no key, and the map paints its regions from the rules. ``source`` is
``"default_level_1"`` where the zone is the SLABS paper's, not SLF's. Since
SNOW-1720 the map rates a region with a zone by the SLABS model
(``track/slabs.py``, ``static/js/slabs_core.js``) up to danger level 3+.

Empty unless the terrain-class tiles are configured, and only the
countries those tiles cover (``TERRAIN_COUNTRIES``): a rule for ground
the map cannot paint is a promise nothing keeps.

The URL carries the date, so a response is safe to cache publicly for the
same five minutes as ``/api/ratings/``.

SNOW-1374 put every control that turns the layer on behind a waffle flag;
SNOW-1377 took it off, and the layer is on by default wherever the
terrain-class tiles are configured.
"""

from __future__ import annotations

import logging
import re
from datetime import date
from typing import Any

from django.conf import settings
from django.db.models import Sum
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.utils import timezone
from django.utils.cache import patch_cache_control
from django.views.decorators.vary import vary_on_headers

from apps.bulletins.models import Bulletin, RegionBulletin, RegionDayRating
from apps.bulletins.services.render_model import RENDER_MODEL_VERSION
from apps.core.json_body import body_response
from apps.ingest.public import CoreZone, TerrainRule, derived_of
from apps.map.models import FeedBody
from apps.map.services.feed_bodies import MapFeed, required_day, stored_body, tables
from apps.public.bulletin_panels import get_render_model
from track.slabs import model_applies

logger = logging.getLogger(__name__)

# The countries the bulletin's terrain layer paints: Switzerland, whose SLF
# rules it reads. Since SNOW-1459 the terrain-class tiles reach the Alps,
# but ALBINA's and Météo-France's rules need their own ticket, so every
# other region still gets no rules — and its sheet no switch.
TERRAIN_COUNTRIES = frozenset({"CH"})

# Seconds a browser may reuse a day's answer before it asks again.
_CACHE_TTL_S = 300

# What reading a bulletin's rules needs (``get_render_model`` and its id),
# on the bulletin itself and through a rating's ``source_bulletin``.
_RULE_FIELDS_OWN = ("bulletin_id", "render_model", "render_model_version")
_RULE_FIELDS = tuple(f"source_bulletin__{name}" for name in _RULE_FIELDS_OWN)


def bulletin_terrain_rules(bulletin: Bulletin) -> list[TerrainRule]:
    """Return one bulletin's problems as terrain rules.

    Args:
        bulletin: The issue to read.

    Returns:
        Its rules, possibly empty.

    """
    # The rules the service stored with the model (SNOW-1341). A stale row
    # reads as the version-0 sentinel, which carries none — and describes
    # no ground, as before.
    rules: list[TerrainRule] = derived_of(get_render_model(bulletin))["terrain_rules"]
    return rules


def bulletin_core_zone(bulletin: Bulletin) -> CoreZone | None:
    """Return one bulletin's core zone, as the service stored it (SNOW-1719).

    Args:
        bulletin: The issue to read.

    Returns:
        Its danger and core zone, or None when it has none.

    """
    zone: CoreZone | None = derived_of(get_render_model(bulletin)).get("core_zone")
    return zone


def problem_terrain_key(
    rules: list[TerrainRule] | None, zone: CoreZone | None = None
) -> dict[str, Any]:
    """Return what a problem-terrain colour key lists.

    The region sheet's key lists only what its bulletin can paint today;
    the map legend's key covers every region, so it lists everything
    (``rules=None``). A region the SLABS model rates (SNOW-1720) is painted
    in the model's two classes; any other region's described slopes are all
    painted the high one, whatever the problem's level (SNOW-1769).

    Args:
        rules: One bulletin's rules, or None for the whole scale.
        zone: The same bulletin's core zone, if it has one.

    Returns:
        ``described`` — whether slopes a rule describes can show;
        ``undecided`` — whether the undecided grey can show;
        ``slabs`` — whether the model's elevated and high can show.

    """
    if rules is not None and model_applies(zone):
        return {"described": False, "undecided": False, "slabs": True}
    if rules is None:
        return {"described": True, "undecided": True, "slabs": True}
    return {
        "described": any(r["decided"] for r in rules),
        "undecided": any(not r["decided"] for r in rules),
        "slabs": False,
    }


# The filter that keeps a query to the regions the terrain tiles cover.
_COVERED = {"region__subregion__major__country__in": TERRAIN_COUNTRIES}


def _rated_bulletins(target_date: date) -> dict[str, Bulletin]:
    """Return each covered region's rated bulletin for a day, rules loaded.

    Args:
        target_date: The day.

    Returns:
        ``{region_id: RegionDayRating.source_bulletin}`` for every rated
        region, each bulletin loaded with only what its rules need.

    """
    rated: dict[str, Bulletin] = {}
    for rating in (
        RegionDayRating.objects.filter(
            **_COVERED, date=target_date, source_bulletin__isnull=False
        )
        .select_related("region", "source_bulletin")
        .only("region", "source_bulletin", "region__region_id", *_RULE_FIELDS)
    ):
        if rating.source_bulletin is not None:
            rated[rating.region.region_id] = rating.source_bulletin
    return rated


def _page_picks(target_date: date, rated: dict[str, Bulletin]) -> dict[str, int]:
    """Return each covered region's page pick for a day, as a bulletin pk.

    The pick ``select_default_issue`` makes — the latest issue forecasting
    the day that built (SNOW-1368) — read from the day's links as ids, start
    times and render-model versions only. A tie with the rated issue is the
    rated issue: the page's pick is one of the latest, and the rating named
    one of them. A region none of whose issues built is left out, so the
    map keeps its danger colour rather than paint its steep ground as
    described by nothing.

    Args:
        target_date: The day.
        rated: ``_rated_bulletins`` for the day.

    Returns:
        ``{region_id: bulletin pk}`` for every region with a built bulletin.

    """
    latest: dict[str, tuple[Any, int]] = {}
    for region_id, pk, valid_from, version in RegionBulletin.objects.filter(
        **_COVERED, bulletin__target_date=target_date
    ).values_list(
        "region__region_id",
        "bulletin_id",
        "bulletin__valid_from",
        "bulletin__render_model_version",
    ):
        # The threshold ``is_built`` reads, on the values already fetched.
        if version < RENDER_MODEL_VERSION:
            continue
        source = rated.get(region_id)
        held = latest.get(region_id)
        if (
            held is None
            or valid_from > held[0]
            or (valid_from == held[0] and source is not None and pk == source.pk)
        ):
            latest[region_id] = (valid_from, pk)
    return {region_id: pk for region_id, (_, pk) in latest.items()}


def build_problem_terrain_payload(target_date: date) -> dict[str, Any]:
    """Return every covered region's rules for one day, grouped by bulletin.

    Two queries, a third only when a region's rating and its page disagree.
    The day's ratings with the bulletin that rated each
    (``RegionDayRating.source_bulletin``), its CAAML deferred; and the
    day's region↔bulletin links, as ids and start times only. A region's
    issue is the one its page shows — the latest forecasting the day that
    built, the pick ``select_default_issue`` makes (SNOW-1368) — which is
    its rated bulletin, a rating naming only a built issue, unless that
    rating has not yet been recomputed for a newer built one or the day has
    no rating at all. Those few are loaded by id. A region with no built
    issue is left out. Each issue's rules and core zone are read from its
    render model's ``derived`` block.

    Args:
        target_date: The day the map is showing.

    Returns:
        ``{"date", "bulletins": {id: rules}, "regions": {region_id: id},
        "core_zones": {id: zone}}``, a bulletin with no zone left out of
        ``core_zones``.

    """
    payload: dict[str, Any] = {
        "date": target_date.isoformat(),
        "bulletins": {},
        "regions": {},
        "core_zones": {},
    }
    if not settings.TERRAIN_CLASS_TILE_URL:
        return payload

    rated = _rated_bulletins(target_date)
    picks = _page_picks(target_date, rated)
    loaded = {b.pk: b for b in rated.values()}
    missing = set(picks.values()) - loaded.keys()
    if missing:
        loaded.update(
            (b.pk, b)
            for b in Bulletin.objects.filter(pk__in=missing).only(*_RULE_FIELDS_OWN)
        )

    rules_by_id: dict[str, list[TerrainRule]] = {}
    zones_by_id: dict[str, CoreZone] = {}
    regions: dict[str, str] = {}
    for region_id in sorted(picks):
        selected = loaded[picks[region_id]]
        key = str(selected.bulletin_id)
        if key not in rules_by_id:
            rules_by_id[key] = bulletin_terrain_rules(selected)
            zone = bulletin_core_zone(selected)
            if zone is not None:
                zones_by_id[key] = zone
        regions[region_id] = key
    payload["bulletins"] = rules_by_id
    payload["regions"] = regions
    payload["core_zones"] = zones_by_id
    return payload


def _fingerprint(day: date | None, country: str) -> str:
    """Return the fingerprint of every table one day's answer reads.

    The day's ratings and links, and the bulletins behind both. A render
    model is rebuilt by an ``UPDATE`` that leaves ``updated_at`` alone, so
    the bulletins' model versions are summed as well.

    Args:
        day: The day the map shows.
        country: Unused: the feed has one answer for every country.

    Returns:
        The fingerprint.

    """
    day = required_day(day)
    bulletins = Bulletin.objects.filter(target_date=day) | Bulletin.objects.filter(
        pk__in=RegionDayRating.objects.filter(date=day).values("source_bulletin")
    )
    versions = bulletins.aggregate(total=Sum("render_model_version"))["total"]
    found = tables(
        RegionDayRating.objects.filter(date=day),
        RegionBulletin.objects.filter(bulletin__target_date=day),
        bulletins,
    )
    return f"{found}|{versions}"


def _release() -> str:
    """Return what outdates every day at once, settled ones included.

    Returns:
        The render model this release reads, and whether the tiles are on.

    """
    tiles = "on" if settings.TERRAIN_CLASS_TILE_URL else "off"
    return f"-{RENDER_MODEL_VERSION}-{tiles}"


PROBLEM_TERRAIN_FEED = MapFeed(
    name=FeedBody.Feed.PROBLEM_TERRAIN,
    # The version its cache key had reached: v2 core zones (SNOW-1719).
    version=2,
    build=lambda day, country: (
        build_problem_terrain_payload(required_day(day)),
        None,
    ),
    fingerprint=_fingerprint,
    is_empty=lambda payload: not payload["regions"],
    day_countries=("",),
    release=_release,
)


@vary_on_headers("Accept-Encoding")
def problem_terrain(request: HttpRequest) -> HttpResponse:
    """Return every covered region's problem-terrain rules for one day.

    Query parameters:
        d (optional): ``YYYY-MM-DD``, the day the map shows. Defaults to
            today. Anything else is a 400, as ``/api/ratings/``.

    Args:
        request: The incoming GET request.

    Returns:
        The payload ``build_problem_terrain_payload`` describes.

    """
    raw = request.GET.get("d")
    if raw:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
            return JsonResponse({"error": "malformed date"}, status=400)
        try:
            target_date = date.fromisoformat(raw)
        except ValueError:
            return JsonResponse({"error": "malformed date"}, status=400)
    else:
        target_date = timezone.localdate()

    row = stored_body(PROBLEM_TERRAIN_FEED, target_date)
    response = body_response(request, row.json_body())
    # On the answer, not the view: an error must not be cached (SNOW-1789).
    patch_cache_control(response, public=True, max_age=_CACHE_TTL_S)
    return response
