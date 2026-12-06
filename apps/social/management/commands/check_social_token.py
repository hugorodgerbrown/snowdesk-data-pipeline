"""
check_social_token — warn before the Meta token expires (SNOW-1631).

Scheduled daily at 09:00 Europe/Zurich. Asks Meta's ``debug_token`` about
``META_PAGE_TOKEN`` and says one of four things:

- it never expires (``expires_at`` 0, a long-lived Page token's usual case);
- it expires on a date more than ``WARN_DAYS`` days away;
- it expires within ``WARN_DAYS`` days — a warning;
- it is invalid — a warning, and the command exits non-zero.

With ``--commit`` each warning is mailed to ``ADMINS`` (``mail_admins``);
without it nothing is sent. With ``ADMINS`` empty it logs a warning that
nobody was told. It writes nothing to the database. Exits
non-zero when ``META_PAGE_TOKEN`` is empty or Meta cannot be asked.

Usage::

    python manage.py check_social_token            # report only
    python manage.py check_social_token --commit   # report and mail admins

Tallies ``valid``, ``expiring``, ``invalid`` and ``emails``.
"""

from __future__ import annotations

import datetime
import logging
from typing import Any

from django.conf import settings
from django.core.mail import mail_admins
from django.core.management.base import CommandError
from django.utils import timezone

from apps.core.command_register import RegisteredCommand
from apps.social.services.meta import (
    TOKEN_SETTINGS,
    MetaClient,
    MetaError,
    MetaNotConfigured,
)

logger = logging.getLogger(__name__)

# How many days before expiry the warning starts.
WARN_DAYS = 7


class Command(RegisteredCommand):
    """Check the Meta Page token and warn admins before it stops working."""

    help = "Check the Meta Page token's validity and expiry."
    mcp_runnable = True

    def add_arguments(self, parser: Any) -> None:
        """Add ``--commit``."""
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Mail admins on a warning. Without it nothing is sent.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Ask Meta about the token and report, warning when it is due."""
        verbosity = int(options["verbosity"])
        commit = bool(options["commit"])
        for name in ("valid", "expiring", "invalid", "emails"):
            self.tally(name, 0)
        try:
            data = MetaClient.from_settings(TOKEN_SETTINGS).debug_token()
        except (MetaNotConfigured, MetaError) as exc:
            raise CommandError(f"check_social_token: {exc}") from exc

        if not data.get("is_valid"):
            self.tally("invalid")
            reason = (data.get("error") or {}).get("message") or "no reason given"
            message = f"The Meta Page token is invalid: {reason}."
            self._warn(message, commit=commit)
            raise CommandError(f"check_social_token: {message}")
        self.tally("valid")
        self._check_expiry(int(data.get("expires_at") or 0), verbosity, commit=commit)

    def _check_expiry(self, expires_at: int, verbosity: int, *, commit: bool) -> None:
        """Report the expiry, warning inside ``WARN_DAYS``; 0 never expires."""
        if expires_at == 0:
            if verbosity >= 1:
                self.stdout.write("The Meta Page token is valid and never expires.")
            return
        expiry = datetime.datetime.fromtimestamp(expires_at, tz=datetime.UTC)
        left = expiry - timezone.now()
        when = expiry.strftime("%Y-%m-%d %H:%M UTC")
        if left > datetime.timedelta(days=WARN_DAYS):
            if verbosity >= 1:
                self.stdout.write(
                    f"The Meta Page token is valid until {when} ({left.days} days)."
                )
            return
        self.tally("expiring")
        self._warn(
            f"The Meta Page token expires on {when}, in {max(left.days, 0)} days. "
            "Mint a new long-lived Page token and set META_PAGE_TOKEN "
            "(docs/deployment.md).",
            commit=commit,
        )

    def _warn(self, message: str, *, commit: bool) -> None:
        """Print, log and (with ``--commit``) mail ``message`` to admins."""
        self.stdout.write(message)
        logger.warning("check_social_token: %s", message)
        if not commit:
            self.stdout.write("Dry run: no email sent. Pass --commit to send it.")
            return
        if not settings.ADMINS:
            logger.warning("check_social_token: ADMINS is empty; nobody was told")
            self.stdout.write("ADMINS is empty: no email sent; nobody was told.")
            return
        mail_admins("Social briefing: Meta token", message, fail_silently=False)
        self.tally("emails")
