"""
apps/mcp_server/place_tools.py — the ops MCP server's place tools (SNOW-1608).

Two tools that let a staff account list a ski village as a **place** — a
named point search finds and the map flies to, with nothing promised beyond
its region's bulletin and a borrowed forecast — and take one away again:

* ``create_place`` — **writes.** Lists a ``Location`` of kind ``VILLAGE``
  with ``listed`` set, at a coordinate. The avalanche region comes from the
  point; a point in no region, or one whose region is in another country
  than the one given, is refused. A place buys no weather fetch
  (``Location.objects.fetched()`` does not reach it).
* ``remove_place`` — **writes.** Clears ``listed``. The row is never
  deleted: a reader who saved the place keeps it as their own pin, with the
  same name and point. A place a resort now pins is refused — it is the
  resort's, and ``retire_resort`` is the way to take that away.

SNOW-1609 adds the review of the bulk import's queue (``PlaceCandidate``,
loaded by ``import_place_candidates``), in batches of about fifty a region:

* ``next_place_candidates`` — **reads.** The next pending candidates in a
  micro-, sub- or major region, each with its point, region, nearest lift
  and resort match (score, band and reason), and how many are left and how
  many were left out as matching a resort.
* ``list_excluded_place_candidates`` — **reads.** Those left out (90+).
* ``review_place_candidates`` — **writes.** Approve, rename or drop each
  candidate of a batch. An approval lists the place through the same helper
  as ``create_place`` (``_list_place``), with its OSM id and alternate names.

SNOW-1610 adds the review of readers' suggestions for places
(``PlaceSuggestion``, sent from a place's sheet), through
``apps.locations.services.place_suggestions`` as the admin does:

* ``list_place_suggestions`` — **reads.** The open suggestions (or those of
  another status), newest first, each with its place, fact, value, source
  and sender — staff-only, so the sender is named.
* ``check_place_suggestion`` — **writes.** Accept one: the fact's checked
  value; a "Not a ski village?" takes the place off the list.
* ``reject_place_suggestion`` — **writes.** Turn one down; its sender is
  emailed.

All follow ``apps.mcp_server.resort_tools``: preview first (``commit``
false writes nothing), then commit; a ``source`` is required and every
write records one admin ``LogEntry`` against the staff account, plus a
WARNING log line carrying ids only. Curating a place into a resort is
``create_resort`` with ``place``. Merged into the ops catalogue by
``apps.mcp_server.ops_tools``, so the tools are staff-only.

See docs/decisions/a-place-is-listed-before-it-is-curated.md.
"""

from __future__ import annotations

import logging
from typing import Any

from django.contrib.admin.models import ADDITION, CHANGE, LogEntry
from django.db import transaction

from apps.locations.models import Location, PlaceCandidate, PlaceSuggestion
from apps.locations.services import place_suggestions
from apps.locations.services.place_candidates import band
from apps.locations.services.places import PlaceIsCurated, unlist_place
from apps.mcp_server.resort_tools import (
    _COMMIT_SCHEMA,
    _SOURCE_SCHEMA,
    _commit,
    _coordinate,
    _source,
)
from apps.mcp_server.tools import ToolError, ToolSpec, _require_str
from apps.regions.models import MajorRegion, MicroRegion, SubRegion
from apps.regions.services.point_match import region_for_point, regions_for_points
from apps.regions.services.resort_edit import nearby_resorts

logger = logging.getLogger(__name__)

# How long a place's name may be: the column's own limit.
MAX_NAME_LENGTH: int = Location._meta.get_field("name").max_length or 0


def _audit(actor: Any, location: Location, action_flag: int, message: str) -> LogEntry:
    """Record one place write in the admin log and the application log.

    Args:
        actor: The staff user who made the change.
        location: The place written (already saved).
        action_flag: ``ADDITION`` or ``CHANGE``.
        message: What changed and why, as the History page should read it.

    Returns:
        The new ``LogEntry``.

    """
    entry: LogEntry = LogEntry.objects.log_actions(
        user_id=actor.pk,
        queryset=[location],
        action_flag=action_flag,
        change_message=message,
        single_object=True,
    )
    logger.warning(
        "ops_mcp: user id=%s %s place %s (admin log entry %s)",
        actor.pk,
        "created" if action_flag == ADDITION else "removed",
        location.short_id,
        entry.pk,
    )
    return entry


def _region(latitude: float, longitude: float, country: str) -> MicroRegion:
    """Return the region a new place lies in, its country checked.

    Raises:
        ToolError: No region contains the point, or it is in another country.

    """
    return _check_region(
        region_for_point(latitude, longitude), latitude, longitude, country
    )


def _check_region(
    found: MicroRegion | None, latitude: float, longitude: float, country: str
) -> MicroRegion:
    """Return the region a point was found in, its country checked.

    Shared by ``create_place`` (one point) and ``review_place_candidates``
    (a batch, resolved at once with ``regions_for_points``).

    Raises:
        ToolError: No region contains the point, or it is in another country.

    """
    if found is None:
        raise ToolError(
            f"No avalanche region contains ({latitude:.5f}, {longitude:.5f}); "
            "check the coordinate."
        )
    region = MicroRegion.objects.select_related("subregion__major").get(pk=found.pk)
    actual = str(region.subregion.major.country).upper()
    if actual != country:
        raise ToolError(
            f"({latitude:.5f}, {longitude:.5f}) is in {region.name} "
            f"({region.region_id}), in {actual}, not {country}; check the "
            "coordinate or the country."
        )
    return region


def _similar(name: str, latitude: float, longitude: float) -> list[dict[str, Any]]:
    """Return the resorts and places a new place at this point may repeat.

    Resorts within ``nearby_resorts``' radius, and places of the same name.
    Listed for the operator to judge, never refused on: two villages may
    share a name.

    """
    found: list[dict[str, Any]] = [
        {
            "kind": "resort",
            "name": near.resort.name,
            "slug": near.resort.slug,
            "distance_km": round(near.distance_km, 2),
        }
        for near in nearby_resorts(latitude, longitude)
    ]
    found += [
        {"kind": "place", "name": place.name, "short_id": place.short_id}
        for place in Location.objects.places().filter(name__iexact=name)
    ]
    return found


def _list_place(
    name: str,
    latitude: float,
    longitude: float,
    region: MicroRegion,
    *,
    source: str,
    actor: Any,
    osm_id: str | None = None,
    alt_names: list[str] | None = None,
) -> tuple[Location, LogEntry]:
    """Create a listed village at a checked point and audit it.

    The one way a place is listed, by ``create_place`` and by an approval in
    ``review_place_candidates``. The caller holds the transaction and has
    checked the region (``_check_region``).

    Args:
        name: The place's name.
        latitude: Its latitude.
        longitude: Its longitude.
        region: The region it lies in, already checked.
        source: Where it comes from; recorded with it.
        actor: The staff user listing it.
        osm_id: The OpenStreetMap element it was imported from, if any.
        alt_names: Other names search finds it by.

    Returns:
        The new place and its ``LogEntry``.

    """
    place = Location.objects.create(
        name=name,
        kind=Location.KIND.VILLAGE,
        listed=True,
        latitude=latitude,
        longitude=longitude,
        osm_id=osm_id,
        alt_names=list(alt_names or []),
    )
    imported = f" OpenStreetMap {osm_id}." if osm_id else ""
    entry = _audit(
        actor,
        place,
        ADDITION,
        f"Listed as a place via the ops MCP server in {region.region_id} at "
        f"({latitude}, {longitude}).{imported} Source: {source}",
    )
    return place, entry


def create_place(
    name: str,
    latitude: float,
    longitude: float,
    country: str,
    source: str,
    commit: bool,
    actor: Any,
) -> dict[str, Any]:
    """Preview or commit a new place — a listed village — at a coordinate.

    Args:
        name: The village's name.
        latitude: Its latitude (WGS-84).
        longitude: Its longitude (WGS-84).
        country: The ISO alpha-2 country it is in, checked against its region.
        source: Where the place comes from; recorded with it.
        commit: False to preview, True to write.
        actor: The staff user creating it.

    Returns:
        ``name``, ``latitude``, ``longitude``, ``country``, ``region_id``,
        ``region_name``, ``similar``, ``short_id`` (once committed),
        ``committed``, ``log_entry_id`` and ``summary``.

    Raises:
        ToolError: The point is in no region or in another country.

    """
    region = _region(latitude, longitude, country)
    similar = _similar(name, latitude, longitude)
    preview: dict[str, Any] = {
        "name": name,
        "latitude": latitude,
        "longitude": longitude,
        "country": country,
        "region_id": region.region_id,
        "region_name": region.name,
        "similar": similar,
    }
    if not commit:
        warning = (
            f" {len(similar)} resort(s) or place(s) nearby or of that name — "
            "check them first."
            if similar
            else ""
        )
        return {
            **preview,
            "short_id": None,
            "committed": False,
            "log_entry_id": None,
            "summary": (
                f"Preview: {name} would be listed as a village in {region.name} "
                f"({region.region_id}), {country}. It gets no weather fetch of "
                f"its own.{warning}"
            ),
        }
    with transaction.atomic():
        place, entry = _list_place(
            name, latitude, longitude, region, source=source, actor=actor
        )
    return {
        **preview,
        "short_id": place.short_id,
        "url": place.get_absolute_url(),
        "committed": True,
        "log_entry_id": entry.pk,
        "summary": (
            f"Listed {name} in {region.name} ({region.region_id}), short id "
            f"{place.short_id}."
        ),
    }


def remove_place(
    short_id: str, source: str, commit: bool, actor: Any
) -> dict[str, Any]:
    """Preview or commit taking a place off the list.

    Clears ``listed`` and nothing else: the row stays, so a reader who saved
    the place keeps it as their own pin. It leaves search, the map, its sheet
    and its page for everyone else.

    Args:
        short_id: The place's short id.
        source: Why; recorded with the change.
        commit: False to preview, True to write.
        actor: The staff user making the change.

    Returns:
        ``short_id``, ``name``, ``saved_by`` (how many readers saved it),
        ``committed``, ``log_entry_id`` and ``summary``.

    Raises:
        ToolError: No listed place has that short id, or a resort now pins it.

    """
    location = Location.objects.filter(short_id=short_id, listed=True).first()
    if location is None:
        raise ToolError(f"No listed place has short id {short_id!r}.")
    if not Location.objects.places().filter(pk=location.pk).exists():
        resort = location.pinned_resorts.first() or next(
            (link.resort for link in location.resort_locations.all()), None
        )
        named = f" {resort.name} (slug {resort.slug})" if resort is not None else ""
        raise ToolError(
            f"{location.name} is now the resort{named}, not a place; use "
            "retire_resort to take it off the map."
        )
    saved_by = location.favourites.count()
    preview: dict[str, Any] = {
        "short_id": location.short_id,
        "name": location.name,
        "saved_by": saved_by,
    }
    kept = (
        f" {saved_by} reader(s) who saved it keep it as their own pin."
        if saved_by
        else ""
    )
    if not commit:
        return {
            **preview,
            "committed": False,
            "log_entry_id": None,
            "summary": (
                f"Preview: {location.name} would leave search and the map; "
                f"the row is kept.{kept}"
            ),
        }
    with transaction.atomic():
        # The shared step (apps.locations.services.places, SNOW-1610): it
        # re-checks under the row lock set_resort_pin(place=…) takes, and
        # drops an approved candidate so a refresh never re-lists it.
        try:
            locked = unlist_place(location)
        except PlaceIsCurated as exc:
            raise ToolError(
                f"{location.name} became a resort while this ran; use "
                "retire_resort to take it off the map."
            ) from exc
        entry = _audit(
            actor,
            locked,
            CHANGE,
            f"Removed from the places list via the ops MCP server. Source: {source}",
        )
    return {
        **preview,
        "committed": True,
        "log_entry_id": entry.pk,
        "summary": f"Removed {location.name} from the places list.{kept}",
    }


# ---------------------------------------------------------------------------
# The place-candidate review (SNOW-1609)
# ---------------------------------------------------------------------------

# How many candidates one batch may hold, and how many by default.
MAX_BATCH = 200
DEFAULT_BATCH = 50
# The actions a decision may take.
ACTIONS = ("approve", "rename", "drop")
NO_LIFT = "No lift mapped within 10 km"


def _region_name(region_id: str) -> str:
    """Return the name of a micro-, sub- or major region, by its id.

    Raises:
        ToolError: No region has that id.

    """
    micro = MicroRegion.objects.filter(region_id__iexact=region_id).first()
    if micro is not None:
        return micro.name
    for model in (SubRegion, MajorRegion):
        found = model.objects.filter(prefix__iexact=region_id).first()
        if found is not None:
            return str(found.name_en or found.name_native)
    raise ToolError(
        f"No avalanche region has id {region_id!r}; give a micro-region "
        "(CH-4115), sub-region (CH-41) or major region (CH-4)."
    )


def _band_label(candidate: PlaceCandidate) -> str:
    """Return how a candidate's band reads in a batch."""
    resort = candidate.matched_resort.name if candidate.matched_resort else ""
    return {
        "MATCHED": f"Matches {resort}",
        "LIKELY": f"Likely already {resort}",
        "POSSIBLE": f"Possibly {resort}",
    }.get(band(candidate.match_score), "New")


def _candidate_row(candidate: PlaceCandidate) -> dict[str, Any]:
    """Return one candidate as a batch shows it."""
    region = candidate.micro_region
    resort = candidate.matched_resort
    lift = (
        f"{candidate.nearest_lift_name}, {candidate.nearest_lift_m:,} m"
        if candidate.nearest_lift_m is not None
        else NO_LIFT
    )
    candidate_band = band(candidate.match_score)
    return {
        "osm_id": candidate.osm_id,
        "name": candidate.name,
        "alt_names": candidate.alt_names,
        "latitude": candidate.latitude,
        "longitude": candidate.longitude,
        "settlement": candidate.settlement,
        "region_id": region.region_id,
        "region_name": region.name,
        "country": str(region.subregion.major.country).upper(),
        "nearest_lift": lift,
        "qualified_by": candidate.qualified_by,
        "match_score": candidate.match_score,
        "band": candidate_band,
        "band_label": _band_label(candidate),
        "matched_resort": (
            {"name": resort.name, "slug": resort.slug} if resort is not None else None
        ),
        "match_reason": candidate.match_reason,
        "default_action": "drop"
        if candidate_band in ("MATCHED", "LIKELY")
        else "approve",
    }


def _in_region(region_id: str) -> Any:
    """Return the candidates under a region, their region and resort joined."""
    return PlaceCandidate.objects.in_region(region_id).select_related(
        "micro_region__subregion__major", "matched_resort"
    )


def next_place_candidates(region_id: str, limit: int) -> dict[str, Any]:
    """Return the next batch of pending candidates in a region. Writes nothing.

    Args:
        region_id: A micro-, sub- or major-region id.
        limit: How many to return.

    Returns:
        ``region_id``, ``region_name``, ``candidates``, ``remaining`` (every
        pending one in the region, this batch included), ``excluded`` (left
        out as matching a resort) and ``summary``.

    Raises:
        ToolError: No region has that id.

    """
    name = _region_name(region_id)
    candidates = _in_region(region_id)
    pending = candidates.filter(status=PlaceCandidate.STATUS.PENDING)
    batch = list(pending.order_by("micro_region__region_id", "name", "osm_id")[:limit])
    remaining = pending.count()
    excluded = candidates.filter(status=PlaceCandidate.STATUS.MATCHED).count()
    left_out = (
        f" {excluded} left out as matching a resort; "
        "list_excluded_place_candidates lists them."
        if excluded
        else ""
    )
    return {
        "region_id": region_id,
        "region_name": name,
        "candidates": [_candidate_row(candidate) for candidate in batch],
        "remaining": remaining,
        "excluded": excluded,
        "summary": (
            f"{len(batch)} of {remaining} pending candidate(s) in {name} "
            f"({region_id}).{left_out}"
        ),
    }


def list_excluded_place_candidates(region_id: str, limit: int) -> dict[str, Any]:
    """Return the candidates left out of a region's batches. Writes nothing.

    Args:
        region_id: A micro-, sub- or major-region id.
        limit: How many to return.

    Returns:
        ``region_id``, ``region_name``, ``candidates`` (each with its matched
        resort, score and reason), ``excluded`` and ``summary``.

    Raises:
        ToolError: No region has that id.

    """
    name = _region_name(region_id)
    matched = _in_region(region_id).filter(status=PlaceCandidate.STATUS.MATCHED)
    batch = list(matched.order_by("-match_score", "name", "osm_id")[:limit])
    excluded = matched.count()
    return {
        "region_id": region_id,
        "region_name": name,
        "candidates": [_candidate_row(candidate) for candidate in batch],
        "excluded": excluded,
        "summary": (
            f"{excluded} candidate(s) in {name} ({region_id}) left out as matching "
            "a resort. Approve one with override: true in review_place_candidates."
        ),
    }


def _refusal(
    candidate: PlaceCandidate, decision: dict[str, Any], taken: set[str]
) -> str | None:
    """Return why a decision cannot be made, or None when it can."""
    status = candidate.status
    if status == PlaceCandidate.STATUS.APPROVED:
        listed = candidate.location.short_id if candidate.location else "a place"
        return f"already approved, as {listed}"
    if decision["action"] == "drop":
        return None
    if status == PlaceCandidate.STATUS.MATCHED and not decision["override"]:
        resort = (
            candidate.matched_resort.name if candidate.matched_resort else "a resort"
        )
        return (
            f"matches {resort} ({candidate.match_score}); pass override: true "
            "to approve it"
        )
    if status == PlaceCandidate.STATUS.DROPPED:
        # The user scope: a dropped candidate is never listed. ``override``
        # is for a resort match only.
        return "was dropped, and a dropped candidate is never listed"
    if candidate.osm_id in taken:
        return "a place with that OpenStreetMap id is already listed"
    return None


def _plan_review(
    decisions: list[dict[str, Any]], *, lock: bool = False
) -> list[tuple[dict[str, Any], PlaceCandidate | None, MicroRegion | None, str]]:
    """Resolve each decision: its candidate, its checked region and any refusal.

    Args:
        decisions: The checked decisions.
        lock: Lock the batch's candidates (``select_for_update``) — the
            commit path, inside its transaction, so a concurrent or retried
            commit waits and then sees the status and taken OSM ids the
            first one wrote, refusing that row rather than failing the
            whole batch on the unique ``osm_id``.

    """
    queryset = PlaceCandidate.objects.filter(
        osm_id__in=[d["osm_id"] for d in decisions]
    ).select_related("micro_region__subregion__major", "matched_resort", "location")
    if lock:
        queryset = queryset.select_for_update(of=("self",))
    candidates = {candidate.osm_id: candidate for candidate in queryset}
    taken = set(
        Location.objects.filter(osm_id__in=list(candidates)).values_list(
            "osm_id", flat=True
        )
    )
    found = regions_for_points(
        [
            (c.latitude, c.longitude)
            for c in (candidates.get(d["osm_id"]) for d in decisions)
            if c is not None
        ]
    )
    regions = iter(found)
    plan: list[
        tuple[dict[str, Any], PlaceCandidate | None, MicroRegion | None, str]
    ] = []
    for decision in decisions:
        candidate = candidates.get(decision["osm_id"])
        if candidate is None:
            plan.append(
                (decision, None, None, "no candidate has that OpenStreetMap id")
            )
            continue
        point_region = next(regions)
        reason = _refusal(candidate, decision, {str(t) for t in taken})
        region: MicroRegion | None = None
        if reason is None and decision["action"] != "drop":
            country = str(candidate.micro_region.subregion.major.country).upper()
            try:
                region = _check_region(
                    point_region, candidate.latitude, candidate.longitude, country
                )
            except ToolError as exc:
                reason = str(exc)
        plan.append((decision, candidate, region, reason or ""))
    return plan


def _decision_row(
    decision: dict[str, Any], candidate: PlaceCandidate | None, reason: str
) -> dict[str, Any]:
    """Return one decision as the review reports it."""
    name = decision.get("name") or (candidate.name if candidate else "")
    return {
        "osm_id": decision["osm_id"],
        "action": decision["action"],
        "name": name,
        "refused": reason or None,
        "short_id": None,
    }


def review_place_candidates(
    decisions: list[dict[str, Any]], source: str, commit: bool, actor: Any
) -> dict[str, Any]:
    """Preview or commit a batch of decisions on place candidates.

    An approval (or a rename, which is an approval under another name) lists
    the candidate as a village through ``_list_place``, with its OSM id and
    alternate names, and marks it approved; a drop marks it dropped, for
    good. A row that cannot be decided is refused with its reason and the
    rest go ahead. A commit is one transaction.

    Args:
        decisions: ``{osm_id, action, name, override}`` per candidate.
        source: Where the decision comes from; recorded with each write.
        commit: False to preview, True to write.
        actor: The staff user deciding.

    Returns:
        ``results`` (one per decision, with ``refused`` and, once committed,
        the place's ``short_id``), ``approved``, ``dropped``, ``refused``,
        ``committed``, ``log_entry_ids`` and ``summary``.

    """
    if not commit:
        plan = _plan_review(decisions)
        results = [_decision_row(d, c, reason) for d, c, _, reason in plan]
        counts = _review_counts(plan)
        return {
            "results": results,
            **counts,
            "committed": False,
            "log_entry_ids": [],
            "summary": (
                f"Preview: {_counts_phrase(counts)}. Listed places get no weather "
                "fetch of their own."
            ),
        }
    entries: list[int] = []
    with transaction.atomic():
        # Planned again under the lock: what the preview saw may have changed.
        plan = _plan_review(decisions, lock=True)
        results = [_decision_row(d, c, reason) for d, c, _, reason in plan]
        for result, (decision, candidate, region, reason) in zip(
            results, plan, strict=True
        ):
            if reason or candidate is None:
                continue
            entries.append(
                _apply_decision(decision, candidate, region, result, source, actor)
            )
    counts = _review_counts(plan)
    return {
        "results": results,
        **counts,
        "committed": True,
        "log_entry_ids": entries,
        "summary": f"Reviewed: {_counts_phrase(counts)}.",
    }


def _review_counts(
    plan: list[tuple[dict[str, Any], PlaceCandidate | None, MicroRegion | None, str]],
) -> dict[str, int]:
    """Return how many of a plan's decisions list, drop and are refused."""
    return {
        "approved": sum(1 for d, _, _, r in plan if not r and d["action"] != "drop"),
        "dropped": sum(1 for d, _, _, r in plan if not r and d["action"] == "drop"),
        "refused": sum(1 for *_, r in plan if r),
    }


def _counts_phrase(counts: dict[str, int]) -> str:
    """Return the counts as the summary reads them."""
    return (
        f"{counts['approved']} to list, {counts['dropped']} to drop, "
        f"{counts['refused']} refused"
    )


def _apply_decision(
    decision: dict[str, Any],
    candidate: PlaceCandidate,
    region: MicroRegion | None,
    result: dict[str, Any],
    source: str,
    actor: Any,
) -> int:
    """Write one decision and return its log entry's id."""
    if decision["action"] == "drop":
        candidate.status = PlaceCandidate.STATUS.DROPPED
        candidate.save(update_fields=["status", "updated_at"])
        entry: LogEntry = LogEntry.objects.log_actions(
            user_id=actor.pk,
            queryset=[candidate],
            action_flag=CHANGE,
            change_message=(
                f"Dropped as a place candidate via the ops MCP server. Source: {source}"
            ),
            single_object=True,
        )
        logger.warning(
            "ops_mcp: user id=%s dropped place candidate %s (admin log entry %s)",
            actor.pk,
            candidate.osm_id,
            entry.pk,
        )
        return int(entry.pk)
    if region is None:  # _plan_review checks one for every approval
        raise ToolError(f"{candidate.osm_id} has no checked region.")
    place, entry = _list_place(
        result["name"],
        candidate.latitude,
        candidate.longitude,
        region,
        source=source,
        actor=actor,
        osm_id=candidate.osm_id,
        alt_names=candidate.alt_names,
    )
    candidate.status = PlaceCandidate.STATUS.APPROVED
    candidate.location = place
    candidate.save(update_fields=["status", "location", "updated_at"])
    result["short_id"] = place.short_id
    return int(entry.pk)


# ---------------------------------------------------------------------------
# Readers' suggestions (SNOW-1610)
# ---------------------------------------------------------------------------

SUGGESTION_STATUSES = tuple(status.lower() for status in PlaceSuggestion.STATUS.values)


def _suggestion_row(suggestion: PlaceSuggestion) -> dict[str, Any]:
    """Return one suggestion as the list tool shows it, its sender named."""
    return {
        "suggestion_id": suggestion.pk,
        "place": suggestion.location.name,
        "short_id": suggestion.location.short_id,
        "field": suggestion.field,
        "fact": suggestion.get_field_display(),
        "value": place_suggestions.display_value(suggestion.field, suggestion.value),
        "source": suggestion.source,
        "sender": suggestion.user.email if suggestion.user else None,
        "status": suggestion.status,
        "created_at": suggestion.created_at.isoformat(),
    }


def list_place_suggestions(status: str, limit: int) -> dict[str, Any]:
    """Return readers' suggestions of one status, newest first.

    Args:
        status: ``open``, ``checked`` or ``rejected``.
        limit: How many to return.

    Returns:
        ``status``, ``total`` (of that status), ``suggestions`` and
        ``summary``.

    """
    found = PlaceSuggestion.objects.filter(status=status.upper()).select_related(
        "location", "user"
    )
    total = found.count()
    rows = [_suggestion_row(suggestion) for suggestion in found[:limit]]
    return {
        "status": status,
        "total": total,
        "suggestions": rows,
        "summary": f"{total} {status} place suggestion(s); showing {len(rows)}.",
    }


def _suggestion(suggestion_id: int) -> PlaceSuggestion:
    """Return a suggestion by id, its place and sender loaded.

    Raises:
        ToolError: No suggestion has that id.

    """
    found = (
        PlaceSuggestion.objects.select_related("location", "user")
        .filter(pk=suggestion_id)
        .first()
    )
    if found is None:
        raise ToolError(f"No place suggestion has id {suggestion_id}.")
    return found


def _review_suggestion(
    suggestion_id: int,
    source: str,
    commit: bool,
    actor: Any,
    *,
    checking: bool,
) -> dict[str, Any]:
    """Preview or commit checking or rejecting one suggestion.

    Raises:
        ToolError: No such suggestion, or the service refuses the decision.

    """
    suggestion = _suggestion(suggestion_id)
    refusal = (
        place_suggestions.check_refusal(suggestion)
        if checking
        else place_suggestions.reject_refusal(suggestion)
    )
    if refusal is not None:
        raise ToolError(refusal)
    preview = (
        place_suggestions.preview_check(suggestion)
        if checking
        else place_suggestions.preview_reject(suggestion)
    )
    row = _suggestion_row(suggestion)
    if not commit:
        return {
            **row,
            "committed": False,
            "log_entry_id": None,
            "summary": f"Preview: {preview}",
        }
    apply = place_suggestions.check if checking else place_suggestions.reject
    try:
        decided, entry = apply(suggestion, actor=actor, note=source)
    except place_suggestions.ReviewRefused as refused:
        raise ToolError(str(refused)) from refused
    return {
        **row,
        "status": decided.status,
        "committed": True,
        "log_entry_id": entry.pk,
        "summary": f"{'Checked' if checking else 'Rejected'}: {preview}",
    }


def check_place_suggestion(
    suggestion_id: int, source: str, commit: bool, actor: Any
) -> dict[str, Any]:
    """Preview or commit checking one reader's suggestion for a place.

    Args:
        suggestion_id: The suggestion's id, as list_place_suggestions gave it.
        source: Why; recorded with the decision.
        commit: False to preview, True to write.
        actor: The staff user deciding.

    Returns:
        The suggestion's row, with ``committed``, ``log_entry_id`` and a
        ``summary`` saying what the sheet will show.

    """
    return _review_suggestion(suggestion_id, source, commit, actor, checking=True)


def reject_place_suggestion(
    suggestion_id: int, source: str, commit: bool, actor: Any
) -> dict[str, Any]:
    """Preview or commit rejecting one reader's suggestion for a place.

    Args:
        suggestion_id: The suggestion's id, as list_place_suggestions gave it.
        source: Why; recorded with the decision, never sent to the reader.
        commit: False to preview, True to write.
        actor: The staff user deciding.

    Returns:
        The suggestion's row, with ``committed``, ``log_entry_id`` and a
        ``summary``.

    """
    return _review_suggestion(suggestion_id, source, commit, actor, checking=False)


# ---------------------------------------------------------------------------
# JSON-RPC adapters
# ---------------------------------------------------------------------------


def _handle_create_place(arguments: dict[str, Any], actor: Any) -> dict[str, Any]:
    """Validate ``create_place`` arguments and call it."""
    name = _require_str(arguments, "name").strip()
    if len(name) > MAX_NAME_LENGTH:
        raise ToolError(f"'name' must be at most {MAX_NAME_LENGTH} characters.")
    country = _require_str(arguments, "country").strip().upper()
    if len(country) != 2 or not country.isalpha():
        raise ToolError("'country' must be an ISO alpha-2 code, e.g. 'CH'.")
    return create_place(
        name,
        _coordinate(arguments, "latitude", 90),
        _coordinate(arguments, "longitude", 180),
        country,
        _source(arguments),
        _commit(arguments),
        actor,
    )


def _handle_remove_place(arguments: dict[str, Any], actor: Any) -> dict[str, Any]:
    """Validate ``remove_place`` arguments and call it."""
    return remove_place(
        _require_str(arguments, "short_id").strip(),
        _source(arguments),
        _commit(arguments),
        actor,
    )


def _suggestion_id(arguments: dict[str, Any]) -> int:
    """Return the required ``suggestion_id`` argument, a positive whole number."""
    value = arguments.get("suggestion_id")
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ToolError("'suggestion_id' must be a positive whole number.")
    return value


def _handle_list_place_suggestions(arguments: dict[str, Any]) -> dict[str, Any]:
    """Validate ``list_place_suggestions`` arguments and call it."""
    status = str(arguments.get("status", "open")).strip().lower()
    if status not in SUGGESTION_STATUSES:
        raise ToolError(f"'status' must be one of {', '.join(SUGGESTION_STATUSES)}.")
    return list_place_suggestions(status, _limit(arguments))


def _handle_check_place_suggestion(
    arguments: dict[str, Any], actor: Any
) -> dict[str, Any]:
    """Validate ``check_place_suggestion`` arguments and call it."""
    return check_place_suggestion(
        _suggestion_id(arguments), _source(arguments), _commit(arguments), actor
    )


def _handle_reject_place_suggestion(
    arguments: dict[str, Any], actor: Any
) -> dict[str, Any]:
    """Validate ``reject_place_suggestion`` arguments and call it."""
    return reject_place_suggestion(
        _suggestion_id(arguments), _source(arguments), _commit(arguments), actor
    )


def _limit(arguments: dict[str, Any]) -> int:
    """Return the optional ``limit`` argument, 1 to ``MAX_BATCH``."""
    value = arguments.get("limit", DEFAULT_BATCH)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ToolError("'limit' must be a positive whole number.")
    return min(value, MAX_BATCH)


def _handle_next_place_candidates(arguments: dict[str, Any]) -> dict[str, Any]:
    """Validate ``next_place_candidates`` arguments and call it."""
    return next_place_candidates(
        _require_str(arguments, "region_id").strip(), _limit(arguments)
    )


def _handle_list_excluded_place_candidates(
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Validate ``list_excluded_place_candidates`` arguments and call it."""
    return list_excluded_place_candidates(
        _require_str(arguments, "region_id").strip(), _limit(arguments)
    )


def _decisions(arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the ``decisions`` argument, each one checked.

    Raises:
        ToolError: Not a list of decisions, or one is malformed or repeated.

    """
    raw = arguments.get("decisions")
    if not isinstance(raw, list) or not raw:
        raise ToolError("'decisions' must be a non-empty list.")
    if len(raw) > MAX_BATCH:
        raise ToolError(f"'decisions' may hold at most {MAX_BATCH} entries.")
    decisions = [_decision(index, item) for index, item in enumerate(raw)]
    osm_ids = [decision["osm_id"] for decision in decisions]
    repeated = sorted({osm_id for osm_id in osm_ids if osm_ids.count(osm_id) > 1})
    if repeated:
        raise ToolError(f"{', '.join(repeated)} decided more than once.")
    return decisions


def _decision(index: int, item: Any) -> dict[str, Any]:
    """Return one decision, checked: ``{osm_id, action, name, override}``.

    Raises:
        ToolError: It is not an object, or a member is missing or malformed.

    """
    if not isinstance(item, dict):
        raise ToolError(f"decisions[{index}] must be an object.")
    action = _require_str(item, "action").strip().lower()
    if action not in ACTIONS:
        raise ToolError(
            f"decisions[{index}].action must be one of {', '.join(ACTIONS)}."
        )
    name = item.get("name")
    if action == "rename" or name is not None:
        name = _require_str(item, "name").strip()
        if len(name) > MAX_NAME_LENGTH:
            raise ToolError(f"'name' must be at most {MAX_NAME_LENGTH} characters.")
    override = item.get("override", False)
    if not isinstance(override, bool):
        raise ToolError(f"decisions[{index}].override must be true or false.")
    return {
        "osm_id": _require_str(item, "osm_id").strip(),
        "action": action,
        "name": name,
        "override": override,
    }


def _handle_review_place_candidates(
    arguments: dict[str, Any], actor: Any
) -> dict[str, Any]:
    """Validate ``review_place_candidates`` arguments and call it."""
    return review_place_candidates(
        _decisions(arguments), _source(arguments), _commit(arguments), actor
    )


_REGION_SCHEMA: dict[str, Any] = {
    "type": "string",
    "description": (
        "A micro-region (CH-4115), sub-region (CH-41) or major region (CH-4) id."
    ),
}
_LIMIT_SCHEMA: dict[str, Any] = {
    "type": "integer",
    "description": (
        f"How many to return (default {DEFAULT_BATCH}, at most {MAX_BATCH})."
    ),
}

_SUGGESTION_ID_SCHEMA: dict[str, Any] = {
    "type": "integer",
    "description": "The suggestion's id, as list_place_suggestions gave it.",
}


PLACE_TOOLS: dict[str, ToolSpec] = {
    "create_place": ToolSpec(
        name="create_place",
        description=(
            "List a ski village as a place on this environment: a named "
            "point map search finds, shown with its region's bulletin and "
            "the forecast of the nearest curated point. A place costs no "
            "weather request. The avalanche region comes from the point; a "
            "point in no region, or in another country than 'country', is "
            "refused. Always preview first (commit false) and show the "
            "operator any resort nearby or place of the same name before "
            "committing. Recorded with its source in the admin History. To "
            "make a place a resort later, use create_resort with 'place'."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "The village's name."},
                "latitude": {"type": "number"},
                "longitude": {"type": "number"},
                "country": {
                    "type": "string",
                    "description": "ISO alpha-2 country it is in, e.g. 'CH'.",
                },
                "source": _SOURCE_SCHEMA,
                "commit": _COMMIT_SCHEMA,
            },
            "required": [
                "name",
                "latitude",
                "longitude",
                "country",
                "source",
                "commit",
            ],
        },
        handler=_handle_create_place,
        writes=True,
        idempotent=False,
    ),
    "remove_place": ToolSpec(
        name="remove_place",
        description=(
            "Take a place off the list on this environment: it leaves search "
            "and the map, and its page and sheet stop answering. The row is "
            "kept, so readers who saved it keep it as their own pin. A place "
            "that is now a resort is refused: use retire_resort for that. "
            "Preview first (commit false), show the operator how many readers "
            "saved it, and commit only when they confirm."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "short_id": {
                    "type": "string",
                    "description": "The place's short id, as create_place gave it.",
                },
                "source": _SOURCE_SCHEMA,
                "commit": _COMMIT_SCHEMA,
            },
            "required": ["short_id", "source", "commit"],
        },
        handler=_handle_remove_place,
        writes=True,
    ),
    "next_place_candidates": ToolSpec(
        name="next_place_candidates",
        description=(
            "Read the next batch of place candidates in a region: villages "
            "imported from OpenStreetMap waiting to be listed as places. Each "
            "shows its name, point, avalanche region, nearest lift and any "
            "resort it may already be, as a band: 'Likely already <resort>' "
            "(60-89, default drop), 'Possibly <resort>' (25-59, default "
            "approve) or 'New'. Show the operator the batch, with the counts "
            "still left and left out (90+), then decide with "
            "review_place_candidates. Writes nothing."
        ),
        input_schema={
            "type": "object",
            "properties": {"region_id": _REGION_SCHEMA, "limit": _LIMIT_SCHEMA},
            "required": ["region_id"],
        },
        handler=_handle_next_place_candidates,
    ),
    "list_excluded_place_candidates": ToolSpec(
        name="list_excluded_place_candidates",
        description=(
            "List the place candidates in a region that were left out of the "
            "batches because they match a resort (score 90+), each with the "
            "resort, its score and the reason. One can still be approved with "
            "override: true in review_place_candidates. Writes nothing."
        ),
        input_schema={
            "type": "object",
            "properties": {"region_id": _REGION_SCHEMA, "limit": _LIMIT_SCHEMA},
            "required": ["region_id"],
        },
        handler=_handle_list_excluded_place_candidates,
    ),
    "review_place_candidates": ToolSpec(
        name="review_place_candidates",
        description=(
            "Decide a batch of place candidates: approve (list it as a place "
            "under its OpenStreetMap name), rename (list it under 'name') or "
            "drop (never list it; a refresh does not bring it back). A listed "
            "place is found by map search and costs no weather request. A "
            "candidate already approved or dropped is refused, and so is one "
            "that matches a resort (90+) unless its decision has override: "
            "true; refused rows are reported and the rest go ahead. "
            "Always preview first (commit false), show the operator the "
            "result, and commit only when they confirm."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "decisions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "osm_id": {
                                "type": "string",
                                "description": "The candidate, e.g. 'node/123'.",
                            },
                            "action": {"type": "string", "enum": list(ACTIONS)},
                            "name": {
                                "type": "string",
                                "description": "The name to list it under (rename).",
                            },
                            "override": {
                                "type": "boolean",
                                "description": (
                                    "Approve a candidate that matches a resort "
                                    "(90+). A dropped one is never listed."
                                ),
                            },
                        },
                        "required": ["osm_id", "action"],
                    },
                },
                "source": _SOURCE_SCHEMA,
                "commit": _COMMIT_SCHEMA,
            },
            "required": ["decisions", "source", "commit"],
        },
        handler=_handle_review_place_candidates,
        writes=True,
        idempotent=False,
    ),
    "list_place_suggestions": ToolSpec(
        name="list_place_suggestions",
        description=(
            "List readers' suggestions for places on this environment, newest "
            "first: facts (lifts, base lift height, top lift height, website, "
            "why it matters) or 'Not a ski village', each with its place, "
            "value, source and the sender's email (staff only; readers never "
            "see a sender). Open ones show on the place's sheet as unchecked. "
            "Decide each with check_place_suggestion or "
            "reject_place_suggestion. Writes nothing."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": list(SUGGESTION_STATUSES),
                    "description": "Which to list (default open).",
                },
                "limit": _LIMIT_SCHEMA,
            },
        },
        handler=_handle_list_place_suggestions,
    ),
    "check_place_suggestion": ToolSpec(
        name="check_place_suggestion",
        description=(
            "Check one reader's suggestion for a place: its value becomes the "
            "fact's checked one, read 'From skiers · checked' with no Add, "
            "and the place's status line lights Described. A checked 'Not a "
            "ski village' takes the place off the list as remove_place does. "
            "Refused when the fact already has a checked value, the place is "
            "now a resort or has been removed, or the suggestion is decided. "
            "Preview first (commit false), show the operator the summary, and "
            "commit only when they confirm."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "suggestion_id": _SUGGESTION_ID_SCHEMA,
                "source": _SOURCE_SCHEMA,
                "commit": _COMMIT_SCHEMA,
            },
            "required": ["suggestion_id", "source", "commit"],
        },
        handler=_handle_check_place_suggestion,
        writes=True,
    ),
    "reject_place_suggestion": ToolSpec(
        name="reject_place_suggestion",
        description=(
            "Reject one reader's suggestion for a place: it leaves the sheet, "
            "and its sender is emailed that it was not accepted (the source "
            "given here is recorded, never sent). Preview first (commit "
            "false), and commit only when the operator confirms."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "suggestion_id": _SUGGESTION_ID_SCHEMA,
                "source": _SOURCE_SCHEMA,
                "commit": _COMMIT_SCHEMA,
            },
            "required": ["suggestion_id", "source", "commit"],
        },
        handler=_handle_reject_place_suggestion,
        writes=True,
    ),
}
