"""
apps/routes/views.py — HTMX endpoints + GeoJSON layer for the routes application.

Five HTMX-only fragment views backing the GPX upload half of SNOW-684 and
the sharing half of SNOW-764:

- ``route_create`` (POST) — multipart upload of a ``.gpx``; parses it,
  stores a Route, returns the route-row partial. A file with times becomes
  a tour under Trips instead, and no Route (SNOW-1562). The uploaded file is read
  into memory, parsed and discarded — nothing is written to disk (see
  ``docs/decisions/gpx-uploads-are-parsed-not-stored.md``).
- ``route_rename`` (POST) — owner-checked rename, returns the updated
  partial.
- ``route_delete`` (POST) — owner-checked deletion.
- ``route_list`` (GET) — SNOW-686: the requesting user's own routes, for
  the map sheet's routes panel.
- ``route_share_claim`` (POST) — SNOW-764: takes a COPY of a shared route
  onto the requesting user's account and returns the new row.
- ``route_upload_claim`` (POST) — SNOW-1542: saves a route carried over
  from the GPX Explorer (the session's pending upload) and returns the new
  row.

plus three navigation/JSON endpoints outside the ``partials/`` prefix:

- ``routes_geojson`` (GET) — SNOW-687: a ``LineString`` FeatureCollection of
  the requesting user's own routes, for the map's routes layer. Not
  ``@require_htmx`` — consumed by a JS ``fetch()`` call, not an HTMX swap.
- ``route_share_redirect`` (GET/HEAD) — SNOW-764: follows a share link,
  records the token in the session and 302s to the map. A navigation, not
  a fragment, which is why it sits outside ``partials/``.
- ``route_share_redirect_3d`` (GET/HEAD) — the same follow into the map's
  3D view (``/routes/s/<token>/3d/``), framed on the shared route when the
  link names no camera of its own. It also seats the session's 3D grant
  (SNOW-1469), so the visitor gets 3D whether or not they are signed in.

SNOW-1733 retired ``route_share_create``: a route's Share line hands out
its own permanent link (``apps.trips.line_link_views``). The follows above
keep answering the links already sent.

SNOW-1536 adds two JSON endpoints for the route panel's edit, owner-scoped
like the rest: ``route_edit`` (POST) removes a route's start or its end,
and ``route_restore`` (POST) puts the original back. Each answers the
route's Feature, so the panel redraws from what the map will draw.

SNOW-1255 adds the drawing half, behind the ``route_drawing`` waffle flag
(404 for anyone the flag does not cover — the flag sits on every endpoint
that MAKES a drawn route, and none of the surfaces that read one):

- ``route_draw_preview`` (POST) — the draft's waypoints in, the same
  Feature ``routes_geojson`` builds out, sampled on the spot so the panel
  can draw the profile and legs as the line grows. Saves nothing, needs no
  account (drawing is free; saving needs one).
- ``route_create_drawn`` (POST) — stores the waypoints as a Route.
- ``route_device_import`` (POST) — SNOW-1761: moves a route a guest kept on
  their device into the account that signs in. Not behind the flag.
- ``route_device_file`` (POST) — SNOW-1762: reads a GPX file for a guest,
  who keeps the answer on their device. Writes no row.
- ``route_gpx`` (GET) — any of the owner's routes as a ``.gpx`` download.

There is no full page here. ``my_routes`` (SNOW-713) rendered
``/account/routes/`` as the account area's own list until SNOW-803 found it
to be a second rendering of the map's routes sheet; the view is gone and the
URL is a permanent redirect to ``/map/?panel=routes``
(``docs/decisions/two-documents-and-a-map.md``). Authentication remains the
only gate since SNOW-724 retired the ``routes`` rollout flag.

All the fragment endpoints are authentication-gated (403 for anonymous) and
owner-scoped via ``Route.objects.for_user()`` — another user's uuid returns
404, never 403, so a probing request can't distinguish "not yours" from
"doesn't exist" (no existence oracle). This mirrors
``apps.favourites.views``, which is the reference implementation for the
whole shape.

Every mutating endpoint here applies django-ratelimit and returns 429 when
the budget is spent: ``route_create`` at 10/m and ``route_share_claim`` at
20/m — both keyed on ``user``, since both are auth-only — and
``route_share_redirect`` at 30/h keyed on (token, IP), because it is the
one endpoint an anonymous stranger can reach. The rates themselves are
named and justified beside their constants below.

TWO ENDPOINTS ARE DELIBERATELY WIDER THAN OWNER-SCOPED (SNOW-764).
``route_list`` and ``routes_geojson`` answer for an ANONYMOUS request when
— and only when — that request's session holds pending share tokens. A
visitor who followed a share link has been handed something to look at
before they have an account to hang it on, and the two surfaces that draw
a route are the panel and the map layer; refusing both until sign-in would
mean the link lands on a map showing nothing.

Three properties keep that widening honest:

* it is keyed on the SESSION, not on a URL parameter, so nothing a caller
  can type reaches either endpoint's pending branch — the token had to
  come through ``route_share_redirect`` first;
* a pending feature carries the share TOKEN and never the route's
  ``uuid``. A non-owner must not learn an identifier the owner-scoped
  rename and delete endpoints are addressed by;
* both short-circuit on an empty session list before any query, so a
  visitor who never followed a share link pays nothing — which is what
  keeps the homepage's query count where it was.

SNOW-1542 widens both the same way for a PENDING UPLOAD: a route carried
over from the GPX Explorer, held in the session
(``apps.routes.services.pending_uploads``). It too is keyed on the session
alone, carries a fixed token and no uuid, and costs no query to look for.
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Callable
from datetime import datetime
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

from django.conf import settings
from django.contrib.auth.models import User
from django.http import (
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponseGone,
    HttpResponseRedirect,
    JsonResponse,
)
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django_ratelimit.decorators import ratelimit
from waffle import flag_is_active

from apps.accounts.identity import request_identity
from apps.core.decorators import require_htmx
from apps.core.freshness import apply_freshness_headers
from apps.core.http import client_ip, is_top_level_navigation
from apps.routes.device import (
    BadDeviceRoute,
    UnknownTour,
    import_route,
    parse_route,
)
from apps.routes.models import Route, RouteShare, SkiTour
from apps.routes.services.device_tracks import (
    BadTrack,
    decode_track,
    draft_track_route,
    encode_track,
)
from apps.routes.services.drawn import (
    DrawnRouteError,
    clean_name,
    clean_waypoints,
    draft_route,
)
from apps.routes.services.edits import (
    EditResult,
    RouteEditError,
    edit_route,
    is_recording,
    line_is_recorded,
    owned_route_legs,
    restore_route,
)
from apps.routes.services.estimate import estimate_for
from apps.routes.services.example import example_share
from apps.routes.services.gpx import GPXParseError, ParsedRoute, parse_gpx
from apps.routes.services.gpx_export import build_gpx, gpx_filename
from apps.routes.services.lift_kinds import needs_lift_kinds
from apps.routes.services.map_3d_grant import seat_map_3d_grant
from apps.routes.services.pending_uploads import (
    PENDING_UPLOAD_TOKEN,
    NoPendingUpload,
    claim_pending_upload,
    draft_pending_route,
    pending_upload,
    release_pending_upload,
)
from apps.routes.services.routes import (
    RouteLimitReached,
    TrackImport,
    create_drawn_route,
    delete_route,
    save_parsed_route,
    save_recording_part,
)
from apps.routes.services.shares import (
    SHARE_FOLLOW_GROUP,
    SHARE_FOLLOW_RATE,
    add_pending_token,
    claim_route_share,
    drop_pending_token,
    pending_shares,
    pending_tokens,
    share_follow_bucket,
)
from apps.routes.services.ski_tours import (
    draft_tour_route,
    save_ski_tour,
    tour_points,
    tour_properties,
    tour_slope_samples,
)
from apps.routes.services.slope_segments import build_slope_samples, walkable_in_request
from apps.routes.services.track_render import current_render
from apps.suunto.services import has_connection as has_suunto_connection, suunto_enabled
from apps.trips.models import Trip
from apps.trips.services.pace import own_pace
from apps.trips.services.trip_naming import place_name
from apps.trips.services.trips import (
    create_tour,
    keep_recording,
    recorded_trip_offers,
    recording_day,
)

logger = logging.getLogger(__name__)

# Stand-in uuid for reversing a __UUID__-templated rename URL. Mirrors
# ``apps.favourites.views._DUMMY_UUID``.
_DUMMY_UUID = UUID(int=0)


def _rename_url_template() -> str:
    """Return routes:rename with ``__UUID__`` where the uuid goes.

    Handed to the account page's template so ``static/js/account_routes.js``
    can build one row's rename URL at commit time, from the uuid riding on
    that row's own pencil — the module must not know how this project spells
    its URLs. The same trick ``apps.favourites.views._rename_url_template``
    uses for the account favourites list, and
    ``apps.public.views`` for the map panel's own copy.

    Reversed per call rather than once at import — this module is imported by
    ``apps.routes.urls``, so reversing at import time would ask the URLconf to
    resolve itself while it is still being built.

    Returns:
        The rename URL with the uuid replaced by ``__UUID__``.

    """
    return reverse("routes:rename", args=[_DUMMY_UUID]).replace(
        str(_DUMMY_UUID), "__UUID__"
    )


# Must match Route.name's max_length. Checked here so an over-length
# submission is turned into a handled 400 instead of a DB DataError (500).
_NAME_MAX_LENGTH = 100

# The multipart field the upload arrives in.
_UPLOAD_FIELD = "file"

# The single response body for every parse failure. Deliberately fixed: it
# says what the user can act on without echoing any part of the parser's
# exception back to them (CodeQL py/stack-trace-exposure).
_GPX_REJECTED_MESSAGE = (
    "That file could not be read as GPX. It must be a valid .gpx file "
    "containing a track or a route."
)

# The share-link follow's budget, shared by every way in that seats a
# pending token (apps/routes/services/shares.py SHARE_FOLLOW_RATE).
_SHARE_FOLLOW_RATE = SHARE_FOLLOW_RATE
_SHARE_FOLLOW_GROUP = SHARE_FOLLOW_GROUP

# A 3D share follow carries one query on to /map/: the camera
# (``?at=lng,lat,zoom,pitch,bearing``, static/js/map_view_core.js
# readCamera), the link's own when it names a readable one and otherwise
# one framed on the route. The retired /map/3d/'s ``layers`` is dropped:
# /map/'s own ``?layers=`` means the layer explainer (SNOW-1450).
#
# The zooms a 3D follow's derived camera is clamped to. The floor is the
# lowest zoom 3D is drawn at (map_view_core.js MIN_ZOOM); the ceiling keeps
# a tiny or single-point route from opening on a few metres of terrain.
_SHARE_3D_MIN_ZOOM = 9.0
_SHARE_3D_MAX_ZOOM = 15.0
# The steepest linked pitch /map/ accepts (map_view_core.js MAX_LINKED_PITCH).
_SHARE_3D_MAX_LINKED_PITCH = 80.0
# A nominal reader viewport, in CSS pixels, that the derived zoom fits the
# route's span into, with a margin either side. A phone's width: a desktop
# shows more round the route, never less of it.
_SHARE_3D_VIEWPORT_PX = 400.0
_SHARE_3D_FIT_MARGIN = 1.2
# MapLibre's world width at zoom 0, in pixels.
_MAPLIBRE_TILE_PX = 512.0

# SNOW-1536: an edit's budget, keyed on ``user`` as every owner write here
# is. Each call rewrites one row and enqueues one terrain walk; a person
# trying cuts, undoing and restoring makes a handful a minute.
_EDIT_RATE = "30/m"

# The fixed reply for an edit that cannot be made. The reason is logged,
# never returned — the same rule ``route_create`` keeps for a parse error.
_EDIT_REJECTED_MESSAGE = "That edit could not be made to this route."

# The claim's budget. Keyed on ``user`` for the same reason the one above
# is keyed the way it is — this endpoint is auth-only, so the account
# is the bucket. Each successful call writes a Route, and the per-user cap
# bounds how many can ever land; this bounds how fast a scripted client can
# spend that cap and how hard it can hammer the locked cap re-check. Looser
# than ``route_create``'s 10/m because a claim carries no upload and no
# parse, and a recipient claiming several routes they were sent in one
# message should not be told to wait.
_SHARE_CLAIM_RATE = "20/m"

# SNOW-1542: the pending upload's Save. The share claim's budget and its
# reasoning: auth-only, so the account is the bucket, and each success
# writes a Route the per-user cap already bounds.
_UPLOAD_CLAIM_RATE = _SHARE_CLAIM_RATE

# SNOW-1542: what a pending upload's map feature never carries. It is drawn
# flat until it is saved (the user scope: slope colours, terrain detail and
# 3D only once saved), so none of the saved-route terrain keys ride on it —
# ``legs`` among them, whose PRESENCE moves a route off the flat line — and
# no ``lifts_pending``, which would have the map re-read the layer for a
# lift-kind task that never runs for an unsaved route.
_UPLOAD_UNSAVED_KEYS = ("slope", "legs", "lift_ranges", "terrain", "lifts_pending")

# SNOW-1255: the drawing flag. Read on the endpoints that MAKE a drawn route
# (the preview and the save) and on the download — never on a surface that
# READS one, because a drawn route that is shared or opened on a trip must
# keep working for a viewer the flag does not cover (docs/feature-flags.md,
# the ``route_sharing`` lesson).
ROUTE_DRAWING_FLAG = "route_drawing"


def _route_row_menu_context(request: HttpRequest) -> dict[str, bool]:
    """Return the flags the route row's "…" menu decides its items by.

    Every view that renders ``routes/partials/_route.html`` for an owned row
    passes these, so a row swapped in after an upload, a rename or a claim
    offers what the same row offers when the list is read. Until SNOW-1535
    only ``route_list`` passed ``gpx_download_enabled``, and a just-uploaded
    or just-renamed row lost its Download GPX until the panel reopened.

    Args:
        request: The incoming request.

    Returns:
        ``gpx_download_enabled`` (SNOW-1260: the ``route_drawing`` flag),
        ``suunto_send_enabled`` (SNOW-1535: the ``suunto_route_sync``
        flag) and ``suunto_connected`` (whether the reader has Suunto
        connected; only asked with the flag on, so a reader outside it
        pays no query).

    """
    suunto = suunto_enabled(request)
    return {
        "gpx_download_enabled": bool(flag_is_active(request, ROUTE_DRAWING_FLAG)),
        "suunto_send_enabled": suunto,
        "suunto_connected": suunto and has_suunto_connection(request.user),
    }


# The preview's budget, keyed on the client IP because drawing needs no
# account. One request per waypoint placed, debounced on the client so a
# burst of taps costs one; a person drawing quickly places a point every
# second or two, so 60/m is a generous ceiling for a human and a hard one
# for a script spending terrain-tile reads on the server's behalf.
_DRAW_PREVIEW_RATE = "60/m"

# SNOW-1417: an SAC tour's Feature read as it is stored, without the terrain
# walk. A download saves every tour in an area, which can be well over a
# hundred, so the walk's budget would leave most of them refused and the
# area never complete. The walk itself (``?sample=1``) keeps the preview's.
_SKI_TOUR_READ_RATE = "600/m"

# The save's budget: the same as an upload's, because each one writes a row
# against the same per-user cap.
_DRAW_CREATE_RATE = "10/m"

# A sign-in moves a device's routes in one after another (SNOW-1761), 25 at
# most, so this leaves room for the whole of it and a retry.
_DEVICE_IMPORT_RATE = "60/m"

# SNOW-1762: a file read for a guest, keyed on the client IP. Reading one is
# an upload's work, so it has an upload's budget; describing again a track
# that is already on the device has the preview's, since a release has a
# device ask about every one it holds.
_DEVICE_FILE_RATE = "10/m"

# Fixed reply for waypoints that cannot make a route. The validation message
# itself is logged, never returned — the same rule ``route_create`` keeps for
# a parse error.
_DRAWN_REJECTED_MESSAGE = "Those points could not be read as a route."

# The 410 body for a share link that has stopped working. Deliberately says
# nothing about WHY: expired, revoked and route-deleted are one answer to a
# holder of the link, and distinguishing them would tell a guesser which
# tokens have ever existed.
_SHARE_GONE_BODY = (
    "<html><body><h1>410 Gone</h1>"
    "<p>This route link is no longer available.</p></body></html>"
)


def _share_follow_rate_limit_key(group: str, request: HttpRequest) -> str:
    """Return the rate-limit bucket for a share-link follow: (token, IP).

    The routes twin of ``apps.public.views._share_rate_limit_key``, and
    keyed the same way for the same reason: one visitor re-following their
    own link is unaffected, while a scanner hammering a single link is
    bounded, and a NATed office network does not share one budget across
    unrelated links.

    Args:
        group: The django-ratelimit group name (unused — one group here,
            shared by the 2-D and 3-D follows).
        request: The current HTTP request.

    Returns:
        An opaque bucket key.

    """
    match = request.resolver_match
    token = match.kwargs.get("token", "") if match is not None else ""
    return share_follow_bucket(token, request)


def _pending_shares_for(request: HttpRequest) -> list[RouteShare]:
    """Return this request's pending shares, or nothing when there are none.

    The guard the two widened endpoints share, and the reason neither of
    them costs a visitor who has never followed a share link anything: the
    session read is a dict lookup on an object the auth middleware has
    already loaded, and the database query sits behind it. An empty list
    short-circuits before the query is ever built, which is what keeps the
    homepage's query count where it was.

    Args:
        request: The current HTTP request.

    Returns:
        The claimable shares this session is holding, oldest-followed
        first; empty when there are none.

    """
    if not pending_tokens(request.session):
        return []
    return pending_shares(request.session)


def _pending_upload_for(request: HttpRequest) -> Route | None:
    """Return this request's pending upload as an unsaved Route (SNOW-1542).

    The upload twin of ``_pending_shares_for``: a session lookup and no
    query, so a visitor who never carried a route over from the GPX
    Explorer pays nothing.

    Args:
        request: The current HTTP request.

    Returns:
        The draft Route, or None when the session holds no live upload.

    """
    upload = pending_upload(request.session)
    return draft_pending_route(upload) if upload is not None else None


def _upload_feature(draft: Route) -> dict[str, Any]:
    """Build the map feature for a pending upload, drawn flat (SNOW-1542).

    Built by ``_route_feature`` from the unsaved Route, so it reads like
    every other route; identified as a pending share is — ``token`` and
    ``pending`` — plus ``upload``, which tells the map which Save endpoint
    to call, and never a ``uuid``, since there is no row yet. The terrain
    keys are then taken off (``_UPLOAD_UNSAVED_KEYS``).

    Args:
        draft: The pending upload, from ``_pending_upload_for``.

    Returns:
        A GeoJSON Feature dict.

    """
    feature = _route_feature(
        draft, {"token": PENDING_UPLOAD_TOKEN, "pending": True, "upload": True}
    )
    for key in _UPLOAD_UNSAVED_KEYS:
        feature["properties"].pop(key, None)
    # SNOW-1562: a track with times is saved as a tour, so the rail's Save
    # says so.
    if draft.started_at is not None:
        feature["properties"]["saves_as_tour"] = True
    return feature


def _sac_tours_for(routes: list[Route]) -> dict[Any, SkiTour]:
    """Return the SAC tours ``routes`` were saved from, by uuid, in one query.

    SNOW-1303: a saved SAC tour keeps SAC's grade, time and guide link in
    its panel. A tour a later sync removed is simply absent, and its copy
    reads as any other route.

    Args:
        routes: The routes about to be described.

    Returns:
        ``{source_uuid: SkiTour}`` for every tour still held.

    """
    uuids = {route.ski_tour_uuid for route in routes if route.ski_tour_uuid}
    if not uuids:
        return {}
    return {
        tour.source_uuid: tour for tour in SkiTour.objects.filter(source_uuid__in=uuids)
    }


def _with_sac(
    feature: dict[str, Any],
    route: Route,
    tours: dict[Any, SkiTour],
    pace: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Add ``sac`` — what the tour panel says beyond the line — to a copy's Feature.

    Args:
        feature: The route's Feature, from ``_route_feature``.
        route: The route it describes.
        tours: ``_sac_tours_for``'s answer.
        pace: The reader's ``own_pace``, for their own time (SNOW-1651).

    Returns:
        ``feature``, with ``properties.sac`` when the route came from a
        tour still held.

    """
    tour = tours.get(route.ski_tour_uuid) if route.ski_tour_uuid else None
    if tour is not None:
        feature["properties"]["sac"] = {
            **tour_properties(tour),
            **_your_time(route, pace),
        }
    return feature


def _your_time(route: Route, pace: dict[str, float] | None) -> dict[str, Any]:
    """Return the reader's own time for an SAC tour's line (SNOW-1651).

    The Time line's "5h00m at M4.2" beside SAC's guide time: the line
    timed at the reader's pace (``estimate_for``), and their Up rate.
    Worked out on read; nothing is stored.

    Args:
        route: The tour's line, saved or a draft.
        pace: The reader's ``own_pace``, or None.

    Returns:
        ``{"your_time_s", "your_munter"}``, or ``{}`` with no pace or no
        known climb.

    """
    if pace is None or not route.points:
        return {}
    seconds = estimate_for(
        route.points, current_render(route), route.slope_samples, pace
    )
    if seconds is None:
        return {}
    return {"your_time_s": seconds, "your_munter": pace["up"]}


def _provenance(route: Route, *, owner: bool = True) -> dict[str, str]:
    """Return where a route came from, for the route panel's label.

    SNOW-1537, reworded by SNOW-1568: everything on the map is a route, so
    the kind says only how it arrived. ``kind`` is one of five: ``part``
    (SNOW-1743: part of a recording, saved from Edit recording by Save as
    line), ``skied``
    (saved from a recorded trip by Save to my routes, with ``day``, that
    trip's date, "Fri 13 Mar"; SNOW-1738 retired the action, and the copies
    made before it keep the label), ``sac`` (a copy of an SAC tour, or the tour
    itself), ``drawn``, and ``uploaded`` (any GPX, ``<trk>`` or ``<rte>``
    alike). "Recorded" and the file's creator are gone: a route carries no
    times, and a recording is a trip. static/js/route_rail_core.js turns
    the kind into the panel's eyebrow, "Route · Skied Fri 13 Mar".

    Args:
        route: The route to describe. Its ``skied_on_trip`` is read, so a
            caller listing many selects it.
        owner: Whether the reader owns it. A share's recipient never sees
            the sharer's trip, so for them a skied route reads as uploaded.

    Returns:
        ``{"kind": str}``, plus ``day`` for ``skied``.

    """
    trip = route.skied_on_trip if owner and route.skied_on_trip_id else None
    if trip is not None:
        return {"kind": "skied", "day": date_format(trip.date, "D j M")}
    if route.source == Route.Source.SKI_TOUR:
        return {"kind": "sac"}
    if route.source == Route.Source.DRAWN:
        return {"kind": "drawn"}
    if route.source == Route.Source.RECORDING_PART:
        return {"kind": "part"}
    return {"kind": "uploaded"}


def _route_feature(route: Route, identity: dict[str, Any]) -> dict[str, Any]:
    """Build one GeoJSON LineString Feature for a route.

    Shared by the owned and the pending branches of ``routes_geojson`` so
    one route reads identically whichever side it arrives on — the popup,
    the elevation profile and the fit-to-bounds all read these names, and
    a second copy of this dict is where they would drift apart.

    ``identity`` is the ONE thing that differs: an owned feature carries
    ``uuid``, a pending one carries ``token`` and ``pending``. Passing it
    in rather than branching inside keeps the rule that a non-owner is
    never handed a uuid visible at both call sites.

    Args:
        route: The route to describe.
        identity: The identifying properties merged into ``properties``.

    Returns:
        A GeoJSON Feature dict.

    """
    # SNOW-1309: everything below the row's own columns is the stored
    # render — the terrain track (SNOW-1043), the slope classes whose
    # ``seams`` index into it (SNOW-1053), the legs, the totals and the
    # ground figures, built together when the terrain was written
    # (apps/routes/services/track_render.py), so none can disagree.
    render = current_render(route)
    points = render["geometry"]
    # The one rule every surface quotes ascent and descent by — the route
    # row's template reads ``route.climb``, which reads this record too.
    # None passes straight through: "unknown", not zero.
    ascent_m, descent_m = render["ascent_m"], render["descent_m"]
    return {
        "type": "Feature",
        "geometry": {
            # Stored in GeoJSON axis order already — see routes_geojson's
            # own note and Route.points' help_text.
            "type": "LineString",
            "coordinates": points,
        },
        "properties": {
            **identity,
            "name": route.name,
            "distance_m": route.distance_m,
            "ascent_m": ascent_m,
            "descent_m": descent_m,
            # SNOW-1568: A ROUTE CARRIES NO TIME. No ``duration_s``, no
            # ``timing_summary`` and no ``estimate_s``, so no Time line, no
            # stop marks and no stop cards: time is shown only on a trip.
            # A legacy timed route (a share link may point at one) keeps
            # its stored times and reads as an untimed route.
            "bounds": route.bounds,
            # SNOW-1536: whether the owner has removed its start or its end,
            # which is what offers Restore original in the rail's menu.
            "edited": route.original is not None,
            # SNOW-1255/1258: how the route arrived.
            "source": route.source,
            # SNOW-1537/1568: the panel's eyebrow, "Route · Uploaded" and
            # the rest (``_provenance``). The sharer's trip day is the
            # owner's alone, like the uuid below.
            "provenance": _provenance(route, owner="uuid" in identity),
            # SNOW-1568: "Skied on Fri 13 Mar", linking to the trip, for
            # the owner alone — the identity says so by carrying the uuid.
            **(
                {"skied_on_trip": str(route.skied_on_trip.uuid)}
                if "uuid" in identity and route.skied_on_trip is not None
                else {}
            ),
            # SNOW-1733: whether the line's link is live, which shows Stop
            # sharing in the rail's menu, for the owner alone.
            **({"line_shared": route.line_is_live} if "uuid" in identity else {}),
            # SNOW-1743: a line with a recorded time offers no Share line
            # (``line_is_recorded``); Stop sharing stays while its link is live.
            **(
                {"line_recorded": True}
                if "uuid" in identity and line_is_recorded(route)
                else {}
            ),
            # Each OMITTED ENTIRELY when there is none, not passed through
            # as a null like the figures above — the record omits them
            # already (track_render.build_track_render), and these notes
            # are why:
            #
            # ``slope``: the key's presence says whether the route has a
            # slope record at all — the map's refetch after an upload
            # waits on exactly that. Unknown-per-segment is expressed
            # inside the value, by a null angle; see compact_slope.
            #
            # ``legs`` (SNOW-1018): the route cut at its transitions, for
            # the rail below the map. ``from``/``to`` are segment indices;
            # ``point_from``/``point_to`` slice the geometry (SNOW-1017).
            # Sent for an unsampled route too, in the indices its record
            # will have (see leg_wire). The home map's ``routes-line``
            # filter tests the key's PRESENCE.
            #
            # ``terrain`` (SNOW-961): the same record in figures, a
            # SEPARATE key from ``slope``: that one answers "is this line
            # already coloured", this one "what does the ground under it
            # amount to".
            #
            # ``lift_ranges`` (SNOW-994): a recorded route's lift rides, in
            # the legs' two index spaces (track/lift_wire.py), for the map's
            # teal line, the profile's band and the point card.
            #
            # ``breaks`` (SNOW-1732): a kept line with gaps, the index in
            # the geometry of each stretch's first vertex after a gap, so
            # the client draws no line across one and counts nothing over
            # it. Absent on a line with no gap, which is every line before.
            **{
                key: render[key]
                for key in ("slope", "legs", "lift_ranges", "terrain", "breaks")
                if key in render
            },
            # SNOW-994: rides whose kind the map is still being asked for;
            # the map refetches until it is gone, as it does for ``slope``.
            **({"lifts_pending": True} if needs_lift_kinds(route.timing) else {}),
        },
    }


def _tour_created(
    request: HttpRequest, user: User, parsed: ParsedRoute, source_filename: str
) -> HttpResponse:
    """Make a trip from a timed upload and answer its row (SNOW-1562).

    The answer is ``trips/partials/_tour_uploaded.html``: the trip's bbox
    as ``data-row-focus`` and its line as ``data-row-notice``, the two
    things static/js/routes.js reads off an upload's response, plus
    ``data-upload-tour``, which tells it the line made a trip, and
    (SNOW-1568) the card's actions: Open trip, and Add to for each same-day
    trip with no recorded line.

    There is no cap on trips (SNOW-1737), so a timed upload always makes a
    trip.

    Args:
        request: The upload request.
        user: Its signed-in user, the trip's organiser.
        parsed: The parsed file, with times.
        source_filename: The file's name, logged.

    Returns:
        The trip's row.

    """
    trip = create_tour(user, parsed, source_filename=source_filename)
    return render(
        request, "trips/partials/_tour_uploaded.html", recorded_trip_offers(trip)
    )


class _UploadRefused(Exception):
    """A posted file that is missing, too large or not a GPX we can read."""

    def __init__(self, message: str, status: int) -> None:
        """Hold the answer.

        Args:
            message: What to say; it repeats nothing from the file.
            status: The HTTP status.

        """
        super().__init__(message)
        self.message = message
        self.status = status


def _read_upload(request: HttpRequest) -> tuple[ParsedRoute, str]:
    """Read the posted GPX file, cheapest check first: presence, size, parse.

    Shared by an account's upload and a guest's (SNOW-1762), so the two take
    the same files and refuse the same ones.

    Args:
        request: The multipart POST request.

    Returns:
        ``(parsed, source_filename)``.

    Raises:
        _UploadRefused: 400 with no file or an unreadable one, 413 over
            ``settings.ROUTE_UPLOAD_MAX_BYTES``.

    """
    upload = request.FILES.get(_UPLOAD_FIELD)
    if upload is None:
        raise _UploadRefused("A .gpx file is required.", 400)
    if upload.size is not None and upload.size > settings.ROUTE_UPLOAD_MAX_BYTES:
        logger.info(
            "Route upload rejected: user=%s size=%s exceeds %s bytes",
            request.user.pk,
            upload.size,
            settings.ROUTE_UPLOAD_MAX_BYTES,
        )
        raise _UploadRefused(
            f"That file is too large — the limit is "
            f"{settings.ROUTE_UPLOAD_MAX_BYTES} bytes.",
            413,
        )
    try:
        return parse_gpx(upload.read()), upload.name or ""
    except GPXParseError as exc:
        # The parser's own message is logged, never returned. It carries
        # internals a caller has no use for — expat's line/column detail,
        # and for a rejected entity payload the attacker's own system_id
        # reflected back — so the response is a fixed string and the
        # diagnosis lives in the log.
        logger.info("Route upload rejected: user=%s %s", request.user.pk, exc)
        raise _UploadRefused(_GPX_REJECTED_MESSAGE, 400) from exc


@require_htmx
@require_POST
@ratelimit(key="user", rate="10/m", block=False)
def route_create(request: HttpRequest) -> HttpResponse:
    """Ingest an uploaded GPX file and return the route-row partial.

    The row is rendered with ``map_focus=True`` (SNOW-886), which is what
    stamps ``data-row-focus`` with the route's bbox. ``route_list``
    hardcodes the same thing for every row it renders, and for the same
    reason: since SNOW-803 the map sheet is the ONLY surface either
    response reaches, so a row without the attribute is a row whose name
    frames nothing. static/js/routes.js reads the bbox straight back out
    of this response to fit the camera to the track that was just
    uploaded, rather than racing a re-read of the list for it.

    Validates the request in cheapest-first order — auth, rate limit,
    presence, size, then parse — so an oversized or absent file never
    reaches the XML parser.

    ``settings.ROUTE_UPLOAD_MAX_BYTES`` is enforced against the uploaded
    file's reported size and answered with 413, which is what that status
    is for; note Django's own ``DATA_UPLOAD_MAX_MEMORY_SIZE`` governs the
    request body as a whole and is a separate, larger backstop.

    SNOW-1562: the file is parsed FIRST, because what it holds decides
    what it becomes. A file with times becomes a tour under Trips
    (``_tour_created``), which no cap limits (SNOW-1737); a file without is
    a route, as it always was, and counts against the routes cap.

    When the user has reached ``settings.ROUTES_MAX_PER_USER``, renders
    ``_route_limit.html`` at HTTP 409 rather than creating a row — a cap is
    a permanent failure (only deleting a route clears it), so 409 and not
    the transient 429, matching ``favourite_create``.

    Errors:
        400 — non-HTMX request; no file supplied; unparseable GPX.
        403 — anonymous request.
        409 — the user has reached ``settings.ROUTES_MAX_PER_USER`` (an
              untimed file).
        413 — the upload exceeds ``settings.ROUTE_UPLOAD_MAX_BYTES``.
        429 — rate limit exceeded (> 10 uploads/min per user).

    Args:
        request: The incoming HTMX multipart POST request.

    Returns:
        The rendered route-row or limit-reached partial, or an error
        response.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    if getattr(request, "limited", False):
        return HttpResponse(
            "Rate limit exceeded — please wait before uploading another route.",
            status=429,
        )

    try:
        parsed, source_filename = _read_upload(request)
    except _UploadRefused as refused:
        return HttpResponse(refused.message, status=refused.status)

    # SNOW-1562: a GPX with times is what was skied, so it becomes a TOUR
    # under Trips and no Route at all, so the routes cap is never consulted
    # for it (and trips have no cap, SNOW-1737).
    if parsed.started_at is not None:
        return _tour_created(request, request.user, parsed, source_filename)

    try:
        route = save_parsed_route(request.user, parsed, source_filename=source_filename)
    except RouteLimitReached:
        logger.info("Route create blocked: user=%s hit the cap", request.user.pk)
        return render(request, "routes/partials/_route_limit.html", {}, status=409)
    track_import = TrackImport(count=parsed.track_count, position=parsed.track_position)

    # SNOW-996: say which track of a multi-track file this is. Only here —
    # route_list re-renders the same row with no such context, so the line
    # is gone the next time the panel opens, and nothing is stored.
    return render(
        request,
        "routes/partials/_route.html",
        {
            "route": route,
            "map_focus": True,
            "track_import": track_import,
            **_route_row_menu_context(request),
        },
    )


@require_htmx
@require_POST
def route_rename(request: HttpRequest, uuid: UUID) -> HttpResponse:
    """Rename an existing Route owned by the requesting user.

    Args:
        request: The incoming HTMX POST request. Expects a ``name`` field,
            rejected with 400 if it exceeds ``Route.name``'s max_length.
        uuid: The Route's uuid, from the URL.

    Returns:
        The rendered updated route-row partial, or an error response.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    try:
        route = Route.objects.for_user(request.user).get(uuid=uuid)
    except Route.DoesNotExist:
        return HttpResponse("Route not found.", status=404)

    name = request.POST.get("name", "")
    if len(name) > _NAME_MAX_LENGTH:
        return HttpResponse(
            f"name must be at most {_NAME_MAX_LENGTH} characters.", status=400
        )

    route.name = name
    # updated_at is auto_now — it must be in update_fields or the DB column
    # is left stale, since save(update_fields=...) skips every field not
    # explicitly listed (auto_now is applied in Python, not by the DB).
    route.save(update_fields=["name", "updated_at"])

    return render(
        request,
        "routes/partials/_route.html",
        {"route": route, "map_focus": True, **_route_row_menu_context(request)},
    )


@require_htmx
@require_POST
def route_delete(request: HttpRequest, uuid: UUID) -> HttpResponse:
    """Delete an existing Route owned by the requesting user.

    Args:
        request: The incoming HTMX POST request.
        uuid: The Route's uuid, from the URL.

    Returns:
        An empty 200 response on success, or an error response.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    try:
        delete_route(request.user, uuid)
    except Route.DoesNotExist:
        return HttpResponse("Route not found.", status=404)

    return HttpResponse("")


def _planned_route_ids(user: Any) -> set[int]:
    """Return the ids of the routes the reader's Planned trips were planned from.

    SNOW-1731. A Planned trip draws its own line, so the route named by its
    ``Trip.route`` is neither drawn at rest nor listed under Other: the map
    and the list would show one line twice. A trip is Planned until it has
    a recording (``started_at``), as ``apps.trips.views._trip_line_features``
    says. Trips the reader joined count; the route is still the organiser's,
    so it is in no other reader's feed. One query.

    Args:
        user: The signed-in reader.

    Returns:
        Route primary keys.

    """
    return set(
        Trip.objects.for_user(user)
        .filter(started_at__isnull=True, route__isnull=False)
        .values_list("route_id", flat=True)
    )


# SNOW-1731: what a Planned or Recorded row in Saved → Routes reads: its
# name, day and time, its figures (distance, ``climb`` over its render, the
# day's length) and its bounds, which the row's press frames.
_ROUTE_TRIP_ROW_FIELDS = (
    "uuid",
    "name",
    "route_name",
    "date",
    "start_time",
    "started_at",
    "distance_m",
    "ascent_m",
    "descent_m",
    "duration",
    "bounds",
    "points",
    "breaks",
    "slope_samples",
    "track_render",
)


def _line_lists(user: Any) -> tuple[list[Trip], list[Trip], set[int]]:
    """Return the reader's Planned and Recorded trips, and the planned-from routes.

    SNOW-1731: Saved → Routes lists every line under Planned, Recorded and
    Other. Planned is every trip with no recording, soonest first; Recorded
    every trip with one (``started_at``), newest first. The third value is
    ``_planned_route_ids``, worked out from the Planned trips already read,
    so the whole costs one query.

    Args:
        user: The signed-in reader.

    Returns:
        ``(planned, recorded, planned_route_ids)``.

    """
    trips = list(Trip.objects.for_user(user).only(*_ROUTE_TRIP_ROW_FIELDS, "route_id"))
    planned = [trip for trip in trips if trip.started_at is None]
    recorded = [trip for trip in trips if trip.started_at is not None]
    planned.sort(key=lambda trip: (trip.date, trip.start_time))
    recorded.sort(key=lambda trip: (trip.date, trip.start_time), reverse=True)
    return planned, recorded, {t.route_id for t in planned if t.route_id is not None}


@require_htmx
@require_GET
def route_list(request: HttpRequest) -> HttpResponse:
    """Render the requesting user's own routes list partial.

    Backs the map sheet's routes panel (SNOW-686), which lazy-loads this
    endpoint over HTMX every time it opens rather than holding rows across
    an open/close cycle — so a row deleted or renamed in one session can
    never survive into the next.

    One template, ``_route_list_map.html``. Until SNOW-803 a ``?variant=``
    parameter chose between it and an account-page sibling; that page is
    gone, the map sheet is this endpoint's only surface, and a parameter
    is ignored.

    No freshness headers and no offline-cache sidecar. A route has no
    safety-critical constituent to go stale (it is the user's own geometry,
    not a danger rating), and no sidecar is needed because the panel's offline
    read (SNOW-950, static/js/routes_offline.js) stores this response's
    rendered body verbatim rather than a record per route. The map layer's own
    copy is SNOW-687's ``routes_geojson`` below, write-through cached by
    static/js/map_overlay_offline_cache.js.

    SNOW-764 WIDENED THE ANONYMOUS BRANCH. 403 is still the answer for a
    visitor with nothing pending, which is every visitor who has not
    followed a share link. One who HAS gets the list, holding only the
    pending rows — they have been handed a route to look at and the panel
    is where a route is read, so refusing it until sign-in would leave the
    link landing on a panel that says "sign in" about something they were
    already shown. See this module's header for the three properties that
    keep that widening from being an ownership hole.

    Pending rows render ABOVE owned ones, on both variants. They are the
    reason the panel was opened, they are the only rows carrying an action
    the user has not yet taken, and a share claimed into a list of
    twenty-four would otherwise arrive below the fold.

    SNOW-1542 adds a pending UPLOAD — a route carried over from the GPX
    Explorer — on the same terms: it widens the anonymous branch, and its
    row leads the pending block.

    SNOW-1731 lists EVERY LINE: below the pending rows, the reader's trips
    under Planned (no recording, soonest first) and Recorded (newest
    first), then their routes under Other (``_line_lists``). A route a
    Planned trip was planned from is that trip's line and leaves Other. An
    empty heading is omitted, and the empty clause shows only when there
    is no line at all.

    Errors:
        400 — non-HTMX request.
        403 — anonymous request holding no pending share or upload.

    Args:
        request: The incoming HTMX GET request.

    Returns:
        Rendered ``_route_list_map.html``, or an error response.

    """
    pending = _pending_shares_for(request)
    upload = _pending_upload_for(request)

    if not request.user.is_authenticated and not pending and upload is None:
        return HttpResponse("Authentication required.", status=403)

    routes = (
        # SNOW-1568: the trip a saved route was skied on, for its eyebrow.
        list(Route.objects.for_user(request.user).select_related("skied_on_trip"))
        if request.user.is_authenticated
        else []
    )
    # SNOW-1731: every line, under Planned, Recorded and Other. A route a
    # Planned trip was planned from is that trip's line, so it leaves Other.
    planned, recorded, planned_route_ids = (
        _line_lists(request.user) if request.user.is_authenticated else ([], [], set())
    )
    routes = [route for route in routes if route.pk not in planned_route_ids]
    any_line = bool(routes or planned or recorded)

    menu = _route_row_menu_context(request)
    drawing = menu["gpx_download_enabled"]
    return render(
        request,
        "routes/partials/_route_list_map.html",
        {
            "routes": routes,
            "planned_trips": planned,
            "recorded_trips": recorded,
            "pending_shares": pending,
            # SNOW-1542: a route carried over from the GPX Explorer, first
            # of the pending rows, and where its signed-out Save sends the
            # visitor: back to the map with the route framed.
            "pending_upload_route": upload,
            # SNOW-1230: the empty clause offers the example route. Only
            # asked when the clause will render, so a list with rows pays
            # no query for it.
            "example_available": (
                not any_line
                and not pending
                and upload is None
                and example_share() is not None
            ),
            # SNOW-764: whether an owned row draws its Share control. It was
            # a per-surface condition while /account/routes/ rendered the
            # same row with no handler for it; the map panel is the only
            # surface since SNOW-803, and static/js/routes.js wires Share.
            "sharing_enabled": True,
            # SNOW-1260: the row menu's Download GPX, behind the drawing
            # flag while that feature is a prototype; SNOW-1535: its Send
            # to Suunto / Connect Suunto, behind suunto_route_sync.
            **menu,
            # SNOW-1278: the empty clause names the three ways to add a
            # route the panel's foot offers while the flag is on.
            "route_drawing_enabled": drawing,
        },
    )


# ---------------------------------------------------------------------------
# routes_geojson (SNOW-687) — the map layer's data
# ---------------------------------------------------------------------------


@require_GET
# Per-user data, so ``private`` and ``no-store``: this payload must never be
# held by an intermediate cache and handed to a different visitor. Mirrors
# ``favourites_geojson``'s header and ``community_reports_geojson``'s
# decorator.
@cache_control(private=True, no_store=True)
def routes_geojson(request: HttpRequest) -> JsonResponse:
    """Return a FeatureCollection of the requesting user's own routes.

    Backs the map's routes line layer (SNOW-687). One ``LineString``
    Feature per route, whose ``coordinates`` are the terrain track —
    ``Route.points`` (``[lon, lat, ele]`` in GeoJSON axis order, RFC 7946,
    already simplified at ingest, so no axis swap can creep in) merged with
    the slope record's 25 m boundary points when the record carries model
    heights, every point on the terrain model's height and any run the
    model does not cover rebased onto its datum (SNOW-1043,
    ``track.terrain_heights``). A barometric altimeter
    drifts, and the profile drawn from it drew climbs that never happened.
    The boundary points lie on the stored line, so the drawn line does
    not change, and the legs' ``point_from``/``point_to`` index this list.

    Properties per feature: ``uuid``, ``name``, ``distance_m``,
    ``ascent_m``, ``descent_m``, ``duration_s`` and ``bounds``; an owned
    route adds ``planned`` (SNOW-1731), true while one of the reader's
    Planned trips was planned from it, which keeps it off the map at rest
    (the trip draws its own line); a copy of
    an SAC tour adds ``sac``, the tour's ``tour_properties`` (SNOW-1303),
    from one query for every copy.
    ``ascent_m`` and ``descent_m`` are summed over those same coordinates
    when the record has model heights, and passed through **as stored**
    otherwise, including ``None`` — ``Route``'s own docstring is explicit
    that null means "the source file carried no elevation data", not
    "flat", and the client omits those figures entirely rather than
    rendering a zero for an unknown.

    ``duration_s`` is DERIVED here rather than sending ``started_at`` and
    ``finished_at`` as a pair (SNOW-750). The popup renders one elapsed
    figure; shipping two ISO strings would push date parsing and a
    timezone question onto the client for a subtraction the server has
    already done. It carries the same null contract as the elevation
    figures — an untimed route sends ``None`` and shows no duration.
    ``bounds`` rides on the feature so a tap can fit the viewport to the
    route from the payload the map already holds, offline included.

    The per-point elevation the popup's profile chart is drawn from needs
    no property of its own: it is already the third ordinate of every
    coordinate in ``geometry``, which RFC 7946 allows and MapLibre
    ignores. ``static/js/elevation_profile_core.js`` reads it from there.

    SNOW-910 ADDS ``slope``, and only to a route that has been sampled —
    the property is absent rather than null otherwise, because its
    presence is what tells the map the route is already being painted by
    the slope layers. Its shape is a COMPACT form of the stored record
    (see ``compact_slope``), not the record itself: the PER-SEGMENT
    aspect and the named unknown reason stay on the server for SNOW-911
    and SNOW-839. What travels beside the angles is DERIVED rather than
    reduced — the no-fall passages (SNOW-964) and the fall-line marks,
    which are a bearing at a point every few hundred metres of steep
    ground rather than an aspect per segment.

    Not ``@require_htmx`` — consumed by a JS ``fetch()`` call, not an HTMX
    swap. Owner-scoped via ``Route.objects.for_user()``, in **one** query
    however many routes the user has.

    Freshness headers follow ``apps.map.api.community_reports_geojson``
    rather than ``favourites_geojson`` (which carries none):
    ``generated_at`` is the newest route's ``updated_at``, falling back to
    "now" for a user with no routes at all, and ``unsafe_after`` is
    ``None`` — a user's own uploaded track is not safety-critical data, so
    the client's freshness state saturates at "stale" and never escalates
    to "unsafe". The default 24h ``max_age`` applies.

    SNOW-764 ADDS PENDING FEATURES. A request whose session holds a
    pending share gets that share's route drawn too, whether or not the
    requester is signed in — the deep link lands here, and a map that
    could not draw the shared line would be a link to nothing. A pending
    feature carries the same display fields plus ``token`` and
    ``pending: true``, and DELIBERATELY NO ``uuid``: the rename and delete
    endpoints are addressed by uuid and owner-scoped, so a non-owner must
    never be handed one. ``static/js/map.js`` keys the pending line off
    ``token`` for exactly that reason.

    SNOW-1542 ADDS A PENDING UPLOAD the same way: a route carried over
    from the GPX Explorer, drawn for whoever holds the session, keyed on
    the fixed ``token`` ``"upload"`` with ``pending`` and ``upload`` set and
    no ``uuid``, and drawn flat — none of the terrain keys (see
    ``_upload_feature``).

    ``private, no-store`` was already required because the payload varied
    per user; it now varies per SESSION as well, which needs the same
    header and no additional one.

    Args:
        request: The incoming GET request.

    Returns:
        A JsonResponse with a FeatureCollection payload, or a 403 error.

    """
    pending = _pending_shares_for(request)
    upload = _pending_upload_for(request)

    if not request.user.is_authenticated and not pending and upload is None:
        return JsonResponse({"error": "authentication_required"}, status=403)

    routes = (
        list(Route.objects.for_user(request.user).select_related("skied_on_trip"))
        if request.user.is_authenticated
        else []
    )

    # SNOW-1731: a route a Planned trip was planned from is drawn as that
    # trip's line, so the map keeps it off the at-rest drawing.
    planned_ids = (
        _planned_route_ids(request.user) if request.user.is_authenticated else set()
    )
    tours = _sac_tours_for(
        routes + [share.route for share in pending if share.route is not None]
    )
    # SNOW-1651: a saved SAC copy carries the reader's own time.
    pace = own_pace(request.user) if tours else None
    newest: datetime | None = None
    features: list[dict[str, Any]] = []
    for route in routes:
        if newest is None or route.updated_at > newest:
            newest = route.updated_at
        owned: dict[str, Any] = {
            "uuid": str(route.uuid),
            "planned": route.pk in planned_ids,
        }
        features.append(_with_sac(_route_feature(route, owned), route, tours, pace))

    for share in pending:
        # ``pending_shares`` only ever returns active shares, so the route
        # is present; the local narrows the nullable FK for mypy.
        shared = share.route
        if shared is None:
            continue
        identity: dict[str, Any] = {"token": share.token, "pending": True}
        if share.is_example:
            # SNOW-1230: the map reads these to mark the example's day and
            # to offer no Save — the example is never claimed.
            identity["example"] = True
            identity["example_date"] = (
                share.example_date.isoformat() if share.example_date else None
            )
        features.append(
            _with_sac(_route_feature(shared, identity), shared, tours, pace)
        )

    if upload is not None:
        features.append(_upload_feature(upload))

    response = JsonResponse(
        {
            "type": "FeatureCollection",
            "features": features,
        }
    )
    apply_freshness_headers(
        response,
        generated_at=newest or timezone.now(),
        unsafe_after=None,
    )
    return response


@require_GET
# Per-user data, as routes.geojson: never held by a shared cache.
@cache_control(private=True, no_store=True)
def route_terrain(request: HttpRequest, uuid: UUID) -> JsonResponse:
    """Return one of the requesting user's routes' terrain rows as JSON.

    SNOW-1146. Backs the route panel's terrain data, the figures behind
    the point on the profile, which every user reveals from the point
    header's terrain slope line. Until then the readout was staff only
    and read the staff terrain table (``public:route_terrain``,
    ``?format=json``), which serves any route; this serves the owner's
    own, so the staff page stays staff only. The rows are the same
    ``terrain_detail`` rows, one per segment by index, and carry no
    coordinate — distances, heights and bearings only.

    Not ``@require_htmx`` — a JS ``fetch()`` from static/js/route_rail.js,
    loaded the first time the data is revealed for a route.

    Args:
        request: The incoming GET request.
        uuid: The Route's uuid, from the URL.

    Returns:
        ``{"rows": [...]}`` (empty for a route never sampled), 403 for an
        anonymous caller, 404 for a route the caller does not own.

    """
    if not request.user.is_authenticated:
        return JsonResponse({"error": "authentication_required"}, status=403)

    try:
        route = Route.objects.for_user(request.user).get(uuid=uuid)
    except Route.DoesNotExist:
        return JsonResponse({"error": "not_found"}, status=404)

    # SNOW-1309: stored with the route's render, never computed per request.
    return JsonResponse({"rows": current_render(route)["rows"]})


@require_GET
# Per-session data, as routes.geojson's pending branch: never held by a
# shared cache.
@cache_control(private=True, no_store=True)
def route_share_terrain(request: HttpRequest, token: str) -> JsonResponse:
    """Return a pending share's terrain rows as JSON (SNOW-1230).

    The pending-share twin of ``route_terrain``, so the terrain data behind
    the point card opens for a route someone was SENT, signed in or not —
    Hugo's call on SNOW-1230: "terrain data for any shared route". The
    example route is one such share.

    Gated exactly as the two widened endpoints are (this module's header):
    on the SESSION's pending tokens, never on the URL alone. The token in
    the path must already be in this browser's pending list — which only
    ``route_share_redirect`` and ``route_example`` write — and must still
    resolve to a live share. A token typed into the URL by anyone else
    answers 404, so this is not a guessing oracle. The rows carry no
    coordinate (``terrain_detail``), and the share already sends its
    recipient the full slope record they summarise.

    Args:
        request: The incoming GET request.
        token: The share token, from the URL.

    Returns:
        ``{"rows": [...]}``, or 404 for a token this session does not hold
        or a share that is no longer live.

    """
    if token not in pending_tokens(request.session):
        return JsonResponse({"error": "not_found"}, status=404)

    share = (
        RouteShare.objects.active().select_related("route").filter(token=token).first()
    )
    route = share.route if share is not None else None
    if route is None:
        return JsonResponse({"error": "not_found"}, status=404)

    # SNOW-1309: stored with the route's render, never computed per request.
    return JsonResponse({"rows": current_render(route)["rows"]})


# ---------------------------------------------------------------------------
# Sharing (SNOW-764)
# ---------------------------------------------------------------------------


@require_http_methods(["GET", "HEAD"])
@ratelimit(
    group=_SHARE_FOLLOW_GROUP,
    key=_share_follow_rate_limit_key,
    rate=_SHARE_FOLLOW_RATE,
    block=False,
)
def route_share_redirect(request: HttpRequest, token: str) -> HttpResponse:
    """Follow a share link: remember the token and 302 to the map.

    The recipient's entry point, and the only way a token reaches a
    session. It does not claim anything — the recipient may not be signed
    in, and even a signed-in one should see what they are being given
    before it lands on their account. What it does is record the intent
    and put the map in front of them with the route drawn:
    ``/?route_share=<token>``, which ``static/js/map.js`` consumes and
    strips.

    THE SESSION IS WHY THIS WORKS ACROSS SIGN-IN. An anonymous recipient
    signs in from the map, comes back, and the parameter that brought them
    is long gone from the address bar; the session carries the pending
    token through that round trip, so the Save control is still there
    when they return. See
    ``docs/decisions/route-share-pending-claim-in-session.md``.

    No 301, ever. A 301 is cached aggressively and by the browser itself,
    so a second follow of the same link would never reach this view and
    would never re-seat the token in a session that had since expired.
    ``Cache-Control: no-store`` for the same reason, and because the
    response's effect is per-session.

    ONLY A REAL NAVIGATION WRITES TO THE SESSION. Speculative requests
    (HEAD, ``Sec-Purpose: prefetch``/``prerender``) still redirect but
    write NOTHING — a browser prefetching a link in a chat window has not
    been given a route, and writing a session for one would both mis-state
    intent and let a scanner grow the session table by prefetch alone.
    Neither does a PASSIVE SUBRESOURCE load: an ``<img src="…">`` or
    ``<iframe src="…">`` on any page anywhere would otherwise plant a token
    in every visitor's session with no interaction at all. ``Sec-Fetch-Dest``
    tells the two apart and ``apps.core.http.is_top_level_navigation``
    reads it — including why an absent header is allowed through.

    Errors:
        404 — the token matches no share at all.
        410 — the share exists but is expired or its route was deleted.
        429 — rate limit exceeded (30/hour per token+IP).

    Args:
        request: The incoming GET or HEAD request.
        token: The share token, from the URL.

    Returns:
        A 302 to the map, or a 404/410/429.

    """
    url = f"{reverse('public:map')}?route_share={token}"
    return _follow_route_share(request, token, lambda _share: url)


@require_http_methods(["GET", "HEAD"])
@ratelimit(
    group=_SHARE_FOLLOW_GROUP,
    key=_share_follow_rate_limit_key,
    rate=_SHARE_FOLLOW_RATE,
    block=False,
)
def route_share_redirect_3d(request: HttpRequest, token: str) -> HttpResponse:
    """Follow a share link into the map's 3D view: ``/routes/s/<token>/3d/``.

    The same follow as ``route_share_redirect`` — the same 404/410/429, the
    same rate-limit bucket and the same pending token seated in the session
    — with the 3D view as the destination:
    ``/map/?route_share=<token>&at=…&view=3d``, for any live share. The
    visitor still sees only the routes their own session followed, through
    ``routes.geojson``, never the sharer's others. A real navigation also
    seats the session's 3D grant (SNOW-1469), so while the sharer is inside
    ``map_3d`` and the share stays claimable the map opens in 3D for anyone,
    signed in or not; otherwise it opens flat, framed on the route.

    The map's route Shares copy this link while it is in 3D, with no camera.
    An old ``/map/3d/`` link's ``at`` is carried across, and nothing else.
    With no readable ``at`` the destination is framed on the shared route
    (``_route_camera``, pitch 0, so the map still tilts in), because the map
    judges 3D's coverage on the boot camera's centre: without one it would
    judge a Swiss route on wherever the reader last left the map, and a
    reader last in the Écrins would open it flat.

    Args:
        request: The incoming GET or HEAD request.
        token: The share token, from the URL.

    Returns:
        A 302 to the map's 3D view, or a 404/410/429.

    """
    incoming_at = request.GET.get("at")

    def destination(share: RouteShare) -> str:
        """Build the 3D map URL for a live share.

        Args:
            share: The followed share, its route loaded.

        Returns:
            ``/map/?route_share=…&at=…&view=3d``.

        """
        query = {"route_share": token}
        # The map decides 3D's coverage on the boot camera's centre, so a
        # link with no camera of its own would be judged on wherever the
        # reader last left the map. The route's own frame decides it.
        at = (
            incoming_at
            if _is_linked_camera(incoming_at)
            # A live share always has its route; is_live checked it.
            else _route_camera(share.route.bounds if share.route else None)
        )
        if at is not None:
            query["at"] = at
        query["view"] = "3d"
        return f"{reverse('public:map')}?{urlencode(query, safe=',')}"

    return _follow_route_share(request, token, destination, grant_3d=True)


def _is_linked_camera(value: str | None) -> bool:
    """Say whether ``value`` is a camera /map/ would read from ``?at=``.

    The server's copy of ``static/js/map_view_core.js`` ``readCamera``'s
    test: five finite numbers, a longitude within ±180, a latitude within
    ±90, a zoom from 0 to 22 and a pitch from 0 to the linked ceiling.

    Args:
        value: The ``at`` query value, or None when absent.

    Returns:
        True when the map would boot on it.

    """
    if not value:
        return False
    try:
        lng, lat, zoom, pitch, bearing = (float(part) for part in value.split(","))
    except ValueError:
        return False
    if not all(math.isfinite(n) for n in (lng, lat, zoom, pitch, bearing)):
        return False
    return (
        abs(lng) <= 180
        and abs(lat) <= 90
        and 0 <= zoom <= 22
        and 0 <= pitch <= _SHARE_3D_MAX_LINKED_PITCH
    )


def _route_camera(bounds: Any) -> str | None:
    """Frame a route's bbox as an ``?at=`` camera, flat and north-up.

    The centre of the bbox, at the zoom that fits its larger side (the
    latitude span stretched by Web Mercator's ``1 / cos(lat)``) into a
    phone-wide viewport with a margin, clamped to
    ``_SHARE_3D_MIN_ZOOM``–``_SHARE_3D_MAX_ZOOM``. A zero-span bbox (one
    point, or a straight north–south or east–west line's other axis) takes
    the ceiling. Pitch 0 means "no tilt asked for", so the map still eases
    to its opening tilt when it boots into 3D.

    Args:
        bounds: ``Route.bounds``, ``[min_lon, min_lat, max_lon, max_lat]``.

    Returns:
        ``"lng,lat,zoom,0,0"``, or None for a bbox that is not four finite
        numbers.

    """
    if not isinstance(bounds, list | tuple) or len(bounds) != 4:
        return None
    try:
        min_lon, min_lat, max_lon, max_lat = (float(n) for n in bounds)
    except TypeError, ValueError:
        return None
    if not all(math.isfinite(n) for n in (min_lon, min_lat, max_lon, max_lat)):
        return None
    lng = (min_lon + max_lon) / 2
    lat = (min_lat + max_lat) / 2
    lat_stretch = 1 / max(math.cos(math.radians(lat)), 0.01)
    span = max(abs(max_lon - min_lon), abs(max_lat - min_lat) * lat_stretch)
    if span > 0:
        framed_px = _MAPLIBRE_TILE_PX * span * _SHARE_3D_FIT_MARGIN
        fitted = math.log2(360 * _SHARE_3D_VIEWPORT_PX / framed_px)
        zoom = min(max(fitted, _SHARE_3D_MIN_ZOOM), _SHARE_3D_MAX_ZOOM)
    else:
        zoom = _SHARE_3D_MAX_ZOOM
    return f"{lng:.5f},{lat:.5f},{zoom:.2f},0,0"


def _follow_route_share(
    request: HttpRequest,
    token: str,
    destination: Callable[[RouteShare], str],
    *,
    grant_3d: bool = False,
) -> HttpResponse:
    """Check a followed share, seat its token in the session and redirect.

    The body the two share follows (flat and 3D) have in common; see
    ``route_share_redirect`` for why each step is the way it is.

    Args:
        request: The incoming GET or HEAD request.
        token: The share token, from the URL.
        destination: Builds where a live share sends the visitor, from the
            share (its route loaded), so the 3D follow can frame the route.
        grant_3d: Also seat the session's 3D grant (SNOW-1469), so the map
            opens in 3D for a visitor outside ``map_3d``. Only the 3D
            follow passes it.

    Returns:
        A 302 to ``destination(share)``, or a 404/410/429.

    """
    if getattr(request, "limited", False):
        return HttpResponse(status=429)

    try:
        share = RouteShare.objects.select_related("route").get(token=token)
    except RouteShare.DoesNotExist as exc:
        # 404 for a token that never existed, 410 below for one that did.
        # The distinction is safe here and useful: a 410 tells the holder
        # of a real link that it has expired rather than that they
        # mistyped it, and a guesser who reaches 404 has learnt only that
        # a random string is not a token.
        raise Http404("No such route share.") from exc

    if not share.is_live:
        gone = HttpResponseGone(_SHARE_GONE_BODY, content_type="text/html")
        gone["Cache-Control"] = "no-store"
        return gone

    if is_top_level_navigation(request):
        add_pending_token(request.session, token)
        if grant_3d:
            seat_map_3d_grant(request.session, token)

    redir = HttpResponseRedirect(destination(share))
    redir["Cache-Control"] = "no-store"
    return redir


@require_http_methods(["GET", "HEAD"])
def route_example(request: HttpRequest) -> HttpResponse:
    """Open the example route on the map, on its own day (SNOW-1230).

    The one address for "the example route": the map's welcome card, the
    "?" menu, the routes panel's empty clause and any link on the site or
    off it all point here, so the example can change (``set_example_route``)
    without any of them changing. It is the share link's path with the
    token looked up rather than typed: the token goes into the session as
    a followed share's does — which is what lets the panel, the profile and
    the terrain data read it — and the visitor lands on the map with the
    route framed, the date set to the example's day, and ``example=1``,
    which starts the walkthrough (static/js/map_example_guide.js).

    A fresh browser works: nothing is needed but this request. And the
    session write is as guarded as the share link's (a real navigation
    only — see ``route_share_redirect``), though here it matters less:
    the example is offered to everyone, so planting it grants nothing.

    No rate limit: there is no token to guess, and the response is a
    redirect computed from one indexed row.

    Errors:
        404 — no example route is set.

    Args:
        request: The incoming GET or HEAD request.

    Returns:
        A 302 to the map, or a 404.

    """
    share = example_share()
    if share is None:
        raise Http404("No example route is set.")

    if is_top_level_navigation(request):
        add_pending_token(request.session, share.token)

    query = f"route_share={share.token}&example=1"
    if share.example_date is not None:
        query += f"&d={share.example_date.isoformat()}"
    redir = HttpResponseRedirect(f"{reverse('public:map')}?{query}")
    redir["Cache-Control"] = "no-store"
    return redir


@require_POST
def route_share_dismiss(request: HttpRequest, token: str) -> HttpResponse:
    """Drop a pending share from this browser's session (SNOW-1230).

    Not ``@require_htmx``: a ``fetch()`` from the walkthrough, whose body is
    read by nothing. CSRF-protected like every POST.

    The example walkthrough calls this when it finishes or is exited, so
    the example stops being drawn on the map and listed in the panel —
    "dismissed", in the ticket's word — until it is opened again from the
    welcome card, the "?" menu or the panel. Nothing is deleted: the share
    is untouched and every other browser holding it keeps it.

    Answers for any token, held or not, with the same 204: dropping a token
    a session does not hold is a no-op (``drop_pending_token``), and a
    different answer would tell a caller which tokens a session holds.

    Args:
        request: The incoming POST request.
        token: The share token, from the URL.

    Returns:
        An empty 204.

    """
    # Only a held token is dropped: dropping one that is not held would
    # still write the (empty) list back, and so create a session for a
    # visitor who had none.
    if token in pending_tokens(request.session):
        drop_pending_token(request.session, token)
    return HttpResponse(status=204)


@require_htmx
@require_POST
@ratelimit(key="user", rate=_SHARE_CLAIM_RATE, block=False)
def route_share_claim(request: HttpRequest, token: str) -> HttpResponse:
    """Take a copy of a shared route onto the requesting user's account.

    Answers with ``routes/partials/_route.html`` for the NEW row — the
    same partial ``route_create`` and ``route_rename`` return — so the
    surface that posted here can swap the claimed route into its list as
    an ordinary owned row. It is owned now: the pending row it replaces
    carried a token, and this one carries a uuid, because the claimer owns
    what they claimed.

    The token is dropped from the session on success. The SHARE stays
    claimable — the link is reusable and other people may still follow it
    — what is dropped is this browser's standing intention to claim it,
    which has now been acted on. Leaving it would re-offer Save for a
    route the user already holds.

    An at-cap claim gets the same treatment an at-cap upload does: 409 and
    ``_route_limit.html``, not the transient 429. A cap is a permanent
    failure until the user deletes a route, and the copy against it is the
    same per-user cap under the same lock (see
    ``apps.routes.services.shares.claim_route_share``).

    Errors:
        400 — non-HTMX request.
        403 — anonymous request. A claim needs an account to claim ONTO;
              the map's own Save control sends an anonymous visitor to
              sign-in rather than posting here.
        404 — the share is unknown, expired, or its route has been
              deleted.
        409 — the claimer is at ``settings.ROUTES_MAX_PER_USER``.
        429 — rate limit exceeded (> 20 claims/min per user).

    Args:
        request: The incoming HTMX POST request.
        token: The share token, from the URL.

    Returns:
        The rendered route-row partial for the new copy, or an error
        response.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    # After the auth check, not before: the limiter keys on ``user``, and an
    # anonymous request has no account to bucket. Same order ``route_create``
    # puts its own limiter in, and for the same reason.
    if getattr(request, "limited", False):
        return HttpResponse(
            "Rate limit exceeded — please wait before saving another route.",
            status=429,
        )

    try:
        route = claim_route_share(request.user, token)
    except RouteShare.DoesNotExist:
        return HttpResponse("Route not found.", status=404)
    except RouteLimitReached:
        logger.info("Route claim blocked: user=%s hit the cap", request.user.pk)
        return render(request, "routes/partials/_route_limit.html", {}, status=409)

    drop_pending_token(request.session, token)

    # ``sharing_enabled`` True because of WHERE this row lands: the only
    # surface that posts here is the map panel (static/js/routes.js), and
    # the row swapped in is an ordinary owned row on the surface whose Share
    # control is wired — the same value ``route_list`` passes.
    return render(
        request,
        "routes/partials/_route.html",
        {"route": route, "sharing_enabled": True, **_route_row_menu_context(request)},
    )


@require_htmx
@require_POST
@ratelimit(key="user", rate=_UPLOAD_CLAIM_RATE, block=False)
def route_upload_claim(request: HttpRequest) -> HttpResponse:
    """Save the session's pending upload to the requesting user's account.

    SNOW-1542: the Save on a route carried over from the GPX Explorer. The
    upload twin of ``route_share_claim``, and answered the same way: the
    new row, rendered by ``routes/partials/_route.html``, which the panel's
    form swaps in for the pending row; the same 409 and
    ``_route_limit.html`` at the cap. The write is
    ``apps.routes.services.pending_uploads.claim_pending_upload``, which is
    ``save_parsed_route`` — the one write an upload makes — and drops the
    session entry once the row exists.

    Not addressed by anything in the URL: the session holds one upload at
    most, and the claim reads it from there, so nothing a caller types can
    reach another visitor's.

    SNOW-1562: a track with times is saved as a tour, under Trips, and no
    Route is written; the answer is then ``trips/partials/_tour_uploaded.html``,
    the answer route_create gives a timed upload, which static/js/routes.js
    and map.js read to send the reader to Trips.

    Errors:
        400 — non-HTMX request.
        403 — anonymous request.
        404 — the session holds no live pending upload.
        409 — the user is at ``settings.ROUTES_MAX_PER_USER``, for a track
            with no times. A track with times makes a trip, which no cap
            limits (SNOW-1737).
        429 — rate limit exceeded (> 20 saves/min per user).

    Args:
        request: The incoming HTMX POST request.

    Returns:
        The rendered route-row partial for the saved route, or an error
        response.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    if getattr(request, "limited", False):
        return HttpResponse(
            "Rate limit exceeded — please wait before saving another route.",
            status=429,
        )

    try:
        saved = claim_pending_upload(
            request.user, request.session, save_tour=create_tour
        )
    except NoPendingUpload:
        return HttpResponse("Route not found.", status=404)
    except RouteLimitReached:
        logger.info("Upload claim blocked: user=%s hit the cap", request.user.pk)
        return render(request, "routes/partials/_route_limit.html", {}, status=409)

    # SNOW-1562: a track with times was saved as a tour, under Trips, and
    # answers as route_create's timed upload does.
    if not isinstance(saved, Route):
        return render(
            request, "trips/partials/_tour_uploaded.html", recorded_trip_offers(saved)
        )
    route = saved

    # ``sharing_enabled`` for the reason ``route_share_claim`` gives: the
    # map panel is the only surface that posts here.
    return render(
        request,
        "routes/partials/_route.html",
        {"route": route, "sharing_enabled": True, **_route_row_menu_context(request)},
    )


# ---------------------------------------------------------------------------
# Full-page views
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Editing a route (SNOW-1536)
# ---------------------------------------------------------------------------


def _edited_response(result: EditResult, viewer: Any) -> JsonResponse:
    """Return an edit's or a Restore's answer: the route's Feature, re-read.

    The Feature ``routes_geojson`` builds for the route as it now is, so
    the rail redraws from exactly what the map will draw on its next
    fetch, plus ``previous_kept`` — the window the route was before,
    which Undo posts back as ``kept``, and ``previous_marks`` (SNOW-1741),
    which it posts beside it as ``marks``. Foreign members of the Feature
    (RFC 7946 §6.1), not properties, because they are about the request
    and not the route.

    Args:
        result: The service's ``EditResult``.
        viewer: ``request.user``, whose pace times an SAC copy (SNOW-1651).

    Returns:
        The JsonResponse.

    """
    route = result.route
    feature = _with_sac(
        _route_feature(route, {"uuid": str(route.uuid)}),
        route,
        _sac_tours_for([route]),
        own_pace(viewer),
    )
    return JsonResponse(
        {
            **feature,
            "previous_kept": result.previous_kept,
            "previous_marks": result.previous_marks,
        }
    )


@require_POST
@ratelimit(key="user", rate=_EDIT_RATE, block=False)
def route_edit(request: HttpRequest, uuid: UUID) -> JsonResponse:
    """Remove the start or the end of one of the user's routes (SNOW-1536).

    JSON in, JSON out, and not under ``partials/``: the caller is the
    route panel's ``fetch``, which redraws the rail from the Feature it
    gets back. NOT ``@require_htmx`` — nothing is swapped into the page,
    the same reason the share follows give.

    Body, one of::

        {"side": "start" | "end", "cut_m": 4600.0}
        {"kept": [from_m, to_m]}
        {"kept": [[from_m, to_m], …], "marks": {…}}

    ``cut_m`` is metres along the route as it is now; ``kept`` is metres
    along its original, as the last answer's ``previous_kept`` gave it —
    what Undo sends. ``marks`` (SNOW-1741) are Edit recording's lift and
    join marks; left out, the route keeps its own. A ``kept`` that is the
    whole original with no marks restores it. See
    ``apps.routes.services.edits``.

    Response (200): the route's Feature, as ``routes_geojson`` draws it,
    with ``previous_kept`` and ``previous_marks``.

    Errors:
        400 — the body is not JSON, or not an edit this route can take.
        403 — anonymous request.
        404 — the uuid is not this user's route.
        429 — rate limit exceeded.

    Args:
        request: The incoming POST request.
        uuid: The Route's uuid, from the URL.

    Returns:
        A JsonResponse.

    """
    if not request.user.is_authenticated:
        return JsonResponse({"error": "authentication_required"}, status=403)

    if getattr(request, "limited", False):
        return JsonResponse({"error": "rate_limit_exceeded"}, status=429)

    try:
        body = json.loads(request.body or b"null")
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return JsonResponse({"error": _EDIT_REJECTED_MESSAGE}, status=400)

    try:
        result = edit_route(
            request.user,
            uuid,
            side=body.get("side"),
            cut_m=body.get("cut_m"),
            kept=body.get("kept"),
            marks=body.get("marks"),
        )
    except Route.DoesNotExist:
        return JsonResponse({"error": "not_found"}, status=404)
    except RouteEditError as exc:
        logger.info("Route edit rejected: user=%s %s", request.user.pk, exc)
        return JsonResponse({"error": _EDIT_REJECTED_MESSAGE}, status=400)

    return _edited_response(result, request.user)


@require_POST
@ratelimit(key="user", rate=_EDIT_RATE, block=False)
def route_restore(request: HttpRequest, uuid: UUID) -> JsonResponse:
    """Put one of the user's edited routes back as it was (SNOW-1536).

    The rail's Restore original. Same shape as ``route_edit``: the
    route's Feature, with ``previous_kept`` and ``previous_marks`` for the
    toast's Undo.

    Errors:
        400 — the route has not been edited.
        403 — anonymous request.
        404 — the uuid is not this user's route.
        429 — rate limit exceeded.

    Args:
        request: The incoming POST request.
        uuid: The Route's uuid, from the URL.

    Returns:
        A JsonResponse.

    """
    if not request.user.is_authenticated:
        return JsonResponse({"error": "authentication_required"}, status=403)

    if getattr(request, "limited", False):
        return JsonResponse({"error": "rate_limit_exceeded"}, status=429)

    try:
        result = restore_route(request.user, uuid)
    except Route.DoesNotExist:
        return JsonResponse({"error": "not_found"}, status=404)
    except RouteEditError as exc:
        logger.info("Route restore rejected: user=%s %s", request.user.pk, exc)
        return JsonResponse({"error": _EDIT_REJECTED_MESSAGE}, status=400)

    return _edited_response(result, request.user)


@require_GET
# Per-user data, as routes.geojson: never held by a shared cache.
@cache_control(private=True, no_store=True)
def route_legs(request: HttpRequest, uuid: UUID) -> JsonResponse:
    """Return the legs Edit recording lists for one of the user's routes.

    SNOW-1741. Every piece of the uploaded recording's original — climbs,
    descents and lifts, each kept or hidden — with the marks it carries
    (``apps.routes.services.edits.recording_legs``). Saving posts the kept
    windows and the marks to ``routes:edit``. Not ``@require_htmx``: the
    panel's ``fetch`` (static/js/recording_edit.js) reads it.

    Errors:
        403 — anonymous request.
        404 — not this user's route, or not an uploaded recording.

    Args:
        request: The incoming GET request.
        uuid: The Route's uuid, from the URL.

    Returns:
        ``{"ready", "timed", "edited", "length_m", "kept", "marks",
        "pieces"}``.

    """
    if not request.user.is_authenticated:
        return JsonResponse({"error": "authentication_required"}, status=403)
    try:
        answer = owned_route_legs(request.user, uuid)
    except Route.DoesNotExist:
        return JsonResponse({"error": "not_found"}, status=404)
    return JsonResponse(answer)


@require_POST
@ratelimit(key="user", rate=_EDIT_RATE, block=False)
def route_save_line(request: HttpRequest, uuid: UUID) -> JsonResponse:
    """Save part of one of the user's recordings as a line (SNOW-1743).

    Edit recording's Save as line. JSON in, JSON out, for the panel's
    ``fetch`` (static/js/recording_edit.js), so NOT ``@require_htmx``, as
    ``route_edit`` is not. The recording itself is not changed.

    Body::

        {"stretches": [[from_m, to_m], …], "label": "Climb 4 – Descent 6"}

    ``stretches`` are metres along the recording's original, as Edit
    recording's ``kept`` is. See ``apps.routes.services.routes.
    save_recording_part``.

    Response (201): ``{"uuid", "name", "bounds"}`` of the new line.

    Errors:
        400 — the body is not JSON, or not stretches of this recording.
        403 — anonymous request.
        404 — not this user's route, or not a recording.
        409 — the user is at the routes limit.
        429 — rate limit exceeded.

    Args:
        request: The incoming POST request.
        uuid: The recording's uuid, from the URL.

    Returns:
        A JsonResponse.

    """
    if not request.user.is_authenticated:
        return JsonResponse({"error": "authentication_required"}, status=403)
    if getattr(request, "limited", False):
        return JsonResponse({"error": "rate_limit_exceeded"}, status=429)
    try:
        body = json.loads(request.body or b"null")
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return JsonResponse({"error": _EDIT_REJECTED_MESSAGE}, status=400)
    route = Route.objects.for_user(request.user).filter(uuid=uuid).first()
    if route is None or not is_recording(route):
        return JsonResponse({"error": "not_found"}, status=404)
    try:
        part = save_recording_part(
            request.user,
            route,
            body.get("stretches"),
            body.get("label"),
            place_of=place_name,
        )
    except RouteLimitReached:
        return JsonResponse({"error": "route_limit_reached"}, status=409)
    except RouteEditError as exc:
        logger.info("Save as line rejected: user=%s %s", request.user.pk, exc)
        return JsonResponse({"error": _EDIT_REJECTED_MESSAGE}, status=400)
    return JsonResponse(
        {"uuid": str(part.uuid), "name": part.name, "bounds": part.bounds},
        status=201,
    )


# ---------------------------------------------------------------------------
# Drawing a route on the map (SNOW-1255 / SNOW-1257 / SNOW-1260)
# ---------------------------------------------------------------------------


def _draw_preview_rate_limit_key(group: str, request: HttpRequest) -> str:
    """Return the rate-limit bucket for a draft preview: the client IP.

    Args:
        group: The django-ratelimit group name (unused — one group here,
            shared by the 2-D and 3-D follows).
        request: The current HTTP request.

    Returns:
        An opaque bucket key.

    """
    return client_ip(request)


def _json_object(request: HttpRequest) -> dict[str, Any]:
    """Decode a JSON object from the request's body.

    Args:
        request: The incoming request.

    Returns:
        The object.

    Raises:
        DrawnRouteError: For a body that is not JSON, or not an object.

    """
    try:
        body = json.loads(request.body or b"null")
    except ValueError as exc:
        raise DrawnRouteError("the body is not JSON") from exc
    if not isinstance(body, dict):
        raise DrawnRouteError("the body is not an object")
    return body


def _read_drawn_body(request: HttpRequest) -> tuple[list[list[float | None]], str]:
    """Decode and validate a drawn route's JSON body.

    Args:
        request: A POST whose body is ``{"points": [[lon, lat], …], "name"?}``.

    Returns:
        ``(points, name)``: the stored-shape points and the cleaned name.

    Raises:
        DrawnRouteError: For a body that is not JSON, not an object, or whose
            points do not make a route.

    """
    body = _json_object(request)
    return clean_waypoints(body.get("points")), clean_name(body.get("name"))


@require_POST
@ratelimit(key=_draw_preview_rate_limit_key, rate=_DRAW_PREVIEW_RATE, block=False)
def route_draw_preview(request: HttpRequest) -> JsonResponse:
    """Describe a draft route exactly as the map would once it is saved.

    The live profile (SNOW-1257). The draft's waypoints are built into an
    UNSAVED ``Route``, the terrain under them is sampled on the spot by the
    same ``build_slope_samples`` walk the saved row will get, and the answer
    is the Feature ``routes_geojson`` builds for a saved route — terrain
    track, climb, legs, slope classes and, for a drawn route, the time
    estimate. So the panel draws a draft with exactly the code that will
    draw it after Save, and the two cannot disagree.

    Nothing is written. No account is needed: drawing is free, saving is
    not (decided 27 Oct 2026). The flag gates it, the IP-keyed rate limit
    bounds what a script can spend on terrain reads, and
    ``drawn.MAX_DRAWN_DISTANCE_M`` bounds what one request can cost.

    Sampled inline, unlike a saved route's queued task: the caller is
    waiting on exactly this answer, and the tiles a growing draft reads are
    mostly the ones its previous preview has just read. Outside the terrain
    model's coverage the sample comes back None and the Feature carries no
    ``slope`` and a null climb — the client says there is no terrain data
    there rather than drawing a flat profile.

    ``"rows": true`` in the body adds ``rows``, the point card's terrain
    data (``route_terrain``'s), for a line a guest keeps on their device
    (SNOW-1761): no other endpoint knows it.

    Errors:
        400 — the body is not a valid set of waypoints.
        404 — the ``route_drawing`` flag is not active for this request.
        429 — rate limit exceeded.

    Args:
        request: The incoming POST request.

    Returns:
        ``{"feature": {...}}``, and ``rows`` when asked.

    """
    if not flag_is_active(request, ROUTE_DRAWING_FLAG):
        raise Http404("Not found.")

    if getattr(request, "limited", False):
        return JsonResponse({"error": "rate_limit_exceeded"}, status=429)

    try:
        points, name = _read_drawn_body(request)
    except DrawnRouteError as exc:
        logger.info("Route draft rejected: %s", exc)
        return JsonResponse({"error": _DRAWN_REJECTED_MESSAGE}, status=400)

    draft = draft_route(points, name=name)
    draft.slope_samples = build_slope_samples(points, "route draft")
    answer: dict[str, Any] = {"feature": _route_feature(draft, {"draft": True})}
    if _json_object(request).get("rows") is True:
        answer["rows"] = current_render(draft)["rows"]
    return JsonResponse(answer)


@require_POST
@ratelimit(key="user", rate=_DRAW_CREATE_RATE, block=False)
def route_create_drawn(request: HttpRequest) -> JsonResponse:
    """Store a route drawn on the map (SNOW-1255).

    JSON in, JSON out, and not under ``partials/``: the caller is a plain
    ``fetch`` that frames the new route from the ``bounds`` it gets back,
    and a JSON body is what the mutation queue can replay once saving
    offline lands (SNOW-1262).

    Response (200)::

        {"uuid": "…", "bounds": [w, s, e, n]}

    Errors:
        400 — the body is not a valid set of waypoints.
        403 — anonymous request.
        404 — the ``route_drawing`` flag is not active for this request.
        409 — the user has reached ``settings.ROUTES_MAX_PER_USER``.
        429 — rate limit exceeded.

    Args:
        request: The incoming POST request.

    Returns:
        A JsonResponse.

    """
    if not flag_is_active(request, ROUTE_DRAWING_FLAG):
        raise Http404("Not found.")

    if not request.user.is_authenticated:
        return JsonResponse({"error": "authentication_required"}, status=403)

    if getattr(request, "limited", False):
        return JsonResponse({"error": "rate_limit_exceeded"}, status=429)

    try:
        points, name = _read_drawn_body(request)
    except DrawnRouteError as exc:
        logger.info("Drawn route rejected: user=%s %s", request.user.pk, exc)
        return JsonResponse({"error": _DRAWN_REJECTED_MESSAGE}, status=400)

    try:
        route = create_drawn_route(request.user, points, name=name)
    except RouteLimitReached:
        logger.info("Drawn route blocked: user=%s hit the cap", request.user.pk)
        return JsonResponse({"error": "route_limit_reached"}, status=409)

    return JsonResponse({"uuid": str(route.uuid), "bounds": route.bounds})


@require_POST
@ratelimit(key="user", rate=_DEVICE_IMPORT_RATE, block=False)
def route_device_import(request: HttpRequest) -> JsonResponse:
    """Move one route from the device into the account that signed in (SNOW-1761).

    One at a time, so one that is refused leaves the rest to go. Posting one
    twice answers with the route it already is (``device.import_route``).
    The ``route_drawing`` flag is not read: a route saved while it was on
    still belongs to its reader once it is off.

    Errors:
        400 — a route that cannot be read.
        403 — anonymous request; or ``account`` is not who is signed in, for
            a tab left open by the last reader, whose routes these are.
        404 — the SAC tour it was saved from is gone.
        409 — the account holds ``settings.ROUTES_MAX_PER_USER``; never for
            a file with times.
        429 — over the rate limit: try again later.

    Args:
        request: The POST request: ``device.parse_route``'s object, with
            ``account``, the page's ``pwa-user-id``.

    Returns:
        ``{"uuid": …, "trip": …}``, the account's route, or the trip a file
        with times became; or an error.

    """
    if not request.user.is_authenticated:
        return JsonResponse({"error": "authentication_required"}, status=403)
    if getattr(request, "limited", False):
        return JsonResponse({"error": "rate_limit_exceeded"}, status=429)
    try:
        body = _json_object(request)
        if body.get("account") != request_identity(request):
            return JsonResponse({"error": "another_account"}, status=403)
        kept = import_route(request.user, parse_route(body), keep_recording)
    except DrawnRouteError, BadDeviceRoute:
        return JsonResponse({"error": "invalid_route"}, status=400)
    except UnknownTour:
        return JsonResponse({"error": "not_found"}, status=404)
    except RouteLimitReached:
        logger.info("Device route refused: user=%s hit the cap", request.user.pk)
        return JsonResponse({"error": "route_limit_reached"}, status=409)
    return JsonResponse({"uuid": str(kept.uuid), "trip": isinstance(kept, Trip)})


def _kept_notice(parsed: ParsedRoute) -> str:
    """Return what a guest should know of the file they are keeping.

    Args:
        parsed: The parsed file.

    Returns:
        Which track of several it is, and that one with times becomes a trip;
        "" for a plain route.

    """
    lines = [TrackImport(parsed.track_count, parsed.track_position).notice]
    if parsed.started_at is not None:
        day = date_format(recording_day(parsed.started_at), "D j M")
        lines.append(
            gettext(
                "Saved on this device as a route. "
                "When you sign in, it becomes your trip on %(day)s."
            )
            % {"day": day}
        )
    return " ".join(f"{line.removesuffix('.')}." for line in lines if line)


def _device_file_rate(group: str, request: HttpRequest) -> str:
    """Return the budget of a guest's file: an upload's, or a preview's.

    Args:
        group: The django-ratelimit group name (unused).
        request: The current HTTP request.

    Returns:
        A django-ratelimit rate string. Each rate counts on its own.

    """
    if _UPLOAD_FIELD in request.FILES or "pending" in request.POST:
        return _DEVICE_FILE_RATE
    return _DRAW_PREVIEW_RATE


def _device_track(request: HttpRequest) -> tuple[ParsedRoute, str, str]:
    """Return the track a guest's device asks about, and its file's name.

    Args:
        request: The POST request ``route_device_file`` takes.

    Returns:
        ``(parsed, source_filename, entry_id)``. The last names the
        session's waiting route, and is empty for the other two.

    Raises:
        _UploadRefused: There is none to read.

    """
    if "pending" in request.POST:
        waiting = pending_upload(request.session)
        if waiting is None:
            raise _UploadRefused("No route is waiting.", 404)
        return waiting.parsed, waiting.source_filename, waiting.entry_id
    if "track" in request.POST:
        try:
            return decode_track(request.POST["track"]), "", ""
        except BadTrack as exc:
            logger.info("Device track refused: %s", exc)
            raise _UploadRefused("That track cannot be read.", 400) from exc
    return *_read_upload(request), ""


@require_POST
@cache_control(private=True, no_store=True)
@ratelimit(key=_draw_preview_rate_limit_key, rate=_device_file_rate, block=False)
def route_device_file(request: HttpRequest) -> JsonResponse:
    """Read a GPX file for a guest, who keeps the answer (SNOW-1762).

    Nothing is written. The device gets the Feature the map draws and the
    parsed track signed (``services/device_tracks.py``), which it posts to
    ``route_device_import`` when its reader signs in.

    One of these is posted, as a form:

    * ``file`` — a ``.gpx`` file, read as an account's upload is;
    * ``pending`` — the route carried over from the GPX Explorer. It stays
      in the session until the device has kept it. The answer's ``entry``
      names it, and posting that as ``drop`` takes it out, unless another
      has replaced it;
    * ``track`` — one the device holds, to be described again. ``rows``
      adds the point card's terrain rows.

    The terrain is walked while the reader waits, as a drawn line's is. A
    track too long for that is drawn from the file's own heights, and is
    walked once it is in an account.

    Errors:
        400 — no file, or one that cannot be read.
        404 — no route is waiting in the session.
        413 — the file exceeds ``settings.ROUTE_UPLOAD_MAX_BYTES``.
        429 — rate limit exceeded.

    Args:
        request: The incoming POST request.

    Returns:
        ``{"feature", "track", "notice"}`` (``_kept_notice``), ``entry`` for
        ``pending`` and ``rows`` when asked; ``{}`` for ``drop``.

    """
    if getattr(request, "limited", False):
        return JsonResponse({"error": "rate_limit_exceeded"}, status=429)
    if "drop" in request.POST:
        release_pending_upload(request.session, request.POST["drop"])
        return JsonResponse({})
    try:
        parsed, source_filename, entry = _device_track(request)
    except _UploadRefused as refused:
        return JsonResponse({"error": refused.message}, status=refused.status)

    draft = draft_track_route(parsed, source_filename)
    # A file that names nothing goes by its own name, as in the routes list.
    draft.name = draft.name or draft.source_filename
    if walkable_in_request(parsed.distance_m):
        draft.slope_samples = build_slope_samples(parsed.points, "device file")
    logger.info(
        "Device file read: points=%d sampled=%s",
        parsed.point_count,
        draft.slope_samples is not None,
    )
    answer: dict[str, Any] = {
        "feature": _route_feature(draft, {"draft": True}),
        "track": encode_track(parsed),
        "notice": _kept_notice(parsed),
    }
    if entry:
        answer["entry"] = entry
    if "rows" in request.POST:
        answer["rows"] = current_render(draft)["rows"]
    return JsonResponse(answer)


def _ski_tour_feature_rate(group: str, request: HttpRequest) -> str:
    """Return the tour Feature's budget: the walk's when it samples (SNOW-1417).

    Args:
        group: The django-ratelimit group name (unused — one group here,
            shared by the 2-D and 3-D follows).
        request: The current HTTP request.

    Returns:
        A django-ratelimit rate string.

    """
    if request.GET.get("sample") == "1":
        return _DRAW_PREVIEW_RATE
    return _SKI_TOUR_READ_RATE


def _ski_tour_or_404(uuid: UUID) -> SkiTour:
    """Return the tour swisstopo keys ``uuid``, or raise 404."""
    try:
        return SkiTour.objects.get(source_uuid=uuid)
    except SkiTour.DoesNotExist as exc:
        raise Http404("Not found.") from exc


@require_GET
@ratelimit(key=_draw_preview_rate_limit_key, rate=_ski_tour_feature_rate, block=False)
def ski_tour_feature(request: HttpRequest, uuid: UUID) -> JsonResponse:
    """Describe one SAC tour as the route panel draws a route (SNOW-1278).

    The tour's line built into an UNSAVED Route and described by the
    Feature ``routes_geojson`` builds for a saved route — so the panel shows
    a tour's profile, legs and estimate with the code that will show them
    once it is saved — plus what SAC says of it (``tour_properties``). The
    Feature carries no ``uuid`` and no ``token``: nothing about it is the
    reader's, so the panel offers none of a route's own actions.

    The terrain is the tour's own record (``tour_slope_samples``). A tour
    never sampled answers at once without it, flagged
    ``terrain_pending``, and the panel asks again with ``?sample=1``, which
    walks the grid (seconds, for a long tour) and keeps the record.

    Errors:
        404 — no such tour, or the ``route_drawing`` flag is off.
        429 — rate limit exceeded.

    Args:
        request: The incoming GET request.
        uuid: The tour's swisstopo uuid (``SkiTour.source_uuid``).

    Returns:
        ``{"feature": {...}}``.

    """
    if not flag_is_active(request, ROUTE_DRAWING_FLAG):
        raise Http404("Not found.")
    if getattr(request, "limited", False):
        return JsonResponse({"error": "rate_limit_exceeded"}, status=429)
    tour = _ski_tour_or_404(uuid)
    sample = request.GET.get("sample") == "1"
    # The terrain first: a first walk can turn the line round (its heights
    # settle which end is the top, runs_reversed), and the draft must take
    # its points in the order the record was walked, or the terrain track
    # interleaves two orders and the legs fan across the map.
    samples = tour_slope_samples(tour, sample=sample)
    draft = draft_tour_route(tour)
    draft.slope_samples = samples
    # SNOW-1309: the tour's stored render, built with the record it holds
    # in this order. A tour with none held is drawn from the draft, flat.
    draft.track_render = tour.track_render if samples is not None else None
    # SNOW-1651: nothing here is the reader's. The service worker keeps
    # this answer for every reader of the device (sw.js PUBLIC_JSON_PATH),
    # so their own time comes from ski_tour_your_time, which it never keeps.
    identity: dict[str, Any] = {"tour": True, **tour_properties(tour)}
    if draft.slope_samples is None and not sample:
        identity["terrain_pending"] = True
    # SNOW-1310: a tour's legs are a route's, cut from its terrain where
    # the ground turns, and read from its render like a route's.
    return JsonResponse({"feature": _route_feature(draft, identity)})


@require_GET
# The reader's own: never held by a cache, the service worker's included
# (sw.js leaves a no-store answer out of every cache it keeps).
@cache_control(private=True, no_store=True)
def ski_tour_your_time(request: HttpRequest, uuid: UUID) -> JsonResponse:
    """Return the reader's own time for one SAC tour (SNOW-1651).

    The "5h00m at M4.2" the route panel's Time line puts beside SAC's
    guide time: the tour's line timed at the reader's pace. Kept out of
    ``ski_tour_feature``, whose answer the service worker shares between
    everyone who reads the map on the device; this one is network-only,
    so offline the line shows SAC's time alone. Reads the tour's held
    terrain only, as ``ski_tour_terrain`` does: a tour never sampled has
    no heights to time, and the panel asks again after its refill.

    Errors:
        404 — no such tour, or the ``route_drawing`` flag is off.

    Args:
        request: The incoming GET request.
        uuid: The tour's swisstopo uuid (``SkiTour.source_uuid``).

    Returns:
        ``{"your_time_s", "your_munter"}``, or ``{}`` signed out, on the
        default pace, or with no terrain held.

    """
    if not flag_is_active(request, ROUTE_DRAWING_FLAG):
        raise Http404("Not found.")
    tour = _ski_tour_or_404(uuid)
    pace = own_pace(request.user)
    if pace is None:
        return JsonResponse({})
    samples = tour_slope_samples(tour, sample=False)
    if samples is None:
        return JsonResponse({})
    draft = draft_tour_route(tour)
    draft.slope_samples = samples
    draft.track_render = tour.track_render
    return JsonResponse(_your_time(draft, pace))


@require_GET
# Never held, as route_terrain: a tour opened before its first sampling
# answers no rows, and a cached empty answer would outlive the sampling
# the panel's ?sample=1 refill triggers moments later.
@cache_control(private=True, no_store=True)
def ski_tour_terrain(request: HttpRequest, uuid: UUID) -> JsonResponse:
    """Return one SAC tour's terrain rows as JSON (SNOW-1278).

    The tour twin of ``route_terrain``, so the terrain data behind the point
    card opens for a tour before it is saved, as it does for a route. A
    tour is reference data, so there is no owner to check. The rows come
    from the tour's held record only (``tour_slope_samples`` without
    ``sample``): the panel's ``?sample=1`` refill builds that record, and
    a tour never sampled answers no rows rather than walking the grid here.

    Errors:
        404 — no such tour, or the ``route_drawing`` flag is off.

    Args:
        request: The incoming GET request.
        uuid: The tour's swisstopo uuid (``SkiTour.source_uuid``).

    Returns:
        ``{"rows": [...]}``, empty for a tour never sampled.

    """
    if not flag_is_active(request, ROUTE_DRAWING_FLAG):
        raise Http404("Not found.")
    tour = _ski_tour_or_404(uuid)
    if tour_slope_samples(tour, sample=False) is None:
        return JsonResponse({"rows": []})
    # SNOW-1309: stored with the tour's render, as a route's are.
    return JsonResponse(
        {"rows": current_render(tour, points=tour_points(tour))["rows"]}  # type: ignore[arg-type]
    )


@require_POST
@ratelimit(key="user", rate=_DRAW_CREATE_RATE, block=False)
def ski_tour_save(request: HttpRequest, uuid: UUID) -> JsonResponse:
    """Copy one SAC tour onto the requesting user's routes (SNOW-1278).

    Response (200)::

        {"uuid": "…", "bounds": [w, s, e, n]}

    Errors:
        403 — anonymous request.
        404 — no such tour, or the ``route_drawing`` flag is off.
        409 — the user has reached ``settings.ROUTES_MAX_PER_USER``.
        429 — rate limit exceeded.

    Args:
        request: The incoming POST request.
        uuid: The tour's swisstopo uuid.

    Returns:
        A JsonResponse.

    """
    if not flag_is_active(request, ROUTE_DRAWING_FLAG):
        raise Http404("Not found.")
    if not request.user.is_authenticated:
        return JsonResponse({"error": "authentication_required"}, status=403)
    if getattr(request, "limited", False):
        return JsonResponse({"error": "rate_limit_exceeded"}, status=429)
    tour = _ski_tour_or_404(uuid)
    try:
        route = save_ski_tour(request.user, tour)
    except RouteLimitReached:
        logger.info("Ski tour save blocked: user=%s hit the cap", request.user.pk)
        return JsonResponse({"error": "route_limit_reached"}, status=409)
    return JsonResponse({"uuid": str(route.uuid), "bounds": route.bounds})


@require_GET
@cache_control(private=True, no_store=True)
def route_gpx(request: HttpRequest, uuid: UUID) -> HttpResponse:
    """Download one of the requesting user's routes as a ``.gpx`` (SNOW-1260).

    The admin's ``download_as_gpx`` for the owner: the same
    ``gpx_export.build_gpx`` reconstitution, which states in its own
    ``<desc>`` how it differs from the file that went in (or, for a drawn
    route, that there never was one). Owner-scoped — another user's uuid
    answers 404, never 403. A route the caller holds only as a followed,
    unclaimed share has no uuid on their side and so no download.

    Errors:
        403 — anonymous request.
        404 — the flag is not active, or the uuid is not this user's route.

    Args:
        request: The incoming GET request.
        uuid: The Route's uuid, from the URL.

    Returns:
        A GPX attachment.

    """
    if not flag_is_active(request, ROUTE_DRAWING_FLAG):
        raise Http404("Not found.")

    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    try:
        route = Route.objects.for_user(request.user).get(uuid=uuid)
    except Route.DoesNotExist as exc:
        raise Http404("Not found.") from exc

    response = HttpResponse(
        build_gpx(route).encode("utf-8"), content_type="application/gpx+xml"
    )
    response["Content-Disposition"] = f'attachment; filename="{gpx_filename(route)}"'
    logger.info("Route downloaded as GPX: uuid=%s user=%s", route.uuid, request.user.pk)
    return response
