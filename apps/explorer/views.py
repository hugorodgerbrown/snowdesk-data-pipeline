"""
apps/explorer/views.py — the GPX Explorer's views (SNOW-1540, SNOW-1542).

* ``landing`` — the page at gpx.snowdesk.info, with its drop zone.
* ``upload`` — the HTMX fragment a dropped file is posted to: the map (with
  its 3D switch, SNOW-1543), the profile and the panel, or one clear
  message and nothing else.
* ``example_download`` — SNOW-1555: the landing's "Download a day in
  Verbier". The canonical lift-served day (``EXAMPLE_GPX``) as an attachment,
  for the visitor to drop on the page and so learn the upload; counted as
  the ``explorer.example_opened`` goal (SNOW-1545's name, kept for the
  funnel's history).
* ``open_in_snowdesk`` — SNOW-1542: the result's "Open this route in
  Snowdesk". The same file, posted again by a plain form submit, parsed
  and held in the session the two hosts share
  (``apps.routes.services.pending_uploads``), then a redirect to Snowdesk's
  map, where the route is drawn and can be saved. Counted as the
  ``explorer.cta_clicked`` goal.
* ``download_trimmed`` — SNOW-1560: the result's "Download trimmed GPX".
  Once a visitor has removed the day's first or last leg, the file the
  browser holds is no longer the one drawn, so Download posts it again,
  with the window the page kept, and the trimmed file comes back as an
  attachment. Nothing is kept.
* ``go_to_snowdesk`` — the card's link on to Snowdesk's map, counted as a
  fivebar goal on the explorer's own site and redirected. The result no
  longer links to it (SNOW-1542's button replaced the link); kept so an
  address already handed out still lands.
* ``track_share`` — SNOW-1572's ``/t/<token>/``, a trip's track shared
  with Share track. SNOW-1733 retired the page, its Download GPX and its
  Save to Snowdesk: a live link now redirects to the trip's own line link
  on Snowdesk (``/l/<token>/``), which every old live link was given. A
  revoked link still answers 410 with "This track is no longer shared."
  (``track_share_gone.html``); an unknown token, or a deleted trip's, 404.
  Rate-limited per (token, IP), as before.
* ``robots`` and ``sitemap`` — SNOW-1564: the explorer host's own
  robots.txt and one-page sitemap. Search engines treat gpx.snowdesk.info
  as its own site, so it answers the files every site is asked for. Its
  favicon.ico is the main site's ``serve_favicon``.

Served only under the explorer's URL conf (``apps.explorer.urls``), so the
main site's URL names do not reverse here. The two absolute links back to
snowdesk.info — the map and the privacy policy — are reversed against
``ROOT_URLCONF`` and joined to ``SITE_BASE_URL``, so staging links to
staging.

SNOW-1560: the result's "Remove from the route" drops the day's first or
last leg. The page keeps the window of time left in the drop zone form's
hidden ``trim_*`` fields, so every post of the file (the upload, the
hand-off and the trimmed download) carries it, and each cuts the file to it
first (``_trim``, ``apps.explorer.services.trim``).

SNOW-1572: the Explorer reads ``apps.trips.models`` for an old shared
track's link, and still owns no table
(docs/decisions/a-line-has-one-permanent-link.md).

Nothing is saved by analysing a file (``apps.explorer.services.analyse``).
Only the button carries the parsed track over, and only into the session,
for at most ``ROUTE_UPLOAD_PENDING_MAX_AGE_S``. Both posts are public, so
both are bounded like ``route_draw_preview``: an IP-keyed rate limit and a
size cap checked before the parser sees a byte.

A dropped FIT, KML or KMZ file, or a zip with one track file in it, is turned into GPX
as it is read (``apps.explorer.services.source``), so every step after that
is about GPX. "Download GPX" then fetches the converted file from
``download_trimmed``, since the browser holds only the original.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import datetime
from pathlib import PurePath
from typing import Any

from django.conf import settings
from django.http import (
    FileResponse,
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponseRedirect,
)
from django.shortcuts import render
from django.urls import reverse
from django.utils.html import escape
from django.utils.http import content_disposition_header
from django.utils.translation import gettext as _, gettext_lazy
from django.views.decorators.http import require_POST, require_safe
from django_ratelimit.decorators import ratelimit

from apps.analytics import fivebar
from apps.core.decorators import require_htmx
from apps.core.http import client_ip, is_speculative
from apps.explorer.services.analyse import analyse_gpx
from apps.explorer.services.kml import LinkedMapError
from apps.explorer.services.source import (
    SeveralFilesError,
    SourceTooLargeError,
    read_source,
)
from apps.explorer.services.trim import trim_gpx
from apps.public.map_shared import beyond_switzerland_context
from apps.routes.services.canonical import RECORDING_DIR
from apps.routes.services.gpx import GPXParseError, parse_gpx
from apps.routes.services.pending_uploads import (
    DEEP_LINK_PARAM,
    stash_pending_upload,
)
from apps.trips.models import TrackShare

logger = logging.getLogger(__name__)

# The multipart field the drop zone's file input posts.
UPLOAD_FIELD = "gpx"

# One visitor's uploads a minute. Each one may walk the terrain model, so
# this bounds what a script can spend, as _DRAW_PREVIEW_RATE does for the
# route drawing's preview.
UPLOAD_RATE = "10/m"

# The field the staff-only "Smallest leg" control posts (Hugo, 23 Nov 2026),
# and the largest height it may ask for, in metres.
MIN_LEG_FIELD = "min_leg_m"
MIN_LEG_MAX_M = 500.0

# SNOW-1560: the window the result's "Remove from the route" keeps, as ISO
# instants, and how many legs it took off each end, for the day header.
TRIM_FROM_FIELD = "trim_from"
TRIM_TO_FIELD = "trim_to"
TRIM_START_LEGS_FIELD = "trim_start_legs"
TRIM_END_LEGS_FIELD = "trim_end_legs"
TRIM_MAX_LEGS = 999

# The trimmed download's type, as the example day's.
GPX_CONTENT_TYPE = "application/gpx+xml"

# Garmin Connect's export, zipped and unzipped.
_GARMIN_EXPORT_NAME = re.compile(r"\d{6,}(_ACTIVITY)?")

_ERROR_TEMPLATE = "explorer/partials/_error.html"

# The landing page's search title and snippet. They name what people type —
# "GPX viewer", "Alps", "ski tour" — beside the product's name, and stay
# within the ~60 and ~155 characters a search result shows whole. The
# description is the JSON-LD's too, so the two cannot disagree.
PAGE_TITLE = gettext_lazy("GPX Explorer: free GPX viewer for Alps ski tours | Snowdesk")
PAGE_DESCRIPTION = gettext_lazy(
    "See your ski tour or ski day on a winter map of the Alps. Drop a GPX, FIT "
    "or KML file for its lifts, climbs and descents, speeds and elevation profile."
)

# SNOW-1545: the example day — the canonical lift-served recording, which
# the lift and stop detection are calibrated on (track/lifts.py).
EXAMPLE_GPX = RECORDING_DIR / "verbier-lift-served-day.gpx"

# SNOW-1555: the name the example day is saved under on the visitor's disk.
EXAMPLE_FILENAME = "verbier-ski-day.gpx"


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


def _structured_data(canonical_url: str) -> str:
    """Return the landing page's schema.org ``WebApplication`` as JSON-LD.

    Tells a search engine what the page is (a free, browser-based GPX
    viewer) and who publishes it (Snowdesk, on the main site), which the
    one-page explorer cannot say through links of its own. ``</`` is
    escaped as ``apps.public.views._serialise_json_ld`` does, so no string
    can close the script tag.

    Args:
        canonical_url: The page's absolute URL.

    Returns:
        A JSON string safe to render unescaped inside the script tag.

    """
    payload = {
        "@context": "https://schema.org",
        "@type": "WebApplication",
        "@id": f"{canonical_url}#app",
        "name": "GPX Explorer",
        "alternateName": str(_("GPX Explorer by Snowdesk")),
        "url": canonical_url,
        "description": str(PAGE_DESCRIPTION),
        "applicationCategory": "SportsApplication",
        "operatingSystem": "Any",
        "browserRequirements": "Requires JavaScript and WebGL",
        "inLanguage": settings.LANGUAGE_CODE,
        "isAccessibleForFree": True,
        "offers": {"@type": "Offer", "price": "0", "priceCurrency": "CHF"},
        "featureList": [
            str(
                _(
                    "View a GPX, FIT or KML track on a winter "
                    "topographic map of the Alps"
                )
            ),
            str(_("Split a ski day into lifts, climbs, descents and stops")),
            str(_("Climbing speed in m/h, descent speed in km/h, and Munter rates")),
            str(_("Elevation profile and timeline of the day")),
            str(_("Trim the first or last leg and download the GPX")),
        ],
        "publisher": {
            "@type": "Organization",
            "name": "Snowdesk",
            "url": settings.SITE_BASE_URL.rstrip("/") + "/",
        },
    }
    return json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")


def _upload_rate(group: str, request: HttpRequest) -> str | None:
    """Return the upload's rate limit: none for staff, ``UPLOAD_RATE`` else.

    Staff re-post the same file each time they step the "Smallest leg"
    control, so ten a minute would stop them mid-tune.

    Args:
        group: django-ratelimit's group name (unused).
        request: The upload's POST.

    Returns:
        None (no limit) for staff; ``UPLOAD_RATE`` for everyone else.

    """
    return None if request.user.is_staff else UPLOAD_RATE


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


def _too_large(limit: int) -> str:
    """Return the message for a file over the size cap.

    Args:
        limit: The cap, in bytes.

    Returns:
        The one sentence the visitor reads.

    """
    return _("That file is larger than %(mb)s MB. Try a shorter recording.") % {
        "mb": limit // (1024 * 1024)
    }


def _refusal(exc: GPXParseError, limit: int) -> tuple[str, int]:
    """Return what to tell a visitor whose file could not be read.

    Args:
        exc: What ``read_source``, ``_trim`` or ``parse_gpx`` raised.
        limit: The size cap, in bytes.

    Returns:
        The message and the HTTP status.

    """
    if isinstance(exc, SourceTooLargeError):
        return _too_large(limit), 413
    if isinstance(exc, LinkedMapError):
        return _(
            "That file only links to a map online. Export the map again without "
            "the network link."
        ), 400
    if isinstance(exc, SeveralFilesError):
        return _(
            "That zip holds more than one track. Unzip it and choose one file."
        ), 400
    return _(
        "That file isn't a GPX, FIT or KML track we can read. Choose another file."
    ), 400


def _file_title(name: str) -> str:
    """Return a file's name as the day's title, or "" when it says nothing.

    A FIT file carries no title, and Garmin Connect names its export by the
    activity's number ("21345678901.zip"), which is no title either: the
    day header then reads "Your route", over the date.

    Args:
        name: The uploaded file's name.

    Returns:
        The name without its extension, or "".

    """
    stem = name.rsplit(".", 1)[0]
    return "" if _GARMIN_EXPORT_NAME.fullmatch(stem) else stem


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
    page = _page_context(request)
    return render(
        request,
        "explorer/landing.html",
        {
            **page,
            **beyond_switzerland_context(request),
            "basemaps": dict(settings.BASEMAP_STYLES),
            "default_basemap_key": settings.BASEMAP,
            "error_message": error_message,
            "page_title": PAGE_TITLE,
            "page_description": PAGE_DESCRIPTION,
            "structured_data_json": _structured_data(page["canonical_url"]),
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
@ratelimit(key=_upload_rate_limit_key, rate=_upload_rate, block=False)
def upload(request: HttpRequest) -> HttpResponse:
    """Analyse an uploaded track file and return the result fragment.

    Validated cheapest-first — rate, presence, size, then parse — so an
    oversized or absent file never reaches the XML parser. Every failure
    renders the error fragment, with no map, no profile and no payload.

    Errors:
        400 — non-HTMX request; no file; not a track file we can read.
        413 — the file, or the one in the zip, exceeds
              ``settings.EXPLORER_UPLOAD_MAX_BYTES``.
        429 — rate limit exceeded (> 10 uploads a minute per IP; staff are
              not limited, as they re-post to tune the smallest leg).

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
        return _error(
            request, _("Choose a GPX, FIT or KML file to see it on the map."), 400
        )

    limit = settings.EXPLORER_UPLOAD_MAX_BYTES
    if upload_file.size is not None and upload_file.size > limit:
        logger.info("Explorer upload rejected: size=%s > %s", upload_file.size, limit)
        return _error(
            request,
            _too_large(limit),
            413,
        )

    min_leg_m = _min_leg_m(request)
    try:
        source = read_source(upload_file.read(), limit)
        raw, trim = _trim(request, source.gpx)
        analysis = analyse_gpx(raw, min_leg_m)
    except GPXParseError as exc:
        # The parser's message is logged, never shown: it carries expat's
        # internals and, for a rejected entity, the payload's own text.
        logger.info("Explorer upload rejected: %s", exc)
        return _error(request, *_refusal(exc, limit))

    _send_goal(request, "explorer.uploaded")
    return render(
        request,
        "explorer/partials/_result.html",
        {
            "analysis": analysis,
            "payload": analysis.payload,
            # The day header's title, when the file names no track: the
            # file's own name, without its extension.
            "file_name": _file_title(upload_file.name or ""),
            # The browser holds another format or a zip, not the GPX drawn, so
            # Download GPX fetches it.
            "converted": source.converted,
            # SNOW-1543: the 3D switch's elevation tiles, for everyone.
            "dem_tile_url": settings.MAP_3D_DEM_TILE_URL,
            # Hugo, 23 Nov 2026: staff tune the smallest leg live.
            "show_min_leg": request.user.is_staff,
            "min_leg_m": settings.EXPLORER_MIN_LEG_HEIGHT_M
            if min_leg_m is None
            else min_leg_m,
            # SNOW-1560: what was trimmed, and whether the first and last
            # legs may go: a recorded day with two legs or more.
            "trim": trim,
            "trimmable": analysis.timed and len(analysis.breakdown) >= 2,
        },
    )


def _parse_instant(value: str) -> datetime | None:
    """Return an ISO 8601 instant with an offset, or None.

    Args:
        value: The posted string.

    Returns:
        The aware datetime, or None for "", a malformed value or one with
        no offset.

    """
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def _leg_count(value: str) -> int | None:
    """Return a posted count of trimmed legs, or None.

    Args:
        value: The posted string.

    Returns:
        A whole number from 0 to ``TRIM_MAX_LEGS``, or None.

    """
    try:
        count = int(value)
    except ValueError:
        return None
    return count if 0 <= count <= TRIM_MAX_LEGS else None


def _trim(request: HttpRequest, raw: bytes) -> tuple[bytes, dict[str, Any]]:
    """Cut a posted file to the window its trim fields name (SNOW-1560).

    The page fills the four ``TRIM_*`` fields when a visitor removes the
    day's first or last leg. All four must be good — two instants with an
    offset, the first before the second, and two counts from 0 to
    ``TRIM_MAX_LEGS`` — or the file is left whole, as it is with none.

    Args:
        request: A POST carrying the file.
        raw: The file's bytes.

    Returns:
        The bytes to analyse, and ``{"start_legs", "end_legs",
        "trimmed"}`` for the day header and the Download button.

    Raises:
        GPXParseError: When the window is good but the file is not a GPX
            document, or the window leaves under two points
            (``trim_gpx``).

    """
    untrimmed: dict[str, Any] = {"start_legs": 0, "end_legs": 0, "trimmed": False}
    start = _parse_instant(request.POST.get(TRIM_FROM_FIELD, ""))
    end = _parse_instant(request.POST.get(TRIM_TO_FIELD, ""))
    start_legs = _leg_count(request.POST.get(TRIM_START_LEGS_FIELD, ""))
    end_legs = _leg_count(request.POST.get(TRIM_END_LEGS_FIELD, ""))
    if start is None or end is None or start_legs is None or end_legs is None:
        return raw, untrimmed
    # A window with no leg counted off either end is no trim: the page
    # blanks its fields then, so only a crafted post sends one.
    if not start < end or start_legs + end_legs == 0:
        return raw, untrimmed
    return trim_gpx(raw, start, end), {
        "start_legs": start_legs,
        "end_legs": end_legs,
        "trimmed": True,
    }


def _min_leg_m(request: HttpRequest) -> float | None:
    """Return the smallest leg a staff member asked for, or None.

    The result's "Smallest leg" control (staff only, Hugo 23 Nov 2026)
    posts the same file again with ``MIN_LEG_FIELD``. Anyone else's value,
    and a value that is not a number from 0 to ``MIN_LEG_MAX_M``, is
    ignored: the split falls back to ``settings.EXPLORER_MIN_LEG_HEIGHT_M``.

    Args:
        request: The upload's POST.

    Returns:
        The height in metres, or None for the setting's.

    """
    if not request.user.is_staff:
        return None
    try:
        value = float(request.POST.get(MIN_LEG_FIELD, ""))
    except ValueError:
        return None
    return value if 0 <= value <= MIN_LEG_MAX_M else None


@require_safe
def example_download(request: HttpRequest) -> FileResponse:
    """Send the example day as a file to save (SNOW-1555).

    The landing's "Download a day in Verbier" links here. The visitor then
    drops the file on the page, which teaches the upload the explorer is
    for; the file is drawn by ``upload`` as any other is. Nothing is
    analysed here, so no rate limit. A HEAD or a speculative prefetch
    sends no goal.

    Args:
        request: The incoming GET.

    Returns:
        ``EXAMPLE_GPX`` as an attachment named ``EXAMPLE_FILENAME``.

    """
    if request.method == "GET" and not is_speculative(request):
        _send_goal(request, "explorer.example_opened")
    return FileResponse(
        EXAMPLE_GPX.open("rb"),
        as_attachment=True,
        filename=EXAMPLE_FILENAME,
        content_type="application/gpx+xml",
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

    A failure renders the landing page with the one message in its result
    area, at the failure's status: this is a page navigation, not a
    fragment swap.

    Errors:
        400 — no file; not a track file we can read.
        413 — the file, or the one in the zip, exceeds
              ``settings.EXPLORER_UPLOAD_MAX_BYTES``.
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

    upload_file = request.FILES.get(UPLOAD_FIELD)
    if upload_file is None:
        return _landing(
            request, _("Choose a GPX, FIT or KML file to see it on the map."), 400
        )

    limit = settings.EXPLORER_UPLOAD_MAX_BYTES
    if upload_file.size is not None and upload_file.size > limit:
        logger.info("Explorer hand-off rejected: size=%s > %s", upload_file.size, limit)
        return _landing(
            request,
            _too_large(limit),
            413,
        )

    try:
        # SNOW-1560: the route as drawn, with any trimmed legs left off.
        source = read_source(upload_file.read(), limit)
        raw, _trimmed = _trim(request, source.gpx)
        parsed = parse_gpx(raw)
    except GPXParseError as exc:
        # Logged, never shown — the same rule ``upload`` keeps.
        logger.info("Explorer hand-off rejected: %s", exc)
        return _landing(request, *_refusal(exc, limit))

    stash_pending_upload(request.session, parsed, upload_file.name or "")
    _send_goal(request, "explorer.cta_clicked")
    return HttpResponseRedirect(f"{_site_url('public:map')}?{DEEP_LINK_PARAM}=1")


@require_POST
@ratelimit(key=_upload_rate_limit_key, rate=UPLOAD_RATE, block=False)
def download_trimmed(request: HttpRequest) -> HttpResponse:
    """Send the drawn track back as a GPX attachment (SNOW-1560).

    The result's "Download trimmed GPX", and its "Download GPX" when the
    visitor dropped anything but a plain GPX, is a submit button on the drop
    zone's form, as "Open in Snowdesk" is, so the file and the hidden trim
    fields are posted here. Validated as ``open_in_snowdesk`` is, cheapest
    first — rate, presence, size, then parse — and cut by ``_trim``; the
    trimmed bytes must still parse (``parse_gpx``) before they are sent.

    A failure renders the landing page with the one message in its result
    area, at the failure's status, as the hand-off does.

    Errors:
        400 — no file; not a track file we can read.
        413 — the file, or the one in the zip, exceeds
              ``settings.EXPLORER_UPLOAD_MAX_BYTES``.
        429 — rate limit exceeded (> 10 a minute per IP).

    Args:
        request: The incoming multipart POST.

    Returns:
        The GPX, named ``<stem>-trimmed.gpx`` or, with no leg removed,
        ``<stem>.gpx``; or the landing page with an error.

    """
    if getattr(request, "limited", False):
        return _landing(
            request, _("Too many files at once. Wait a minute, then try again."), 429
        )

    upload_file = request.FILES.get(UPLOAD_FIELD)
    if upload_file is None:
        return _landing(
            request, _("Choose a GPX, FIT or KML file to see it on the map."), 400
        )

    limit = settings.EXPLORER_UPLOAD_MAX_BYTES
    if upload_file.size is not None and upload_file.size > limit:
        logger.info("Explorer download rejected: size=%s > %s", upload_file.size, limit)
        return _landing(
            request,
            _too_large(limit),
            413,
        )

    try:
        source = read_source(upload_file.read(), limit)
        raw, trim = _trim(request, source.gpx)
        parse_gpx(raw)
    except GPXParseError as exc:
        # Logged, never shown — the same rule ``upload`` keeps.
        logger.info("Explorer download rejected: %s", exc)
        return _landing(request, *_refusal(exc, limit))

    stem = PurePath(upload_file.name or "").stem or "route"
    suffix = "-trimmed" if trim["trimmed"] else ""
    response = HttpResponse(raw, content_type=GPX_CONTENT_TYPE)
    response["Content-Disposition"] = content_disposition_header(
        as_attachment=True, filename=f"{stem}{suffix}.gpx"
    )
    return response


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


# ---------------------------------------------------------------------------
# A trip's track, shared (SNOW-1572)
# ---------------------------------------------------------------------------

# Each token endpoint's budget, keyed on (token, IP). The trip share page's
# (``apps.trips.views._SHARE_PAGE_RATE``) and for its reason: a viewer
# re-opening their own link never approaches it, while a client hammering
# one link is slowed. Keyed per token, it does not stop enumeration across
# tokens: the token's ~64 bits of entropy (secrets.token_urlsafe(8)) do,
# as for the trip share. django-ratelimit's default group is
# the view, so the page, the download and Save each have a budget.
TRACK_SHARE_RATE = "30/h"

_TRACK_SHARE_GONE_TEMPLATE = "explorer/track_share_gone.html"


def _track_share_rate_limit_key(group: str, request: HttpRequest) -> str:
    """Return the rate-limit bucket for a shared track: (token, IP).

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
    """Mark a shared track's response as never to be held by a cache.

    The account menu in the header varies with who is signed in, and a
    revoked link must stop answering at once, not when an edge copy ages.

    Args:
        response: The response.

    Returns:
        The same response.

    """
    response["Cache-Control"] = "no-store"
    return response


def _gone(request: HttpRequest) -> HttpResponse:
    """Render the page an old link opens: the track is no longer shared.

    Args:
        request: The current request.

    Returns:
        The Explorer-shell page, at 410.

    """
    page = _page_context(request)
    return _no_store(
        render(
            request,
            _TRACK_SHARE_GONE_TEMPLATE,
            {**page, "landing_url": reverse("landing")},
            status=410,
        )
    )


@require_safe
@ratelimit(key=_track_share_rate_limit_key, rate=TRACK_SHARE_RATE, block=False)
def track_share(request: HttpRequest, token: str) -> HttpResponse:
    """Follow an old Share track link to the trip's line link (SNOW-1733).

    Share track's page is gone; the line link replaced it, and every live
    track share was given its trip's ``line_token`` when it shipped
    (``apps/trips/migrations/0019_mint_line_tokens.py``). So a live link
    redirects to ``{SITE_BASE_URL}/l/<line_token>/``, which answers for
    itself (410 once its line is no longer shared).

    Errors:
        404 — the token matches no share, or the trip was deleted.
        410 — the share was revoked ("This track is no longer shared."),
            or its trip holds no line link.
        429 — rate limit exceeded (30 an hour per token and IP).

    Args:
        request: The incoming GET or HEAD.
        token: The old share token, from the URL.

    Returns:
        A 302 to the line link, or an error.

    """
    if getattr(request, "limited", False):
        return _no_store(HttpResponse(status=429))
    share = TrackShare.objects.select_related("trip").filter(token=token).first()
    if share is None:
        raise Http404("No such track.")
    line_token = share.trip.line_token
    if not share.is_live or not line_token:
        return _gone(request)
    path = reverse("lines:link", args=[line_token], urlconf=settings.ROOT_URLCONF)
    return _no_store(
        HttpResponseRedirect(f"{settings.SITE_BASE_URL.rstrip('/')}{path}")
    )


# SNOW-1564: what robots.txt asks crawlers to skip — the addresses that only
# answer the page's own forms and fragments, and the CSP report endpoint.
# SNOW-1572: an old shared track's link, /t/<token>/, is deliberately NOT
# here. A disallow would block the unfurlers that follow its redirect to the
# line link (SNOW-1733) to preview it in a chat.
_ROBOTS_DISALLOW = (
    "/partials/",
    "/download/",
    "/open-in-snowdesk/",
    "/go/",
    "/csp/",
)


@require_safe
def robots(request: HttpRequest) -> HttpResponse:
    """Serve the explorer host's ``/robots.txt`` (SNOW-1564).

    The page is open to every crawler. The form-only addresses are
    disallowed, and the ``Sitemap:`` line is on the request's own host,
    not ``SITE_BASE_URL``, which is the main site's. Cached as briefly as
    the main site's robots (``apps.public.views.serve_robots``).

    Args:
        request: The incoming request, on the explorer's host.

    Returns:
        The ``text/plain`` robots body.

    """
    lines = [
        "# GPX Explorer by Snowdesk: see a GPX ski day or tour on a map of the Alps.",
        "",
        "User-agent: *",
        "Allow: /",
        *(f"Disallow: {path}" for path in _ROBOTS_DISALLOW),
        "",
        f"Sitemap: {request.build_absolute_uri(reverse('sitemap'))}",
        "",
    ]
    response = HttpResponse("\n".join(lines), content_type="text/plain; charset=utf-8")
    response["Cache-Control"] = "public, max-age=300"
    return response


@require_safe
def sitemap(request: HttpRequest) -> HttpResponse:
    """Serve the explorer host's ``/sitemap.xml``: its one page (SNOW-1564).

    Built by hand rather than with ``django.contrib.sitemaps``: there is one
    page and no queryset. The ``<loc>`` is the landing page's absolute URL
    on the request's host, as its canonical link is (``_page_context``).

    Args:
        request: The incoming request, on the explorer's host.

    Returns:
        The ``application/xml`` urlset, held by the edge for a day.

    """
    loc = escape(request.build_absolute_uri(reverse("landing")))
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"  <url><loc>{loc}</loc></url>\n"
        "</urlset>\n"
    )
    response = HttpResponse(body, content_type="application/xml")
    response["Cache-Control"] = "public, max-age=86400"
    return response
