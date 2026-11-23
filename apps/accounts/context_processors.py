"""
apps/accounts/context_processors.py — Template context processors for accounts.

Adds ``PWA_USER_ID`` so ``base.html`` can bake the signed-in user's public
identifier into a ``<meta>`` tag without reaching for ``request.user``
itself (SNOW-549), and ``ACCOUNT_TIME_ZONE``, the once-per-sign-in time-zone
notice's context (SNOW-1551).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ObjectDoesNotExist
from django.utils.functional import SimpleLazyObject

from apps.accounts.identity import request_identity
from apps.accounts.services.time_zone import account_zone, zone_label

if TYPE_CHECKING:
    from django.http import HttpRequest

logger = logging.getLogger(__name__)

# The session key that marks the notice as offered for this sign-in. Django
# cycles the session at every login, so a fresh sign-in starts without it.
TIME_ZONE_CHECKED_SESSION_KEY = "time_zone_checked"


def pwa_user_identity(request: HttpRequest) -> dict[str, Any]:
    """
    Inject the signed-in user's public identifier into every template.

    ``base.html`` renders this into ``<meta name="pwa-user-id">``, which the
    PWA reads as the mutation queue's principal — the binding SNOW-462
    added so queued mutations are discarded on account change
    (``static/js/mutation_queue.js``, ``db.js``, ``sw.js``,
    ``map_overlay_offline_cache.js``). Those consumers treat the value as
    an opaque string and only compare it for equality, so switching it from
    the sequential ``auth.User`` PK to ``Account.uuid`` (SNOW-549) needed no
    JS change.

    Empty for anonymous requests — ``db.js`` treats an empty tag as null.

    Args:
        request: The incoming HTTP request.

    Returns:
        ``{"PWA_USER_ID": str}`` — the account uuid, or ``""``.

    """
    return {"PWA_USER_ID": request_identity(request)}


def account_time_zone(request: HttpRequest) -> dict[str, Any]:
    """
    Inject the time-zone notice's context, once per sign-in (SNOW-1551).

    ``public/base.html`` includes ``accounts/partials/_time_zone_notice.html``
    when ``ACCOUNT_TIME_ZONE`` is truthy. It is truthy for a signed-in user
    with an Account whose session has no ``time_zone_checked`` yet, and
    reading it sets that flag, so the notice is included on the first page
    of a sign-in and on none after it.

    Lazy, the ``PWA_FIRST_LAUNCH`` way: only a template that reads it (the
    base shell) evaluates it, so a fragment rendered first — an HTMX
    partial, an email — neither pays a query nor uses up the session's
    notice. ``is_authenticated`` first, so an anonymous request reads no
    session key and runs no query; a signed-in user with no Account (staff)
    gets ``{}`` and the page carries no notice and no script.

    Args:
        request: The incoming HTTP request.

    Returns:
        ``{"ACCOUNT_TIME_ZONE": SimpleLazyObject}`` — ``{"saved_zone",
        "declined_zone", "saved_label"}`` when the notice applies, else ``{}``.

    """
    return {"ACCOUNT_TIME_ZONE": SimpleLazyObject(lambda: _time_zone_notice(request))}


def _time_zone_notice(request: HttpRequest) -> dict[str, str]:
    """Return the notice's context and mark the session, or ``{}``.

    Args:
        request: The incoming HTTP request.

    Returns:
        ``saved_zone``, ``declined_zone`` and ``saved_label``, or an empty
        dict when the notice does not apply.

    """
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {}
    session = getattr(request, "session", None)
    if session is None or session.get(TIME_ZONE_CHECKED_SESSION_KEY):
        return {}
    try:
        account = user.account
    except ObjectDoesNotExist:
        return {}
    session[TIME_ZONE_CHECKED_SESSION_KEY] = True
    return {
        "saved_zone": account.time_zone,
        "declined_zone": account.time_zone_declined,
        "saved_label": zone_label(account_zone(account).key),
    }
