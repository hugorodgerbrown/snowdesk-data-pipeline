"""
apps/explorer/views.py — the GPX Explorer's views (SNOW-1540, SNOW-1542).

* ``landing`` — the page at gpx.snowdesk.info, with its drop zone.
* ``upload`` — the HTMX fragment a dropped file is posted to: the map (with
  its 3D switch, SNOW-1543), the profile and the panel, or one clear
  message and nothing else.
* ``example`` — SNOW-1545: the landing's "No file? Try a day in Verbier",
  the same fragment drawn from the canonical lift-served day
  (``EXAMPLE_GPX``), counted as the ``explorer.example_opened`` goal. Its
  "Open this route in Snowdesk" posts ``?example=1``, which
  ``open_in_snowdesk`` reads the same file for: the browser holds no file
  to post again.
* ``open_in_snowdesk`` — SNOW-1542: the result's "Open this route in
  Snowdesk". The same file, posted again by a plain form submit, parsed
  and held in the session the two hosts share
  (``apps.routes.services.pending_uploads``), then a redirect to Snowdesk's
  map, where the route is drawn and can be saved. Counted as the
  ``explorer.cta_clicked`` goal.
* ``go_to_snowdesk`` — the card's link on to Snowdesk's map, counted as a
  fivebar goal on the explorer's own site and redirected. The result no
  longer links to it (SNOW-1542's button replaced the link); kept so an
  address already handed out still lands.

Served only under the explorer's URL conf (``apps.explorer.urls``), so the
main site's URL names do not reverse here. The two absolute links back to
snowdesk.info — the map and the privacy policy — are reversed against
``ROOT_URLCONF`` and joined to ``SITE_BASE_URL``, so staging links to
staging.

Nothing is saved by analysing a file (``apps.explorer.services.analyse``).
Only the button carries the parsed track over, and only into the session,
for at most ``ROUTE_UPLOAD_PENDING_MAX_AGE_S``. Both posts are public, so
both are bounded like ``route_draw_preview``: an IP-keyed rate limit and a
size cap checked before the parser sees a byte.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from django.conf import settings
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST, require_safe
from django_ratelimit.decorators import ratelimit

from apps.analytics import fivebar
from apps.core.decorators import require_htmx
from apps.core.http import client_ip, is_speculative
from apps.explorer.services.analyse import analyse_gpx
from apps.public.map_shared import (
    map_beyond_switzerland_contours_enabled,
    map_beyond_switzerland_enabled,
)
from apps.routes.services.canonical import RECORDING_DIR
from apps.routes.services.gpx import GPXParseError, parse_gpx
from apps.routes.services.pending_uploads import (
    DEEP_LINK_PARAM,
    stash_pending_upload,
)

logger = logging.getLogger(__name__)

# The multipart field the drop zone's file input posts.
UPLOAD_FIELD = "gpx"

# One visitor's uploads a minute. Each one may walk the terrain model, so
# this bounds what a script can spend, as _DRAW_PREVIEW_RATE does for the
# route drawing's preview.
UPLOAD_RATE = "10/m"

_ERROR_TEMPLATE = "explorer/partials/_error.html"

# SNOW-1545: the example day — the canonical lift-served recording, which
# the lift and stop detection are calibrated on (track/lifts.py).
EXAMPLE_GPX = RECORDING_DIR / "verbier-lift-served-day.gpx"

# The query parameter the example's "Open this route in Snowdesk" posts.
EXAMPLE_PARAM = "example"


def _site_url(name: str) -> str:
    """Return an absolute URL on the main site, from a URL name there.

    Args:
        name: A URL name in ``ROOT_URLCONF`` (``"public:map"``).

    Returns:
        ``SITE_BASE_URL`` joined to the reversed path.

    """
    path = reverse(name, urlconf=settings.ROOT_URLCONF)
    return f"{settings.SITE_BASE_URL.rstrip('/')}{path}"


def _distinct_id(request: HttpRequest) -> str:
    """Return the id a fivebar goal is sent under.

    The explorer has no accounts, so it is the session key when there is
    one, and otherwise a one-off id, as ``share_link_clicked`` does. Never
    the IP address (``apps/analytics/fivebar.py``, Privacy).

    Args:
        request: The current request.

    Returns:
        An opaque identifier.

    """
    return request.session.session_key or f"anon-{uuid.uuid4()}"


def _send_goal(request: HttpRequest, event: str) -> None:
    """Send one of the explorer's goals to its own fivebar site.

    Args:
        request: The request the goal happened on.
        event: ``"explorer.uploaded"``, ``"explorer.cta_clicked"`` or
            (SNOW-1545) ``"explorer.example_opened"``.

    """
    fivebar.send(
        event,
        _distinct_id(request),
        {},
        page=fivebar.page_of(request),
        domain=settings.EXPLORER_FIVEBAR_DOMAIN,
    )


def _page_context(request: HttpRequest) -> dict[str, Any]:
    """Return what the explorer's shell renders on every page.

    Args:
        request: The current request.

    Returns:
        The canonical URL, the privacy policy's URL, the explorer's
        fivebar site and the upload limit in megabytes.

    """
    return {
        "canonical_url": request.build_absolute_uri(reverse("landing")),
        "privacy_url": _site_url("public:privacy") + "#gpx-explorer",
        "explorer_fivebar_domain": settings.EXPLORER_FIVEBAR_DOMAIN,
        "max_upload_mb": settings.EXPLORER_UPLOAD_MAX_BYTES // (1024 * 1024),
    }


def _beyond_switzerland_context(request: HttpRequest) -> dict[str, Any]:
    """Return what the map needs to draw the winter style past the border.

    The same flags and URLs as /map/ (``apps.map.views``, SNOW-1460 and
    SNOW-1533), rendered on ``[data-explorer]`` for
    ``map_beyond_switzerland.js``. Without them a track outside
    Switzerland sits on a blank map. No relief tuning: that panel is
    /map/'s, for staff.

    Args:
        request: The current request.

    Returns:
        The two flags, the OpenFreeMap style URL and the DEM tile URL;
        the URLs are empty off the flag.

    """
    enabled = map_beyond_switzerland_enabled(request)
    return {
        "map_beyond_switzerland": enabled,
        "map_beyond_switzerland_contours": (
            enabled and map_beyond_switzerland_contours_enabled(request)
        ),
        "osm_style_url": settings.OPENFREEMAP_STYLE_URL if enabled else "",
        "map_3d_dem_tile_url": settings.MAP_3D_DEM_TILE_URL if enabled else "",
    }


def _upload_rate_limit_key(group: str, request: HttpRequest) -> str:
    """Return the rate-limit bucket for an upload: the client IP.

    Args:
        group: The django-ratelimit group name (unused — one group).
        request: The current HTTP request.

    Returns:
        An opaque bucket key.

    """
    return client_ip(request)


def _error(request: HttpRequest, message: str, status: int) -> HttpResponse:
    """Render the error fragment: one message, and no map or profile.

    Args:
        request: The current request.
        message: The one clear sentence the visitor reads.
        status: The HTTP status.

    Returns:
        The rendered fragment.

    """
    return render(request, _ERROR_TEMPLATE, {"message": message}, status=status)


def _landing(
    request: HttpRequest, error_message: str = "", status: int = 200
) -> HttpResponse:
    """Render the landing page, with an error in its result area if given.

    Args:
        request: The current request.
        error_message: The one sentence an open-in-Snowdesk failure shows,
            or "" for none.
        status: The HTTP status.

    Returns:
        The full page.

    """
    return render(
        request,
        "explorer/landing.html",
        {
            **_page_context(request),
            **_beyond_switzerland_context(request),
            "basemaps": dict(settings.BASEMAP_STYLES),
            "default_basemap_key": settings.BASEMAP,
            "error_message": error_message,
        },
        status=status,
    )


@require_safe
def landing(request: HttpRequest) -> HttpResponse:
    """Render the explorer's landing page, with its drop zone.

    Args:
        request: The incoming request.

    Returns:
        The full page.

    """
    return _landing(request)


@require_htmx
@require_POST
@ratelimit(key=_upload_rate_limit_key, rate=UPLOAD_RATE, block=False)
def upload(request: HttpRequest) -> HttpResponse:
    """Analyse an uploaded GPX file and return the result fragment.

    Validated cheapest-first — rate, presence, size, then parse — so an
    oversized or absent file never reaches the XML parser. Every failure
    renders the error fragment, with no map, no profile and no payload.

    Errors:
        400 — non-HTMX request; no file; not a GPX file we can read.
        413 — the file exceeds ``settings.EXPLORER_UPLOAD_MAX_BYTES``.
        429 — rate limit exceeded (> 10 uploads a minute per IP).

    Args:
        request: The incoming HTMX multipart POST.

    Returns:
        The result or error fragment.

    """
    if getattr(request, "limited", False):
        return _error(
            request,
            _("Too many files at once. Wait a minute, then try again."),
            429,
        )

    upload_file = request.FILES.get(UPLOAD_FIELD)
    if upload_file is None:
        return _error(request, _("Choose a GPX file to see it on the map."), 400)

    limit = settings.EXPLORER_UPLOAD_MAX_BYTES
    if upload_file.size is not None and upload_file.size > limit:
        logger.info("Explorer upload rejected: size=%s > %s", upload_file.size, limit)
        return _error(
            request,
            _("That file is larger than %(mb)s MB. Try a shorter recording.")
            % {"mb": limit // (1024 * 1024)},
            413,
        )

    try:
        analysis = analyse_gpx(upload_file.read())
    except GPXParseError as exc:
        # The parser's message is logged, never shown: it carries expat's
        # internals and, for a rejected entity, the payload's own text.
        logger.info("Explorer upload rejected: %s", exc)
        return _error(
            request,
            _("That file isn't a GPX track we can read. Choose another file."),
            400,
        )

    _send_goal(request, "explorer.uploaded")
    return render(
        request,
        "explorer/partials/_result.html",
        {
            "analysis": analysis,
            "payload": analysis.payload,
            # SNOW-1543: the 3D switch's elevation tiles, for everyone.
            "dem_tile_url": settings.MAP_3D_DEM_TILE_URL,
        },
    )


@require_htmx
@require_POST
@ratelimit(key=_upload_rate_limit_key, rate=UPLOAD_RATE, block=False)
def example(request: HttpRequest) -> HttpResponse:
    """Analyse the example day and return the result fragment (SNOW-1545).

    The landing's "No file? Try a day in Verbier" posts here. The file is
    the repository's own (``EXAMPLE_GPX``), analysed as an upload is and
    on the same rate limit, because it walks the terrain model too.

    Errors:
        400 — non-HTMX request.
        429 — rate limit exceeded (> 10 a minute per IP).

    Args:
        request: The incoming HTMX POST.

    Returns:
        The result fragment, its CTA carrying the example over.

    """
    if getattr(request, "limited", False):
        return _error(
            request,
            _("Too many files at once. Wait a minute, then try again."),
            429,
        )
    analysis = analyse_gpx(EXAMPLE_GPX.read_bytes())
    _send_goal(request, "explorer.example_opened")
    return render(
        request,
        "explorer/partials/_result.html",
        {
            "analysis": analysis,
            "payload": analysis.payload,
            "example": True,
            # SNOW-1543: the example day gets the 3D switch as an upload does.
            "dem_tile_url": settings.MAP_3D_DEM_TILE_URL,
        },
    )


@require_POST
@ratelimit(key=_upload_rate_limit_key, rate=UPLOAD_RATE, block=False)
def open_in_snowdesk(request: HttpRequest) -> HttpResponse:
    """Carry the analysed file over to Snowdesk's map (SNOW-1542).

    The result's "Open this route in Snowdesk" is a submit button on the
    drop zone's own form, so the browser still holds the file and posts it
    here as a plain multipart form. Validated as ``upload`` is, cheapest
    first — rate, presence, size, then parse — and parsed by the same
    bounded ``parse_gpx`` ``analyse_gpx`` runs. No terrain walk: the route
    is drawn flat until it is saved.

    The parsed track, never the file, is held in the session
    (``stash_pending_upload``, replacing any earlier one), which SNOW-1541's
    shared cookie makes Snowdesk's session too, and the visitor is sent to
    ``{SITE_BASE_URL}/map/?route_upload=1``. Nothing is written to an
    account here: that takes a Save on the map.

    SNOW-1545: the example day's button posts ``?example=1``; the example
    file is read and held instead of any file the form carries.

    A failure renders the landing page with the one message in its result
    area, at the failure's status: this is a page navigation, not a
    fragment swap.

    Errors:
        400 — no file; not a GPX file we can read.
        413 — the file exceeds ``settings.EXPLORER_UPLOAD_MAX_BYTES``.
        429 — rate limit exceeded (> 10 a minute per IP).

    Args:
        request: The incoming multipart POST.

    Returns:
        A 302 to Snowdesk's map, or the landing page with an error.

    """
    if getattr(request, "limited", False):
        return _landing(
            request, _("Too many files at once. Wait a minute, then try again."), 429
        )

    # SNOW-1545: the example day's CTA. The browser holds no file to post
    # again, so the example is read here, whatever the form carries.
    if request.GET.get(EXAMPLE_PARAM) == "1":
        example_day = parse_gpx(EXAMPLE_GPX.read_bytes())
        stash_pending_upload(request.session, example_day, EXAMPLE_GPX.name)
        _send_goal(request, "explorer.cta_clicked")
        return HttpResponseRedirect(f"{_site_url('public:map')}?{DEEP_LINK_PARAM}=1")

    upload_file = request.FILES.get(UPLOAD_FIELD)
    if upload_file is None:
        return _landing(request, _("Choose a GPX file to see it on the map."), 400)

    limit = settings.EXPLORER_UPLOAD_MAX_BYTES
    if upload_file.size is not None and upload_file.size > limit:
        logger.info("Explorer hand-off rejected: size=%s > %s", upload_file.size, limit)
        return _landing(
            request,
            _("That file is larger than %(mb)s MB. Try a shorter recording.")
            % {"mb": limit // (1024 * 1024)},
            413,
        )

    try:
        parsed = parse_gpx(upload_file.read())
    except GPXParseError as exc:
        # Logged, never shown — the same rule ``upload`` keeps.
        logger.info("Explorer hand-off rejected: %s", exc)
        return _landing(
            request,
            _("That file isn't a GPX track we can read. Choose another file."),
            400,
        )

    stash_pending_upload(request.session, parsed, upload_file.name or "")
    _send_goal(request, "explorer.cta_clicked")
    return HttpResponseRedirect(f"{_site_url('public:map')}?{DEEP_LINK_PARAM}=1")


@require_safe
def go_to_snowdesk(request: HttpRequest) -> HttpResponse:
    """Count the link on to Snowdesk's map, then follow it.

    A prefetch or a HEAD is redirected without being counted.

    Args:
        request: The incoming request.

    Returns:
        A 302 to Snowdesk's map.

    """
    if not is_speculative(request):
        _send_goal(request, "explorer.cta_clicked")
    return HttpResponseRedirect(_site_url("public:map"))
