"""
apps/suunto/services.py — Connecting, disconnecting and sending a route (SNOW-1535).

The views call these and nothing else; each takes its ``SuuntoClient`` as an
argument (a fresh one by default) so a test hands in a mock.

* ``has_connection(user)`` — whether a reader has Suunto connected. The
  route menu asks it to choose between Connect Suunto and Send to Suunto,
  which is why it is the one function ``apps.routes`` imports from here.
* ``connect(user, tokens)`` — store, or replace, a reader's connection after
  the OAuth callback.
* ``disconnect(connection)`` — revoke at Suunto, best effort, and delete.
* ``send_route(connection, route)`` — upload a route.

THE FILE SENT IS THE FILE DOWNLOAD GPX GIVES. The body is
``apps.routes.services.gpx_export.build_gpx(route)``, whose ``<metadata>``
and ``<trk>`` names are the route's own label (its name, else its file's
name), which is the name the Suunto app lists it under. One adjustment: a
route with neither, which Snowdesk shows as "Untitled route", is exported
by ``build_gpx`` as ``route-<uuid>``; the copy sent to Suunto carries the
name the reader sees instead. Download GPX is unchanged.

TOKENS. A send refreshes first when the stored access token has expired,
and refreshes once more if Suunto answers 401 anyway, then retries once.
Refreshed tokens are saved. When Suunto refuses the refresh token itself —
or the stored tokens cannot be decrypted, because the key was rotated —
the connection is deleted and ``SuuntoAuthExpired`` raised, so the Settings
row and the route menu both go back to "connect". Any other failure
(``SuuntoError``: an outage, a timeout, a refused upload) leaves the
connection alone so the reader can try again.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

# ``escape`` only writes XML and parses nothing; the defusedxml rule fires on
# any ``xml.*`` import. Same suppression as apps.routes.services.gpx_export.
# nosemgrep: python.lang.security.use-defused-xml.use-defused-xml
from xml.sax.saxutils import escape

from django.utils.translation import gettext

from apps.routes.services.gpx_export import build_gpx
from apps.routes.services.track_render import recording_label
from apps.suunto.client import SuuntoAuthExpired, SuuntoClient, SuuntoTokens
from apps.suunto.crypto import TokenDecryptionError
from apps.suunto.models import SuuntoConnection

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from apps.routes.models import Route

logger = logging.getLogger(__name__)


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

    Args:
        user: The signed-in reader.
        tokens: What the code exchange returned.

    Returns:
        The saved connection.

    """
    connection = SuuntoConnection.objects.for_user(user).first()
    if connection is None:
        connection = SuuntoConnection(user=user)
    connection.access_token = tokens.access_token
    connection.refresh_token = tokens.refresh_token
    connection.expires_at = tokens.expires_at
    connection.username = tokens.username[:150]
    connection.save()
    logger.info("suunto: user %s connected", user.pk)
    return connection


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
    try:
        refresh_token = connection.refresh_token
    except TokenDecryptionError:
        raise _expire(connection, "stored refresh token unreadable") from None
    try:
        tokens = client.refresh(refresh_token)
    except SuuntoAuthExpired:
        raise _expire(connection, "refresh refused") from None
    connection.access_token = tokens.access_token
    connection.refresh_token = tokens.refresh_token
    connection.expires_at = tokens.expires_at
    update_fields = [
        "access_token_encrypted",
        "refresh_token_encrypted",
        "expires_at",
        "updated_at",
    ]
    if tokens.username:
        connection.username = tokens.username[:150]
        update_fields.append("username")
    connection.save(update_fields=update_fields)
    return tokens.access_token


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

    if connection.is_expired:
        access = _refresh(connection, client)
    else:
        try:
            access = connection.access_token
        except TokenDecryptionError:
            raise _expire(connection, "stored access token unreadable") from None

    try:
        answer = client.import_route(access, document)
    except SuuntoAuthExpired:
        # One refresh and one retry. A second 401 on a token Suunto has just
        # issued means the reader's consent is gone, not that it is stale.
        access = _refresh(connection, client)
        try:
            answer = client.import_route(access, document)
        except SuuntoAuthExpired:
            raise _expire(connection, "import refused after refresh") from None

    logger.info("suunto: user %s sent route %s", connection.user_id, route.pk)
    return answer
