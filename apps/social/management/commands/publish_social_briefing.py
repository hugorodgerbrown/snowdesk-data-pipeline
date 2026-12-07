"""
publish_social_briefing — post the day's social briefing to Meta (SNOW-1631).

The last of the social briefing's three daily steps, scheduled at 08:15
Europe/Zurich with retries at 08:35 and 08:55 (``--final``). It claims the
day's ``READY``, unheld ``SocialPost`` and posts it: Instagram first, as a
four-slide carousel, then the Facebook Page, as a four-photo post, both
with the caption (``apps.social.services.briefing_post.publish``).

- A held row is left alone, whatever its status.
- A row still ``PENDING`` waits for the next attempt; on the final one it
  becomes ``FAILED`` at ``DEADLINE`` ("images not ready") and admins are
  mailed, once.
- A row already claimed, published, failed or skipped is left alone.

Dry by default: it says what it would do and calls nothing. Exits non-zero
when the Meta settings are empty, and when the post failed or went to
Instagram only.

Usage::

    python manage.py publish_social_briefing                    # preview
    python manage.py publish_social_briefing --commit           # post
    python manage.py publish_social_briefing --commit --final   # 08:55

Tallies ``published``, ``partial``, ``failed``, ``held``, ``waiting`` and
``deadline``.
"""

from __future__ import annotations

import datetime
import logging
from typing import Any

from django.core.management.base import CommandError

from apps.core.command_register import RegisteredCommand
from apps.social.models import SocialPost
from apps.social.services import briefing_post
from apps.social.services.meta import MetaClient, MetaNotConfigured

logger = logging.getLogger(__name__)

STATUS = SocialPost.STATUS

TALLIES = ("published", "partial", "failed", "held", "waiting", "deadline")


def _day(raw: str) -> datetime.date:
    """Argparse ``type=`` for ``--date``."""
    return datetime.date.fromisoformat(raw)


class Command(RegisteredCommand):
    """Post the day's ready social briefing to Instagram, then Facebook."""

    help = "Publish the day's social briefing to Instagram and the Facebook Page."
    mcp_runnable = True

    def add_arguments(self, parser: Any) -> None:
        """Add ``--commit``, ``--final`` and ``--date``."""
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Post, and record the outcome. Without it nothing is called.",
        )
        parser.add_argument(
            "--final",
            action="store_true",
            help="The day's last attempt: a row still PENDING fails (deadline).",
        )
        parser.add_argument(
            "--date",
            type=_day,
            default=None,
            help="The day, YYYY-MM-DD (default today, Europe/Zurich).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Decide what the day's row needs and, with ``--commit``, do it."""
        verbosity = int(options["verbosity"])
        day = options["date"] or briefing_post.today()
        for name in TALLIES:
            self.tally(name, 0)
        try:
            client = MetaClient.from_settings()
        except MetaNotConfigured as exc:
            raise CommandError(f"publish_social_briefing: {exc}") from exc

        # One row per day: no queryset to stream, so iterate_rows does not
        # apply (AGENTS.md rule 5 exemption — single-row work).
        post = SocialPost.objects.filter(day=day).select_related("resort").first()
        if post is None:
            self._say(verbosity, f"{day.isoformat()}: no post prepared; nothing to do")
            return
        label = f"{post.pk} {post.to_string()}"
        if post.held:
            self.tally("held")
            self._say(verbosity, f"{label}: held; not posting")
        elif post.status == STATUS.PENDING:
            self._pending(
                post,
                label,
                verbosity,
                commit=bool(options["commit"]),
                final=bool(options["final"]),
            )
        elif post.status not in {STATUS.READY, STATUS.PUBLISHING}:
            self._say(verbosity, f"{label}: nothing to publish")
        elif not options["commit"]:
            self._say(verbosity, f"{label}: would publish (dry run; pass --commit)")
        else:
            self._publish(post, client, label, verbosity)

    def _publish(
        self, post: SocialPost, client: MetaClient, label: str, verbosity: int
    ) -> None:
        """Claim and post the row, then report how it went."""
        outcome = briefing_post.claim_and_publish(post.pk, client, manual=False)
        if not outcome.changed:
            self._say(verbosity, f"{label}: {outcome.message}; not posting")
            return
        self._report(outcome.post, verbosity)

    def _say(self, verbosity: int, line: str) -> None:
        """Write ``line`` at verbosity 1 and above."""
        if verbosity >= 1:
            self.stdout.write(line)

    def _pending(
        self,
        post: SocialPost,
        label: str,
        verbosity: int,
        *,
        commit: bool,
        final: bool,
    ) -> None:
        """Wait for the images, or fail the row on the final attempt."""
        if not final:
            self.tally("waiting")
            self._say(verbosity, f"{label}: images not ready; waiting")
            return
        self.tally("deadline")
        if not commit:
            self._say(verbosity, f"{label}: would fail (deadline; dry run)")
            return
        self.tally("failed")
        briefing_post.mark_deadline_failed(post)
        raise CommandError(
            f"publish_social_briefing: {label}: images not ready by the last attempt"
        )

    def _report(self, post: SocialPost, verbosity: int) -> None:
        """Tally the outcome and raise on anything short of PUBLISHED."""
        label = f"{post.pk} {post.to_string()}"
        if post.status == STATUS.PUBLISHED:
            self.tally("published")
            self._say(verbosity, f"{label}: {post.ig_permalink} {post.fb_permalink}")
            return
        if post.status == STATUS.PARTIAL:
            self.tally("partial")
            self.tally("failed")
            raise CommandError(
                f"publish_social_briefing: {label}: posted to Instagram only: "
                f"{post.error}"
            )
        self.tally("failed")
        raise CommandError(f"publish_social_briefing: {label}: {post.error}")
