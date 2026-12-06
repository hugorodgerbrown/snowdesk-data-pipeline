"""
apps/accounts/services/alert_email.py — The bulletin alert email (SNOW-1327).

Email is the alerts fallback: it reaches an account with no push device,
and anyone who asked for both. ``send_alert_email`` sends synchronously and
says whether the message went (SNOW-1362). Its callers are the alert
delivery worker (``apps.bulletins.services.alerts._worker_deliver_alert``),
already a django-tasks task, which needs the result to settle the send log
as SENT or FAILED, and the operator's ``resend_bulletin_alert`` command
(SNOW-1493). Invariant 3 holds: no SMTP round-trip on the request path.
SMTP errors propagate to the caller, which records the alert as not
emailed.

Every message carries ``List-Unsubscribe`` with a signed, never-expiring
link and ``List-Unsubscribe-Post: List-Unsubscribe=One-Click`` (RFC 8058),
which Gmail and Yahoo require of bulk senders and which lets a mail client
offer its own unsubscribe button. Following the link sets the account's
``alert_email`` to NEVER; push alerts are untouched.

Sent from ``settings.ALERTS_FROM_EMAIL``, not the sign-in sender, so the
two reputations are separate (docs/alerts.md).

SNOW-1503: ``settings.ALERTS_REPLY_TO_EMAIL``, when set, is the Reply-To,
so answering an alert reaches the feedback mailbox; and every alert carries
a "Tell me what you think" link to /feedback/ whose ``from`` is the page
the alert opens. Empty (the default) adds no Reply-To, and
a reply goes to the From:.

SNOW-1552: the email names the day and every place. Its subject is
``alert_wording.email_subject``'s, a hidden preheader writes the inbox
preview (``alert_wording.email_preheader``), and each place has a row with
its level as a tile in its EAWS colour holding the figure ("2", "2−"),
then the place, its lead problem and, only when the level moved, the move
("up from Low"): "no change" is left out, since the email is short of
room on a phone. (SNOW-1576's alert icon beside each place gave way to the
tile, which says the same thing.) The
release time is written in the account's zone (``account_zone``, SNOW-1551)
with the Alps' clock after it when the two differ, and in the Alps' clock
alone while no zone is saved. Every message carries a fresh
``X-Entity-Ref-ID`` so Gmail never threads two issues together. A call
with no ``rows`` (a delivery task queued before SNOW-1552) renders the
earlier email: the title as subject, the body, "Open the bulletin".

SNOW-1575: ``snow_rows`` (``alert_wording.email_snow_rows``) add a line per
place where new snow is about to fall — "Verbier: 35 cm by Saturday.
Danger rising to 3." — under the bulletin rows, or alone in a powder-only
email, whose button opens the forecast; each leads with the same level
tile as a place's row. The account's alert email setting
decides whether it goes, as for every alert email.
"""

from __future__ import annotations

import datetime
import logging
import uuid
from typing import Any

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.http import urlencode
from django.utils.translation import gettext as _

from apps.accounts.logging_utils import mask_email
from apps.accounts.models import Account
from apps.accounts.services.time_zone import account_zone, valid_zone
from apps.accounts.services.token import (
    SALT_ALERT_UNSUBSCRIBE,
    generate_token,
    verify_token,
)
from apps.bulletins.services.alert_wording import ALERT_TZ, email_preheader

logger = logging.getLogger(__name__)

# The chip each danger level is drawn in: (fill, ink). The EAWS palette
# mirrored from src/css/main.css @theme (--color-eaws-<level> and
# --color-eaws-<level>-fg); an email cannot read the stylesheet, so the
# values are copied here, the one place the email keeps them. An unrated
# place takes --color-tag and --color-text-2.
CHIP_COLOURS: dict[str, tuple[str, str]] = {
    "low": ("#ccff66", "#1a1916"),
    "moderate": ("#ffff00", "#1a1916"),
    "considerable": ("#ff9900", "#1a1916"),
    "high": ("#ff0000", "#ffffff"),
    "very_high": ("#820100", "#ffffff"),
}
UNRATED_CHIP: tuple[str, str] = ("#f5f3ef", "#6b6860")

# The Snowdesk mark shown beside the wordmark: the production app icon.
MARK_PATH = "icons/pwa/icon-192.png"

# A new-snow line carries only its level (1–5), so its tile's colours are
# looked up through the level's CHIP_COLOURS key.
LEVEL_CLASSES: dict[int, str] = {
    1: "low",
    2: "moderate",
    3: "considerable",
    4: "high",
    5: "very_high",
}


def _absolute(path: str) -> str:
    """Return ``path`` on ``SITE_BASE_URL``."""
    base = getattr(settings, "SITE_BASE_URL", "http://localhost:8000").rstrip("/")
    return f"{base}{path}"


def _image_url(path: str) -> str:
    """Return the absolute URL of the static image at ``path``, unhashed.

    Not ``static()``: this email is sent by the task worker, whose headless
    build runs no ``collectstatic`` (``bin/build_headless.sh``), so in
    production it has no staticfiles manifest and ``static()`` raises for
    every file. The website serves each collected file under its own name
    as well as its hashed one, so the plain path loads in a mail client.

    Args:
        path: The file's path under ``STATIC_URL``, e.g. ``MARK_PATH``.

    Returns:
        The URL on ``SITE_BASE_URL``.

    """
    return _absolute(f"{settings.STATIC_URL.rstrip('/')}/{path}")


def unsubscribe_token(account: Account) -> str:
    """
    Return the signed token that stops alert emails for ``account``.

    Args:
        account: The account.

    Returns:
        A URL-safe token embedding the account's uuid.

    """
    return generate_token(str(account.uuid), salt=SALT_ALERT_UNSUBSCRIBE)


def account_for_unsubscribe(token: str) -> Account | None:
    """
    Return the account a token names, or None for a bad token.

    Args:
        token: A token from :func:`unsubscribe_token`.

    Returns:
        The account, or None.

    """
    value = verify_token(token, salt=SALT_ALERT_UNSUBSCRIBE, max_age=None)
    if value is None:
        return None
    return Account.objects.filter(uuid=value).select_related("user").first()


def unsubscribe_url(account: Account) -> str:
    """Return the absolute one-click unsubscribe URL for ``account``."""
    return _absolute(
        reverse(
            "accounts:alert_unsubscribe",
            kwargs={"token": unsubscribe_token(account)},
        )
    )


def _hhmm(moment: datetime.datetime) -> str:
    """Return ``moment`` as "17:00" on its own clock."""
    return moment.strftime("%H:%M")


def release_lines(account: Account, provider: str, released_at: str) -> tuple[str, str]:
    """
    Write who released an alert and when, in the account's time.

    Args:
        account: The recipient.
        provider: Who released it ("SLF", "SLF and ALBINA"), or "" when
            no provider is known.
        released_at: The one release instant, ISO 8601, or "" when the
            bulletins name no single time.

    Returns:
        ``(line, preview)``. The line is "Released by SLF at 16:00 your
        time (17:00 in the Alps)" for a zone whose clock differs from the
        Alps', "… at 17:00 your time" for one that agrees, "… at 17:00 Alps
        time" while no zone is saved, and "Released by SLF and ALBINA" with
        no single time. The preview is the inbox's shorter sentence ("SLF
        released it at 16:00."). Both are "" when no provider is known.

    """
    if not provider:
        return "", ""
    if not released_at:
        return (
            _("Released by %(provider)s") % {"provider": provider},
            _("Released by %(provider)s.") % {"provider": provider},
        )
    instant = datetime.datetime.fromisoformat(released_at)
    alps = _hhmm(instant.astimezone(ALERT_TZ))
    if valid_zone(account.time_zone) is None:
        values = {"provider": provider, "time": alps}
        return (
            _("Released by %(provider)s at %(time)s Alps time") % values,
            _("%(provider)s released it at %(time)s.") % values,
        )
    local = _hhmm(instant.astimezone(account_zone(account)))
    values = {"provider": provider, "time": local, "alps": alps}
    line = (
        _("Released by %(provider)s at %(time)s your time") % values
        if local == alps
        else _("Released by %(provider)s at %(time)s your time (%(alps)s in the Alps)")
        % values
    )
    return line, _("%(provider)s released it at %(time)s.") % values


def _chip_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Return the email's rows with each level tile's text and colours added.

    Args:
        rows: ``alert_wording.email_rows`` dicts.

    Returns:
        Copies carrying ``chip`` ("3 Considerable", "No rating"), which the
        plain part writes and the tile names; ``tile``, the figure the tile
        shows ("3", "2−", or "–" unrated); ``chip_bg`` and ``chip_fg``; and
        ``trend`` with "no change" blanked, so only a move is written.

    """
    unchanged = _("no change")
    out = []
    for row in rows:
        bg, fg = CHIP_COLOURS.get(str(row.get("level_class", "")), UNRATED_CHIP)
        figure = row.get("figure", "")
        chip = f"{figure} {row.get('word', '')}" if figure else row.get("word", "")
        trend = "" if row.get("trend") == unchanged else row.get("trend", "")
        out.append(
            {
                **row,
                "chip": chip,
                "tile": figure or "–",
                "chip_bg": bg,
                "chip_fg": fg,
                "trend": trend,
            }
        )
    return out


def _snow_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Return the email's snow lines with each level tile's text and colours added.

    Args:
        rows: ``alert_wording.email_snow_rows`` dicts.

    Returns:
        Copies carrying ``tile`` (the level, "–" with none), ``chip`` (the
        tile's title, "Danger level 3"), ``chip_bg`` and ``chip_fg``, in the
        same EAWS colours as :func:`_chip_rows`.

    """
    out = []
    for row in rows:
        level = int(row.get("level") or 0)
        bg, fg = CHIP_COLOURS.get(LEVEL_CLASSES.get(level, ""), UNRATED_CHIP)
        chip = _("Danger level %(level)s") % {"level": level} if level else ""
        out.append(
            {
                **row,
                "tile": str(level) if level in LEVEL_CLASSES else "–",
                "chip": chip,
                "chip_bg": bg,
                "chip_fg": fg,
            }
        )
    return out


def send_alert_email(
    account: Account,
    title: str,
    body: str,
    url: str,
    *,
    force: bool = False,
    rows: list[dict[str, Any]] | None = None,
    subject: str = "",
    released_at: str = "",
    day: str = "",
    snow_rows: list[dict[str, Any]] | None = None,
) -> bool:
    """
    Render and send one alert email for ``account``, now.

    Called from the alert delivery worker and from ``resend_bulletin_alert``,
    never on a request path. An account that turned email off, never
    verified or has no address is not emailed. SMTP errors are not caught:
    the caller records them.

    Args:
        account: The recipient, with ``user`` loaded.
        title: The email's heading ("Monday's avalanche bulletin"); with no
            ``rows``, the subject too.
        body: Who released it ("SLF"); with no ``rows``, the body paragraph.
        url: The site-relative link the alert opens.
        force: Send even when the account turned alert email off. An
            operator's explicit resend (SNOW-1493) sets it; an unverified
            or empty address is still never emailed.
        rows: One ``alert_wording.email_rows`` dict per place (SNOW-1552).
            None or empty renders the email from before SNOW-1552.
        subject: The subject naming the places; ``title`` when empty.
        released_at: The one release instant, ISO 8601, or "".
        day: The weekday the button names ("Monday").
        snow_rows: One ``alert_wording.email_snow_rows`` dict per place
            where new snow is about to fall (SNOW-1575). With no ``rows``,
            a powder-only email.

    Returns:
        True only when the mail backend accepted the message.

    """
    if account.alert_email == Account.AlertEmail.NEVER and not force:
        return False
    email = account.user.email.lower()
    if not email or not account.is_verified:
        return False
    unsubscribe = unsubscribe_url(account)
    context: dict[str, Any] = {
        "title": title,
        "body": body,
        "open_url": _absolute(url),
        "settings_url": _absolute(reverse("accounts:settings")),
        "unsubscribe_url": unsubscribe,
        # ``from`` is the page the alert opens, so the message arrives with
        # the bulletin it is about and the thank-you leads back to it.
        "feedback_url": _absolute(
            reverse("feedback:feedback") + "?" + urlencode({"from": url})
        ),
    }
    detailed = bool(rows or snow_rows)
    if detailed:
        line, preview = release_lines(account, body, released_at)
        if rows:
            preheader = email_preheader(rows, preview)
        else:
            first = (snow_rows or [{}])[0]
            preheader = f"{first.get('label', '')}: {first.get('line', '')}"
        context |= {
            "rows": _chip_rows(rows or []),
            "snow_rows": _snow_rows(snow_rows or []),
            "release_line": line,
            "preheader": preheader,
            "day": day,
            "mark_url": _image_url(MARK_PATH),
        }
    reply_to = settings.ALERTS_REPLY_TO_EMAIL
    message = EmailMultiAlternatives(
        # A place's label is the person's own text: one line, so a newline
        # in a favourite's name can't make the header invalid.
        subject=" ".join(((subject or title) if detailed else title).split()),
        body=render_to_string("accounts/emails/bulletin_alert.txt", context),
        from_email=settings.ALERTS_FROM_EMAIL,
        to=[email],
        reply_to=[reply_to] if reply_to else None,
        headers={
            "List-Unsubscribe": f"<{unsubscribe}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
            # A fresh id per message: Gmail threads by subject, and this
            # keeps two issues with one subject apart (SNOW-1552).
            "X-Entity-Ref-ID": uuid.uuid4().hex,
        },
    )
    message.attach_alternative(
        render_to_string("accounts/emails/bulletin_alert.html", context), "text/html"
    )
    logger.info("Sending bulletin alert email to %s", mask_email(email))
    return message.send() > 0
