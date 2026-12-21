"""
apps/suunto/views.py — Connect, callback, disconnect, send, and workouts in.

Four views from SNOW-1535, every one behind the ``suunto_route_sync``
waffle flag: a request the flag does not cover gets a 404, as though the
feature did not exist. Two from SNOW-1652, for Suunto workouts arriving as
trips, listed after them.

- ``suunto_connect`` (GET) — a plain navigation from Settings → Connected
  devices. Holds a fresh ``state`` nonce in the session and redirects to
  Suunto's consent page. A signed-out visitor is sent to sign in first.
- ``suunto_callback`` (GET) — where Suunto sends the reader back. Checks
  ``state`` against the session (400 when missing or wrong: the request
  did not start here), exchanges the code, stores the connection and
  redirects to Settings' Connected devices. A reader who declined at
  Suunto (``?error=``) goes back to Settings unconnected.
- ``suunto_disconnect`` (POST, HTMX) — revokes and deletes the reader's
  connection and answers the Settings row in its not-connected state.
- ``suunto_send`` (POST, HTMX, rate-limited) — sends one of the reader's
  own routes and answers a toast: "Sent to Suunto", "Not sent. Try
  again.", or, when Suunto no longer accepts the reader's sign-in (the
  connection has been deleted), "Not sent. Connect Suunto again." with a
  link to Settings. Every outcome is a 200, because htmx swaps only a 2xx
  and the toast is the answer either way.

SNOW-1652:

- ``suunto_webhook`` (POST, csrf-exempt) — Suunto's workout notification.
  Answers 413 for a body over 16 KiB and 429 past a per-IP rate, both
  before the body is read, and 401 unless ``X-HMAC-SHA256-Signature`` is
  the HMAC of the body, else 200, whatever it then does: the import, if
  wanted, is enqueued (``apps.suunto.workout_import.handle_notification``)
  and never awaited.
  Not flag-gated, since there is no request user; it is inert for a
  reader without the switch on, and the task checks the flag.
- ``suunto_import_toggle`` (POST, HTMX) — the "Import new trips" switch
  under the Settings row, behind both flags; answers the row.

SNOW-1670, "Import old trips", behind the same two flags (404 outside
them); a signed-out visitor is sent to sign in, a reader with no
connection to Settings' Connected devices:

- ``suunto_older`` (GET) — the page. Twelve months of the reader's snow
  workouts from Suunto's list (``workout_import.older_workouts``), newest
  first, grouped by month in the reader's zone, each with a tick box; one
  already in Snowdesk shows "✓ In Snowdesk" and cannot be ticked. A
  refused sign-in sends the reader to Settings, where the connection now
  shows as gone; any other Suunto failure renders an error line.
- ``suunto_older_page`` (GET, HTMX) — "Show older": the next twelve
  months before ``?until=`` (epoch ms), and a fresh button, until the
  window reaches ``workout_import.OLDER_FLOOR``.
- ``suunto_older_route`` (GET, HTMX, rate-limited; SNOW-1717) — a row's
  chevron: the route of the workout ``?workout=`` names, by the same
  signed token its tick box carries (400 when bad or expired). Answers the
  map's payload, "No route recorded", or the error line
  (``workout_import.workout_line``). Ticks and imports nothing.
- ``suunto_older_import`` (POST, a plain form) — "Import N". Each tick box
  carries a ``TimestampSigner`` token over its workout key, salted with
  the reader's pk, so the post can name only workouts this page listed
  for this reader. Bad tokens are dropped, more than 50 refused with 400,
  keys already in as a live trip skipped; the rest are queued
  (``workout_import.queue_chosen``) and the reader lands on their trips
  with ``?importing=<n>``.

The send runs on the request path, not on the task worker: it is one small
upload the reader is waiting on, the client's timeout is short, and the
view is rate-limited. Invariant 3 is about subscription email only.

The two HTMX views are owner-scoped like apps.routes': another reader's
route uuid is a 404, never a 403.
"""

from __future__ import annotations

import json
import logging
import secrets
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from urllib.parse import urlencode
from uuid import UUID
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.signing import BadSignature, TimestampSigner
from django.http import (
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseRedirect,
)
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import number_format
from django.utils.translation import gettext
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from django_ratelimit.decorators import ratelimit

from apps.accounts.services.time_zone import DEFAULT_ZONE, account_zone
from apps.core.decorators import require_htmx
from apps.core.durations import split_hours_minutes
from apps.public.map_shared import basemap_context
from apps.routes.models import Route
from apps.suunto import services, workout_import
from apps.suunto.activities import SNOW_ACTIVITY_NAMES
from apps.suunto.client import SuuntoAuthExpired, SuuntoClient, SuuntoError
from apps.suunto.models import SuuntoConnection
from apps.suunto.services import suunto_enabled, workout_import_enabled

logger = logging.getLogger(__name__)


# The session key holding the OAuth ``state`` nonce between connect and
# callback. One at a time: starting a second connect replaces it.
_STATE_SESSION_KEY = "suunto_oauth_state"

# Sends per reader per minute. As route_create's upload budget: each one is
# an outbound call on the request path, and nobody sends ten routes a minute.
_SEND_RATE = "10/m"

# The largest webhook body taken. A notification is a few hundred bytes;
# anything far bigger is refused before it is read.
_WEBHOOK_MAX_BYTES = 16 * 1024

# Webhook posts per sending IP per minute. Suunto's servers send them all,
# so the budget is generous; it only caps a flood from one address.
_WEBHOOK_RATE = "120/m"

# SNOW-1670: "Import old trips" loads per reader per minute. Each one pages
# through Suunto's workout list on the request path; nobody reads twenty
# years of workouts a minute, so the budget only stops a hammered button
# from draining Suunto's quota.
_OLDER_RATE = "20/m"

# SNOW-1717: routes opened per reader per minute. Each one not yet cached
# downloads a FIT on the request path.
_OLDER_ROUTE_RATE = "20/m"

# SNOW-1670: how long a tick box's signed workout key is good for. A page
# left open overnight and then posted lists its workouts again.
_OLDER_TOKEN_MAX_AGE_S = 24 * 60 * 60

# SNOW-1670: the most workouts one "Import N" may name; more is a 400.
OLDER_MAX_CHOSEN = 50

# SNOW-1670: the tick boxes' field name.
_OLDER_FIELD = "workout"

# Where the toast's outcome is named; the template maps each to its copy.
SENT = "sent"
FAILED = "failed"
EXPIRED = "expired"


def _require_flag(request: HttpRequest) -> None:
    """Raise 404 when the flag does not cover ``request``.

    Args:
        request: The incoming request.

    Raises:
        Http404: The feature is off for this request.

    """
    if not suunto_enabled(request):
        raise Http404("Not found.")


def _devices_url() -> str:
    """Return Settings' Connected devices group, by its anchor."""
    return f"{reverse('accounts:settings')}#devices"


def _htmx_redirect(url: str) -> HttpResponse:
    """Answer an HTMX request by sending the whole page to ``url``.

    Args:
        url: Where to go.

    Returns:
        An empty 204 carrying ``HX-Redirect``.

    """
    response = HttpResponse(status=204)
    response["HX-Redirect"] = url
    return response


def _sign_in_redirect(next_url: str | None = None) -> HttpResponseRedirect:
    """Send a signed-out visitor to sign in, coming back to ``next_url``.

    Args:
        next_url: Where to come back to; Settings by default.

    Returns:
        A redirect to sign-in.

    """
    query = urlencode({"next": next_url or reverse("accounts:settings")})
    return HttpResponseRedirect(f"{reverse('accounts:sign_in')}?{query}")


def _redirect_uri(request: HttpRequest) -> str:
    """Return the absolute callback URL Suunto sends the reader back to.

    Args:
        request: The incoming request.

    Returns:
        The callback's absolute URL on this host.

    """
    return request.build_absolute_uri(reverse("suunto:callback"))


@require_GET
def suunto_connect(request: HttpRequest) -> HttpResponse:
    """Send the reader to Suunto to let Snowdesk in.

    Args:
        request: The incoming GET.

    Returns:
        A redirect to Suunto's consent page, or to sign-in.

    """
    _require_flag(request)
    if not request.user.is_authenticated:
        return _sign_in_redirect()
    if not (
        settings.SUUNTO_CLIENT_ID
        and settings.SUUNTO_CLIENT_SECRET
        and settings.SUUNTO_TOKEN_ENCRYPTION_KEY
    ):
        # Checked here, before the reader spends a code at Suunto that the
        # callback could not then store.
        logger.error("suunto: connect refused, credentials are not configured")
        return HttpResponseRedirect(_devices_url())
    state = secrets.token_urlsafe(32)
    request.session[_STATE_SESSION_KEY] = state
    url = SuuntoClient().authorize_url(_redirect_uri(request), state)
    return HttpResponseRedirect(url)


@require_GET
def suunto_callback(request: HttpRequest) -> HttpResponse:
    """Finish connecting: check ``state``, exchange the code, store tokens.

    Errors:
        400 — ``state`` missing, not this session's, or no ``code``.
        404 — the flag is off.

    Args:
        request: Suunto's redirect back, carrying ``code`` and ``state`` (or
            ``error``).

    Returns:
        A redirect to Settings' Connected devices, or to sign-in.

    """
    _require_flag(request)
    if not request.user.is_authenticated:
        return _sign_in_redirect()

    expected = request.session.pop(_STATE_SESSION_KEY, None)
    if request.GET.get("error"):
        # The reader declined at Suunto, or Suunto could not ask them. Not
        # an attack and not a fault: back to where they started.
        logger.info(
            "suunto: user %s returned without connecting: %s",
            request.user.pk,
            # repr, so a crafted value cannot forge a log line.
            repr(request.GET.get("error", "")[:100]),
        )
        return HttpResponseRedirect(_devices_url())

    state = request.GET.get("state", "")
    if not expected or not state or not secrets.compare_digest(state, expected):
        logger.warning("suunto: callback with a bad state for user %s", request.user.pk)
        return HttpResponse("This sign-in link is not valid.", status=400)
    code = request.GET.get("code", "")
    if not code:
        return HttpResponse("Suunto sent no authorisation code.", status=400)

    try:
        tokens = SuuntoClient().exchange_code(code, _redirect_uri(request))
    except SuuntoError:
        logger.warning("suunto: code exchange failed for user %s", request.user.pk)
        return HttpResponseRedirect(_devices_url())
    services.connect(request.user, tokens)
    return HttpResponseRedirect(_devices_url())


@require_htmx
@require_POST
def suunto_disconnect(request: HttpRequest) -> HttpResponse:
    """Disconnect the reader's Suunto account and answer the row, unconnected.

    Idempotent: with no connection to remove, the answer is the same row.

    Errors:
        400 — non-HTMX request.
        403 — anonymous request.
        404 — the flag is off.

    Args:
        request: The HTMX POST from the Settings row.

    Returns:
        ``suunto/partials/_devices_row.html`` with no connection.

    """
    _require_flag(request)
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)
    connection = SuuntoConnection.objects.for_user(request.user).first()
    if connection is not None:
        services.disconnect(connection)
    return render(
        request,
        "suunto/partials/_devices_row.html",
        {"suunto_connection": None, "suunto_import_offered": False},
    )


@require_htmx
@require_POST
@ratelimit(key="user", rate=_SEND_RATE, block=False)
def suunto_send(request: HttpRequest, uuid: UUID) -> HttpResponse:
    """Send one of the reader's routes to Suunto and answer a toast.

    Errors:
        400 — non-HTMX request.
        403 — anonymous request.
        404 — the flag is off, or the route is not the reader's.

    Rate-limited, or with no connection left, the answer is still a toast:
    "Not sent. Try again." or "Not sent. Connect Suunto again."

    Args:
        request: The HTMX POST from the route menu.
        uuid: The route's uuid.

    Returns:
        ``suunto/partials/_send_toast.html`` naming the outcome.

    """
    _require_flag(request)
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)
    # After the auth check: the limiter keys on ``user``, as route_create's.
    if getattr(request, "limited", False):
        # A toast, at 200, because htmx swaps only a 2xx and the reader
        # would otherwise see nothing happen.
        return _send_toast(request, FAILED)
    try:
        route = Route.objects.for_user(request.user).get(uuid=uuid)
    except Route.DoesNotExist:
        return HttpResponse("Route not found.", status=404)
    connection = SuuntoConnection.objects.for_user(request.user).first()
    if connection is None:
        # The menu was drawn while connected and Suunto has since been
        # disconnected (in Settings, or by an expired sign-in): say so.
        return _send_toast(request, EXPIRED)

    try:
        services.send_route(connection, route)
    except SuuntoAuthExpired:
        outcome = EXPIRED
    except SuuntoError:
        outcome = FAILED
    else:
        outcome = SENT
    return _send_toast(request, outcome)


def _send_toast(request: HttpRequest, outcome: str) -> HttpResponse:
    """Render the send toast naming ``outcome``.

    Args:
        request: The send request.
        outcome: ``SENT``, ``FAILED`` or ``EXPIRED``.

    Returns:
        ``suunto/partials/_send_toast.html``, at 200.

    """
    return render(
        request,
        "suunto/partials/_send_toast.html",
        {"outcome": outcome, "devices_url": _devices_url()},
    )


def _reader_zone(request: HttpRequest) -> str:
    """Return the IANA zone the reader's times are shown in.

    The account's saved zone (SNOW-1551), else Swiss time, as the Today
    page's cards name theirs; a user with no account gets Swiss time too.

    Args:
        request: A request from a signed-in user.

    Returns:
        The zone's name, for the template's ``timezone`` filter.

    """
    account = getattr(request.user, "account", None)
    return account_zone(account).key if account is not None else DEFAULT_ZONE


def devices_context(request: HttpRequest) -> dict[str, object]:
    """Return what Settings' Connected devices group renders from.

    Called by ``apps.accounts.views._settings_context``. Empty when the flag
    is off, so the group does not render at all.

    Args:
        request: The settings request, from a signed-in user.

    Returns:
        ``suunto_devices_enabled``, the reader's ``suunto_connection``
        (None when unconnected; it carries the switch's state and the last
        import time, SNOW-1652), ``suunto_import_offered``, whether the
        ``suunto_workout_import`` flag shows the switch, and ``suunto_zone``,
        the zone the last import time is shown in; or an empty dict.

    """
    if not suunto_enabled(request):
        return {}
    return {
        "suunto_devices_enabled": True,
        "suunto_connection": SuuntoConnection.objects.for_user(request.user).first(),
        "suunto_import_offered": workout_import_enabled(request),
        "suunto_zone": _reader_zone(request),
    }


def _content_length(request: HttpRequest) -> int:
    """Return the request's declared body length, 0 when absent or unreadable.

    Args:
        request: The incoming request.

    Returns:
        ``CONTENT_LENGTH`` as a number of bytes.

    """
    try:
        return int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        return 0


# Suunto's server posts the notification with no session and no CSRF token;
# the HMAC signature over the raw body is the authentication.
# nosemgrep: python.django.security.audit.csrf-exempt.no-csrf-exempt
@csrf_exempt
@require_POST
@ratelimit(key="ip", rate=_WEBHOOK_RATE, method="POST", block=False)
def suunto_webhook(request: HttpRequest) -> HttpResponse:
    """Take Suunto's workout notification and queue the import (SNOW-1652).

    CSRF-exempt: Suunto's server posts it, with no session, and the
    signature is the authentication. Nothing here calls Suunto, so the
    answer is quick. The size and rate checks come before the body is
    read.

    Errors:
        401 — the signature is missing or wrong, or no secret is set.
        405 — not a POST.
        413 — the declared body is over 16 KiB.
        429 — too many posts from one IP.

    Args:
        request: Suunto's POST, a JSON body signed in
            ``X-HMAC-SHA256-Signature``.

    Returns:
        An empty 200 once the signature checks, whether or not the
        workout is wanted, so Suunto does not retry a deliberate drop.

    """
    if getattr(request, "limited", False):
        logger.warning("suunto: webhook rate-limited")
        return HttpResponse(status=429)
    if _content_length(request) > _WEBHOOK_MAX_BYTES:
        logger.warning("suunto: webhook body over the size limit")
        return HttpResponse(status=413)
    signature = request.headers.get(workout_import.SIGNATURE_HEADER, "")
    if not workout_import.valid_signature(request.body, signature):
        logger.warning("suunto: webhook with a bad or missing signature")
        return HttpResponse(status=401)
    try:
        payload = json.loads(request.body)
    except ValueError:
        logger.warning("suunto: signed webhook body was not JSON")
        return HttpResponse(status=200)
    workout_import.handle_notification(payload)
    return HttpResponse(status=200)


@require_htmx
@require_POST
def suunto_import_toggle(request: HttpRequest) -> HttpResponse:
    """Turn "Import new trips" on or off and answer the row (SNOW-1652).

    The switch posts ``import_enabled=on`` when on and nothing when off,
    as a checkbox does. With no connection the answer is the row,
    unconnected.

    Errors:
        400 — non-HTMX request.
        403 — anonymous request.
        404 — either flag is off.

    Args:
        request: The HTMX POST from the switch.

    Returns:
        ``suunto/partials/_devices_row.html``.

    """
    _require_flag(request)
    if not workout_import_enabled(request):
        raise Http404("Not found.")
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)
    connection = SuuntoConnection.objects.for_user(request.user).first()
    if connection is not None:
        services.set_import_enabled(
            connection, request.POST.get("import_enabled") == "on"
        )
    return render(
        request,
        "suunto/partials/_devices_row.html",
        {
            "suunto_connection": connection,
            "suunto_import_offered": True,
            "suunto_zone": _reader_zone(request),
        },
    )


# ---------------------------------------------------------------------------
# Import old trips (SNOW-1670)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _OlderRow:
    """One workout row in "Import old trips", ready to render.

    Attributes:
        key: Suunto's workout key.
        value: The tick box's value, the key signed for this reader.
        day: The day it started, in the reader's zone.
        figures: "14.2km · 1610m ↑ · 6h05m", each part left out when
            Suunto's list does not give it.
        sport: The snow sport's name, or "" for an id with no name.
        in_snowdesk: Already in as a trip; it cannot be ticked.

    """

    key: str
    value: str
    day: date
    figures: str
    sport: str
    in_snowdesk: bool


@dataclass(frozen=True)
class _OlderMonth:
    """One month's rows, newest first.

    Attributes:
        first: The month's first day, for its "December 2026" heading.
        rows: Its workouts.

    """

    first: date
    rows: list[_OlderRow]


def _older_signer(request: HttpRequest) -> TimestampSigner:
    """Return the signer for the reader's tick boxes.

    Salted with the reader's pk, so a token taken from one reader's page
    is refused on another's post.

    Args:
        request: A request from a signed-in reader.

    Returns:
        The signer.

    """
    return TimestampSigner(salt=f"suunto-older:{request.user.pk}")


def _older_figures(workout: workout_import.OlderWorkout) -> str:
    """Return a workout's figures, as a past trip's row spells them.

    "14.2km · 1610m ↑ · 6h05m", with the same message ids and the same
    closed-up units (SNOW-830) as ``apps.trips.views._figures_line``.

    Args:
        workout: The workout, from Suunto's list.

    Returns:
        The line, or "" when Suunto gave none of the three.

    """
    parts: list[str] = []
    if workout.distance_m:
        km = number_format(workout.distance_m / 1000, 1)
        parts.append(gettext("%(km)skm") % {"km": km})
    if workout.ascent_m is not None:
        metres = number_format(round(workout.ascent_m), 0)
        parts.append(gettext("%(metres)sm ↑") % {"metres": metres})
    if workout.duration_s:
        split = split_hours_minutes(timedelta(seconds=workout.duration_s))
        if split is not None:
            parts.append(gettext("%(hours)sh%(minutes)sm") % split)
    return " · ".join(parts)


def _older_months(
    request: HttpRequest, workouts: list[workout_import.OlderWorkout]
) -> list[_OlderMonth]:
    """Group the workouts by month in the reader's zone, newest first.

    Args:
        request: A request from a signed-in reader.
        workouts: The workouts, newest first.

    Returns:
        The month groups.

    """
    zone = ZoneInfo(_reader_zone(request))
    signer = _older_signer(request)
    months: list[_OlderMonth] = []
    for workout in workouts:
        day = workout.started_at.astimezone(zone).date()
        first = day.replace(day=1)
        if not months or months[-1].first != first:
            months.append(_OlderMonth(first=first, rows=[]))
        months[-1].rows.append(
            _OlderRow(
                key=workout.key,
                value=signer.sign(workout.key),
                day=day,
                figures=_older_figures(workout),
                sport=str(SNOW_ACTIVITY_NAMES.get(workout.activity_id, "")),
                in_snowdesk=workout.in_snowdesk,
            )
        )
    return months


def _older_window(
    request: HttpRequest, connection: SuuntoConnection, until: datetime
) -> dict[str, object]:
    """Read one twelve-month window and return what the months partial renders.

    Args:
        request: A request from a signed-in reader.
        connection: The reader's connection.
        until: The window's end, aware.

    Returns:
        ``older_months``; ``older_since`` and ``older_until``, the window
        as dates in the reader's zone, for the empty line; and
        ``older_next_until``, the next window's ``?until=`` in epoch ms,
        or None at ``OLDER_FLOOR``.

    Raises:
        SuuntoAuthExpired: The reader must connect again; the connection
            has been deleted.
        SuuntoError: Suunto failed.

    """
    client = SuuntoClient()
    workouts = services.with_fresh_token(
        connection,
        lambda access: workout_import.older_workouts(connection, access, client, until),
        client=client,
        what="workout list",
    )
    since = workout_import.older_window_start(until)
    zone = ZoneInfo(_reader_zone(request))
    return {
        "older_months": _older_months(request, workouts),
        "older_since": since.astimezone(zone).date(),
        "older_until": until.astimezone(zone).date(),
        "older_next_until": (
            int(since.timestamp() * 1000)
            if since > workout_import.OLDER_FLOOR
            else None
        ),
    }


def _older_gate(
    request: HttpRequest, *, next_url: str | None = None
) -> SuuntoConnection | HttpResponse:
    """Apply "Import old trips"'s gates: the connection, or the answer.

    Args:
        request: The incoming request.
        next_url: Where sign-in comes back to.

    Returns:
        The reader's connection, or a redirect: to sign in when signed
        out, to Settings' Connected devices with no connection.

    Raises:
        Http404: Either flag is off.

    """
    _require_flag(request)
    if not workout_import_enabled(request):
        raise Http404("Not found.")
    if not request.user.is_authenticated:
        return _sign_in_redirect(next_url)
    connection = SuuntoConnection.objects.for_user(request.user).first()
    if connection is None:
        return HttpResponseRedirect(_devices_url())
    return connection


@require_GET
@ratelimit(key="user_or_ip", rate=_OLDER_RATE, block=False)
def suunto_older(request: HttpRequest) -> HttpResponse:
    """Render "Import old trips": the last twelve months of snow workouts.

    Errors:
        404 — either flag is off.

    Args:
        request: The incoming GET.

    Returns:
        ``suunto/older.html``; or a redirect to sign-in, or to Settings
        when there is no connection or Suunto refused the reader's
        sign-in.

    """
    gate = _older_gate(request, next_url=reverse("suunto:older"))
    if isinstance(gate, HttpResponse):
        return gate
    # SNOW-1717: the basemaps a row's map resolves the reader's choice from.
    context: dict[str, object] = {"older_error": False, **basemap_context()}
    if getattr(request, "limited", False):
        logger.warning("suunto: older list rate-limited for user %s", request.user.pk)
        context["older_error"] = True
        return render(request, "suunto/older.html", context)
    try:
        context.update(_older_window(request, gate, timezone.now()))
    except SuuntoAuthExpired:
        return HttpResponseRedirect(_devices_url())
    except SuuntoError:
        logger.warning("suunto: workout list failed for user %s", request.user.pk)
        context["older_error"] = True
    return render(request, "suunto/older.html", context)


def _until_from(raw: str) -> datetime | None:
    """Read "Show older"'s ``?until=``, epoch milliseconds.

    Args:
        raw: The parameter.

    Returns:
        The instant, or None when it is not a whole number after
        ``OLDER_FLOOR`` and no later than now.

    """
    try:
        millis = int(raw)
    except ValueError:
        return None
    try:
        until = datetime.fromtimestamp(millis / 1000, tz=UTC)
    except OverflowError, OSError, ValueError:
        return None
    if not workout_import.OLDER_FLOOR < until <= timezone.now():
        return None
    return until


@require_htmx
@require_GET
@ratelimit(key="user_or_ip", rate=_OLDER_RATE, block=False)
def suunto_older_page(request: HttpRequest) -> HttpResponse:
    """Answer "Show older": the twelve months before ``?until=``.

    Errors:
        400 — non-HTMX request, or ``until`` missing or out of range.
        404 — either flag is off.

    Args:
        request: The HTMX GET from the "Show older" button.

    Returns:
        ``suunto/partials/_older_months.html``: the month groups (or the
        window's "No snow trips" line) and a fresh button, or an error
        line and the same button to try again. With no connection, or a
        refused sign-in, an ``HX-Redirect`` to Settings.

    """
    gate = _older_gate(request, next_url=reverse("suunto:older"))
    if isinstance(gate, HttpResponse):
        return _htmx_redirect(gate["Location"])
    until = _until_from(request.GET.get("until", ""))
    if until is None:
        return HttpResponseBadRequest("Not a valid window.")
    try:
        if getattr(request, "limited", False):
            raise SuuntoError("Rate-limited before calling Suunto.")
        context = _older_window(request, gate, until)
    except SuuntoAuthExpired:
        return _htmx_redirect(_devices_url())
    except SuuntoError:
        logger.warning("suunto: workout list failed for user %s", request.user.pk)
        context = {
            "older_error": True,
            "older_months": [],
            "older_next_until": int(until.timestamp() * 1000),
        }
    return render(request, "suunto/partials/_older_months.html", context)


def _line_payload(line: workout_import.WorkoutLine) -> dict[str, object]:
    """Return what ``suunto_older_route_core.js`` draws a workout from.

    The trip page's payload shape (``apps.trips.views._trip_map_payload``)
    with no meeting point and no ``slope``: the terrain is not walked until
    the workout is imported.

    Args:
        line: A workout's route.

    Returns:
        A JSON-serialisable dict with ``route`` and ``bounds``.

    """
    return {
        "route": {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": line.geometry},
            # Omitted rather than empty: the drawing reads its presence.
            "properties": {"legs": line.legs} if line.legs else {},
        },
        "bounds": line.bounds,
    }


@require_htmx
@require_GET
@ratelimit(key="user_or_ip", rate=_OLDER_ROUTE_RATE, block=False)
def suunto_older_route(request: HttpRequest) -> HttpResponse:
    """Answer a row's chevron: the workout's route, for the map under it.

    Errors:
        400 — non-HTMX request, or ``workout`` missing, forged, another
            reader's or expired.
        404 — either flag is off.

    Args:
        request: The HTMX GET from the row's chevron, ``?workout=`` being
            the row's signed workout key.

    Returns:
        ``suunto/partials/_older_route.html``: the map, "No route
        recorded", or the error line. With no connection, or a refused
        sign-in, an ``HX-Redirect`` to Settings.

    """
    gate = _older_gate(request, next_url=reverse("suunto:older"))
    if isinstance(gate, HttpResponse):
        return _htmx_redirect(gate["Location"])
    try:
        key = _older_signer(request).unsign(
            request.GET.get(_OLDER_FIELD, ""), max_age=_OLDER_TOKEN_MAX_AGE_S
        )
    except BadSignature:
        return HttpResponseBadRequest("Not a listed workout.")
    context: dict[str, object] = {}
    try:
        if getattr(request, "limited", False):
            raise SuuntoError("Rate-limited before calling Suunto.")
        line = workout_import.workout_line(gate, key)
    except SuuntoAuthExpired:
        return _htmx_redirect(_devices_url())
    except SuuntoError as exc:
        logger.warning(
            "suunto: route of workout %s failed for user %s: %s",
            key,
            request.user.pk,
            exc,
        )
        context["route_error"] = True
    else:
        if line.has_track:
            context["route_payload"] = _line_payload(line)
    return render(request, "suunto/partials/_older_route.html", context)


@require_POST
def suunto_older_import(request: HttpRequest) -> HttpResponse:
    """Queue the workouts the reader ticked, then show their trips.

    Errors:
        400 — more than ``OLDER_MAX_CHOSEN`` tick boxes posted.
        404 — either flag is off.

    Args:
        request: The form post from "Import N".

    Returns:
        A redirect to ``trips:list?importing=<n>``, or back to the list
        when nothing was left to import; or to sign-in or Settings.

    """
    gate = _older_gate(request, next_url=reverse("suunto:older"))
    if isinstance(gate, HttpResponse):
        return gate
    values = request.POST.getlist(_OLDER_FIELD)
    if len(values) > OLDER_MAX_CHOSEN:
        return HttpResponseBadRequest("Too many workouts chosen at once.")
    signer = _older_signer(request)
    keys: list[str] = []
    for value in values:
        try:
            key = signer.unsign(value, max_age=_OLDER_TOKEN_MAX_AGE_S)
        except BadSignature:
            continue
        if key not in keys:
            keys.append(key)
    live = workout_import.live_import_keys(gate.user_id, keys) if keys else set()
    keys = [key for key in keys if key not in live]
    if not keys:
        return HttpResponseRedirect(reverse("suunto:older"))
    workout_import.queue_chosen(gate.pk, keys)
    logger.info(
        "suunto: %s chosen workouts queued for user %s", len(keys), gate.user_id
    )
    query = urlencode({"importing": len(keys)})
    return HttpResponseRedirect(f"{reverse('trips:list')}?{query}")
