"""
apps/suunto/services.py — Connecting, disconnecting and sending a route (SNOW-1535).

The views call these and nothing else; each takes its ``SuuntoClient`` as an
argument (a fresh one by default) so a test hands in a mock.

* ``has_connection(user)`` — whether a reader has Suunto connected. The
  route menu asks it to choose between Connect Suunto and Send to Suunto,
  which is why it is the one function ``apps.routes`` imports from here.
* ``connect(user, tokens)`` — store, or replace, a reader's connection after
  the OAuth callback. Since SNOW-1652 it turns the workout import on and
  counts from now (``import_since``), and takes the Suunto account from
  any other reader who had it: one Suunto account, one reader, so a
  workout webhook naming it finds one connection. The latest connect wins.
* ``set_import_enabled(connection, enabled)`` (SNOW-1652) — the "Bring in
  my tours" switch; turning it back on counts from then.
* ``disconnect(connection)`` — revoke at Suunto, best effort, and delete.
* ``send_route(connection, route)`` — upload a route.
* ``with_fresh_token(connection, call)`` (SNOW-1652) — run one Suunto call
  under the token rules below; ``send_route`` and the workout import both
  go through it.

THE FILE SENT IS THE FILE DOWNLOAD GPX GIVES. The body is
``apps.routes.services.gpx_export.build_gpx(route)``, whose ``<metadata>``
and ``<trk>`` names are the route's own label (its name, else its file's
name), which is the name the Suunto app lists it under. One adjustment: a
route with neither, which Snowdesk shows as "Untitled route", is exported
by ``build_gpx`` as ``route-<uuid>``; the copy sent to Suunto carries the
name the reader sees instead. Download GPX is unchanged.

TOKENS. A call refreshes at most once: first when the stored access token
has expired, otherwise when Suunto answers 401, then retries once. The
refresh locks the row, so concurrent sends never spend a rotated refresh
token twice.
Refreshed tokens are saved, and the username Suunto reports with them
unless it is blank or another connection holds it (then the old one is
kept and a warning logged; only ``connect`` moves a username). When
Suunto refuses the refresh token itself — or the stored tokens cannot be
decrypted, because the key was rotated —
the connection is deleted and ``SuuntoAuthExpired`` raised, so the Settings
row and the route menu both go back to "connect". Any other failure
(``SuuntoError``: an outage, a timeout, a refused upload) leaves the
connection alone so the reader can try again.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, TypeVar

# ``escape`` only writes XML and parses nothing; the defusedxml rule fires on
# any ``xml.*`` import. Same suppression as apps.routes.services.gpx_export.
# nosemgrep: python.lang.security.use-defused-xml.use-defused-xml
from xml.sax.saxutils import escape

from django.db import transaction
from django.http import HttpRequest
from django.utils import timezone
from django.utils.translation import gettext
from waffle import flag_is_active

from apps.routes.services.gpx_export import build_gpx
from apps.routes.services.track_render import recording_label
from apps.suunto.client import SuuntoAuthExpired, SuuntoClient, SuuntoTokens
from apps.suunto.crypto import TokenDecryptionError
from apps.suunto.models import SuuntoConnection

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from apps.routes.models import Route

logger = logging.getLogger(__name__)

_Answer = TypeVar("_Answer")


def suunto_enabled(request: HttpRequest) -> bool:
    """Return whether the Suunto feature is on for this request.

    Here rather than in the views so ``apps.routes`` reads it without
    importing a view module.

    Args:
        request: The incoming request.

    Returns:
        True when the ``suunto_route_sync`` flag covers it.

    """
    # The literal name, not a constant: tests/core/services/
    # test_waffle_manifest_call_sites.py finds call sites by their literal.
    return bool(flag_is_active(request, "suunto_route_sync"))


def workout_import_enabled(request: HttpRequest) -> bool:
    """Return whether the workout import's switch is on offer (SNOW-1652).

    Args:
        request: The incoming request.

    Returns:
        True when the ``suunto_workout_import`` flag covers it.

    """
    # The literal name, as suunto_enabled's: the manifest guard reads it.
    return bool(flag_is_active(request, "suunto_workout_import"))


def has_connection(user: "User | Any") -> bool:
    """Return whether ``user`` has a Suunto account connected.

    Args:
        user: The request's user; anonymous is never connected.

    Returns:
        True when a ``SuuntoConnection`` exists for them.

    """
    return SuuntoConnection.objects.for_user(user).exists()


def connect(user: "User", tokens: SuuntoTokens) -> SuuntoConnection:
    """Store a reader's Suunto tokens, replacing any earlier connection.

    SNOW-1652: the workout import is turned on and counts from now, and a
    Suunto account another reader had connected is theirs no longer: that
    connection is deleted, so the account links to one reader.

    Args:
        user: The signed-in reader.
        tokens: What the code exchange returned.

    Returns:
        The saved connection.

    """
    username = tokens.username[:150]
    with transaction.atomic():
        if username:
            taken = SuuntoConnection.objects.filter(username=username).exclude(
                user=user
            )
            for other in taken.only("user_id"):
                logger.info(
                    "suunto: user %s connected the Suunto account user %s had; "
                    "theirs is removed",
                    user.pk,
                    other.user_id,
                )
            taken.delete()
        connection = SuuntoConnection.objects.for_user(user).first()
        if connection is None:
            connection = SuuntoConnection(user=user)
        connection.access_token = tokens.access_token
        connection.refresh_token = tokens.refresh_token
        connection.expires_at = tokens.expires_at
        connection.username = username
        connection.import_enabled = True
        connection.import_since = timezone.now()
        connection.save()
    logger.info("suunto: user %s connected", user.pk)
    return connection


def set_import_enabled(connection: SuuntoConnection, enabled: bool) -> None:
    """Turn the "Bring in my tours" switch on or off (SNOW-1652).

    Turning it on from off counts from now: workouts recorded while it was
    off never come in, as nothing before connecting does.

    Args:
        connection: The reader's connection.
        enabled: The switch's new state.

    """
    update_fields = ["import_enabled", "updated_at"]
    if enabled and not connection.import_enabled:
        connection.import_since = timezone.now()
        update_fields.append("import_since")
    connection.import_enabled = enabled
    connection.save(update_fields=update_fields)
    logger.info(
        "suunto: user %s turned the workout import %s",
        connection.user_id,
        "on" if enabled else "off",
    )


def disconnect(
    connection: SuuntoConnection, client: SuuntoClient | None = None
) -> None:
    """Revoke a connection at Suunto, best effort, and delete it.

    Args:
        connection: The reader's connection.
        client: The Suunto client; a new one by default.

    """
    client = client or SuuntoClient()
    try:
        access = connection.access_token
    except TokenDecryptionError:
        access = ""
    if access:
        client.deauthorize(access)
    user_id = connection.user_id
    connection.delete()
    logger.info("suunto: user %s disconnected", user_id)


def suunto_gpx(route: "Route") -> str:
    """Return the GPX document sent to Suunto for ``route``.

    ``build_gpx``'s document, with an untitled route named as the reader
    sees it (see the module header).

    Args:
        route: The route.

    Returns:
        The GPX document.

    """
    document = build_gpx(route)
    if recording_label(route):
        return document
    fallback = escape(f"route-{route.uuid}")
    shown = escape(gettext("Untitled route"))
    return document.replace(f"<name>{fallback}</name>", f"<name>{shown}</name>")


def _expire(connection: SuuntoConnection, reason: str) -> SuuntoAuthExpired:
    """Delete a connection Suunto no longer honours and return the error.

    Args:
        connection: The connection.
        reason: What gave out, for the log.

    Returns:
        The exception for the caller to raise.

    """
    logger.info("suunto: user %s connection removed: %s", connection.user_id, reason)
    connection.delete()
    return SuuntoAuthExpired(f"Suunto connection removed: {reason}.")


class _RefreshRefused(Exception):
    """Suunto will not refresh this connection; it must be deleted."""


def _refresh(connection: SuuntoConnection, client: SuuntoClient) -> str:
    """Refresh a connection's tokens, save them, and return the new access.

    Args:
        connection: The connection.
        client: The Suunto client.

    Returns:
        The new access token.

    Raises:
        SuuntoAuthExpired: Suunto refused the refresh token, or it cannot be
            decrypted; the connection has been deleted.
        SuuntoError: Suunto could not be reached; the connection is kept.

    """
    # The row is locked for the refresh, so two sends that both find the
    # token expired refresh it once between them. Without the lock, the
    # second would present a refresh token Suunto has already rotated, be
    # refused, and delete a connection that is in fact fine.
    try:
        with transaction.atomic():
            return _refresh_under_lock(connection, client)
    except _RefreshRefused as refused:
        # Deleted only now, outside the transaction the exception rolled back.
        raise _expire(connection, str(refused)) from None


def _refresh_under_lock(connection: SuuntoConnection, client: SuuntoClient) -> str:
    """Lock the connection's row, then refresh it unless another send has.

    Args:
        connection: The connection.
        client: The Suunto client.

    Returns:
        The access token to use.

    Raises:
        _RefreshRefused: The refresh token was refused or is unreadable.
        SuuntoAuthExpired: The connection was removed meanwhile.
        SuuntoError: Suunto could not be reached; the connection is kept.

    """
    locked = (
        SuuntoConnection.objects.select_for_update().filter(pk=connection.pk).first()
    )
    if locked is None:
        raise SuuntoAuthExpired("Suunto connection already removed.")
    if locked.refresh_token_encrypted != connection.refresh_token_encrypted:
        # Another request refreshed while this one waited: use its tokens.
        connection.refresh_from_db()
        try:
            return connection.access_token
        except TokenDecryptionError:
            raise _RefreshRefused("stored access token unreadable") from None
    return _refresh_locked(connection, client)


def _refresh_locked(connection: SuuntoConnection, client: SuuntoClient) -> str:
    """Refresh a connection whose row the caller holds locked.

    Args:
        connection: The connection.
        client: The Suunto client.

    Returns:
        The new access token.

    Raises:
        _RefreshRefused: Suunto refused the refresh token, or it cannot be
            decrypted.
        SuuntoError: Suunto could not be reached; the connection is kept.

    """
    try:
        refresh_token = connection.refresh_token
    except TokenDecryptionError:
        raise _RefreshRefused("stored refresh token unreadable") from None
    try:
        tokens = client.refresh(refresh_token)
    except SuuntoAuthExpired:
        raise _RefreshRefused("refresh refused") from None
    connection.access_token = tokens.access_token
    connection.refresh_token = tokens.refresh_token
    connection.expires_at = tokens.expires_at
    update_fields = [
        "access_token_encrypted",
        "refresh_token_encrypted",
        "expires_at",
        "updated_at",
    ]
    if _username_may_change(connection, tokens.username[:150]):
        connection.username = tokens.username[:150]
        update_fields.append("username")
    connection.save(update_fields=update_fields)
    return tokens.access_token


def _username_may_change(connection: SuuntoConnection, username: str) -> bool:
    """Return whether a refresh may set ``connection.username`` to ``username``.

    Only a non-blank, different name that no other connection holds: the
    unique constraint would otherwise fail the save and lose the new
    tokens. A name another reader holds is left to ``connect``, which
    moves it deliberately; a refresh keeps the old one and says so.

    Args:
        connection: The connection being refreshed.
        username: The username Suunto reported, already truncated.

    Returns:
        True when the username should be saved.

    """
    if not username or username == connection.username:
        return False
    if (
        SuuntoConnection.objects.filter(username=username)
        .exclude(pk=connection.pk)
        .exists()
    ):
        logger.warning(
            "suunto: refresh for user %s named a username another "
            "connection holds; keeping the old one",
            connection.user_id,
        )
        return False
    return True


def send_route(
    connection: SuuntoConnection,
    route: "Route",
    client: SuuntoClient | None = None,
) -> dict[str, Any]:
    """Upload ``route`` to the reader's Suunto library.

    Args:
        connection: The reader's connection.
        route: One of the reader's own routes.
        client: The Suunto client; a new one by default.

    Returns:
        Suunto's answer to the import.

    Raises:
        SuuntoAuthExpired: The reader must connect again; the connection
            has been deleted.
        SuuntoError: The send failed and may be retried.

    """
    client = client or SuuntoClient()
    document = suunto_gpx(route)
    answer = with_fresh_token(
        connection,
        lambda access: client.import_route(access, document),
        client=client,
        what="import",
    )
    logger.info("suunto: user %s sent route %s", connection.user_id, route.pk)
    return answer


def with_fresh_token(
    connection: SuuntoConnection,
    call: Callable[[str], _Answer],
    *,
    client: SuuntoClient | None = None,
    what: str = "call",
) -> _Answer:
    """Run ``call`` with a working access token, refreshing at most once.

    First when the stored token has expired, otherwise when ``call``
    answers 401, then retries once (see the module header). Extracted from
    ``send_route`` (SNOW-1652) so the workout import keeps the same rules.

    Args:
        connection: The reader's connection.
        call: The Suunto call, given the access token.
        client: The Suunto client the refresh uses; a new one by default.
        what: The call's name, for the log.

    Returns:
        ``call``'s answer.

    Raises:
        SuuntoAuthExpired: The reader must connect again; the connection
            has been deleted.
        SuuntoError: The call failed and may be retried.

    """
    client = client or SuuntoClient()
    refreshed = connection.is_expired
    if refreshed:
        access = _refresh(connection, client)
    else:
        try:
            access = connection.access_token
        except TokenDecryptionError:
            raise _expire(connection, "stored access token unreadable") from None

    try:
        return call(access)
    except SuuntoAuthExpired:
        # One refresh per call. A 401 on a token Suunto has just issued
        # means the reader's consent is gone, not that it is stale.
        if refreshed:
            raise _expire(connection, f"{what} refused after refresh") from None
        access = _refresh(connection, client)
        try:
            return call(access)
        except SuuntoAuthExpired:
            raise _expire(connection, f"{what} refused after refresh") from None
