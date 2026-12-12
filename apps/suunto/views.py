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
- ``suunto_import_toggle`` (POST, HTMX) — the "Bring in my tours" switch
  under the Settings row, behind both flags; answers the row.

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
from urllib.parse import urlencode
from uuid import UUID

from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from django_ratelimit.decorators import ratelimit

from apps.accounts.services.time_zone import DEFAULT_ZONE, account_zone
from apps.core.decorators import require_htmx
from apps.routes.models import Route
from apps.suunto import services, workout_import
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


def _sign_in_redirect() -> HttpResponseRedirect:
    """Send a signed-out visitor to sign in, coming back to Settings."""
    query = urlencode({"next": reverse("accounts:settings")})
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
    """Turn "Bring in my tours" on or off and answer the row (SNOW-1652).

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
