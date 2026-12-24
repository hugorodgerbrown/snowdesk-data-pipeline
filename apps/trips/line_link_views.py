"""
apps/trips/line_link_views.py — a line's one permanent link (SNOW-1733).

Mounted at ``/l/`` by ``config/urls.py`` (``apps.trips.line_link_urls``),
for trips and routes alike: the token namespace is one
(``apps.trips.services.line_links``).

* ``line_link`` (GET/HEAD) — the link itself. Sends a route's owner to
  their own ``/map/?route=``, a trip's organiser to ``/map/?trip=``, and
  everyone else, participants and signed-out readers included, to
  ``/map/?line=<token>``: the line alone, drawn and selected. Never a 3D
  grant: the link always opens the normal map, and unfurls as the map.
* ``line_geojson`` and ``line_terrain`` (GET) — what that map reads: the
  allow-listed FeatureCollection (``public_payload``) and the terrain rows.
* ``line_save`` (HTMX POST, under ``partials/``) — Save a copy: an
  untimed route on the reader's account.
* ``trip_line_share`` / ``trip_line_stop`` and ``route_line_share`` /
  ``route_line_stop`` (POST, JSON) — Share line and Stop sharing. A trip's
  for anyone on it; a route's for its owner. SNOW-1743: Share line on a
  line with a recorded time answers 409 ``recording_not_shared``; Stop
  sharing still turns a live link off.

THE TOKEN ENDPOINTS answer 404 for a token no line holds (unknown, or the
line deleted) and 410 for one whose link was turned off: the holder of a
real link is told it stopped, as the old track link told them. Each is
rate-limited per (token, IP) at the trip share page's budget, and every
answer is ``no-store``, so Stop sharing takes effect at once.
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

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
from django.utils.http import urlencode
from django.views.decorators.http import (
    require_GET,
    require_http_methods,
    require_POST,
)
from django_ratelimit.decorators import ratelimit

from apps.core.decorators import require_htmx
from apps.core.http import client_ip
from apps.routes.models import Route
from apps.routes.services.routes import RouteLimitReached
from apps.trips.models import Trip
from apps.trips.services.line_links import (
    Line,
    LineLinkCollision,
    RecordingNotShared,
    line_url,
    public_payload,
    resolve,
    save_copy,
    share_route_line,
    share_trip_line,
    stop_route_line,
    stop_trip_line,
    terrain_rows,
)

logger = logging.getLogger(__name__)

# The token endpoints' budget, keyed on (token, IP): the trip share page's
# (``apps.trips.views._SHARE_PAGE_RATE``). django-ratelimit's default group
# is the view, so the link, its geojson and its terrain each have one.
_LINK_FOLLOW_RATE = "30/h"

# Share line, Stop sharing and Save a copy: per user, as every share write.
_LINE_WRITE_RATE = "20/m"

# The 410 body: the link was turned off. Plain, as a route share's is.
_LINE_GONE_BODY = (
    "<html><body><h1>410 Gone</h1><p>This line is no longer shared.</p></body></html>"
)


def _token_rate_limit_key(group: str, request: HttpRequest) -> str:
    """Return the rate-limit bucket for a line link: (token, IP).

    Args:
        group: The django-ratelimit group name (unused).
        request: The current HTTP request.

    Returns:
        An opaque bucket key.

    """
    match = request.resolver_match
    token = match.kwargs.get("token", "") if match is not None else ""
    return f"{token}|{client_ip(request)}"


def _no_store(response: HttpResponse) -> HttpResponse:
    """Mark a line link's answer as never to be held by a cache.

    Args:
        response: The response.

    Returns:
        The same response.

    """
    response["Cache-Control"] = "no-store"
    return response


def _live_line_or_answer(token: str) -> Line | JsonResponse:
    """Return the live line behind a token, or the JSON answer for a dead one.

    Args:
        token: The token from the URL.

    Returns:
        The line, or a 404 (no such line) or 410 (turned off) JsonResponse.

    """
    line = resolve(token)
    if line is None:
        return JsonResponse({"error": "not_found"}, status=404)
    if not line.line_is_live:
        return JsonResponse({"error": "gone"}, status=410)
    return line


def _map_url(parameter: str, value: str) -> str:
    """Return ``/map/?<parameter>=<value>``.

    Args:
        parameter: ``"trip"``, ``"route"`` or ``"line"``.
        value: The uuid or token.

    Returns:
        A root-relative URL.

    """
    return f"{reverse('public:map')}?{urlencode({parameter: value})}"


def _destination(line: Line, request: HttpRequest) -> str:
    """Return where a live link sends this reader.

    Only the line's owner opens it as their own: a route's owner by
    ``?route=``, a trip's organiser by ``?trip=``. Everyone else, a
    participant included, gets the line alone (``?line=``), as anyone
    holding the link would.

    Args:
        line: The live line.
        request: The current request.

    Returns:
        A root-relative map URL.

    """
    user = request.user
    signed_in = user.is_authenticated
    if isinstance(line, Route) and signed_in and line.user_id == user.pk:
        return _map_url("route", str(line.uuid))
    if isinstance(line, Trip) and signed_in and line.created_by_id == user.pk:
        return _map_url("trip", str(line.uuid))
    return _map_url("line", line.line_token or "")


@require_http_methods(["GET", "HEAD"])
@ratelimit(key=_token_rate_limit_key, rate=_LINK_FOLLOW_RATE, block=False)
def line_link(request: HttpRequest, token: str) -> HttpResponse:
    """Follow a line's link: redirect to the map, the line drawn and selected.

    Errors:
        404 — no line holds the token.
        410 — the line's link was turned off (Stop sharing).
        429 — rate limit exceeded (30/hour per token+IP).

    Args:
        request: The incoming GET or HEAD.
        token: The line's token.

    Returns:
        A 302 to the map, or an error.

    """
    if getattr(request, "limited", False):
        return _no_store(HttpResponse("Too many requests.", status=429))
    line = resolve(token)
    if line is None:
        raise Http404("No such line.")
    if not line.line_is_live:
        return _no_store(HttpResponseGone(_LINE_GONE_BODY, content_type="text/html"))
    return _no_store(HttpResponseRedirect(_destination(line, request)))


@require_GET
@ratelimit(key=_token_rate_limit_key, rate=_LINK_FOLLOW_RATE, block=False)
def line_geojson(request: HttpRequest, token: str) -> JsonResponse:
    """Serve a linked line to the map: the allow-listed FeatureCollection.

    Errors:
        404 — no line holds the token.
        410 — the line's link was turned off.
        429 — rate limit exceeded.

    Args:
        request: The incoming GET.
        token: The line's token.

    Returns:
        The FeatureCollection, or an error.

    """
    if getattr(request, "limited", False):
        return JsonResponse({"error": "rate_limit_exceeded"}, status=429)
    line = _live_line_or_answer(token)
    if isinstance(line, JsonResponse):
        return line
    response = JsonResponse(public_payload(line))
    _no_store(response)
    return response


@require_GET
@ratelimit(key=_token_rate_limit_key, rate=_LINK_FOLLOW_RATE, block=False)
def line_terrain(request: HttpRequest, token: str) -> JsonResponse:
    """Return a linked line's terrain rows, for its sheet's terrain data.

    Errors:
        404 — no line holds the token.
        410 — the line's link was turned off.
        429 — rate limit exceeded.

    Args:
        request: The incoming GET.
        token: The line's token.

    Returns:
        ``{"rows": [...]}``, or an error.

    """
    if getattr(request, "limited", False):
        return JsonResponse({"error": "rate_limit_exceeded"}, status=429)
    line = _live_line_or_answer(token)
    if isinstance(line, JsonResponse):
        return line
    response = JsonResponse({"rows": terrain_rows(line)})
    _no_store(response)
    return response


@require_htmx
@require_POST
@ratelimit(key="user", rate=_LINE_WRITE_RATE, block=False)
def line_save(request: HttpRequest, token: str) -> HttpResponse:
    """Save a copy of a linked line onto the reader's account.

    An untimed route under ``ROUTES_MAX_PER_USER``, answered as a claimed
    route share is: the new row, ``routes/partials/_route.html``.

    Errors:
        400 — non-HTMX request.
        403 — anonymous request.
        404 — no line holds the token.
        409 — the reader is at ``ROUTES_MAX_PER_USER``.
        410 — the line's link was turned off.
        429 — rate limit exceeded.

    Args:
        request: The incoming HTMX POST.
        token: The line's token.

    Returns:
        The new route's row, or an error.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)
    if getattr(request, "limited", False):
        return HttpResponse("Rate limit exceeded.", status=429)
    line = resolve(token)
    if line is None:
        return HttpResponse("Line not found.", status=404)
    if not line.line_is_live:
        return HttpResponse("This line is no longer shared.", status=410)
    try:
        route = save_copy(request.user, line)
    except RouteLimitReached:
        logger.info("Line copy blocked: user=%s hit the cap", request.user.pk)
        return render(request, "routes/partials/_route_limit.html", {}, status=409)
    # Imported here: apps.routes.views imports apps.trips, and the row's
    # menu flags are its to decide.
    from apps.routes.views import _route_row_menu_context  # noqa: PLC0415

    return render(
        request,
        "routes/partials/_route.html",
        {"route": route, "sharing_enabled": True, **_route_row_menu_context(request)},
    )


def _write_refusal(request: HttpRequest) -> JsonResponse | None:
    """Return the refusal for a Share line or Stop sharing post, if any.

    Args:
        request: The incoming POST.

    Returns:
        403 anonymous, 429 limited, or None to go on.

    """
    if not request.user.is_authenticated:
        return JsonResponse({"error": "authentication_required"}, status=403)
    if getattr(request, "limited", False):
        return JsonResponse({"error": "rate_limit_exceeded"}, status=429)
    return None


def _shared_answer(request: HttpRequest, line: Line) -> JsonResponse:
    """Answer Share line with the line's absolute link.

    Args:
        request: The incoming POST.
        line: The line, its token set.

    Returns:
        ``{"url": "https://…/l/<token>/"}``, as every share mint answers.

    """
    body: dict[str, Any] = {
        "url": request.build_absolute_uri(line_url(line.line_token or ""))
    }
    return JsonResponse(body)


@require_POST
@ratelimit(key="user", rate=_LINE_WRITE_RATE, block=False)
def trip_line_share(request: HttpRequest, uuid: UUID) -> JsonResponse:
    """Share a trip's line: anyone on the trip.

    Errors:
        403 — anonymous request.
        404 — not a trip this user is on.
        409 — the trip's line is a recording (SNOW-1743).
        429 — rate limit exceeded.
        503 — no token could be minted.

    Args:
        request: The incoming POST.
        uuid: The trip's uuid.

    Returns:
        ``{"url": …}``, or an error.

    """
    refusal = _write_refusal(request)
    if refusal is not None:
        return refusal
    try:
        trip = share_trip_line(request.user, uuid)  # type: ignore[arg-type]
    except Trip.DoesNotExist:
        return JsonResponse({"error": "not_found"}, status=404)
    except RecordingNotShared:
        return JsonResponse({"error": "recording_not_shared"}, status=409)
    except LineLinkCollision:
        return JsonResponse({"error": "try_again"}, status=503)
    return _shared_answer(request, trip)


@require_POST
@ratelimit(key="user", rate=_LINE_WRITE_RATE, block=False)
def trip_line_stop(request: HttpRequest, uuid: UUID) -> JsonResponse:
    """Stop sharing a trip's line: anyone on the trip.

    Errors:
        403 — anonymous request.
        404 — not a trip this user is on.
        429 — rate limit exceeded.

    Args:
        request: The incoming POST.
        uuid: The trip's uuid.

    Returns:
        ``{"ok": true}``, or an error.

    """
    refusal = _write_refusal(request)
    if refusal is not None:
        return refusal
    try:
        stop_trip_line(request.user, uuid)  # type: ignore[arg-type]
    except Trip.DoesNotExist:
        return JsonResponse({"error": "not_found"}, status=404)
    return JsonResponse({"ok": True})


@require_POST
@ratelimit(key="user", rate=_LINE_WRITE_RATE, block=False)
def route_line_share(request: HttpRequest, uuid: UUID) -> JsonResponse:
    """Share one of the owner's routes.

    Errors:
        403 — anonymous request.
        404 — not a route this user owns.
        409 — the route is a recording (SNOW-1743).
        429 — rate limit exceeded.
        503 — no token could be minted.

    Args:
        request: The incoming POST.
        uuid: The route's uuid.

    Returns:
        ``{"url": …}``, or an error.

    """
    refusal = _write_refusal(request)
    if refusal is not None:
        return refusal
    try:
        route = share_route_line(request.user, uuid)  # type: ignore[arg-type]
    except Route.DoesNotExist:
        return JsonResponse({"error": "not_found"}, status=404)
    except RecordingNotShared:
        return JsonResponse({"error": "recording_not_shared"}, status=409)
    except LineLinkCollision:
        return JsonResponse({"error": "try_again"}, status=503)
    return _shared_answer(request, route)


@require_POST
@ratelimit(key="user", rate=_LINE_WRITE_RATE, block=False)
def route_line_stop(request: HttpRequest, uuid: UUID) -> JsonResponse:
    """Stop sharing one of the owner's routes, and its old share links.

    Errors:
        403 — anonymous request.
        404 — not a route this user owns.
        429 — rate limit exceeded.

    Args:
        request: The incoming POST.
        uuid: The route's uuid.

    Returns:
        ``{"ok": true}``, or an error.

    """
    refusal = _write_refusal(request)
    if refusal is not None:
        return refusal
    try:
        stop_route_line(request.user, uuid)  # type: ignore[arg-type]
    except Route.DoesNotExist:
        return JsonResponse({"error": "not_found"}, status=404)
    return JsonResponse({"ok": True})
