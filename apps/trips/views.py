"""
apps/trips/views.py — the trip page and the fragments that author one.

Three full pages, which share none of the fragment rules because they are
not fragments:

- ``trip_list`` (GET) — ``/trips/``: the reader's own agenda, split
  upcoming / past. Scoped by PARTICIPATION, so a trip they joined is on it
  and one they organised is labelled rather than filed separately.
- ``trip_new`` (GET) — ``/trips/new/?route=<uuid>``: the authoring form for
  a trip planned from one of the requesting user's own routes.
- ``trip_detail`` (GET) — ``/trips/<uuid>/``: the trip itself. A REAL PAGE
  rather than a redirect into the map, so a shared link unfurls as a proper
  card in a message and the recipient sees what they were sent before being
  asked for anything. Since SNOW-1570 the one home for a plan and a trip:
  the action row, Edit in place, the notes and the recap
  (``_trip_page_context``). Trip notes and Upload GPX answer it in page
  mode, ``?page=1``.

plus three HTMX fragments under the ``partials/`` prefix, every one
``@require_htmx`` (invariant 4):

- ``trip_create`` (POST) — writes the trip and answers ``HX-Redirect`` to
  its page.
- ``trip_edit`` (POST) — updates the plan; answers ``HX-Redirect`` on
  success, and re-renders the form with its errors when the submission is
  invalid.
- ``trip_delete`` (POST) — deletes the trip and answers ``HX-Redirect``;
  with ``?panel=1``, from the Saved tab's Trips list (SNOW-1479), an empty
  200 that removes the row instead.
- ``trip_panel_list`` (GET, SNOW-1479) — the reader's trips for the
  installed phone app's Saved tab, upcoming soonest first and then past.
- ``trip_rename`` (POST, SNOW-1479) — renames an organised trip in place
  on its row, answering the row with the same per-row facts the list
  hangs on it (``_dress_rows``, SNOW-1652).
- ``trip_join`` / ``trip_leave`` (POST, SNOW-822; relabelled Save / Remove
  by SNOW-848) — the two verbs a shared trip has. Join answers the save
  card in its saved state; Leave answers ``HX-Redirect`` to the agenda,
  because the page it is pressed on is participation-scoped and stops
  being readable the moment the row is gone.
- ``trip_route_save`` (POST, SNOW-824) — copies the trip's SNAPSHOT into the
  viewer's own routes, and answers the saved-state control.

plus the sharing pair (SNOW-821), neither of which is a fragment:

- ``trip_share_create`` (POST) — mints (or rotates) the trip's ONE link and
  answers JSON with its absolute URL, for the native share sheet. NOT
  ``@require_htmx``: its body goes to ``navigator.share``, not into the page.
- ``trip_track_share_create`` (POST, SNOW-1572) — Share track: a recorded
  trip's line on the GPX Explorer, a ``TrackShare`` row of its own,
  answered as JSON with the Explorer's absolute URL. The page it opens is
  the Explorer's (``apps.explorer.views.track_share``).
- ``trip_share_revoke`` / ``trip_track_share_revoke`` (POST, SNOW-1596) —
  the Shared trip band's two Stop sharing controls. SNOW-1584 removed
  both; they are back, answering ``{"revoked": true}`` to a plain
  ``fetch()``. The trip's link nulls its token, the track's stamps
  ``revoked_at`` so its old link answers 410.
- ``trip_share_page`` (GET/HEAD) — ``/trips/s/<token>/``, the public page a
  recipient opens. The one endpoint here an anonymous stranger can reach, so
  it is rate-limited on the (token, IP) key ``apps.routes.views`` established
  for the routes twin: this is the token-guessing surface.

plus the pair that hands the route to the MAP (SNOW-828), neither a
fragment and neither a page:

- ``trip_route_geojson`` (GET) — ``/trips/<uuid>/route.geojson``, for
  somebody on the trip.
- ``trip_lines_geojson`` (GET, SNOW-1731) — ``/trips/lines.geojson``, every
  line the reader's trips have, drawn at rest on the map by kind: Planned
  or Recorded.
- ``trip_share_route_geojson`` (GET) — ``/trips/s/<token>/route.geojson``,
  for somebody holding the link, joined or not. Rate-limited on the same
  (token, IP) key as the share page: same token-guessing surface, different
  verb.

**Why the form is a page and the writes are fragments.** The "Plan a trip"
control lives on a route row inside the map's routes panel, whose body is
re-cloned from a ``<template>`` on every open — a form swapped into it would
be thrown away the moment the sheet closed, mid-typing. Planning a trip is
a five-field authoring task, which is a page. The WRITES stay fragments
because the form posts over HTMX from that page and needs to re-render
itself with errors without a round trip through a full re-render.

Ownership: the uuid-addressed surfaces are PARTICIPANT-scoped (SNOW-822
opened them past the organiser), the tokenised ones are open to whoever
holds a live link, and the authoring endpoints stay organiser-scoped
through the service layer's own lookups. All of them raise
``DoesNotExist`` for an identifier the caller may not have, and the view
answers 404 and never 403, so a probing request cannot distinguish "not
yours" from "doesn't exist".
"""

from __future__ import annotations

import datetime
import json
import logging
from typing import TYPE_CHECKING, Any
from uuid import UUID

import waffle
from django.conf import settings
from django.db.models import Exists, OuterRef
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format, number_format
from django.utils.http import urlencode
from django.utils.translation import gettext
from django.views.decorators.http import (
    require_GET,
    require_http_methods,
    require_POST,
)
from django_ratelimit.decorators import ratelimit

from apps.accounts.identity import attest_principal
from apps.core.coordinates import parse_coordinates
from apps.core.decorators import require_htmx
from apps.core.durations import split_hours_minutes
from apps.core.explorer_urls import EXPLORER_URLCONF, explorer_url
from apps.core.http import client_ip
from apps.ingest.public import convert_to_3wa
from apps.locations.services.what3words import fill_what3words, what3words_map_url
from apps.public.map_shared import basemap_context
from apps.regions.services.track_regions import track_regions
from apps.routes.models import Route
from apps.routes.services.edits import EditResult, RouteEditError
from apps.routes.services.estimate import estimate_for
from apps.routes.services.gpx import GPXParseError, parse_gpx
from apps.routes.services.gpx_export import build_gpx, gpx_filename
from apps.routes.services.lift_kinds import needs_lift_kinds
from apps.routes.services.pending_uploads import NoPendingUpload
from apps.routes.services.routes import RouteLimitReached
from apps.routes.services.track_render import current_render, is_current
from apps.trips.forms import TripForm
from apps.trips.models import Trip, TripQuerySet
from apps.trips.services import meeting_place
from apps.trips.services.example import example_trip
from apps.trips.services.pace import own_pace
from apps.trips.services.participants import (
    OrganiserCannotLeave,
    display_label_for,
    is_participant,
    join_trip,
    leave_trip_by_uuid,
)
from apps.trips.services.plan_days import plan_week, trip_dangers, with_weather
from apps.trips.services.review import trip_review
from apps.trips.services.routes import (
    already_saved,
    save_recorded_route,
    save_trip_route,
)
from apps.trips.services.shares import (
    TripShareTokenCollision,
    mint_trip_share,
    revoke_trip_share,
)
from apps.trips.services.tours import edit_tour, restore_tour
from apps.trips.services.track_shares import (
    TrackShareRefused,
    live_share_for,
    mint_track_share,
    revoke_track_share,
)
from apps.trips.services.trip_naming import PlaceNames, plan_again_name
from apps.trips.services.trip_weather import (
    TripWeather,
    meeting_point_weather,
    nearest_weather,
)
from apps.trips.services.trips import (
    NOTES_MAX_LENGTH,
    RecordingTargetRefused,
    TripLimitReached,
    add_to_offers,
    attach_pending_recording,
    attach_recording,
    create_trip,
    delete_trip,
    organised_trip,
    recorded_trip_offers,
    rename_trip,
    replace_trip_line,
    save_trip_notes,
    update_trip,
    with_from_suunto,
)
from apps.weather.services.weather_display import ForecastPanelDay

if TYPE_CHECKING:
    from django.contrib.auth.models import User

logger = logging.getLogger(__name__)

# Stand-in uuid for reversing a ``__UUID__``-templated share URL. Mirrors
# ``apps.routes.views._DUMMY_UUID``.
_DUMMY_UUID = UUID(int=0)

# SNOW-1211: the meeting time a new trip's form opens on. Safari on iPad
# draws an EMPTY time input as a blank box with no placeholder, so a form
# that arrived unfilled read as broken. 08:00 is a plausible start for a
# day out and one tap from whatever the organiser actually means.
_DEFAULT_START_TIME = datetime.time(8, 0)


def _share_url_templates() -> dict[str, str]:
    """Return the share URLs with ``__UUID__`` where the uuid goes.

    Handed to the trip page so ``static/js/trip_share.js`` can build the
    endpoints at click time from the uuid riding on the button — the module
    must not know how this project spells its URLs. The same trick
    ``apps.routes.views._rename_url_template`` uses.

    Reversed per call rather than once at import: this module is imported
    by ``apps.trips.urls``, so reversing at import time would ask the
    URLconf to resolve itself while it is still being built.

    SNOW-1572 adds the track's, Share track, beside the trip's own;
    SNOW-1596 adds the Shared trip band's two Stop sharing endpoints.

    Returns:
        A dict of the four templated paths, ready for the page's context.

    """
    dummy = str(_DUMMY_UUID)

    def templated(name: str) -> str:
        """Return one share URL with ``__UUID__`` for the uuid."""
        return reverse(name, args=[_DUMMY_UUID]).replace(dummy, "__UUID__")

    return {
        "share_url_template": templated("trips:share_create"),
        "track_share_url_template": templated("trips:track_share_create"),
        "share_revoke_url_template": templated("trips:share_revoke"),
        "track_share_revoke_url_template": templated("trips:track_share_revoke"),
    }


# The share-page follow's budget, keyed on (token, IP). Mirrors
# ``apps.routes.views._SHARE_FOLLOW_RATE`` and its reasoning: a real
# recipient re-opening their own link never approaches it, while a scanner
# walking the token space cannot do so quickly, and a NATed office network
# does not share one budget across unrelated links.
_SHARE_PAGE_RATE = "30/h"

# The organiser's Share button's budget. Keyed on ``user`` because the
# endpoint is auth-only, matching the authoring limiter below.
_SHARE_WRITE_RATE = "20/m"

# The query parameter ``trip_create`` hands the list so it can confirm the
# write it just made. A parameter and not a session flash: the project has
# never used ``django.contrib.messages`` (it is installed for the admin
# alone), and a one-message flash framework is a second notification system
# on a site whose own is the toast partial. Reloading the page shows the
# confirmation again, which is the honest reading — the trip really is
# there.
_CREATED_PARAMETER = "created"

# SNOW-1670: the query parameter "Import old trips" (suunto:older_import)
# hands the list, the number of Suunto workouts it queued, so the page can
# say they are on their way. A number in a URL anyone can type, so it is
# only ever a count in a sentence, clamped to what one post may queue.
_IMPORTING_PARAMETER = "importing"
_IMPORTING_MAX = 50

# SNOW-1479: the query parameter the Saved tab's Trips list adds to a row's
# Delete, so ``trip_delete`` answers the row's swap rather than a redirect.
_PANEL_PARAMETER = "panel"

# SNOW-1570: the query parameter the trip's own page adds to Trip notes and
# Upload GPX, so ``trip_notes`` answers the in-page form and both answer
# ``HX-Redirect`` back to the page rather than the map sheet's fragments.
_PAGE_PARAMETER = "page"

# The authoring endpoints' rate-limit budget, keyed on ``user`` because both
# are auth-only. Each create writes three rows (a Location, a Trip and the
# organiser's participant row), so the cap is what stops a scripted client
# filling the tables between two cap checks. 20/m is far above anything a
# person planning trips reaches and far below what a script needs to matter.
_TRIP_WRITE_RATE = "20/m"

# The live meeting-point address's budget (SNOW-1214). The Plan page asks
# once each time the map settles, debounced to ~400 ms, so a person panning
# steadily asks about twice a second at most. Sixty a minute leaves that
# room and stops a script walking the endpoint as a free geocoder.
_ADDRESS_LOOKUP_RATE = "60/m"

# SNOW-1562: a tour's edit and Restore, at the route edit's budget
# (apps.routes.views._EDIT_RATE): each is a write and a terrain walk.
_TOUR_EDIT_RATE = "30/m"
_TOUR_EDIT_REJECTED_MESSAGE = "That edit could not be made to this tour."

# SNOW-1563: Upload GPX's one answer to a file that is not GPX, fixed for
# the reason ``apps.routes.views._GPX_REJECTED_MESSAGE`` is.
_GPX_REJECTED_MESSAGE = (
    "That file could not be read as GPX. It must be a valid .gpx file "
    "containing a track or a route."
)


def _trip_map_payload(trip: Trip) -> dict[str, Any]:
    """Build the inline GeoJSON payload ``static/js/trip_map.js`` draws.

    One ``LineString`` Feature for the track and one ``Point`` Feature for
    the meeting point, plus the snapshot's ``bounds`` for the initial
    fit. Inline in the page rather than fetched from an endpoint of its
    own: the whole payload is already loaded by the time the page renders,
    it is small, and a public share page that had to make a second
    authenticated-looking request to draw its own map would be a page that
    shows nothing to the person it was sent to.

    ``points`` is emitted in the snapshot's own GeoJSON axis order, so
    there is no axis transform here. When the snapshot's slope record has
    model heights it is the terrain track instead — the snapshot merged
    with the record's boundary points, on the model's heights (SNOW-1043,
    see ``_route_drawing``) — and the ascent and descent are summed over it.
    The route carries ``legs`` too, so it is drawn as the map draws it
    (SNOW-1212).

    Args:
        trip: The trip to describe.

    Returns:
        A JSON-serialisable dict with ``route``, ``meeting`` and
        ``bounds`` keys.

    """
    meeting = trip.meeting_point
    # SNOW-1309: the snapshot's stored render, read as the routes feed
    # reads a route's.
    render = current_render(trip)
    ascent_m, descent_m = render["ascent_m"], render["descent_m"]
    points, drawing = _route_drawing(render)
    return {
        "route": {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": points},
            "properties": {
                "distance_m": trip.distance_m,
                "ascent_m": ascent_m,
                "descent_m": descent_m,
                **drawing,
                **({"terrain": render["terrain"]} if "terrain" in render else {}),
            },
        },
        "meeting": {
            "type": "Feature",
            "geometry": {
                "type": "Point",
                # GeoJSON axis order — longitude first (RFC 7946) — even
                # though every Python signature in this project is
                # latitude-first. The two conventions meet here.
                "coordinates": [meeting.longitude, meeting.latitude],
            },
            "properties": {},
        },
        "bounds": trip.bounds,
    }


def _route_drawing(
    render: dict[str, Any],
) -> tuple[list[list[float | None]], dict[str, Any]]:
    """Return a track and the properties the shared route drawing reads.

    SNOW-1212. ``static/js/route_drawing_core.js`` draws a route as its
    legs below z14 and in slope classes from z14, as the map does, and it
    reads two keys off the route Feature to do it: ``slope`` (the classes)
    and ``legs`` (the legs, with ``point_from``/``point_to`` into the
    geometry). Both come from the stored render (SNOW-1309,
    ``apps.routes.services.track_render``), exactly as the routes feed
    reads them, over the terrain track, so the two indices and the
    geometry describe one series.

    Each key is OMITTED rather than nulled when there is none, for the
    reason the feed gives: the drawing reads a key's PRESENCE. A trip
    with no legs is drawn flat, and one never sampled keeps its legs'
    colours at every zoom.

    Shared by the trip page's payload and the meeting picker's, so the
    picker draws the route the trip page will.

    Args:
        render: The track's ``track_render`` (``current_render``).

    Returns:
        ``(points, properties)`` — the terrain track to send as the
        geometry, and the ``slope`` and ``legs`` keys that apply.

    """
    return render["geometry"], {
        key: render[key] for key in ("slope", "legs") if key in render
    }


def _trip_day_weather(trip: Trip) -> tuple[ForecastPanelDay, TripWeather] | None:
    """Return the trip's day from the forecast nearest its meeting point.

    SNOW-1217; borrowed since 2026-10-28. See
    ``apps.trips.services.trip_weather.meeting_point_weather`` for which
    row it reads; this picks the trip's day out of it, and keeps the point
    it came from so the card can name it.

    Args:
        trip: The trip, with ``meeting_point`` loaded.

    Returns:
        The day's forecast and where it is from, or None.

    """
    weather = meeting_point_weather(trip, timezone.localdate())
    day = weather.on(trip.date) if weather else None
    if weather is None or day is None:
        return None
    return day, weather


def _plan_context(form: TripForm, source: Route | Trip | None) -> dict[str, Any]:
    """Return what the form's "When" section renders from (SNOW-1215).

    The week of day tiles, with each day's danger level where a bulletin
    rated it (``apps.trips.services.plan_days``) and its forecast from the
    nearest forecast point (``trip_weather``, SNOW-1217), and the day the form
    holds, as the tiles compare it. A day outside the week — a trip
    planned further ahead, or an edited trip already past — is the "Other"
    tile's, which then shows it.

    Spread into the context at the form's four render sites, as
    ``_what3words_context`` is, so none of them renders a week the others
    do not.

    Args:
        form: The form being rendered, bound or unbound.
        source: The route or trip the plan is drawn from — its track, for
            the forecast point, and the regions it crosses (SNOW-945) — or
            None, which plans with no levels and no forecast.

    Returns:
        A dict with ``plan_week``, ``plan_date``, ``plan_other``,
        ``plan_other_date`` (that day as a date, for the tile to print) and
        ``plan_min``, the picker's floor: the week's first day, or an
        edited past trip's own day, which the edit view accepts — a
        browser refuses to submit a date input whose value is under its
        ``min``, even an unnamed one.

    """
    today = timezone.localdate()
    points = source.points if source is not None else []
    regions = (
        track_regions(source.crossed_regions, source.points)
        if source is not None
        else []
    )
    # SNOW-1217: each tile's forecast, from the forecast point nearest the
    # route's start — a route has no forecast of its own.
    weather = nearest_weather(points[0][1], points[0][0], today) if points else None
    week = with_weather(plan_week(today, regions), weather)
    value = form["date"].value()
    plan_date = (
        value.isoformat() if isinstance(value, datetime.date) else str(value or "")
    )
    in_week = {day.date.isoformat() for day in week.days}
    other = plan_date if plan_date and plan_date not in in_week else ""
    try:
        other_date = datetime.date.fromisoformat(other) if other else None
    except ValueError:
        # A bound form carrying a value that is not a day at all; the
        # field's own error says so, and the tile shows nothing.
        other_date = None
    return {
        "plan_week": week,
        "plan_date": plan_date,
        "plan_other": other,
        "plan_other_date": other_date,
        "plan_min": min(week.first, other_date) if other_date else week.first,
    }


def _what3words_context(request: HttpRequest) -> dict[str, Any]:
    """Return whether the ``what3words`` flag is active for this viewer.

    SNOW-840. The meeting picker tells the organiser that the pin they are
    dropping will be converted to a three word address when the trip is
    saved. With the flag off no conversion happens, so that sentence would
    be a lie — the copy is rendered only when this says so.

    A helper spread as ``**_what3words_context(request)`` rather than a
    key repeated at four render sites, exactly as ``basemap_context``
    already is: the picker is rendered by ``trip_new``, by both of the
    form's validation-error re-renders and by ``_trip_context``, and a
    flag read that is missing from one of them is a page that promises
    something the others do not.

    Takes the request because a waffle flag can be scoped to a user, a
    percentage or a session — there is no flag state independent of who is
    asking.

    Args:
        request: The current request, which the flag is evaluated against.

    Returns:
        A dict with ``what3words_active``.

    """
    return {"what3words_active": waffle.flag_is_active(request, "what3words")}


def _map_deep_link(parameter: str, value: str) -> str:
    """Return the map URL that draws one trip, as ``/?<parameter>=<value>``.

    Two parameters, never one: ``trip`` carries a uuid and is answered by
    the participant-scoped endpoint, ``trip_share`` carries a token and is
    answered by the tokenised one. Discriminating a single parameter by
    the SHAPE of its value would work — a uuid and an 11-character token
    are not confusable — but it would put the rule that a link-holder is
    never handed a uuid inside a regex instead of in the URL space, where
    the rest of this app keeps it.

    Args:
        parameter: ``"trip"`` or ``"trip_share"``.
        value: The trip's uuid or its share token.

    Returns:
        A root-relative URL.

    """
    return f"{reverse('public:map')}?{urlencode({parameter: value})}"


def _saved_route_uuid(trip: Trip, viewer: Any) -> str:
    """Return the uuid of the route saved from ``trip``, or "" (SNOW-1579).

    Only for the viewer who owns that route, its organiser: a participant
    or a link-holder gets "", because the route is not theirs to open.
    Hoisted from ``_saved_route_url`` so the map's trip Feature can name
    the route it selects in place of drawing the trip's own line.

    Args:
        trip: The trip.
        viewer: The requesting user, possibly anonymous, or None.

    Returns:
        The route's uuid as a string, or "".

    """
    if viewer is None or not viewer.is_authenticated or not trip.started_at:
        return ""
    uuid = (
        Route.objects.filter(skied_on_trip=trip, user_id=viewer.pk)
        .values_list("uuid", flat=True)
        .first()
    )
    return str(uuid) if uuid is not None else ""


def _saved_route_url(trip: Trip, viewer: Any) -> str:
    """Return the map link to the route saved from ``trip``, or "" (SNOW-1568).

    "The route" on the trip panel and the trip page. Only for the viewer
    who owns that route, its organiser: a participant or a link-holder
    sees no link, because the route is not theirs to open.

    Args:
        trip: The trip.
        viewer: The requesting user, possibly anonymous, or None.

    Returns:
        ``/map/?route=<uuid>``, or "".

    """
    uuid = _saved_route_uuid(trip, viewer)
    return _map_deep_link("route", uuid) if uuid else ""


def _trip_eyebrow(trip: Trip) -> str:
    """Return a trip's kind line, "Planned trip · Sat 5 Dec" or "Trip · …".

    A trip is a day (docs/decisions/a-trip-is-a-day-a-route-is-a-line.md),
    so the line names the day for every trip, recorded or not (SNOW-1568).
    SNOW-1584 says which side of it the trip is on: "Planned trip" until it
    has happened (``Trip.has_happened``), then "Trip". The trip page and
    the Saved panel's rows both read it.

    Args:
        trip: The trip.

    Returns:
        The translated line, the day in the reader's locale.

    """
    day = date_format(trip.date, "D j M")
    if not trip.has_happened:
        return gettext("Planned trip · %(date)s") % {"date": day}
    return gettext("Trip · %(date)s") % {"date": day}


def _spell(seconds: float | None) -> str:
    """Spell seconds as the route panel does, "4h25m" or "0h41m".

    A plan's estimate reads in the route panel's spelling (SNOW-1570).

    Args:
        seconds: The span, or None.

    Returns:
        The span spelled, "0m" for nothing.

    """
    parts = split_hours_minutes(datetime.timedelta(seconds=seconds or 0)) or {
        "hours": "",
        "minutes": "0",
    }
    if parts["hours"]:
        return f"{parts['hours']}h{parts['minutes']}m"
    return f"{parts['minutes']}m"


def _estimate_text(trip: Trip, pace: dict[str, float] | None) -> str:
    """Return a plan's estimate, from its recording or at the reader's pace.

    The recording's time wins (SNOW-1570): ``planned_duration`` and
    ``planned_moving``, copied from the recording the plan was planned
    from. Otherwise a trip with no recording of its own is timed at the
    reader's pace (SNOW-1651, ``apps.routes.services.estimate``), so each
    participant sees their own time. Plain text: the plan's own line
    carries no times. The figures line and the recap's Planned cell both
    read this one value.

    Args:
        trip: The trip.
        pace: The reader's ``own_pace``, or None.

    Returns:
        The translated estimate, or "" when there is none.

    """
    total = trip.planned_duration
    if total is None or total.total_seconds() <= 0:
        return _pace_estimate_text(trip, pace)
    moving = trip.planned_moving
    if moving is None or moving.total_seconds() <= 0:
        return gettext("~%(total)s") % {"total": _spell(total.total_seconds())}
    return gettext("~%(total)s, %(moving)s moving") % {
        "total": _spell(total.total_seconds()),
        "moving": _spell(moving.total_seconds()),
    }


def _pace_estimate_text(trip: Trip, pace: dict[str, float] | None) -> str:
    """Return "~5h20m at your pace" for a trip with no recording, or "".

    Args:
        trip: The trip.
        pace: The reader's ``own_pace``, or None.

    Returns:
        The translated estimate, or "" with no pace, a recording, or a
        line whose climb is unknown.

    """
    if pace is None or trip.started_at is not None or not trip.points:
        return ""
    seconds = estimate_for(trip.points, current_render(trip), trip.slope_samples, pace)
    if seconds is None:
        return ""
    return gettext("~%(total)s at your pace") % {"total": _spell(seconds)}


def _tour_urls(trip: Trip, viewer: Any) -> dict[str, str]:
    """Return the endpoints a tour's route panel calls, by who is looking.

    SNOW-1562. The route panel (static/js/route_rail.js) and the edit panel
    (static/js/route_edit.js) switch to a tour's endpoints by these URLs
    alone, so a tour is never addressed by a route's uuid. Every
    participant may read the terrain rows, download the GPX and plan the
    day again; only the organiser shares, edits and restores.

    Args:
        trip: A tour.
        viewer: The requesting user.

    Returns:
        ``{name: url}``.

    """
    uuid = trip.uuid
    urls = {
        "terrain": reverse("trips:terrain", args=[uuid]),
        "gpx": reverse("trips:gpx", args=[uuid]),
        "plan": f"{reverse('trips:new')}?{urlencode({'trip': str(uuid)})}",
    }
    if viewer is not None and trip.created_by_id == viewer.pk:
        urls["share"] = reverse("trips:share_create", args=[uuid])
        urls["edit"] = reverse("trips:edit_route", args=[uuid])
        urls["restore"] = reverse("trips:restore_route", args=[uuid])
    return urls


def _tour_properties(trip: Trip, render: dict[str, Any]) -> dict[str, Any]:
    """Return what a tour's route Feature adds to a plan's (SNOW-1562).

    The recording's own facts, in the names a recorded route's Feature
    carries them (apps/routes/views.py ``_route_feature``), so the route
    panel reads the lift rides and the terrain figures off a tour as it
    does off a route. Never a route ``uuid`` and never ``provenance``: a
    tour is not a route, and its eyebrow is ``trip_label``.

    SNOW-1579: no ``duration_s`` and no ``timing_summary``, so the map's
    sheet draws the line and its profile without times (no Time line, no
    stop marks). A trip's times are on its own page (SNOW-1571), which
    reads them from the recording, not from this Feature.

    Args:
        trip: A tour.
        render: Its ``current_render``.

    Returns:
        The properties.

    """
    return {
        "trip_kind": "tour",
        "tour_date": trip.date.isoformat(),
        "trip_label": _trip_eyebrow(trip),
        "edited": trip.original is not None,
        **{key: render[key] for key in ("lift_ranges", "terrain") if key in render},
        **({"lifts_pending": True} if needs_lift_kinds(trip.timing) else {}),
    }


def _trip_notes_properties(trip: Trip, viewer: Any) -> dict[str, Any]:
    """Return what Trip notes add to a trip's route Feature (SNOW-1563).

    For everyone on the trip, plan or tour: ``trip_uuid``, which the
    panel's Add observation files the report for (Hugo, 2026-11-26), and
    the trip's notes and the observations filed for it, which its panel
    lists. A link-holder's Feature carries none of them, as it carries no
    URL: who filed what is the group's, and a link-holder is not on the
    trip. The organiser's endpoints ride in ``urls``, on any day: merged
    into a tour's, and alone on a plan, where they are what shows Add trip
    notes.

    Args:
        trip: The trip.
        viewer: The participant asking by uuid, or None for a link-holder.

    Returns:
        The properties, perhaps none.

    """
    properties: dict[str, Any] = {}
    if viewer is not None:
        properties["trip_uuid"] = str(trip.uuid)
        properties["notes"] = trip.notes
        properties["observations"] = trip_observation_rows(trip)
    urls = _notes_urls(trip, viewer)
    if urls:
        tour_urls = _tour_urls(trip, viewer) if trip.has_happened else {}
        properties["urls"] = {**tour_urls, **urls}
    return properties


def _trip_route_collection(
    trip: Trip, page_url: str, viewer: Any = None
) -> dict[str, Any]:
    """Build the FeatureCollection the MAP draws for a trip (SNOW-828).

    The same two geometries ``_trip_map_payload`` describes, in the shape
    ``map.js`` consumes: one FeatureCollection rather than a dict of named
    Features, because the map installs it as a single GeoJSON source and
    separates the two with a ``kind`` filter per layer.

    **From the SNAPSHOT, never the ``route`` FK.** ``trip.points`` and
    ``trip.bounds`` were copied at creation and are never re-read from the
    source route, which is exactly why a trip survives the organiser
    renaming or deleting the route it was planned from — see
    ``docs/decisions/a-trip-is-one-object-with-a-roster.md``. Reading
    ``trip.route`` here would reintroduce the dependency that snapshot
    exists to remove.

    ``name`` and ``page_url`` ride on the route Feature because the map's
    trip panel names the trip and links back to it, and the map must not
    have to make a second request to find out what it is drawing.
    ``page_url`` is passed in rather than reversed here: the two callers
    address the trip differently (uuid for a participant, token for a
    link-holder) and a link-holder must never be handed the uuid.

    SNOW-1562: a TOUR's route Feature carries its recording too
    (``_tour_properties``), and, for a participant addressing it by uuid,
    the endpoints its panel calls (``_tour_urls``). A link-holder's
    collection carries no URL: every one of them is uuid-addressed.

    SNOW-1579: every trip's route Feature, plan or tour, on either
    endpoint, carries ``trip_date``, the trip's day, which the map moves
    its date row to. ``saved_route_uuid`` names the route saved from the
    trip, for its owner alone, so the map selects that route instead of
    drawing the trip's line; a link-holder's collection never carries it.

    Args:
        trip: The trip to describe.
        page_url: Where the map's banner links back to — the surface the
            viewer arrived from, addressed as that viewer may address it.
        viewer: The participant asking by uuid, or None for a link-holder.

    Returns:
        A JSON-serialisable GeoJSON FeatureCollection.

    """
    meeting = trip.meeting_point
    # SNOW-1213: the slope record and the legs ride along, so the map draws
    # the trip as it draws a route (legs, slope classes from z14) and a tap
    # opens the route panel with its profile and point card — all read
    # from the snapshot's stored render (SNOW-1309).
    render = current_render(trip)
    ascent_m, descent_m = render["ascent_m"], render["descent_m"]
    points, drawing = _route_drawing(render)
    saved_route_uuid = _saved_route_uuid(trip, viewer)
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {
                    # Stored in GeoJSON axis order already — see
                    # ``_trip_map_payload`` and ``Trip.points``' help_text.
                    "type": "LineString",
                    "coordinates": points,
                },
                "properties": {
                    "kind": "route",
                    "name": trip.name,
                    "page_url": page_url,
                    "bounds": trip.bounds,
                    "distance_m": trip.distance_m,
                    "ascent_m": ascent_m,
                    "descent_m": descent_m,
                    # SNOW-1579: the day the map's date row moves to.
                    "trip_date": trip.date.isoformat(),
                    **drawing,
                    **(
                        _tour_properties(trip, render)
                        if trip.has_happened
                        else {"trip_label": _trip_eyebrow(trip)}
                    ),
                    **(
                        {"urls": _tour_urls(trip, viewer)}
                        if trip.has_happened and viewer is not None
                        else {}
                    ),
                    # SNOW-1563: the trip's uuid, notes and observations
                    # for everyone on it; the organiser's Trip notes
                    # endpoints on any trip of theirs.
                    **_trip_notes_properties(trip, viewer),
                    # SNOW-1568: "The route", for its owner alone; and
                    # (SNOW-1579) its uuid, which the map selects.
                    **(
                        {
                            "saved_route_url": _map_deep_link(
                                "route", saved_route_uuid
                            ),
                            "saved_route_uuid": saved_route_uuid,
                        }
                        if saved_route_uuid
                        else {}
                    ),
                },
            },
            {
                "type": "Feature",
                "geometry": {
                    # Longitude first (RFC 7946), as everywhere GeoJSON is
                    # emitted — even though every Python signature in this
                    # project is latitude-first.
                    "type": "Point",
                    "coordinates": [meeting.longitude, meeting.latitude],
                },
                "properties": {"kind": "meeting"},
            },
        ],
    }


def _trip_route_response(
    trip: Trip, page_url: str, *, cache_control: str = "no-store", viewer: Any = None
) -> JsonResponse:
    """Answer one trip's route as GeoJSON.

    Shared by the uuid- and token-addressed endpoints so the two cannot
    drift about what a trip's geometry is — the difference between them is
    who may ask, and (SNOW-965) how the answer may be kept.

    ``no-store`` by default, for the reason ``trip_share_page`` carries it:
    the payload is per-recipient in the sense that matters, and an
    intermediate cache holding one visitor's answer and handing it to
    another would hand out a route its holder was never sent. The token
    endpoint keeps it.

    Args:
        trip: The trip to serve.
        page_url: The banner's link back, as ``_trip_route_collection``
            takes it.
        cache_control: The ``Cache-Control`` value to answer with.
        viewer: The participant asking by uuid, or None (SNOW-1562).

    Returns:
        A JsonResponse carrying the FeatureCollection.

    """
    response = JsonResponse(_trip_route_collection(trip, page_url, viewer))
    response["Cache-Control"] = cache_control
    return response


def _picker_payload(
    points: list[list[float]],
    bounds: list[float],
    latitude: float,
    longitude: float,
    render: dict[str, Any] | None = None,
    distance_m: float | None = None,
) -> dict[str, Any]:
    """Build the payload ``static/js/trip_meeting_picker.js`` draws.

    The same route Feature ``_trip_map_payload`` emits — the picker reuses
    ``pwaTripMapCore.routeSourceData`` to draw it, so the two must agree on
    its shape — plus the bounds to frame it and the pin's starting
    position.

    ``meeting`` is a bare ``[lon, lat]`` pair here rather than the Point
    Feature the trip map takes. The picker owns a draggable
    ``maplibregl.Marker`` rather than a symbol layer (a marker can be
    dragged; a symbol cannot), so the coordinate never becomes a source and
    wrapping it in a Feature would be a shape nothing reads.

    Takes the geometry as values rather than a ``Route`` or a ``Trip``
    because both call it: creating reads a route, editing reads a trip's
    snapshot, and the picker cannot tell the difference.

    Args:
        points: The track as ``[[lon, lat, ele], …]``, GeoJSON axis order.
        bounds: The GeoJSON bbox ``[min_lon, min_lat, max_lon, max_lat]``.
        latitude: The pin's starting latitude.
        longitude: The pin's starting longitude.
        render: The track's stored render (``current_render``), so the
            picker draws the route's legs and slope classes as the map
            does (SNOW-1212); None for a route that is gone, drawn as
            ``points``.
        distance_m: The route's length, which the Plan page's profile
            scales its ticks to (SNOW-1215), as the map's panel does.

    Returns:
        A JSON-serialisable dict with ``route``, ``meeting`` and ``bounds``.

    """
    track, drawing = _route_drawing(render or {"geometry": points})
    return {
        "route": {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": track},
            "properties": {
                **drawing,
                **({"distance_m": distance_m} if distance_m is not None else {}),
            },
        },
        # Longitude first — GeoJSON axis order, as the marker's own
        # setLngLat takes it.
        "meeting": [longitude, latitude],
        "bounds": bounds,
    }


def _submitted_picker_payload(
    request: HttpRequest,
    points: list[list[float]],
    bounds: list[float],
    render: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the picker payload for a form that failed validation.

    The pin goes back where the organiser left it, not back to the route's
    start: they may well have moved it correctly and mistyped the date, and
    silently resetting the one part they got right is the worst answer
    available. The submitted coordinates are read raw and unvalidated —
    ``form.cleaned_data`` is empty or partial here by definition — and
    anything unparseable falls back to the route's first point, which is
    the same default the unbound form arrives with. So does anything
    non-finite or outside WGS-84 (SNOW-452).

    Args:
        request: The POST request, read for the submitted coordinates.
        points: The source track, or empty when the route is unavailable.
        bounds: The source bbox, or empty on the same condition.
        render: The source's stored render, for the route drawing.

    Returns:
        The picker payload.

    """
    first = points[0] if points else [0.0, 0.0]
    # Missing, unparseable, non-finite or out-of-range all fall back alike,
    # so the picker never receives NaN or a point off the globe (SNOW-452).
    coords = parse_coordinates(
        request.POST.get("latitude"), request.POST.get("longitude")
    )
    latitude, longitude = coords if coords is not None else (first[1], first[0])
    return _picker_payload(points, bounds, latitude, longitude, render)


def _meeting_place(trip: Trip) -> dict[str, str]:
    """Say where a trip's meeting point is without its coordinate.

    SNOW-1214. A meeting point never shows its latitude and longitude. Its
    three word address is the name; this is what stands beside it, and in
    its place when there is none: one sentence placing the point against
    the trip's own route, and a link that opens the spot in a maps app.

    Args:
        trip: The trip, read for its track snapshot and meeting point.

    Returns:
        ``place`` (the sentence) and ``maps_url`` (the link).

    """
    point = trip.meeting_point
    return {
        "place": meeting_place.sentence(
            meeting_place.describe(trip.points, point.latitude, point.longitude)
        ),
        "maps_url": meeting_place.maps_url(point.latitude, point.longitude),
    }


def _trip_context(trip: Trip, request: HttpRequest) -> dict[str, Any]:
    """Build the context every trip surface renders from.

    One builder shared by the object page and (from SNOW-821) the public
    share page, so the two cannot disagree about what a trip is — the
    difference between them is who may see it, never what it says.

    Args:
        trip: The trip being rendered.
        request: The current request, read for the viewer's identity.

    Returns:
        The template context.

    """
    viewer = request.user
    is_organiser = viewer.is_authenticated and trip.created_by_id == viewer.pk
    # Read ONCE and reused for both the address and the picker's copy
    # below. Two reads of one flag in one render is two chances for them to
    # disagree — a percentage-scoped flag is not obliged to answer the same
    # way twice — and the second read would buy nothing.
    what3words_active = waffle.flag_is_active(request, "what3words")
    meeting_point_w3w = (
        fill_what3words(trip.meeting_point) if what3words_active else None
    )
    # The organiser's edit form, bound to nothing and prefilled from the
    # trip. Built here rather than in the template because a form is
    # Python; rendered only inside the ``is_organiser`` branch.
    edit_form = (
        TripForm(
            initial={
                "date": trip.date,
                "start_time": trip.start_time,
                "name": trip.name,
                "description": trip.description,
                "latitude": trip.meeting_point.latitude,
                "longitude": trip.meeting_point.longitude,
            },
            route_name=trip.route_name,
        )
        if is_organiser
        else None
    )
    return {
        "trip": trip,
        "is_organiser": is_organiser,
        # SNOW-848. How the organiser is NAMED, for the "Marta's trip"
        # eyebrow and the "Notes from Marta" label. This is the ONE piece
        # of social information a trip surface still carries: it answers
        # "who sent me this", which the message carrying the link already
        # answered, and withholding it would make the page more anonymous
        # than the group chat it arrived in. Everything else the roster
        # published — the count, the names, the going state — is gone.
        #
        # ``display_label_for`` never returns a full email address; see
        # its docstring for why the local part is the right granularity
        # for a link that travels.
        "organiser_label": display_label_for(trip.created_by),
        # SNOW-848. Whether the viewer already holds this trip, which is
        # the save card's whole state machine. Underneath it is still
        # participation — ``TripParticipant`` records every save, and that
        # is how ``Trip.objects.for_user`` knows whose agenda a trip
        # belongs on. The word changed; the row did not.
        "trip_is_saved": is_participant(viewer, trip),
        # The two verbs, left unset by the shared builder because they are
        # exactly what the two surfaces DISAGREE about: the object page is
        # uuid-addressed and the share page token-addressed, and a
        # link-holder who has not saved the trip must never be handed a
        # uuid. Each page view sets its own.
        "save_url": None,
        "remove_url": None,
        "trip_url": None,
        # SNOW-828. "View on the map" — the way OUT of this page's 320px
        # canvas into the real one, with the layers, the danger overlay and
        # the scrubber a document page cannot carry. Uuid-addressed here
        # and token-addressed on the share page, the same split
        # ``save_route_url`` above makes and for the same reason.
        #
        # A deep link the map CONSUMES rather than a standing instruction:
        # ``static/js/map.js`` fetches the geometry, frames it and strips
        # the parameter, and nothing is written to the session. A trip has
        # a durable page of its own to come back to, so the drawn route is
        # for this visit — unlike a route share, which persists because it
        # is an offer awaiting a decision with nowhere else to live.
        "map_url": _map_deep_link("trip", str(trip.uuid)),
        "map_payload": _trip_map_payload(trip),
        # SNOW-1216, SNOW-945. The day's danger level in each region the
        # route crosses, in route order, one line each on the plan card —
        # empty on every day no bulletin rated, which is most of them, and
        # the card then simply has no lines.
        "trip_dangers": trip_dangers(
            trip.date, track_regions(trip.crossed_regions, trip.points)
        ),
        # SNOW-1217. The forecast for the trip's day, borrowed from the
        # curated point nearest the meeting point, and that point — or
        # None outside the forecast window.
        "trip_weather": _trip_day_weather(trip),
        # SNOW-829. The CATALOGUE, not one resolved URL, because the page
        # resolves the reader's own choice client-side: ``localStorage`` is
        # scoped per ORIGIN, so a trip page reads
        # ``snowdesk.map.basemap`` — the key the map's picker writes —
        # exactly as the map page does. Somebody who picked swisstopo
        # because it is dramatically clearer for Swiss terrain keeps it on
        # the one page where the route is actually being read.
        #
        # (The comment this replaced said the choice "lives in the map
        # page's own localStorage where this page cannot read it". That
        # was a factual error about how localStorage is scoped. The
        # BEHAVIOUR it justified — the site default everywhere — was a
        # reasonable default; the reason given for it was simply wrong.)
        #
        # Still no basemap PICKER here: a trip is a document about one plan
        # rather than a map to explore, and SNOW-828's "View on the map" is
        # where exploring belongs. What the page does carry is a way out of
        # a blank canvas — see ``basemap_style_core.js::drewNothing`` for
        # why the national basemaps need one and why no coverage table
        # could provide it.
        "basemaps": dict(settings.BASEMAP_STYLES),
        "default_basemap_key": settings.BASEMAP,
        # SNOW-840. The meeting point as ///filled.count.soap, or None,
        # which the summary partial reads as "print the coordinates" —
        # there is never a blank where the meeting point was.
        #
        # Resolved HERE rather than in the template, following the
        # codebase's one gating convention (``apps.public.views.help_page``
        # does the same for ``sync_log``): no template in the tree loads
        # ``waffle_tags``, and the flag decides whether an outbound HTTP
        # call happens, which is not a decision to leave to a render.
        # Flag off means no call, no query and no behaviour change.
        #
        # Both surfaces get it because both come through this builder, so
        # the organiser's page and the public link cannot end up naming
        # the meeting point two different ways.
        "meeting_point_w3w": meeting_point_w3w,
        # Where that address LINKS to — what3words' own map, which is the
        # only place the square itself can be seen. None whenever the
        # address is, so the summary partial's one ``if`` covers both and
        # the coordinate fallback can never sprout a link to nowhere.
        "meeting_point_w3w_url": what3words_map_url(meeting_point_w3w),
        # SNOW-1214. The sentence and maps link that stand in for the
        # address when it cannot be had — never the coordinate.
        "meeting_point_place": _meeting_place(trip),
        # The picker's conversion copy is gated on the same read — see
        # ``_what3words_context``, which is what the three render sites
        # that have no ``_trip_context`` use.
        "what3words_active": what3words_active,
        # The meeting picker's own payload, for the edit form. ORGANISER
        # ONLY, and None for everybody else on purpose: it repeats the
        # whole track, which ``map_payload`` above already carries, so
        # emitting it on the public share page would double that page's
        # weight to draw a control only the organiser can see.
        "picker_payload": (
            _picker_payload(
                trip.points,
                trip.bounds,
                trip.meeting_point.latitude,
                trip.meeting_point.longitude,
                current_render(trip),
                trip.distance_m,
            )
            if is_organiser
            else None
        ),
        "edit_form": edit_form,
        # SNOW-1568, SNOW-1584: the kind line over the title, "Planned
        # trip · Sat 5 Dec" or "Trip · Fri 13 Mar".
        "trip_eyebrow": _trip_eyebrow(trip),
        # SNOW-1568: "The route", for the owner of the route saved from it.
        "saved_route_url": _saved_route_url(trip, viewer),
        # SNOW-1215: the edit form is the Plan page's form, week and all.
        **(_plan_context(edit_form, trip) if edit_form is not None else {}),
        # Only the organiser's page wires the share controls, so only it
        # needs the templates. The public page gets empty strings rather
        # than a missing key, so a stray attribute renders as "" rather
        # than as the string "None".
        **(
            _share_url_templates()
            if is_organiser
            else {
                "share_url_template": "",
                "track_share_url_template": "",
                "share_revoke_url_template": "",
                "track_share_revoke_url_template": "",
            }
        ),
    }


# ---------------------------------------------------------------------------
# Full pages
# ---------------------------------------------------------------------------


def _source_label(source: Route | Trip) -> str:
    """Return a plan's source's own label: a route's, or a tour's (SNOW-1562).

    Args:
        source: The Route, or the tour, a plan is drawn from.

    Returns:
        Its name, falling back to a route's file or a tour's route name. A
        trip still named "<place> · <date>" offers the place alone
        (SNOW-1584, ``plan_again_name``), as ``create_trip`` stores it.

    """
    if isinstance(source, Trip):
        return plan_again_name(source)
    return source.name or source.source_filename


@require_GET
def trip_new(request: HttpRequest) -> HttpResponse:
    """Render the authoring form for a trip planned from one of my routes.

    The route is named by a ``?route=<uuid>`` parameter and looked up
    owner-scoped, so a uuid that is not this user's 404s rather than
    revealing that it exists.

    The form is prefilled with the route's first coordinate as the meeting
    point — see ``TripForm``'s docstring for why that is two number
    inputs rather than a pin drop.

    Anonymous visitors are REDIRECTED to sign-in rather than answered
    403: this is a page, and ``apps.accounts.views``'s own auth-gated
    pages set that precedent. Django's ``@login_required`` is deliberately
    not used — it points at ``settings.LOGIN_URL``, which this project
    never set, so it would send visitors to Django's own
    ``/accounts/login/`` and a 404.

    SNOW-1562: ``?trip=<uuid>`` plans from a TOUR the reader is on,
    organised or joined, instead of a route; the plan is time-free.
    SNOW-1570: from a plan too, the trip page's Plan again.

    Errors:
        404 — no ``route`` parameter, or one that is not this user's; a
              ``trip`` that is not a trip this user is on.

    Args:
        request: The incoming GET request.

    Returns:
        The rendered authoring page, or a redirect to sign-in.

    """
    if not request.user.is_authenticated:
        return redirect("accounts:sign_in")

    route: Route | Trip
    raw_tour = request.GET.get("trip", "")
    try:
        if raw_tour:
            # SNOW-1562: Plan a trip from a trip the reader is on; since
            # SNOW-1570 a plan too (Plan again). The plan copies its line
            # time-free (``_snapshot_of``).
            route = Trip.objects.for_user(request.user).get(uuid=UUID(raw_tour))
        else:
            raw_uuid = request.GET.get("route", "")
            route = Route.objects.for_user(request.user).get(uuid=UUID(raw_uuid))
    except (ValueError, Route.DoesNotExist, Trip.DoesNotExist) as exc:
        raise Http404("No such route.") from exc

    first = route.points[0] if route.points else [0.0, 0.0]
    # SNOW-1211: tomorrow at 08:00 rather than two empty boxes — see
    # ``_DEFAULT_START_TIME``. Tomorrow because a trip is planned ahead,
    # and today is one tap away in the picker.
    form = TripForm(
        initial={
            "date": timezone.localdate() + datetime.timedelta(days=1),
            "start_time": _DEFAULT_START_TIME,
            # Latitude first in the signature, longitude first in the
            # storage — see ``_trip_map_payload``.
            "latitude": first[1],
            "longitude": first[0],
        },
        # SNOW-1215: the route's name is the trip name's placeholder, not
        # its value — a trip left unnamed is called after its route.
        route_name=_source_label(route),
    )
    return render(
        request,
        "trips/trip_new.html",
        {
            "form": form,
            "route": route,
            # SNOW-1562: which hidden field names the source.
            "route_uuid": "" if isinstance(route, Trip) else str(route.uuid),
            "tour_uuid": str(route.uuid) if isinstance(route, Trip) else "",
            "picker_payload": _picker_payload(
                route.points,
                route.bounds,
                first[1],
                first[0],
                current_render(route),
                route.distance_m,
            ),
            **_plan_context(form, route),
            **basemap_context(),
            **_what3words_context(request),
        },
    )


@require_GET
def trip_detail(request: HttpRequest, uuid: UUID) -> HttpResponse:
    """Render one trip's own page.

    PARTICIPANT-scoped since SNOW-822: ``Trip.objects.for_user`` filters by
    membership, so everyone on the roster reaches it and everyone else
    gets a 404. The organiser holds a participant row from creation, so
    they need no branch of their own.

    An anonymous visitor is redirected to sign-in on the same reasoning
    ``trip_new`` states, not 404'd: a person who is on this trip and
    merely signed out should be asked to sign in, and the tokenised page
    is where somebody without an account is sent instead.

    Errors:
        404 — the uuid is not a trip this user organised.

    Args:
        request: The incoming GET request.
        uuid: The Trip's uuid, from the URL.

    Returns:
        The rendered trip page, or a redirect to sign-in.

    """
    if not request.user.is_authenticated:
        return redirect("accounts:sign_in")

    try:
        trip = (
            Trip.objects.for_user(request.user)
            .select_related("meeting_point")
            .get(uuid=uuid)
        )
    except Trip.DoesNotExist as exc:
        raise Http404("No such trip.") from exc

    context = _trip_context(trip, request)
    # SNOW-848. Remove is uuid-addressed and lives HERE, on the surface
    # that also carries the plan being removed — and never for the
    # organiser, who cannot leave their own trip (``leave_trip`` raises)
    # and whose exit is Delete in the page's "…" menu.
    #
    # Save is not offered on this page at all: reaching it means the trip
    # is already on the reader's agenda, which is what
    # ``Trip.objects.for_user`` filtered on above.
    if not context["is_organiser"]:
        context["remove_url"] = reverse("trips:leave", args=[trip.uuid])
    context.update(_trip_page_context(trip, context, request.user))
    return render(request, "trips/trip.html", context)


def _trip_page_context(
    trip: Trip, context: dict[str, Any], viewer: Any, *, public_view: bool = False
) -> dict[str, Any]:
    """Return what trips/trip.html adds to ``_trip_context`` (SNOW-1570).

    The page is the one home for a plan and a trip: its "…" menu, its
    notes and observations, its recap and its estimate. SNOW-1571 adds
    ``review``, a timed trip's GPX Explorer review (``_review_context``).

    SNOW-1584: the share page renders the same template, with
    ``public_view``. That strips every action, and empties every
    uuid-addressed URL here (``observe_url``, ``plan_again_url``,
    ``review_gpx_url``): a link-holder must never be handed the uuid the
    participant-scoped endpoints key on. ``can_edit`` is False there even
    for the organiser, who is looking at what their friends see.

    Args:
        trip: The trip.
        context: ``_trip_context``'s answer, read for ``is_organiser`` and
            ``saved_route_url``.
        viewer: ``request.user``, whose pace times the estimate.
        public_view: The share page, not the trip's own.

    Returns:
        The page's own keys.

    """
    uuid = str(trip.uuid)
    can_edit = context["is_organiser"] and not public_view
    review = _review_context(trip)
    if public_view and review.get("review_gpx_url"):
        review["review_gpx_url"] = ""
    return {
        "public_view": public_view,
        # The organiser's actions: Edit in place, the notes, Upload GPX,
        # Share and the "…" menu's Rename and Delete. Nothing is gated on
        # the day.
        "can_edit": can_edit,
        # + Add notes until there are some, then Edit.
        "trip_has_notes": bool(trip.notes.strip()),
        "trip_observations": trip_observation_rows(trip),
        # "~4h30m, 3h00m moving": a plan's estimate, plain text on its
        # route line and the Planned cell of a trip's recap.
        "trip_estimate": _estimate_text(trip, own_pace(viewer)),
        # A plan's route line carries no times.
        "plan_line": not trip.has_happened,
        # + Add observation opens the map on the trip and starts the
        # report there (static/js/map.js, ``openTripDeepLink``).
        "observe_url": (
            ""
            if public_view
            else f"{reverse('public:map')}?{urlencode({'trip': uuid, 'observe': '1'})}"
        ),
        "plan_again_url": (
            "" if public_view else f"{reverse('trips:new')}?{urlencode({'trip': uuid})}"
        ),
        # SNOW-1568's gate for Save to my routes: a recorded line, and
        # "Route saved" once it is one of the organiser's routes.
        "offer_save_route": can_edit and trip.started_at is not None,
        "route_saved": bool(context["saved_route_url"]),
        # SNOW-1652: "Add to <plan>" after Upload GPX, once per same-day
        # plan with no recording, when Add to would take this trip.
        "add_to_targets": (
            add_to_offers(viewer, [trip]).get(trip.pk, []) if can_edit else []
        ),
        **review,
        **_track_share_context(trip, can_edit),
    }


def _track_share_context(trip: Trip, is_organiser: bool) -> dict[str, Any]:
    """Return the trip page's Share track offer and its Shared trip band.

    The organiser's recorded trip (``started_at`` set, SNOW-1568's test),
    where the GPX Explorer is served, carries Share track in its "…" menu
    beside Share trip (SNOW-1572).

    SNOW-1596: ``trip_share_live`` and ``track_share_live`` show the
    Shared trip band's two rows (``_trip_share_band.html``), each while
    its link is live. Both are False for anyone but the organiser, and the
    track's lookup is only made where Share track is offered, so a plan
    or a participant costs no query.

    Args:
        trip: The trip.
        is_organiser: Whether the reader organised it.

    Returns:
        ``offer_track_share``, ``trip_share_live`` and ``track_share_live``.

    """
    offer = is_organiser and trip.started_at is not None and bool(explorer_url())
    return {
        "offer_track_share": offer,
        "trip_share_live": is_organiser and trip.share_is_live,
        "track_share_live": offer and live_share_for(trip) is not None,
    }


def _review_context(trip: Trip) -> dict[str, Any]:
    """Return the GPX Explorer's review of a timed trip's line (SNOW-1571).

    Set by the trip's own page alone, so the share page keeps its plain
    map. A plan or an untimed trip has no review and draws the line and
    profile as before.

    Args:
        trip: The trip, with ``meeting_point`` loaded.

    Returns:
        ``review`` (the ``Analysis``, or None), and with it the page's
        ``review_payload``, the 3D switch's ``dem_tile_url``, the
        ``review_meeting_point`` the review's map pins (lon, lat and
        label, as JSON) and ``review_gpx_url``, Download GPX.

    """
    review = trip_review(trip)
    if review is None:
        return {"review": None}
    meeting = trip.meeting_point
    return {
        "review": review,
        "review_payload": review.payload,
        "dem_tile_url": settings.MAP_3D_DEM_TILE_URL,
        "review_meeting_point": json.dumps(
            {
                "lon": meeting.longitude,
                "lat": meeting.latitude,
                "label": gettext("Meeting point"),
            }
        ),
        "review_gpx_url": reverse("trips:gpx", args=[trip.uuid]),
    }


# ---------------------------------------------------------------------------
# HTMX fragments
# ---------------------------------------------------------------------------


def _fill_meeting_address(request: HttpRequest, trip: Trip) -> None:
    """Convert the trip's meeting point to a three word address, now.

    **AT THE WRITE, NOT AT THE READ**, and the reason is the trips list.
    That page prints a card per upcoming trip with ``Meet at ///…`` in its
    footer, and it reads the CACHE only — see ``_attach_meeting_addresses``
    for why a page that converted per card would take a 5-second timeout
    once per uncached trip while the reader waited. Converting here is
    what makes the cached case the normal one: a trip is created, the
    address is spent once, and the list has it from the first render.

    **The 30-day licence ceiling is not a problem for this shape.** Most
    of a trip's life happens within thirty days of it being created — it
    is planned, shared, saved and skied — so a cache filled at creation is
    warm for as long as anybody is looking at it. A trip planned further
    out than that falls back to the coordinate pair on the list until
    somebody opens it, which is the pre-existing behaviour and not a
    regression.

    Called after ``update_trip`` too: moving the pin CLEARS the cache (the
    address describes the square the pin used to stand on), so an edited
    trip would drop back to coordinates on the list for no reason.

    OUTSIDE the service's transaction, deliberately. ``create_trip`` and
    ``update_trip`` write inside ``transaction.atomic()``, and an outbound
    HTTP call in there would hold a database transaction open for the
    length of a third party's response. Nothing here raises — see
    ``fill_what3words`` — so a what3words outage costs the write nothing.

    Args:
        request: The current request, read for the ``what3words`` flag.
        trip: The trip whose meeting point to resolve. Not re-saved here;
            ``fill_what3words`` writes the two cache columns itself.

    """
    # Flag off means no call, no query and no behaviour change — the same
    # gate ``_trip_context`` applies, resolved in the view rather than the
    # template because it decides whether an outbound call happens.
    if waffle.flag_is_active(request, "what3words"):
        fill_what3words(trip.meeting_point)


@require_htmx
@require_POST
@ratelimit(key="user", rate=_TRIP_WRITE_RATE, block=False)
def trip_create(request: HttpRequest) -> HttpResponse:
    """Create a trip from the posted form and redirect to its page.

    Answers ``HX-Redirect`` rather than a fragment because the next thing
    the organiser wants is the trip itself, and a redirect header is how
    HTMX navigates. An invalid submission comes back as the form with its
    errors, swapped in place, which is the whole reason this is a fragment
    endpoint and not a plain form post.

    Errors:
        400 — non-HTMX request, or an invalid submission (the form, with
              its errors, at 400 so HTMX's own error handling is not
              silently bypassed by a 200 that changed nothing).
        403 — anonymous request.
        409 — the user has reached ``settings.TRIPS_MAX_PER_USER``.
        429 — rate limit exceeded.

    Args:
        request: The incoming HTMX POST request.

    Returns:
        An empty 200 carrying ``HX-Redirect``, or an error response.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    # After the auth check, not before: the limiter keys on ``user``, and an
    # anonymous request has no account to bucket.
    if getattr(request, "limited", False):
        return HttpResponse(
            "Rate limit exceeded — please wait before creating another trip.",
            status=429,
        )

    # SNOW-1562: a plan is drawn from a route, or from a tour (``tour``).
    raw_tour = request.POST.get("tour", "")
    raw_uuid = raw_tour or request.POST.get("route", "")
    try:
        source_uuid = UUID(raw_uuid)
    except ValueError:
        return HttpResponse("A route is required.", status=400)
    route_uuid = None if raw_tour else source_uuid
    tour_uuid = source_uuid if raw_tour else None

    form = TripForm(request.POST, earliest_date=timezone.localdate())
    if not form.is_valid():
        # The re-rendered form carries the picker's payload too, or the map
        # would vanish on the first validation error and leave the
        # organiser with the bare coordinate fields this control exists to
        # replace. Owner-scoped, and tolerant of a route that has since
        # gone: a missing payload costs the map, not the form.
        route: Route | Trip | None = (
            Trip.objects.for_user(request.user).filter(uuid=source_uuid).first()
            if raw_tour
            else Route.objects.for_user(request.user).filter(uuid=source_uuid).first()
        )
        if route is not None:
            form.name_after(_source_label(route))
        return render(
            request,
            "trips/partials/_trip_form.html",
            {
                "form": form,
                "route_uuid": "" if raw_tour else raw_uuid,
                "tour_uuid": raw_tour,
                "picker_payload": _submitted_picker_payload(
                    request,
                    route.points if route else [],
                    route.bounds if route else [],
                    current_render(route) if route else None,
                ),
                **_plan_context(form, route),
                **basemap_context(),
                **_what3words_context(request),
            },
            status=400,
        )

    try:
        trip = create_trip(
            request.user,
            route_uuid=route_uuid,
            tour_uuid=tour_uuid,
            date=form.cleaned_data["date"],
            start_time=form.cleaned_data["start_time"],
            name=form.cleaned_data["name"],
            description=form.cleaned_data["description"],
            latitude=form.cleaned_data["latitude"],
            longitude=form.cleaned_data["longitude"],
        )
    except Route.DoesNotExist, Trip.DoesNotExist:
        return HttpResponse("Route not found.", status=404)
    except TripLimitReached:
        logger.info("Trip create blocked: user=%s hit the cap", request.user.pk)
        return render(request, "trips/partials/_trip_limit.html", {}, status=409)

    # Before the redirect, so the list this response sends the organiser
    # to already has the address to print on the card it is about to mark.
    _fill_meeting_address(request, trip)

    response = HttpResponse("")
    # To the LIST, carrying the new trip's uuid — not to the trip's own
    # page. Creating one trip is rarely creating only one, and the list is
    # the surface that says what the organiser now has; the uuid is what
    # lets it confirm the write and put the Share control for that trip
    # under the reader's eye (SNOW-834). ``trip_list`` ignores a uuid that
    # is not on the reader's own agenda, so the parameter cannot be used
    # to make the page assert anything about a trip its reader is not on.
    response["HX-Redirect"] = (
        f"{reverse('trips:list')}?{urlencode({_CREATED_PARAMETER: str(trip.uuid)})}"
    )
    return response


@require_htmx
@require_POST
@ratelimit(key="user", rate=_TRIP_WRITE_RATE, block=False)
def trip_edit(request: HttpRequest, uuid: UUID) -> HttpResponse:
    """Update the plan half of one of the organiser's own trips.

    Answers ``HX-Redirect`` back to the trip's own page on success. A
    redirect rather than a swapped-in summary because a trip page draws a
    map, an elevation profile and a save card off one context — repainting
    part of that from a fragment would leave the rest describing the old
    plan.

    Errors:
        400 — non-HTMX request, or an invalid submission.
        403 — anonymous request.
        404 — the uuid is not a trip this user organised.
        429 — rate limit exceeded.

    Args:
        request: The incoming HTMX POST request.
        uuid: The Trip's uuid, from the URL.

    Returns:
        An empty 200 carrying ``HX-Redirect``, or an error response.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    if getattr(request, "limited", False):
        return HttpResponse(
            "Rate limit exceeded — please wait before editing again.",
            status=429,
        )

    # Looked up before validating, for two things: the picker's route on an
    # invalid submission, and the date floor (SNOW-1211) — an edit may keep
    # the day the trip already has even once it is past, but may not move
    # it EARLIER than that. Owner-scoped, so an invalid
    # submission against someone else's trip still learns nothing. A
    # missing trip costs the map, not the form — the 404 for that case is
    # ``update_trip``'s to raise on a valid submission.
    trip = Trip.objects.filter(created_by=request.user, uuid=uuid).first()
    today = timezone.localdate()
    form = TripForm(
        request.POST,
        earliest_date=min(today, trip.date) if trip is not None else today,
    )
    if not form.is_valid():
        if trip is not None:
            form.name_after(trip.route_name)
        return render(
            request,
            "trips/partials/_trip_form.html",
            {
                "form": form,
                "trip_uuid": str(uuid),
                # The snapshot, not the route FK — the same rule every
                # other rendering path here follows.
                "picker_payload": _submitted_picker_payload(
                    request,
                    trip.points if trip else [],
                    trip.bounds if trip else [],
                    current_render(trip) if trip else None,
                ),
                **_plan_context(form, trip),
                **basemap_context(),
                **_what3words_context(request),
            },
            status=400,
        )

    try:
        trip = update_trip(
            request.user,
            uuid,
            date=form.cleaned_data["date"],
            start_time=form.cleaned_data["start_time"],
            name=form.cleaned_data["name"],
            description=form.cleaned_data["description"],
            latitude=form.cleaned_data["latitude"],
            longitude=form.cleaned_data["longitude"],
        )
    except Trip.DoesNotExist:
        return HttpResponse("Trip not found.", status=404)

    # Moving the pin CLEARS the cached address — it named the square the
    # pin used to stand on — so an edited trip would drop back to a
    # coordinate pair on the list for no reason. A no-op when the pin did
    # not move: ``fill_what3words`` returns the fresh cache untouched.
    _fill_meeting_address(request, trip)

    response = HttpResponse("")
    response["HX-Redirect"] = reverse("trips:detail", args=[uuid])
    return response


@require_htmx
@require_POST
def trip_delete(request: HttpRequest, uuid: UUID) -> HttpResponse:
    """Delete one of the organiser's own trips.

    Deleting removes the trip for EVERYONE on it — the participant rows
    cascade — which is what the confirm on the trip page's Delete
    (``trips/partials/_trip_page_menu_items.html``) says out loud before
    the press.

    Errors:
        400 — non-HTMX request.
        403 — anonymous request.
        404 — the uuid is not a trip this user organised.

    Args:
        request: The incoming HTMX POST request.
        uuid: The Trip's uuid, from the URL.

    PANEL MODE (SNOW-1479). The Saved tab's Trips list posts with
    ``?panel=1``: its row's Delete swaps the row out on the empty 200, as
    the routes and favourites rows do, and a redirect would take the
    reader off the map they are on.

    Returns:
        An empty 200 carrying ``HX-Redirect`` (none in panel mode), or an
        error response.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    try:
        delete_trip(request.user, uuid)
    except Trip.DoesNotExist:
        return HttpResponse("Trip not found.", status=404)

    response = HttpResponse("")
    if request.GET.get(_PANEL_PARAMETER):
        return response
    # The list, not the map: a deleted trip leaves the organiser looking at
    # the other trips they still have, which is where the thing they just
    # removed used to be.
    response["HX-Redirect"] = reverse("trips:list")
    return response


# ---------------------------------------------------------------------------
# Sharing (SNOW-821)
# ---------------------------------------------------------------------------


def _share_page_rate_limit_key(group: str, request: HttpRequest) -> str:
    """Return the rate-limit bucket for a share-page read: (token, IP).

    The trips twin of ``apps.routes.views._share_follow_rate_limit_key``,
    keyed the same way for the same reason: one recipient re-opening their
    own link is unaffected, a scanner hammering one link is bounded, and a
    NATed office network does not share one budget across unrelated links.

    Args:
        group: The django-ratelimit group name (unused — one group here).
        request: The current HTTP request.

    Returns:
        An opaque bucket key.

    """
    match = request.resolver_match
    token = match.kwargs.get("token", "") if match is not None else ""
    return f"{token}|{client_ip(request)}"


@require_POST
@ratelimit(key="user", rate=_SHARE_WRITE_RATE, block=False)
def trip_share_create(request: HttpRequest, uuid: UUID) -> JsonResponse:
    """Mint (or rotate) the trip's one share link and return its URL.

    Response (200)::

        {"url": "https://snowdesk.info/trips/s/<token>/"}

    Returns JSON rather than a partial because the caller does not render
    it: ``static/js/share.js`` hands the URL straight to the native share
    sheet (or the clipboard). The same shape ``routes:share_create``
    returns, so one JS helper serves both.

    NOT ``@require_htmx``. Its response is a string handed to
    ``navigator.share``, not swapped into the page, and requiring the
    header would be asserting a contract that is not the one in force.

    **Calling this twice ROTATES the link** — see ``mint_trip_share``. It
    is the organiser's only revoke-and-reshare, and it is why a link sent
    to the wrong person is recoverable.

    Errors:
        403 — anonymous request.
        404 — the uuid is not a trip this user organised.
        429 — rate limit exceeded.
        500 — a unique token could not be minted (implausible).

    Args:
        request: The incoming POST request.
        uuid: The Trip's uuid, from the URL.

    Returns:
        A JsonResponse carrying the absolute share URL.

    """
    if not request.user.is_authenticated:
        return JsonResponse({"error": "authentication_required"}, status=403)

    if getattr(request, "limited", False):
        return JsonResponse({"error": "rate_limit_exceeded"}, status=429)

    try:
        trip = mint_trip_share(request.user, uuid)
    except Trip.DoesNotExist:
        return JsonResponse({"error": "not_found"}, status=404)
    except TripShareTokenCollision:
        logger.error("trip_share_create: token collision, user=%s", request.user.pk)
        return JsonResponse({"error": "token_collision"}, status=500)

    url = request.build_absolute_uri(
        reverse("trips:share_page", args=[trip.share_token])
    )
    return JsonResponse({"url": url})


@require_POST
@ratelimit(key="user", rate=_SHARE_WRITE_RATE, block=False)
def trip_share_revoke(request: HttpRequest, uuid: UUID) -> JsonResponse:
    """Stop the trip being reachable by link (SNOW-1596).

    The Shared trip band's Stop sharing. Answers ``{"revoked": true}``.
    JSON rather than a fragment for the same reason its sibling above
    does: ``static/js/trip_share.js`` posts it with a plain ``fetch()`` and
    hides the band's row itself. The old link then answers as any dead
    trip link does (``trip_share_page``).

    Idempotent: revoking an unshared trip is a 200, not an error.

    Errors:
        403 — anonymous request.
        404 — the uuid is not a trip this user organised.
        429 — rate limit exceeded.

    Args:
        request: The incoming POST request.
        uuid: The Trip's uuid, from the URL.

    Returns:
        A JsonResponse confirming the revoke.

    """
    if not request.user.is_authenticated:
        return JsonResponse({"error": "authentication_required"}, status=403)

    if getattr(request, "limited", False):
        return JsonResponse({"error": "rate_limit_exceeded"}, status=429)

    try:
        revoke_trip_share(request.user, uuid)
    except Trip.DoesNotExist:
        return JsonResponse({"error": "not_found"}, status=404)

    return JsonResponse({"revoked": True})


@require_POST
@ratelimit(key="user", rate=_SHARE_WRITE_RATE, block=False)
def trip_track_share_create(request: HttpRequest, uuid: UUID) -> JsonResponse:
    """Share a recorded trip's track on the GPX Explorer (SNOW-1572).

    Response (200)::

        {"url": "https://gpx.snowdesk.info/t/<token>/"}

    The shape ``trip_share_create`` answers, so ``window.pwaShare`` hands
    it to the share sheet the same way. Idempotent while a track share is
    live (``mint_track_share``): the same link comes back. JSON to a plain
    ``fetch()``, not a fragment, for the reason its sibling gives.

    Errors:
        403 — anonymous request.
        404 — the uuid is not a trip this user organised, or the GPX
              Explorer is not served here.
        409 — the trip has no recorded track.
        429 — rate limit exceeded.
        500 — a unique token could not be minted (implausible).

    Args:
        request: The incoming POST request.
        uuid: The Trip's uuid, from the URL.

    Returns:
        A JsonResponse carrying the Explorer's absolute URL.

    """
    if not request.user.is_authenticated:
        return JsonResponse({"error": "authentication_required"}, status=403)

    if getattr(request, "limited", False):
        return JsonResponse({"error": "rate_limit_exceeded"}, status=429)

    if not explorer_url():
        return JsonResponse({"error": "not_found"}, status=404)

    try:
        share = mint_track_share(request.user, uuid)
    except Trip.DoesNotExist:
        return JsonResponse({"error": "not_found"}, status=404)
    except TrackShareRefused:
        return JsonResponse({"error": "not_recorded"}, status=409)
    except TripShareTokenCollision:
        logger.error(
            "trip_track_share_create: token collision, user=%s", request.user.pk
        )
        return JsonResponse({"error": "token_collision"}, status=500)

    path = reverse("track_share", urlconf=EXPLORER_URLCONF, args=[share.token])
    return JsonResponse({"url": explorer_url(path)})


@require_POST
@ratelimit(key="user", rate=_SHARE_WRITE_RATE, block=False)
def trip_track_share_revoke(request: HttpRequest, uuid: UUID) -> JsonResponse:
    """Stop sharing a recorded trip's track (SNOW-1596).

    The Shared track row's Stop sharing. Answers ``{"revoked": true}``.
    The trip's own link is left alone; the track's old link then answers
    410, "This track is no longer shared." Idempotent.

    Errors:
        403 — anonymous request.
        404 — the uuid is not a trip this user organised.
        409 — the trip has no recorded track.
        429 — rate limit exceeded.

    Args:
        request: The incoming POST request.
        uuid: The Trip's uuid, from the URL.

    Returns:
        A JsonResponse confirming the revoke.

    """
    if not request.user.is_authenticated:
        return JsonResponse({"error": "authentication_required"}, status=403)

    if getattr(request, "limited", False):
        return JsonResponse({"error": "rate_limit_exceeded"}, status=429)

    try:
        revoke_track_share(request.user, uuid)
    except Trip.DoesNotExist:
        return JsonResponse({"error": "not_found"}, status=404)
    except TrackShareRefused:
        return JsonResponse({"error": "not_recorded"}, status=409)

    return JsonResponse({"revoked": True})


@require_GET
@ratelimit(key="user", rate=_ADDRESS_LOOKUP_RATE, block=False)
def meeting_point_address(request: HttpRequest) -> JsonResponse:
    """Return the three word address of the spot under the Plan page's pin.

    SNOW-1214. The meeting point is named in three words as the organiser
    places it, not only once the trip is saved, so the address is asked for
    each time the map under the pin settles. Nothing is stored: the trip's
    own ``Location`` is converted again on save (``_fill_meeting_address``),
    which is what the trip page reads.

    Request::

        GET /trips/what3words/?lat=46.08&lon=7.31

    Response (200)::

        {"words": "filled.count.soap", "url": "https://what3words.com/…"}

    ``words`` and ``url`` are both null when the conversion fails — no key,
    a timeout, the upstream down. The page then says the address is added
    when the trip is saved; it never shows the coordinate instead.

    Errors:
        400 — ``lat`` / ``lon`` missing, not numbers, or out of range.
        403 — anonymous request; only an organiser places a pin.
        404 — the ``what3words`` flag is off for this viewer, so the page
              rendered no address line to fill.
        429 — rate limit exceeded.

    Args:
        request: The incoming GET request.

    Returns:
        A JsonResponse carrying the address and its link.

    """
    if not request.user.is_authenticated:
        return JsonResponse({"error": "authentication_required"}, status=403)

    if not waffle.flag_is_active(request, "what3words"):
        return JsonResponse({"error": "not_found"}, status=404)

    if getattr(request, "limited", False):
        return JsonResponse({"error": "rate_limit_exceeded"}, status=429)

    coords = parse_coordinates(request.GET.get("lat"), request.GET.get("lon"))
    if coords is None:
        return JsonResponse({"error": "invalid_coordinate"}, status=400)
    latitude, longitude = coords

    words = convert_to_3wa(latitude, longitude)
    return JsonResponse({"words": words, "url": what3words_map_url(words)})


def _present_example(trip: Trip) -> None:
    """Show the example trip as today's (SNOW-1604), in memory only.

    The example is a sample a visitor opens on any day, so its day line,
    its forecast (``weather.on(trip.date)``) and its danger level are
    always today's. Sets ``trip.date`` on the instance in hand and never
    saves it: the stored date is the day ``set_example_trip`` ran, and
    nothing reads it for display. An ordinary trip is left alone.

    Args:
        trip: The trip about to be rendered or served.

    """
    if trip.is_example:
        trip.date = timezone.localdate()


@require_http_methods(["GET", "HEAD"])
def trip_example(request: HttpRequest) -> HttpResponse:
    """Open the example trip's share page (SNOW-1604).

    The one address for "the sample trip": the homepage's Trips card links
    here, so the example can change (``set_example_trip``) without the
    link changing. The twin of ``routes:example``: a redirect computed from
    one indexed row, so no rate limit, and ``no-store`` so a cached hop
    never outlives the example it named.

    Errors:
        404 — no example trip is set.

    Args:
        request: The incoming GET or HEAD request.

    Returns:
        A 302 to the example's share page, or a 404.

    """
    trip = example_trip()
    if trip is None:
        raise Http404("No example trip is set.")
    response: HttpResponse = redirect("trips:share_page", trip.share_token)
    response["Cache-Control"] = "no-store"
    return response


@require_http_methods(["GET", "HEAD"])
@ratelimit(key=_share_page_rate_limit_key, rate=_SHARE_PAGE_RATE, block=False)
def trip_share_page(request: HttpRequest, token: str) -> HttpResponse:
    """Render the public page behind a trip's share link.

    **A page, not a redirect.** The link is what somebody is sent in a
    message, so it has to unfurl as a card and then open as something the
    recipient can READ before being asked for anything. Since SNOW-1584 it
    is the trip's own page (trips/trip.html) with ``public_view``: the
    meeting card and its note, the trip notes, the observations, and the
    route or the recorded timeline, with every action stripped and no uuid
    anywhere in it for a reader who has not saved the trip.

    ``noindex`` is emitted (see ``includes/_page_meta.html``) rather than a
    ``robots.txt`` disallow: ``Disallow: /trips/`` would prefix-match this
    very path and block the unfurlers the page exists to serve, while an
    unguessable URL turning up in a search result would defeat the token.

    ONE ANSWER FOR EVERY DEAD LINK. Unknown, revoked and expired are all
    404, decided by ``TripQuerySet.shared()``. Distinguishing them would
    tell a guesser which tokens have ever existed.

    Errors:
        404 — the token matches no live link.
        429 — rate limit exceeded (30/hour per token+IP).

    Args:
        request: The incoming GET or HEAD request.
        token: The share token, from the URL.

    Returns:
        The rendered public trip page, or an error response.

    """
    if getattr(request, "limited", False):
        return HttpResponse(status=429)

    try:
        trip = (
            Trip.objects.shared().select_related("meeting_point").get(share_token=token)
        )
    except Trip.DoesNotExist as exc:
        raise Http404("No such trip.") from exc

    if is_participant(request.user, trip):
        # SNOW-1584 (Codex's scope review): somebody already on the trip,
        # the organiser included, gets the trip as they always see it, with
        # their own controls, so the link takes them to its own page rather
        # than a stripped copy of it. The stripped page is for a reader who
        # is not on the trip, and is handed no uuid.
        response: HttpResponse = redirect("trips:detail", trip.uuid)
        response["Cache-Control"] = "no-store"
        return response

    # SNOW-1604: the example is always today's, before anything reads the day.
    _present_example(trip)
    context = _trip_context(trip, request)
    # SNOW-1584: the trip's own page, every action stripped.
    context.update(_trip_page_context(trip, context, request.user, public_view=True))
    context["share_token"] = token
    # "Join this trip" is addressed by TOKEN, never by uuid: somebody who
    # holds the link but has not saved the trip must not be handed the
    # identifier the participant-scoped endpoints key on. The routes app's
    # own pending rows follow the same rule.
    # SNOW-1604: none for the example trip, which nobody joins.
    context["save_url"] = (
        None if trip.is_example else reverse("trips:join", args=[token])
    )
    # SNOW-828. Token-addressed for the same reason, and answered by the
    # tokenised geojson endpoint rather than the participant-scoped one.
    context["map_url"] = _map_deep_link("trip_share", token)
    response = render(request, "trips/trip.html", context)
    # Per-recipient in the sense that matters: the page varies with who is
    # signed in — the save card shows a sign-in link, a Save button or the
    # saved line depending on the reader — so it must never be held by an
    # intermediate cache and handed to somebody else. Matches
    # ``routes:share_redirect``'s own header.
    response["Cache-Control"] = "no-store"
    return response


# ---------------------------------------------------------------------------
# The route, for the map (SNOW-828)
# ---------------------------------------------------------------------------
#
# Two endpoints answering one question — "draw this trip's route" — split
# by who is allowed to ask. They are the map's half of the "View on the
# map" control: the page links to ``/?trip=…`` or ``/?trip_share=…``, and
# ``static/js/map.js`` fetches whichever of these the parameter names.
#
# THEY LIVE HERE AND NOT IN ``routes.geojson``. The alternative considered
# was folding a trip into the routes feed the way SNOW-764 folds a pending
# share, via a session entry. It would have reused the route line, its
# popup and its fit-to-bounds for free — but it puts trips inside the
# routes app's feed, and it makes an owner-scoped endpoint conditionally
# not owner-scoped for a second, unrelated reason. Trips serve trip
# geometry; the routes feed stays what it says it is.
#
# NOTHING IS WRITTEN TO THE SESSION, which is the other half of that
# choice. A route share persists in the session because it is an offer
# awaiting a decision with nowhere else to live: strip the token from the
# URL and the recipient could not find it again. A trip has a durable page
# of its own — the one the viewer just came from, which the map's banner
# links back to — so the drawn route is for this visit and the map's
# parameter is consumed rather than kept.


@require_GET
def trip_route_geojson(request: HttpRequest, uuid: UUID) -> JsonResponse:
    """Serve one trip's route to the map, for somebody ON the trip.

    Participant-scoped through ``Trip.objects.for_user``, which is
    membership and not authorship — a person who joined draws the route
    exactly as the organiser does.

    Not ``@require_htmx``: consumed by a ``fetch()`` in ``map.js``, not
    swapped into a page.

    Errors:
        403 — anonymous request. A 403 rather than the sign-in redirect
            ``trip_detail`` answers with, because this is an endpoint a
            script reads and not a page a person navigates to.
        404 — the uuid is not a trip this user is on.

    Args:
        request: The incoming GET request.
        uuid: The Trip's uuid, from the URL.

    Returns:
        A JsonResponse carrying the FeatureCollection, or an error.

    """
    if not request.user.is_authenticated:
        return JsonResponse({"error": "authentication_required"}, status=403)

    try:
        trip = (
            Trip.objects.for_user(request.user)
            .select_related("meeting_point")
            .get(uuid=uuid)
        )
    except Trip.DoesNotExist:
        return JsonResponse({"error": "not_found"}, status=404)

    # SNOW-965: ``private, no-cache`` rather than ``no-store``, so the
    # service worker may keep a participant's copy for an offline read of
    # a downloaded area — stamped with their principal and served back to
    # them alone. ``private`` still keeps it out of every shared cache, and
    # ``no-cache`` makes an online read revalidate, so a trip someone has
    # left stops drawing the moment the network can say so.
    # And it names its viewer (``attest_principal``), so the worker stamps
    # the kept copy from the answer itself rather than from a principal it
    # read asynchronously, and keeps nothing when the two disagree.
    return attest_principal(
        _trip_route_response(
            trip,
            reverse("trips:detail", args=[trip.uuid]),
            cache_control="private, no-cache",
            viewer=request.user,
        ),
        request,
    )


# SNOW-1731: what ``trip_lines_geojson`` reads off each trip. The stored
# render carries the line and its lift rides, so nothing else is loaded.
_LINE_FIELDS = ("uuid", "started_at", "track_render")
# What ``render_of`` builds a missing or stale render from. Read in one
# further query, for those trips alone, so a stale row costs no query of
# its own (a deferred field read is one query per row).
_RENDER_SOURCE_FIELDS = ("points", "slope_samples", "ascent_m", "descent_m", "timing")


def _multi_line(stretches: list[list[list[float | None]]]) -> dict[str, Any]:
    """Return a MultiLineString geometry of every stretch of two points or more.

    Args:
        stretches: Runs of ``[lon, lat, ele]`` points.

    Returns:
        The geometry.

    """
    return {
        "type": "MultiLineString",
        "coordinates": [stretch for stretch in stretches if len(stretch) >= 2],
    }


def _trip_line_features(trip: Trip) -> list[dict[str, Any]]:
    """Return a trip's line at rest, as the map's trip lines read it (SNOW-1731).

    **Recorded** when the trip has ``started_at`` (a timed GPX or a
    Suunto workout); **Planned** otherwise, a past trip with only notes or
    an observation included, until a recording is added
    (``docs/decisions/every-line-is-on-the-map.md``).

    A recorded line is cut at its lift rides (the render's
    ``lift_ranges``, whose ``point_from`` / ``point_to`` index its
    geometry): one ``line`` Feature for the stretches between them and one
    ``lift`` Feature for the rides, which the map draws thin and dashed.
    Every other line is one ``line`` Feature. The geometry is the stored
    render's, the line the trip's sheet draws once it is selected.

    Args:
        trip: The trip, with ``_LINE_FIELDS`` loaded.

    Returns:
        One or two GeoJSON Features carrying ``trip_uuid``, ``kind`` and
        ``role``.

    """
    render = current_render(trip)
    geometry = render["geometry"]
    kind = "recorded" if trip.started_at is not None else "planned"
    rides = (render.get("lift_ranges") or []) if kind == "recorded" else []
    lines: list[list[list[float | None]]] = []
    lifts: list[list[list[float | None]]] = []
    start = 0
    for ride in sorted(rides, key=lambda r: r["point_from"]):
        point_from, point_to = int(ride["point_from"]), int(ride["point_to"])
        if point_from < start:
            continue
        lines.append(geometry[start : point_from + 1])
        lifts.append(geometry[point_from : point_to + 1])
        start = point_to
    lines.append(geometry[start:])

    def feature(role: str, stretches: list[list[list[float | None]]]) -> dict[str, Any]:
        """Return one Feature of the trip's line."""
        return {
            "type": "Feature",
            "geometry": _multi_line(stretches),
            "properties": {"trip_uuid": str(trip.uuid), "kind": kind, "role": role},
        }

    features = [feature("line", lines)]
    if lifts:
        features.append(feature("lift", lifts))
    return features


def _with_render_sources(trips: list[Trip]) -> list[Trip]:
    """Return ``trips`` with each stale one re-read with its track loaded.

    ``current_render`` rebuilds a missing or stale render from the trip's
    track, which ``_LINE_FIELDS`` defers; read lazily, that is a query per
    field per trip. Those trips are read again together instead, with
    ``_RENDER_SOURCE_FIELDS``, in one query, and none when every render is
    current.

    Args:
        trips: The reader's trips, with ``_LINE_FIELDS`` loaded.

    Returns:
        The same trips in the same order, the stale ones replaced.

    """
    stale = [trip.pk for trip in trips if not is_current(trip.track_render)]
    if not stale:
        return trips
    reread = {
        trip.pk: trip
        for trip in Trip.objects.filter(pk__in=stale).only(
            *_LINE_FIELDS, *_RENDER_SOURCE_FIELDS
        )
    }
    return [reread.get(trip.pk, trip) for trip in trips]


@require_GET
def trip_lines_geojson(request: HttpRequest) -> JsonResponse:
    """Serve every line the reader's trips have, for the map at rest (SNOW-1731).

    One FeatureCollection, drawn by the routes overlay beside the routes
    feed: each trip the reader is on, organised or joined
    (``Trip.objects.for_user``), as ``_trip_line_features`` describes it.
    The map draws them flat, by kind, and opens a trip's own sheet
    (``trip_route_geojson``) when one is tapped; nothing here is what the
    sheet reads.

    One query, with ``.only()``: the stored render is the whole of what
    each line needs. A trip whose render is missing or stale is read once
    more, with what ``current_render`` builds one from, in one further
    query for all of them (``_with_render_sources``).

    ``private, no-store``, as the routes feed is: the payload is one
    account's own days. It names its viewer (``attest_principal``), as
    ``trip_route_geojson`` does.

    Not ``@require_htmx``: consumed by a ``fetch()`` in ``map.js``.

    Errors:
        403 — anonymous request.

    Args:
        request: The incoming GET request.

    Returns:
        A JsonResponse carrying the FeatureCollection, or a 403.

    """
    if not request.user.is_authenticated:
        return JsonResponse({"error": "authentication_required"}, status=403)

    trips = _with_render_sources(
        list(Trip.objects.for_user(request.user).only(*_LINE_FIELDS))
    )
    features: list[dict[str, Any]] = []
    for trip in trips:
        features.extend(_trip_line_features(trip))
    response = JsonResponse({"type": "FeatureCollection", "features": features})
    response["Cache-Control"] = "private, no-store"
    return attest_principal(response, request)


@require_GET
@ratelimit(key=_share_page_rate_limit_key, rate=_SHARE_PAGE_RATE, block=False)
def trip_share_route_geojson(request: HttpRequest, token: str) -> JsonResponse:
    """Serve one trip's route to the map, for somebody holding the LINK.

    The endpoint that makes "View on the map" work for the person the trip
    was sent to — the one who could not get there at all before, because
    ``routes:geojson`` is owner-scoped and a non-participant has no route
    on the map to focus. Available whether or not they have joined, and
    whether or not they are signed in: someone still deciding whether to
    come is exactly the person who wants a proper look at the terrain.

    ONE ANSWER FOR EVERY DEAD LINK, matching ``trip_share_page``: unknown,
    revoked and expired are all 404, decided by ``TripQuerySet.shared()``.
    Distinguishing them would tell a guesser which tokens have ever
    existed.

    Rate-limited on the same (token, IP) key and at the same budget as the
    share page, because it is the same token-guessing surface reached by a
    different verb — a limiter on the page alone would leave the token
    space walkable through here.

    Errors:
        404 — the token matches no live link.
        429 — rate limit exceeded (30/hour per token+IP).

    Args:
        request: The incoming GET request.
        token: The share token, from the URL.

    Returns:
        A JsonResponse carrying the FeatureCollection, or an error.

    """
    if getattr(request, "limited", False):
        return JsonResponse({"error": "rate_limit_exceeded"}, status=429)

    try:
        trip = (
            Trip.objects.shared().select_related("meeting_point").get(share_token=token)
        )
    except Trip.DoesNotExist:
        return JsonResponse({"error": "not_found"}, status=404)

    # Token-addressed, never the uuid: the banner's link back must send a
    # link-holder to the surface they are entitled to, and handing them the
    # uuid would hand them the identifier the participant-scoped endpoints
    # key on.
    # SNOW-1604: the example's ``trip_date`` is today, as its page is.
    _present_example(trip)
    return _trip_route_response(trip, reverse("trips:share_page", args=[token]))


# ---------------------------------------------------------------------------
# Joining and leaving (SNOW-822)
# ---------------------------------------------------------------------------


def _saved_fragment(request: HttpRequest, trip: Trip) -> HttpResponse:
    """Render the save card in its SAVED state.

    The answer to a successful save, and the only state this helper
    renders: the endpoint that calls it has just written the row, so the
    card can say so without asking the database again.

    ``remove_url`` is deliberately not passed. This fragment is the share
    page's answer, and Remove is uuid-addressed — see ``trip_share_page``
    for why a link-holder is never handed one. ``trip_url`` is, so the
    saver's next step is the page where removing lives.

    Args:
        request: The current request, read for the viewer's identity.
        trip: The trip that was just saved.

    Returns:
        The rendered save-card fragment.

    """
    return render(
        request,
        "trips/partials/_trip_save.html",
        {
            "trip": trip,
            "trip_is_saved": True,
            "save_url": None,
            "remove_url": None,
            "trip_url": reverse("trips:detail", args=[trip.uuid]),
        },
    )


@require_htmx
@require_POST
@ratelimit(key="user", rate=_TRIP_WRITE_RATE, block=False)
def trip_join(request: HttpRequest, token: str) -> HttpResponse:
    """Put the requesting account on the trip behind a live share link.

    ADDRESSED BY TOKEN, and that is the whole access rule: holding a live
    link is what lets somebody join, and the token is the only identifier
    a non-participant has been given. The uuid would be an identifier the
    participant-scoped endpoints key on, so a link-holder never sees one
    (the routes app's pending rows follow the same rule).

    Idempotent through ``join_trip``: a double-tapped Join writes one row
    and answers 200 twice, rather than surfacing the ``(trip, user)``
    uniqueness constraint on a request path.

    Answers the save card in its saved state, so the control that was
    just pressed repaints as the confirmation and a link on to the trip's
    own page.

    Errors:
        400 — non-HTMX request.
        403 — anonymous request. Joining needs an account to join WITH;
              the share page draws a sign-in link for that visitor rather
              than a button that posts here.
        404 — the token matches no live link, or is the example trip's
              (SNOW-1604), which nobody joins.
        429 — rate limit exceeded.

    Args:
        request: The incoming HTMX POST request.
        token: The share token, from the URL.

    Returns:
        The rendered save card, or an error response.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    if getattr(request, "limited", False):
        return HttpResponse(
            "Rate limit exceeded — please wait before trying again.",
            status=429,
        )

    try:
        # SNOW-1604: nobody joins the example trip, so its token answers as
        # a dead link does here, as the example route is never claimable.
        trip = Trip.objects.shared().filter(is_example=False).get(share_token=token)
    except Trip.DoesNotExist:
        return HttpResponse("Trip not found.", status=404)

    join_trip(request.user, trip)

    return _saved_fragment(request, trip)


@require_htmx
@require_POST
def trip_leave(request: HttpRequest, uuid: UUID) -> HttpResponse:
    """Take the requesting account off a trip they are on.

    Participation-scoped by the LOOKUP (``leave_trip_by_uuid``), so a uuid
    the caller has nothing to do with is a 404 rather than a 403 — this
    endpoint cannot be used to learn which trip uuids exist.

    THE ORGANISER CANNOT LEAVE. A trip whose organiser is not on it is
    incoherent: nobody is answerable for the plan, and the roster no
    longer holds the person whose name answers "who sent me this". They
    get 409 and a message pointing at Delete, which is the real exit and
    which says out loud that it removes the trip for everyone. 409 rather
    than 403 because this is a permanent conflict with the object's own
    state, not a permissions failure the caller could ever clear.

    Errors:
        400 — non-HTMX request.
        403 — anonymous request.
        404 — the caller is not on a trip with that uuid.
        409 — the caller organises it.

    Args:
        request: The incoming HTMX POST request.
        uuid: The Trip's uuid, from the URL.

    Returns:
        An empty 200 carrying ``HX-Redirect``, or an error response.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    try:
        leave_trip_by_uuid(request.user, uuid)
    except Trip.DoesNotExist:
        return HttpResponse("Trip not found.", status=404)
    except OrganiserCannotLeave:
        return HttpResponse(
            "You organised this trip, so you're always on it. "
            "Delete it to remove it for everyone.",
            status=409,
        )

    # SNOW-848: HX-Redirect to the agenda rather than a fragment. This
    # endpoint is only reachable from the trip's OWN page, which is
    # participation-scoped — so the moment the row is gone the caller is
    # standing on a page they can no longer reload, and swapping a control
    # into it would leave them there. Sending them where the trip used to
    # be is the honest end of "Leave this trip", and it is the shape
    # ``trip_delete`` beside it already uses.
    response = HttpResponse(status=200)
    response["HX-Redirect"] = reverse("trips:list")
    return response


# ---------------------------------------------------------------------------
# Saving the route (SNOW-824)
# ---------------------------------------------------------------------------


def _save_route_fragment(
    request: HttpRequest, *, saved: bool, save_url: str
) -> HttpResponse:
    """Render the Save-route control in one of its two states.

    Args:
        request: The current request.
        saved: Whether the viewer already holds a matching route.
        save_url: The endpoint the control posts to.

    Returns:
        The rendered control fragment.

    """
    return render(
        request,
        "trips/partials/_trip_save_route.html",
        {"route_already_saved": saved, "save_route_url": save_url},
    )


def _save_route(
    request: HttpRequest, user: "User", trip: Trip, save_url: str
) -> HttpResponse:
    """Copy ``trip``'s route onto the requester's account and answer.

    The shared body of the two entry points below, which differ only in
    how they resolve the trip — by share token for a link-holder, by uuid
    for a participant — and therefore in which URL the returned control
    posts to next.

    Answers the saved-state control rather than a route row: the route row
    belongs to the routes panel, and swapping one into a trip page would
    put a rename pencil and a trash can for a route on a page about a
    trip.

    Args:
        request: The incoming HTMX POST request.
        user: The authenticated saver. Passed separately from ``request``
            because each caller has already narrowed it past its own
            anonymous check, and that narrowing does not survive the call.
        trip: The trip whose snapshot is being copied.
        save_url: The endpoint the returned control posts to.

    Returns:
        The rendered control, or an error response.

    """
    if already_saved(user, trip):
        # Idempotent, on the same reasoning ``join_trip`` is: a
        # double-tapped Save must not spend a slot of the user's cap on a
        # second copy of one track. The check is a geometry match — see
        # ``already_saved`` for why that is the honest question here.
        return _save_route_fragment(request, saved=True, save_url=save_url)

    try:
        save_trip_route(user, trip)
    except RouteLimitReached:
        logger.info("Trip route save blocked: user=%s hit the cap", user.pk)
        return render(request, "routes/partials/_route_limit.html", {}, status=409)

    return _save_route_fragment(request, saved=True, save_url=save_url)


@require_htmx
@require_POST
@ratelimit(key="user", rate=_TRIP_WRITE_RATE, block=False)
def trip_route_save_shared(request: HttpRequest, token: str) -> HttpResponse:
    """Save the route of a trip reached by its share link.

    Addressed by TOKEN, on the rule Join follows: holding a live link is
    what lets somebody act on a trip they are not on, and the uuid keys
    the participant-scoped endpoints.

    Errors:
        400 — non-HTMX request.
        403 — anonymous request. A saved route needs an account to sit on;
              the page draws a sign-in link for that visitor.
        404 — the token matches no live link, or names the example trip,
              which nobody saves from (SNOW-1604), as with Join.
        409 — the viewer is at ``settings.ROUTES_MAX_PER_USER``.
        429 — rate limit exceeded.

    Args:
        request: The incoming HTMX POST request.
        token: The share token, from the URL.

    Returns:
        The rendered saved-state control, or an error response.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    if getattr(request, "limited", False):
        return HttpResponse(
            "Rate limit exceeded — please wait before trying again.",
            status=429,
        )

    try:
        trip = Trip.objects.shared().filter(is_example=False).get(share_token=token)
    except Trip.DoesNotExist:
        return HttpResponse("Trip not found.", status=404)

    return _save_route(
        request,
        request.user,
        trip,
        reverse("trips:save_route_shared", args=[token]),
    )


@require_htmx
@require_POST
@ratelimit(key="user", rate=_TRIP_WRITE_RATE, block=False)
def trip_route_save(request: HttpRequest, uuid: UUID) -> HttpResponse:
    """Save the route of a trip the requester is on.

    Participation-scoped by the lookup, so an unrelated uuid is a 404 and
    never a 403 — this endpoint cannot be used to learn which trip uuids
    exist.

    Errors:
        400 — non-HTMX request.
        403 — anonymous request.
        404 — the caller is not on a trip with that uuid.
        409 — the viewer is at ``settings.ROUTES_MAX_PER_USER``.
        429 — rate limit exceeded.

    Args:
        request: The incoming HTMX POST request.
        uuid: The Trip's uuid, from the URL.

    Returns:
        The rendered saved-state control, or an error response.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    if getattr(request, "limited", False):
        return HttpResponse(
            "Rate limit exceeded — please wait before trying again.",
            status=429,
        )

    try:
        trip = Trip.objects.for_user(request.user).get(uuid=uuid)
    except Trip.DoesNotExist:
        return HttpResponse("Trip not found.", status=404)

    return _save_route(
        request, request.user, trip, reverse("trips:save_route", args=[uuid])
    )


# ---------------------------------------------------------------------------
# The list (SNOW-823)
# ---------------------------------------------------------------------------


def _created_trip(request: HttpRequest, trips: list[Trip]) -> Trip | None:
    """Return the trip named by ``?created=``, if it is one of these.

    ``trip_create`` redirects here with the new trip's uuid so the page can
    say the write happened and mark the row it happened to (SNOW-834). The
    parameter is a hint from a URL, though, and a URL is something anyone
    can type — so it is resolved against the agenda the view has ALREADY
    built rather than looked up. That costs no query, and it makes it
    impossible for the page to confirm the existence of a trip its reader
    is not on.

    Returning the trip rather than the uuid is what lets the row partial
    ask ``{% if trip == created_trip %}``: two model instances with the
    same primary key compare equal, so neither side has to stringify a
    uuid in a template.

    Args:
        request: The incoming GET request.
        trips: Every trip on this reader's agenda, upcoming and past.

    Returns:
        The trip, or ``None`` when the parameter is absent, unparseable, or
        names a trip this reader is not on.

    """
    raw = request.GET.get(_CREATED_PARAMETER, "")
    try:
        created = UUID(raw)
    except ValueError:
        return None
    return next((trip for trip in trips if trip.uuid == created), None)


def _importing_count(request: HttpRequest) -> int | None:
    """Return the number of Suunto imports named by ``?importing=`` (SNOW-1670).

    Args:
        request: The incoming GET request.

    Returns:
        A whole number from 1 to 50, or None when the parameter is absent,
        not a number, or out of that range.

    """
    try:
        count = int(request.GET.get(_IMPORTING_PARAMETER, ""))
    except ValueError:
        return None
    return count if 1 <= count <= _IMPORTING_MAX else None


def _attach_meeting_addresses(request: HttpRequest, trips: list[Trip]) -> None:
    """Hang each trip's three word address on the instance, for the list.

    **THE STORED ADDRESS ONLY, NEVER A CONVERSION**, and that is the whole
    reason this is not ``fill_what3words``. The cost argument that first
    justified it turned out not to exist — ``convert-to-3wa`` is unmetered
    on a paid plan — but the LATENCY one is untouched and was always the
    stronger of the two: the call carries a five-second timeout, so a list
    page that converted per card would take that timeout once per uncached
    trip while the reader waited. ``Location.three_word_address`` is a
    plain property read.

    A trip whose address is not stored yet shows the sentence placing its
    meeting point against the route, and an "Open in maps" link, exactly as
    the trip's own page does when a conversion fails (SNOW-1214). There is
    never a blank where the meeting point was, and never a coordinate.

    Attributes on the instances rather than a parallel list: the card
    partial reads ``trip.meeting_point_w3w`` beside ``trip.date``, and a
    second structure keyed by uuid would put half a card's data one
    lookup away from the other half.

    Args:
        request: The current request, read for the ``what3words`` flag.
        trips: The trips to annotate, mutated in place.

    """
    # Read ONCE for the whole page, not per trip: a percentage-scoped flag
    # is not obliged to answer the same way twice, and a page that showed
    # some cards an address and others a coordinate would look broken
    # rather than gated. Flag off means no address on any card.
    active = waffle.flag_is_active(request, "what3words")
    for trip in trips:
        words = trip.meeting_point.three_word_address if active else None
        # Hung on the instance for the card partial to read, the idiom
        # ``apps.favourites.views`` uses for a region pin's day rating and
        # for the same reason: the value is per-row, computed once here,
        # and a parallel structure keyed by uuid would put half a card's
        # data one lookup away from the other half.
        trip.meeting_point_w3w = words  # type: ignore[attr-defined]
        trip.meeting_point_w3w_url = what3words_map_url(  # type: ignore[attr-defined]
            words
        )
        # SNOW-1214: the card's fallback is the route sentence and a maps
        # link, never the coordinate pair.
        trip.meeting_point_place = _meeting_place(trip)  # type: ignore[attr-defined]


def _figures_line(trip: Trip) -> str:
    """Return a past row's figures, "9.8km · 1240m ↑ · 4h40m" (SNOW-1652).

    Distance, climb and the day's length, each left out when it is not
    known, rather than dashed. Units closed up to their value, the
    spelling every other surface gives a figure (SNOW-830). The climb is
    ``trip.climb``, the rule the map payload applies (SNOW-1043); the
    length ``Trip.duration`` through ``split_hours_minutes``, as every
    other surface spells it.

    Args:
        trip: The trip.

    Returns:
        The line, or "" when nothing is known.

    """
    parts: list[str] = []
    if trip.distance_m:
        parts.append(gettext("%(km)skm") % {"km": number_format(trip.distance_km, 1)})
    ascent_m = trip.climb.ascent_m
    if ascent_m is not None:
        parts.append(gettext("%(metres)sm ↑") % {"metres": number_format(ascent_m, 0)})
    split = split_hours_minutes(trip.duration)
    if split is not None:
        parts.append(gettext("%(hours)sh%(minutes)sm") % split)
    return " · ".join(parts)


def _dress_rows(
    user: Any,
    trips: list[Trip],
    today: datetime.date,
    *,
    with_offers: bool = True,
) -> None:
    """Hang each row's per-trip facts on the instances (SNOW-1652).

    The trips list's Earlier rows and the Saved tab's rows read them, and
    ``trip_rename`` answers one row with the same, so a re-rendered row is
    the row the list drew:

    * ``is_past`` — dated before today: the day-first row.
    * ``title_is_day`` — a past trip still carrying its automatic
      place-and-date name (``has_generated_name``) leads with its day; a
      typed name, or its route's, leads with the name.
    * ``place`` — the place a past trip is near, for "near <place>", or "".
    * ``figures`` — ``_figures_line``.
    * ``add_to`` — the plans its "…" menu offers to add it to
      (``add_to_offers``); empty unless ``with_offers``.

    ``from_suunto`` is not hung here: it is the queryset's annotation
    (``with_from_suunto``). The places cost two queries for the whole
    list (``PlaceNames``), and the offers at most four, so the page's
    query count does not grow with its rows.

    Args:
        user: The reader.
        trips: The rows, mutated in place.
        today: The split between Coming up and Earlier.
        with_offers: Work out the Add to items; the trips page has no menu.

    """
    past = [trip for trip in trips if trip.date < today]
    places = PlaceNames(past)
    offers = add_to_offers(user, trips) if with_offers else {}
    for trip in trips:
        # Hung on the instance, as the list's other per-row facts are
        # (``_attach_meeting_addresses``).
        trip.is_past = trip.date < today  # type: ignore[attr-defined]
        trip.add_to = offers.get(trip.pk, [])  # type: ignore[attr-defined]
    for trip in past:
        trip.place = places.place_of(trip)  # type: ignore[attr-defined]
        trip.title_is_day = places.has_generated_name(trip)  # type: ignore[attr-defined]
        trip.figures = _figures_line(trip)  # type: ignore[attr-defined]


@require_GET
def trip_list(request: HttpRequest) -> HttpResponse:
    """Render the reader's own trips, split upcoming and past.

    **Scoped by PARTICIPATION**, through ``Trip.objects.for_user`` — a trip
    they joined belongs on their agenda exactly as much as one they
    organised. Organising is a LABEL on the row rather than a section of
    its own: splitting by authorship would file two trips on the same
    morning under different headings, and the reader's question is "what
    am I doing", not "what did I write".

    **Split against the trip's own date, and a trip dated TODAY counts as
    upcoming** — the day it exists for has not finished, and a group still
    meeting this afternoon must not find their trip filed under "past" over
    breakfast. Upcoming reads soonest-first (an agenda reads forwards) and
    past most-recent-first (a history reads backwards).

    Unpaginated and unindexed, both deliberately. A person organises a
    handful of trips a season and the cap is 25 organised each; a page that
    long needs neither.

    Anonymous visitors are redirected to sign-in rather than answered 403,
    matching this module's other pages — see ``trip_new`` for why
    ``@login_required`` is not used.

    Args:
        request: The incoming GET request.

    Returns:
        The rendered list page, or a redirect to sign-in.

    """
    if not request.user.is_authenticated:
        return redirect("accounts:sign_in")

    # ``timezone.localdate()`` and not ``date.today()``: the split is
    # against the site's own current day, which is what a reader means by
    # "today" — and the only clock either half of the split may use, or a
    # trip could fall into both or neither.
    today = timezone.localdate()
    # ``select_related`` on the meeting point: every upcoming card prints
    # its three word address, so the FK would otherwise be one query per
    # card and the page's query count would grow with the reader's own
    # agenda. (SNOW-848 removed the ``participant_count`` annotation this
    # replaced — no card states a count any more.)
    trips = with_from_suunto(
        Trip.objects.for_user(request.user).select_related("meeting_point")
    )
    upcoming = list(trips.upcoming(today))
    past = list(trips.past(today))
    _attach_meeting_addresses(request, upcoming)
    # SNOW-1652: the Earlier rows lead with the day, its figures and place.
    _dress_rows(request.user, past, today, with_offers=False)

    return render(
        request,
        "trips/trip_list.html",
        {
            "upcoming_trips": upcoming,
            "past_trips": past,
            "created_trip": _created_trip(request, upcoming + past),
            "importing": _importing_count(request),
            **_share_url_templates(),
        },
    )


# ---------------------------------------------------------------------------
# The Saved tab's Trips list (SNOW-1479)
# ---------------------------------------------------------------------------


@require_htmx
@require_GET
def trip_panel_list(request: HttpRequest) -> HttpResponse:
    """Render the reader's trips for the installed phone app's Saved tab.

    Loaded over HTMX by ``static/js/trips_panel.js`` into the Trips sheet's
    rows. Scoped by participation, as ``trip_list`` is, in two sections
    since SNOW-1568, as ``trip_list`` has: Coming up, soonest first (a trip
    dated today counts), then Earlier, most recent first. A trip is a day,
    so a plan and a recorded trip sit in the same list.

    Each row is ``includes/_ugc_panel_row.html``, its actions in
    ``trips/partials/_trip_row_menu_items.html``. Every row leads with Add
    observation, for anyone on the trip; the organiser's "…" menu follows
    it with Add trip notes (Edit trip notes on a tour) and Upload GPX on
    any day (Hugo, 2026-11-26), then a tour's Plan a trip, Share, a tour's
    Edit route, Rename and Delete. A participant's plan has Add
    observation alone, a bare icon; a participant's tour has Add
    observation and Plan a trip, a "…" menu (interaction principle 5). A
    recorded trip's organiser also has Save to my routes, or "Route saved"
    once it is (SNOW-1568).

    Errors:
        400 — non-HTMX request.
        403 — anonymous request.

    Args:
        request: The incoming HTMX GET request.

    Returns:
        Rendered ``trips/partials/_trip_panel_rows.html``.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    today = timezone.localdate()
    fields = (
        "uuid",
        "name",
        "route_name",
        "date",
        "start_time",
        "created_by_id",
        # SNOW-1569: whether it happened, which decides the row's menu.
        "has_happened",
        # SNOW-1568: a recorded line, which offers Save to my routes.
        "started_at",
        *_PANEL_ROW_FIELDS,
    )
    trips = with_from_suunto(
        _with_saved_route(Trip.objects.for_user(request.user).only(*fields))
    )
    upcoming = list(trips.upcoming(today))
    earlier = list(trips.past(today))
    for trip in upcoming + earlier:
        # Hung on the instance for the row, as the list's other per-row
        # facts are (``_attach_meeting_addresses``): it decides the menu.
        trip.viewer_organises = trip.created_by_id == request.user.pk  # type: ignore[attr-defined]
    _dress_rows(request.user, upcoming + earlier, today)
    return render(
        request,
        "trips/partials/_trip_panel_rows.html",
        {"upcoming": upcoming, "earlier": earlier},
    )


# SNOW-1652: what ``_dress_rows`` reads, beyond the row's own fields: the
# figures (distance, ``climb`` and its render, the duration), the place
# (bounds, regions) and Add to's refusal (notes, share link).
_PANEL_ROW_FIELDS = (
    "points",
    "slope_samples",
    "track_render",
    "distance_m",
    "ascent_m",
    "descent_m",
    "duration",
    "bounds",
    "crossed_regions",
    "notes",
    "share_token",
)


def _with_saved_route(trips: TripQuerySet) -> TripQuerySet:
    """Annotate each trip with ``has_saved_route`` (SNOW-1568).

    Whether its recorded line is already one of its organiser's routes,
    which turns the menu's Save to my routes into "Route saved". An
    ``Exists``, so the list stays one query.

    Args:
        trips: A Trip queryset.

    Returns:
        The queryset, annotated.

    """
    return trips.annotate(
        has_saved_route=Exists(Route.objects.filter(skied_on_trip=OuterRef("pk")))
    )


@require_htmx
@require_POST
@ratelimit(key="user", rate=_TRIP_WRITE_RATE, block=False)
def trip_rename(request: HttpRequest, uuid: UUID) -> HttpResponse:
    """Rename one of the organiser's own trips from its Trips row.

    The pencil in the row's menu opens the inline editor
    (static/js/inline_rename.js) and ``static/js/row_rename_commit.js`` posts
    the name here, as the routes and favourites rows do. Answers the row,
    re-rendered; the panel re-reads its list anyway.

    Errors:
        400 — non-HTMX request.
        403 — anonymous request.
        404 — the uuid is not a trip this user organised.
        429 — rate limit exceeded.

    Args:
        request: The incoming HTMX POST request, carrying ``name``.
        uuid: The Trip's uuid, from the URL.

    Returns:
        Rendered ``trips/partials/_trip_panel_row.html``, or an error.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    if getattr(request, "limited", False):
        return HttpResponse(
            "Rate limit exceeded — please wait before renaming.", status=429
        )

    try:
        trip = rename_trip(request.user, uuid, request.POST.get("name", ""))
    except Trip.DoesNotExist:
        return HttpResponse("Trip not found.", status=404)

    trip.viewer_organises = True  # type: ignore[attr-defined]
    # SNOW-1568: the menu's Save to my routes reads it.
    trip.has_saved_route = Route.objects.filter(skied_on_trip=trip).exists()  # type: ignore[attr-defined]
    # SNOW-1652: the same facts the list hangs on the row, so the answer
    # is the row the list drew: the watch mark, title, figures, place and
    # Add to items.
    trip.from_suunto = trip.suunto_imports.exists()  # type: ignore[attr-defined]
    _dress_rows(request.user, [trip], timezone.localdate())
    return render(request, "trips/partials/_trip_panel_row.html", {"trip": trip})


# ---------------------------------------------------------------------------
# A tour's route panel (SNOW-1562)
# ---------------------------------------------------------------------------
#
# The route panel's four reads and writes for a tour, mirroring the route
# ones in apps.routes.views (``route_terrain``, ``route_gpx``,
# ``route_edit``, ``route_restore``) in method, shape and answer, so
# static/js/route_rail.js and route_edit.js switch to them by URL alone.
# PARTICIPANT-scoped reads, ORGANISER-scoped writes: a participant asking
# to edit is answered 403, a stranger 404, so nobody off the roster learns
# the tour exists.


def _participant_tour(request: HttpRequest, uuid: UUID) -> Trip | None:
    """Return the tour ``uuid`` when the requesting user is on it, else None.

    Args:
        request: The request, its user signed in.
        uuid: The tour's uuid.

    Returns:
        The tour, or None.

    """
    return (
        Trip.objects.for_user(request.user)  # type: ignore[arg-type]
        .happened()
        .filter(uuid=uuid)
        .first()
    )


@require_GET
def trip_terrain(request: HttpRequest, uuid: UUID) -> JsonResponse:
    """Return a tour's terrain rows, for its route panel's terrain data.

    ``routes:terrain``'s twin: the stored render's ``rows``, one per
    segment, with no coordinate. Any participant.

    Errors:
        403 — anonymous request.
        404 — not a tour this user is on.

    Args:
        request: The incoming GET request.
        uuid: The tour's uuid.

    Returns:
        ``{"rows": [...]}``.

    """
    if not request.user.is_authenticated:
        return JsonResponse({"error": "authentication_required"}, status=403)
    tour = _participant_tour(request, uuid)
    if tour is None:
        return JsonResponse({"error": "not_found"}, status=404)
    response = JsonResponse({"rows": current_render(tour).get("rows", [])})
    response["Cache-Control"] = "private, no-store"
    return response


@require_GET
def trip_gpx(request: HttpRequest, uuid: UUID) -> HttpResponse:
    """Download a tour as a ``.gpx``, its points carrying their times.

    ``routes:gpx``'s twin, through the same ``build_gpx``. Any participant.

    Errors:
        403 — anonymous request.
        404 — not a tour this user is on.

    Args:
        request: The incoming GET request.
        uuid: The tour's uuid.

    Returns:
        A GPX attachment.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)
    tour = _participant_tour(request, uuid)
    if tour is None:
        raise Http404("Not found.")
    response = HttpResponse(
        build_gpx(tour).encode("utf-8"), content_type="application/gpx+xml"
    )
    response["Content-Disposition"] = f'attachment; filename="{gpx_filename(tour)}"'
    response["Cache-Control"] = "private, no-store"
    logger.info("Tour downloaded as GPX: uuid=%s user=%s", tour.uuid, request.user.pk)
    return response


def _tour_edited_response(request: HttpRequest, result: EditResult) -> JsonResponse:
    """Answer a tour's edit or Restore: its route Feature, re-read.

    ``apps.routes.views._edited_response``'s twin: the Feature the map
    draws for the tour as it now is, with ``previous_kept`` for Undo.

    Args:
        request: The request, for the viewer's URLs.
        result: The service's ``EditResult``.

    Returns:
        The JsonResponse.

    """
    tour = Trip.objects.select_related("meeting_point").get(pk=result.route.pk)
    collection = _trip_route_collection(
        tour, reverse("trips:detail", args=[tour.uuid]), request.user
    )
    feature = collection["features"][0]
    return JsonResponse({**feature, "previous_kept": result.previous_kept})


def _tour_write_refusal(request: HttpRequest, uuid: UUID) -> JsonResponse:
    """Answer a write to a tour the user does not organise: 403 or 404.

    Args:
        request: The request.
        uuid: The tour's uuid.

    Returns:
        403 for a participant, 404 for anyone off the roster.

    """
    if _participant_tour(request, uuid) is not None:
        return JsonResponse({"error": "organiser_only"}, status=403)
    return JsonResponse({"error": "not_found"}, status=404)


@require_POST
@ratelimit(key="user", rate=_TOUR_EDIT_RATE, block=False)
def trip_edit_route(request: HttpRequest, uuid: UUID) -> JsonResponse:
    """Remove the start or the end of one of the organiser's tours.

    ``routes:edit``'s twin, body and answer alike: ``{"side", "cut_m"}`` or
    ``{"kept"}`` in, the tour's route Feature with ``previous_kept`` out.
    Not ``@require_htmx``: the caller is the edit panel's ``fetch``.

    Errors:
        400 — the body is not JSON, or not an edit this tour can take.
        403 — anonymous, or a participant who is not the organiser.
        404 — not a tour this user is on.
        429 — rate limit exceeded.

    Args:
        request: The incoming POST request.
        uuid: The tour's uuid.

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
        return JsonResponse({"error": _TOUR_EDIT_REJECTED_MESSAGE}, status=400)
    try:
        result = edit_tour(
            request.user,
            uuid,
            side=body.get("side"),
            cut_m=body.get("cut_m"),
            kept=body.get("kept"),
        )
    except Trip.DoesNotExist:
        return _tour_write_refusal(request, uuid)
    except RouteEditError as exc:
        logger.info("Tour edit rejected: user=%s %s", request.user.pk, exc)
        return JsonResponse({"error": _TOUR_EDIT_REJECTED_MESSAGE}, status=400)
    return _tour_edited_response(request, result)


@require_POST
@ratelimit(key="user", rate=_TOUR_EDIT_RATE, block=False)
def trip_restore_route(request: HttpRequest, uuid: UUID) -> JsonResponse:
    """Put one of the organiser's edited tours back as it was first stored.

    ``routes:restore``'s twin.

    Errors:
        400 — the tour has not been edited.
        403 — anonymous, or a participant who is not the organiser.
        404 — not a tour this user is on.
        429 — rate limit exceeded.

    Args:
        request: The incoming POST request.
        uuid: The tour's uuid.

    Returns:
        A JsonResponse.

    """
    if not request.user.is_authenticated:
        return JsonResponse({"error": "authentication_required"}, status=403)
    if getattr(request, "limited", False):
        return JsonResponse({"error": "rate_limit_exceeded"}, status=429)
    try:
        result = restore_tour(request.user, uuid)
    except Trip.DoesNotExist:
        return _tour_write_refusal(request, uuid)
    except RouteEditError as exc:
        logger.info("Tour restore rejected: user=%s %s", request.user.pk, exc)
        return JsonResponse({"error": _TOUR_EDIT_REJECTED_MESSAGE}, status=400)
    return _tour_edited_response(request, result)


# ---------------------------------------------------------------------------
# Trip notes and Upload GPX (SNOW-1563)
# ---------------------------------------------------------------------------
#
# On any day, plan or tour, the organiser may write how the day went (the
# Trip notes sheet, trips/partials/_trip_notes_sheet.html) and put the
# track they skied on it (Upload GPX). Save saves the notes like any other
# field; notes, an observation or a timed GPX make a plan a trip, and taking
# them all away makes it a plan again (SNOW-1569, recompute_has_happened).
# Both are the organiser's: a participant is answered 403 and anyone off
# the roster 404. There is no date gate (Hugo, 2026-11-26).


def trip_observation_rows(trip: Trip) -> list[dict[str, Any]]:
    """Return the observations filed for a trip, as its lists show them.

    One row per observation, oldest first: its label, "Wind slab ·
    3,050 m" (the type, and the elevation once it is known), and where it
    is, so a row can focus the map on it. The Trip notes sheet renders
    them through ``trips/partials/_trip_observations.html`` and a tour's
    route Feature carries them for its panel, so the two cannot disagree.

    Args:
        trip: The trip.

    Returns:
        ``[{"label", "latitude", "longitude"}, ...]``.

    """
    rows = []
    observations = trip.observations.select_related("location").order_by(
        "observed_at", "id"
    )
    for observation in observations:
        label = observation.get_observation_type_display()
        location = observation.location
        if location.elevation_m is not None:
            label = gettext("%(type)s · %(elevation)s m") % {
                "type": label,
                "elevation": number_format(
                    round(location.elevation_m), force_grouping=True
                ),
            }
        rows.append(
            {
                "label": label,
                "latitude": location.latitude,
                "longitude": location.longitude,
            }
        )
    return rows


def _notes_urls(trip: Trip, viewer: Any) -> dict[str, str]:
    """Return the Trip notes endpoints the viewer may call on a trip.

    The organiser's, on any trip of theirs, plan or tour, on any day
    (Hugo, 2026-11-26): none for anyone else.

    Args:
        trip: The trip.
        viewer: The requesting user, or None.

    Returns:
        ``{"notes", "upload"}``, or ``{}``.

    """
    if viewer is None or trip.created_by_id != viewer.pk:
        return {}
    return {
        "notes": reverse("trips:notes", args=[trip.uuid]),
        "upload": reverse("trips:upload", args=[trip.uuid]),
    }


def _organised_trip_or_refusal(request: HttpRequest, uuid: UUID) -> Trip | HttpResponse:
    """Return the organiser's trip, plan or tour, or the refusal.

    Args:
        request: The request.
        uuid: The trip's uuid.

    Returns:
        The trip, or the refusal: 403 anonymous or for a participant, 404
        off the roster.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)
    try:
        return organised_trip(request.user, uuid)
    except Trip.DoesNotExist:
        on_it = Trip.objects.for_user(request.user).filter(uuid=uuid).exists()
        if on_it:
            return HttpResponse("Only the organiser can do that.", status=403)
        return HttpResponse("Trip not found.", status=404)


@require_htmx
@require_http_methods(["GET", "POST"])
@ratelimit(key="user", rate=_TRIP_WRITE_RATE, method="POST", block=False)
def trip_notes(request: HttpRequest, uuid: UUID) -> HttpResponse:
    """Render the Trip notes sheet, or save it.

    GET answers the sheet's body (``trips/partials/_trip_notes_sheet.html``):
    the Notes box, the observations filed for the trip with + Add
    observation, Upload GPX, and Cancel and Save. POST is Save: it saves
    the notes like any other field, and the trip counts as happened while
    it holds notes, an observation or a timed GPX (``save_trip_notes``,
    SNOW-1569). It answers an empty 200 with
    ``HX-Trigger: trip-notes-saved``, so static/js/trips_panel.js closes
    the sheet and the map reads the trip again.

    PAGE MODE (SNOW-1570). The trip's page posts with ``?page=1``: GET
    answers the in-page notes form
    (``trips/partials/_trip_notes_page_form.html``) and POST answers
    ``HX-Redirect`` back to the page.

    Errors:
        400 — non-HTMX request, or notes over ``NOTES_MAX_LENGTH``.
        403 — anonymous, or a participant.
        404 — not a trip this user is on.
        429 — rate limit exceeded.

    Args:
        request: The incoming HTMX request; a POST carries ``notes``.
        uuid: The trip's uuid.

    Returns:
        The sheet's body, an empty 200, or an error.

    """
    trip = _organised_trip_or_refusal(request, uuid)
    if isinstance(trip, HttpResponse):
        return trip
    on_page = bool(request.GET.get(_PAGE_PARAMETER))
    if request.method == "GET" and on_page:
        return render(
            request,
            "trips/partials/_trip_notes_page_form.html",
            {"trip": trip, "notes_max_length": NOTES_MAX_LENGTH},
        )
    if request.method == "GET":
        return render(
            request,
            "trips/partials/_trip_notes_sheet.html",
            {
                "trip": trip,
                "observations": trip_observation_rows(trip),
                "notes_max_length": NOTES_MAX_LENGTH,
            },
        )
    if getattr(request, "limited", False):
        return HttpResponse(
            "Rate limit exceeded — please wait before saving again.", status=429
        )
    notes = request.POST.get("notes", "")
    if len(notes) > NOTES_MAX_LENGTH:
        return HttpResponse(
            f"Trip notes are limited to {NOTES_MAX_LENGTH} characters.", status=400
        )
    save_trip_notes(request.user, uuid, notes)  # type: ignore[arg-type]
    response = HttpResponse("")
    if on_page:
        # The page draws its notes, its layout and its menu from the trip
        # as it now is, so it is read again rather than patched.
        response["HX-Redirect"] = reverse("trips:detail", args=[uuid])
        return response
    response["HX-Trigger"] = json.dumps({"trip-notes-saved": {"trip": str(uuid)}})
    return response


@require_htmx
@require_POST
@ratelimit(key="user", rate="10/m", block=False)
def trip_upload(request: HttpRequest, uuid: UUID) -> HttpResponse:
    """Replace a trip's line with an uploaded GPX: Upload GPX.

    The Trip notes sheet's Upload GPX and the Trips row's menu item post
    the file here (``trips/partials/_trip_upload_form.html``). The checks
    are ``routes:create``'s, in its order: a file, then
    ``ROUTE_UPLOAD_MAX_BYTES``, then ``parse_gpx``. The file becomes the
    trip's line (``replace_trip_line``), with its times when it has them;
    a timed file makes a plan a trip, and an untimed one clears the times,
    so the trip is a plan again unless notes or an observation hold it
    (SNOW-1569). Answers the sheet's GPX row, re-rendered,
    with ``HX-Trigger: trip-line-changed``, so the map draws the new line.
    With ``?page=1``, from the trip's page (SNOW-1570), it answers
    ``HX-Redirect`` to that page instead.

    Errors:
        400 — non-HTMX request, no file, or a file that is not GPX.
        403 — anonymous, or a participant.
        404 — not a trip this user is on.
        413 — the file exceeds ``settings.ROUTE_UPLOAD_MAX_BYTES``.
        429 — rate limit exceeded.

    Args:
        request: The incoming multipart HTMX POST, the file in ``file``.
        uuid: The trip's uuid.

    Returns:
        Rendered ``trips/partials/_trip_upload_form.html``, an empty 200
        carrying ``HX-Redirect`` in page mode, or an error.

    """
    trip = _organised_trip_or_refusal(request, uuid)
    if isinstance(trip, HttpResponse):
        return trip
    if getattr(request, "limited", False):
        return HttpResponse(
            "Rate limit exceeded — please wait before uploading again.", status=429
        )
    upload = request.FILES.get("file")
    if upload is None:
        return HttpResponse("A .gpx file is required.", status=400)
    if upload.size is not None and upload.size > settings.ROUTE_UPLOAD_MAX_BYTES:
        return HttpResponse(
            f"That file is too large — the limit is "
            f"{settings.ROUTE_UPLOAD_MAX_BYTES} bytes.",
            status=413,
        )
    try:
        parsed = parse_gpx(upload.read())
    except GPXParseError as exc:
        # Logged, never returned: the parser's message carries internals
        # (see apps.routes.views.route_create).
        logger.info("Trip upload rejected: user=%s %s", request.user.pk, exc)
        return HttpResponse(_GPX_REJECTED_MESSAGE, status=400)
    trip = replace_trip_line(trip, parsed)
    if request.GET.get(_PAGE_PARAMETER):
        # The trip's page: the new line may make the plan a trip, which
        # changes the whole page, so it is read again.
        response = HttpResponse("")
        response["HX-Redirect"] = reverse("trips:detail", args=[uuid])
        return response
    response = render(
        request,
        "trips/partials/_trip_upload_form.html",
        {"trip": trip, "uploaded_name": upload.name or ""},
    )
    response["HX-Trigger"] = json.dumps({"trip-line-changed": {"trip": str(uuid)}})
    return response


# ---------------------------------------------------------------------------
# Save to my routes and Add to (SNOW-1568)
# ---------------------------------------------------------------------------


@require_htmx
@require_POST
@ratelimit(key="user", rate=_TRIP_WRITE_RATE, block=False)
def trip_save_recorded_route(request: HttpRequest, uuid: UUID) -> HttpResponse:
    """Save a recorded trip's line as one of the organiser's routes.

    Save to my routes, on the upload's result card and in the trip's "…"
    menu (``save_recorded_route``). No date or state gate: any trip with a
    recording, on any day. Answers ``_trip_save_to_routes.html`` in its
    saved state, as a menu item when ``menu`` is posted; with ``page``
    posted too (the trip page's "…" menu, SNOW-1570), it also fills the
    page's status line.

    Errors:
        400 — non-HTMX request, or a trip with no recording.
        403 — anonymous, or a participant.
        404 — not a trip this user is on.
        409 — the organiser is at ``settings.ROUTES_MAX_PER_USER``.
        429 — rate limit exceeded.

    Args:
        request: The incoming HTMX POST request.
        uuid: The trip's uuid.

    Returns:
        The saved-state control, or an error response.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)
    trip = _organised_trip_or_refusal(request, uuid)
    if isinstance(trip, HttpResponse):
        return trip
    if getattr(request, "limited", False):
        return HttpResponse(
            "Rate limit exceeded — please wait before trying again.", status=429
        )
    try:
        save_recorded_route(request.user, trip)
    except ValueError:
        return HttpResponse("This trip has no recorded line.", status=400)
    except RouteLimitReached:
        logger.info("Recorded route save blocked: user=%s hit the cap", request.user.pk)
        return render(request, "routes/partials/_route_limit.html", {}, status=409)
    return render(
        request,
        "trips/partials/_trip_save_to_routes.html",
        {
            "trip": trip,
            "route_saved": True,
            "menu": bool(request.POST.get("menu")),
            # SNOW-1570: from the trip page's "…" menu, which closes on
            # the press, so the result is also said in the page's status
            # line under the action row.
            "announce": bool(request.POST.get("page")),
        },
    )


@require_htmx
@require_POST
@ratelimit(key="user", rate=_TRIP_WRITE_RATE, block=False)
def trip_attach_recording(request: HttpRequest, uuid: UUID) -> HttpResponse:
    """Add an upload's recording to one of the organiser's same-day trips.

    Add to, on the upload's result card (``source`` posted: the trip the
    upload made, which goes) or on the trips-limit card (``pending=1``: the
    upload waiting in the session). The target, addressed by ``uuid``, must
    have no recorded line (``recording_target_filter``). Answers
    ``_tour_uploaded.html`` for the target, so the card offers its Open
    trip and Save to my routes next.

    SNOW-1652: the "…" menu's "Add to <plan>"
    (trips/partials/_trip_add_to_menu_item.html) posts ``source`` and
    ``menu=1``, from a recorded trip's row or page. Its answer is an empty
    200 carrying ``HX-Redirect`` to the plan's page, where the one trip
    now stands.

    Errors:
        400 — non-HTMX request, or neither ``source`` nor ``pending``.
        403 — anonymous, or a participant.
        404 — the target or the source is not a trip this user organises,
              or the session holds no upload with times.
        409 — the target is on another day or already has a recorded line.
        429 — rate limit exceeded.

    Args:
        request: The incoming HTMX POST request.
        uuid: The target trip's uuid.

    Returns:
        The target's result card, or an error response.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)
    target = _organised_trip_or_refusal(request, uuid)
    if isinstance(target, HttpResponse):
        return target
    if getattr(request, "limited", False):
        return HttpResponse(
            "Rate limit exceeded — please wait before trying again.", status=429
        )
    source_uuid = request.POST.get("source", "")
    pending = request.POST.get("pending") == "1"
    if not source_uuid and not pending:
        return HttpResponse("Name the recording to add.", status=400)
    try:
        if pending:
            trip = attach_pending_recording(request.user, request.session, target)
        else:
            source = organised_trip(request.user, UUID(source_uuid))
            trip = attach_recording(request.user, source, target)
    except ValueError, Trip.DoesNotExist, NoPendingUpload:
        return HttpResponse("Trip not found.", status=404)
    except RecordingTargetRefused:
        return HttpResponse(
            "That trip can't take this recording: it is on another day "
            "or already has a recorded line.",
            status=409,
        )
    return _attached_response(request, trip)


def _attached_response(request: HttpRequest, trip: Trip) -> HttpResponse:
    """Answer an Add to that has joined a recording to ``trip``.

    Args:
        request: The Add to POST; ``menu=1`` when a "…" menu sent it
            (SNOW-1652).
        trip: The target, now holding the recording.

    Returns:
        From a menu, an empty 200 carrying ``HX-Redirect`` to the trip's
        page; otherwise the target's result card.

    """
    if request.POST.get("menu") == "1":
        response = HttpResponse(status=200)
        response["HX-Redirect"] = reverse("trips:detail", args=[trip.uuid])
        return response
    return render(
        request,
        "trips/partials/_tour_uploaded.html",
        {**recorded_trip_offers(trip), "attached": True},
    )
