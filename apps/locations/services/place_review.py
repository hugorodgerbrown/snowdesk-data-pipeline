"""
apps/locations/services/place_review.py — deciding place candidates (SNOW-1616).

The review of the bulk import's queue (``PlaceCandidate``, SNOW-1609): an
approval (or a rename, an approval under another name) lists the candidate
as a village with its OpenStreetMap id and alternate names; a drop marks it
dropped, for good. Two surfaces reach it:

* the ops MCP server's chat tools (``apps.mcp_server.place_tools``), which
  turn ``PlaceReviewError`` into their own ``ToolError`` at the tool edge, so
  they answer exactly as they did when this lived there;
* the in-map place review (``/map/?edit=places``, ``apps.map.editor``), the
  main review surface, which decides one candidate at a time and can undo.

Moved out of ``apps/mcp_server/place_tools.py`` so the map never imports
``apps.mcp_server``. The public surface is ``review``, ``undo``,
``candidate_row``, ``queue`` and ``queue_counts``; ``list_place`` and
``audit`` are shared with the chat tools' ``create_place`` and
``remove_place``.

Every write records one admin ``LogEntry`` against the staff account, its
message naming the surface it came through (``Channel.via``), plus a WARNING
log line carrying ids only.

See docs/decisions/place-candidates-are-a-committed-file-reviewed-in-batches.md.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from django.contrib.admin.models import ADDITION, CHANGE, LogEntry
from django.db import transaction

from apps.locations.models import Location, PlaceCandidate, PlaceCandidateQuerySet
from apps.locations.services.place_candidates import MATCHED_FROM, band
from apps.locations.services.places import unlist_place
from apps.regions.models import MicroRegion
from apps.regions.services.point_match import regions_for_points

logger = logging.getLogger(__name__)

# How long a place's name may be: the column's own limit.
MAX_NAME_LENGTH: int = Location._meta.get_field("name").max_length or 0
# The actions a decision may take.
ACTIONS = ("approve", "rename", "drop")
NO_LIFT = "No lift mapped within 10 km"

# One decision resolved: the decision, its candidate (None when no candidate
# has that OSM id), its checked region (approvals only) and why it is
# refused ("" when it is not).
PlanRow = tuple[dict[str, Any], PlaceCandidate | None, MicroRegion | None, str]
Planner = Callable[..., list[PlanRow]]


class PlaceReviewError(ValueError):
    """A decision or an undo the review cannot make, with the reason."""


@dataclass(frozen=True)
class Channel:
    """The surface a review write came through, as its audit names it.

    Attributes:
        via: How the admin History reads it, after "via".
        log_prefix: The application log line's prefix.

    """

    via: str
    log_prefix: str


OPS_MCP = Channel(via="the ops MCP server", log_prefix="ops_mcp")
MAP_EDITOR = Channel(via="the map editor", log_prefix="map_editor")


def audit(
    actor: Any,
    location: Location,
    action_flag: int,
    message: str,
    *,
    channel: Channel = OPS_MCP,
) -> LogEntry:
    """Record one place write in the admin log and the application log.

    Args:
        actor: The staff user who made the change.
        location: The place written (already saved).
        action_flag: ``ADDITION`` or ``CHANGE``.
        message: What changed and why, as the History page should read it.
        channel: The surface the write came through.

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
        "%s: user id=%s %s place %s (admin log entry %s)",
        channel.log_prefix,
        actor.pk,
        "created" if action_flag == ADDITION else "removed",
        location.short_id,
        entry.pk,
    )
    return entry


def check_region(
    found: MicroRegion | None, latitude: float, longitude: float, country: str
) -> MicroRegion:
    """Return the region a point was found in, its country checked.

    Shared by ``create_place`` (one point) and the review (a batch, resolved
    at once with ``regions_for_points``).

    Args:
        found: The region the point lies in, or None.
        latitude: The point's latitude.
        longitude: The point's longitude.
        country: The ISO alpha-2 country the point should be in.

    Returns:
        The region, its sub- and major region loaded.

    Raises:
        PlaceReviewError: No region contains the point, or it is in another
            country.

    """
    if found is None:
        raise PlaceReviewError(
            f"No avalanche region contains ({latitude:.5f}, {longitude:.5f}); "
            "check the coordinate."
        )
    region = MicroRegion.objects.select_related("subregion__major").get(pk=found.pk)
    actual = str(region.subregion.major.country).upper()
    if actual != country:
        raise PlaceReviewError(
            f"({latitude:.5f}, {longitude:.5f}) is in {region.name} "
            f"({region.region_id}), in {actual}, not {country}; check the "
            "coordinate or the country."
        )
    return region


def list_place(
    name: str,
    latitude: float,
    longitude: float,
    region: MicroRegion,
    *,
    source: str,
    actor: Any,
    osm_id: str | None = None,
    alt_names: list[str] | None = None,
    channel: Channel = OPS_MCP,
) -> tuple[Location, LogEntry]:
    """Create a listed village at a checked point and audit it.

    The one way a place is listed, by ``create_place`` and by an approval.
    The caller holds the transaction and has checked the region
    (``check_region``).

    Args:
        name: The place's name.
        latitude: Its latitude.
        longitude: Its longitude.
        region: The region it lies in, already checked.
        source: Where it comes from; recorded with it.
        actor: The staff user listing it.
        osm_id: The OpenStreetMap element it was imported from, if any.
        alt_names: Other names search finds it by.
        channel: The surface the write came through.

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
    entry = audit(
        actor,
        place,
        ADDITION,
        f"Listed as a place via {channel.via} in {region.region_id} at "
        f"({latitude}, {longitude}).{imported} Source: {source}",
        channel=channel,
    )
    return place, entry


# ---------------------------------------------------------------------------
# One candidate, as the review shows it
# ---------------------------------------------------------------------------


def band_label(candidate: PlaceCandidate) -> str:
    """Return how a candidate's band reads, its matched resort named.

    Args:
        candidate: The candidate, its matched resort loaded.

    Returns:
        ``Matches …``, ``Likely already …``, ``Possibly …`` or ``New``.

    """
    resort = candidate.matched_resort.name if candidate.matched_resort else ""
    return {
        "MATCHED": f"Matches {resort}",
        "LIKELY": f"Likely already {resort}",
        "POSSIBLE": f"Possibly {resort}",
    }.get(band(candidate.match_score), "New")


def candidate_row(candidate: PlaceCandidate) -> dict[str, Any]:
    """Return one candidate as a batch, and the map's sheet, shows it.

    Args:
        candidate: The candidate, its region chain and matched resort loaded.

    Returns:
        Its point, settlement, region, nearest lift and resort match.

    """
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
        "band_label": band_label(candidate),
        "matched_resort": (
            {"name": resort.name, "slug": resort.slug} if resort is not None else None
        ),
        "match_reason": candidate.match_reason,
        "default_action": "drop"
        if candidate_band in ("MATCHED", "LIKELY")
        else "approve",
    }


# ---------------------------------------------------------------------------
# The map's queue
# ---------------------------------------------------------------------------


def queue() -> PlaceCandidateQuerySet:
    """Return every candidate still to decide, those left out (90+) aside.

    Only the fields a row reads are loaded. The region chain carries three
    boundary polygons per row, and loading them for every candidate of a
    3,000-strong queue ran the web instance out of memory (2 Dec 2026).

    Returns:
        The pending candidates scoring under ``MATCHED_FROM``, their region
        chain and matched resort's pin loaded.

    """
    return (
        PlaceCandidate.objects.pending()
        .filter(match_score__lt=MATCHED_FROM)
        .select_related("micro_region__subregion__major", "matched_resort__location")
        .only(*QUEUE_FIELDS)
    )


# What ``candidate_row`` and the map's feature read, and nothing more.
QUEUE_FIELDS = (
    "uuid",
    "osm_id",
    "name",
    "alt_names",
    "latitude",
    "longitude",
    "settlement",
    "qualified_by",
    "nearest_lift_name",
    "nearest_lift_m",
    "match_score",
    "match_reason",
    "status",
    "micro_region__region_id",
    "micro_region__name",
    "micro_region__subregion__major__country",
    "matched_resort__name",
    "matched_resort__slug",
    "matched_resort__latitude",
    "matched_resort__longitude",
    "matched_resort__location__latitude",
    "matched_resort__location__longitude",
)


def queue_counts() -> dict[str, int]:
    """Return how many candidates are left to review, approved and dropped.

    Those left out (90+) are counted in none of them.

    Returns:
        ``to_review``, ``approved`` and ``dropped``.

    """
    below = PlaceCandidate.objects.filter(match_score__lt=MATCHED_FROM)
    return {
        "to_review": queue().count(),
        "approved": below.filter(status=PlaceCandidate.STATUS.APPROVED).count(),
        "dropped": below.filter(status=PlaceCandidate.STATUS.DROPPED).count(),
    }


# ---------------------------------------------------------------------------
# Deciding
# ---------------------------------------------------------------------------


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
) -> list[PlanRow]:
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
    plan: list[PlanRow] = []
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
                region = check_region(
                    point_region, candidate.latitude, candidate.longitude, country
                )
            except PlaceReviewError as exc:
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


def _review_counts(plan: list[PlanRow]) -> dict[str, int]:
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


def _log_candidate(
    actor: Any, candidate: PlaceCandidate, message: str, verb: str, channel: Channel
) -> LogEntry:
    """Record one write to a candidate in the admin and application logs."""
    entry: LogEntry = LogEntry.objects.log_actions(
        user_id=actor.pk,
        queryset=[candidate],
        action_flag=CHANGE,
        change_message=message,
        single_object=True,
    )
    logger.warning(
        "%s: user id=%s %s place candidate %s (admin log entry %s)",
        channel.log_prefix,
        actor.pk,
        verb,
        candidate.osm_id,
        entry.pk,
    )
    return entry


def _apply_decision(
    decision: dict[str, Any],
    candidate: PlaceCandidate,
    region: MicroRegion | None,
    result: dict[str, Any],
    source: str,
    actor: Any,
    channel: Channel,
) -> int:
    """Write one decision and return its log entry's id."""
    if decision["action"] == "drop":
        candidate.status = PlaceCandidate.STATUS.DROPPED
        candidate.save(update_fields=["status", "updated_at"])
        entry = _log_candidate(
            actor,
            candidate,
            f"Dropped as a place candidate via {channel.via}. Source: {source}",
            "dropped",
            channel,
        )
        return int(entry.pk)
    if region is None:  # _plan_review checks one for every approval
        raise PlaceReviewError(f"{candidate.osm_id} has no checked region.")
    place, entry = list_place(
        result["name"],
        candidate.latitude,
        candidate.longitude,
        region,
        source=source,
        actor=actor,
        osm_id=candidate.osm_id,
        alt_names=candidate.alt_names,
        channel=channel,
    )
    candidate.status = PlaceCandidate.STATUS.APPROVED
    candidate.location = place
    candidate.save(update_fields=["status", "location", "updated_at"])
    result["short_id"] = place.short_id
    return int(entry.pk)


def review(
    decisions: list[dict[str, Any]],
    source: str,
    commit: bool,
    actor: Any,
    *,
    channel: Channel = OPS_MCP,
    plan: Planner = _plan_review,
) -> dict[str, Any]:
    """Preview or commit a batch of decisions on place candidates.

    An approval (or a rename, which is an approval under another name) lists
    the candidate as a village through ``list_place``, with its OSM id and
    alternate names, and marks it approved; a drop marks it dropped, for
    good. A row that cannot be decided is refused with its reason and the
    rest go ahead. A commit is one transaction.

    Args:
        decisions: ``{osm_id, action, name, override}`` per candidate.
        source: Where the decision comes from; recorded with each write.
        commit: False to preview, True to write.
        actor: The staff user deciding.
        channel: The surface the decisions came through.
        plan: Resolves the decisions; the chat tools pass their own name for
            ``_plan_review`` so their tests can watch it.

    Returns:
        ``results`` (one per decision, with ``refused`` and, once committed,
        the place's ``short_id``), ``approved``, ``dropped``, ``refused``,
        ``committed``, ``log_entry_ids`` and ``summary``.

    """
    if not commit:
        planned = plan(decisions)
        results = [_decision_row(d, c, reason) for d, c, _, reason in planned]
        counts = _review_counts(planned)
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
        planned = plan(decisions, lock=True)
        results = [_decision_row(d, c, reason) for d, c, _, reason in planned]
        for result, (decision, candidate, region, reason) in zip(
            results, planned, strict=True
        ):
            if reason or candidate is None:
                continue
            entries.append(
                _apply_decision(
                    decision, candidate, region, result, source, actor, channel
                )
            )
    counts = _review_counts(planned)
    return {
        "results": results,
        **counts,
        "committed": True,
        "log_entry_ids": entries,
        "summary": f"Reviewed: {_counts_phrase(counts)}.",
    }


def undo(
    candidate: PlaceCandidate,
    actor: Any,
    source: str,
    *,
    channel: Channel = MAP_EDITOR,
) -> PlaceCandidate:
    """Put a decided candidate back in the queue, in one transaction.

    An approval is undone by taking its place off the list
    (``unlist_place``, which keeps the row) and releasing the place's
    OpenStreetMap id, so the candidate can be approved again; a drop simply
    goes back to pending. Either way the candidate is pending again, with no
    place.

    Args:
        candidate: The candidate to put back.
        actor: The staff user undoing.
        source: Where the undo comes from; recorded with it.
        channel: The surface the undo came through.

    Returns:
        The candidate, saved as pending.

    Raises:
        PlaceReviewError: The candidate is not approved or dropped.
        PlaceIsCurated: A resort now pins or links the approved place; nothing
            is changed.

    """
    with transaction.atomic():
        # Lock the place before the candidate, the order remove_place and a
        # checked removal take, so an undo racing a removal cannot deadlock.
        place_id = (
            PlaceCandidate.objects.filter(pk=candidate.pk)
            .values_list("location_id", flat=True)
            .get()
        )
        if place_id is not None:
            list(
                Location.objects.select_for_update()
                .filter(pk=place_id)
                .values_list("pk", flat=True)
            )
        locked = (
            PlaceCandidate.objects.select_for_update(of=("self",))
            .select_related("location")
            .get(pk=candidate.pk)
        )
        if locked.location_id != place_id:
            raise PlaceReviewError(
                f"{locked.name} changed while it was being undone; try again."
            )
        if locked.status == PlaceCandidate.STATUS.APPROVED:
            place = locked.location
            if place is not None:
                unlisted = unlist_place(place)
                # The unlisted row keeps its name and point for any reader
                # who saved it; its OSM id goes, or a second approval of this
                # candidate would be refused as already listed.
                unlisted.osm_id = None
                unlisted.save(update_fields=["osm_id", "updated_at"])
            undone = "approval"
        elif locked.status == PlaceCandidate.STATUS.DROPPED:
            undone = "drop"
        else:
            raise PlaceReviewError(
                f"{locked.name} is {locked.get_status_display().lower()}, "
                "so there is nothing to undo."
            )
        locked.status = PlaceCandidate.STATUS.PENDING
        locked.location = None
        locked.save(update_fields=["status", "location", "updated_at"])
        _log_candidate(
            actor,
            locked,
            f"Undid the {undone} of a place candidate via {channel.via}. "
            f"Source: {source}",
            f"undid the {undone} of",
            channel,
        )
    return locked
