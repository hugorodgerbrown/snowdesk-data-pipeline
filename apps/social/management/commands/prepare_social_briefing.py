"""
prepare_social_briefing — choose the day's resort and write its post (SNOW-1631).

The first of the social briefing's three daily steps, scheduled at 07:05
Europe/Zurich. Picks the day's resort from ``apps.social.rotation.ROTATION``
(passing any resort whose region has no bulletin), builds its caption with
``build_caption(build_briefing(resort, day))`` and writes a ``PENDING``
``SocialPost`` for the render job to photograph. With no resort qualifying
the day is written ``SKIPPED``. A day that already has a row is left alone,
so a second run is a no-op.

Dry by default: it prints the pick and the caption and writes nothing,
and needs no Meta settings. ``--commit`` needs them: without them it exits
non-zero naming the missing ones, because a row prepared then could never
be posted.

Usage::

    python manage.py prepare_social_briefing                 # preview today
    python manage.py prepare_social_briefing --commit        # write today's row
    python manage.py prepare_social_briefing --date 2026-12-07

Once a new ``PENDING`` row is written, the render workflow is started at
once (``briefing_post.dispatch_render``, SNOW-1647); a failure to start it
is mailed to admins and leaves the row for the workflow's cron, without
failing the command.

Tallies ``prepared``, ``skipped``, ``existing`` and ``render_dispatched``
(1 only when GitHub accepted the dispatch).
"""

from __future__ import annotations

import datetime
import logging
from typing import Any

from django.core.management.base import CommandError

from apps.core.command_register import RegisteredCommand
from apps.social.models import SocialPost
from apps.social.services import briefing_post
from apps.social.services.meta import MetaNotConfigured, require_settings

logger = logging.getLogger(__name__)


def _day(raw: str) -> datetime.date:
    """Argparse ``type=`` for ``--date``."""
    return datetime.date.fromisoformat(raw)


class Command(RegisteredCommand):
    """Write the day's ``PENDING`` (or ``SKIPPED``) social post."""

    help = "Choose the day's social briefing resort and write its post."
    mcp_runnable = True

    def add_arguments(self, parser: Any) -> None:
        """Add ``--commit`` and ``--date``."""
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Write the row. Without it nothing is written.",
        )
        parser.add_argument(
            "--date",
            type=_day,
            default=None,
            help="The day, YYYY-MM-DD (default today, Europe/Zurich).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Plan the day and, with ``--commit``, write it."""
        verbosity = int(options["verbosity"])
        day = options["date"] or briefing_post.today()
        for name in ("prepared", "skipped", "existing", "render_dispatched"):
            self.tally(name, 0)
        if options["commit"]:
            try:
                require_settings()
            except MetaNotConfigured as exc:
                raise CommandError(f"prepare_social_briefing: {exc}") from exc

        # One row per day: no queryset to stream, so iterate_rows does not
        # apply (AGENTS.md rule 5 exemption — single-row work).
        existing = SocialPost.objects.filter(day=day).select_related("resort").first()
        if existing is not None:
            self.tally("existing")
            self._say(
                verbosity, f"{existing.pk} {existing.to_string()}: already prepared"
            )
            return

        plan = briefing_post.plan_day(day)
        label = plan.resort.slug if plan.resort else "no resort"
        self._say(verbosity, f"{day.isoformat()}: {label} → {plan.status}")
        if plan.caption:
            self._say(verbosity, plan.caption, level=2)
        self.tally("prepared" if plan.resort else "skipped")
        if not options["commit"]:
            self._say(verbosity, "Dry run: nothing written. Pass --commit to write.")
            return
        post, created = briefing_post.prepare(plan)
        verb = "wrote" if created else "already had"
        self._say(verbosity, f"{post.pk} {post.to_string()}: {verb}")
        if created and post.status == SocialPost.STATUS.PENDING:
            self._start_render(post, verbosity)

    def _start_render(self, post: SocialPost, verbosity: int) -> None:
        """Start the render for a newly written ``PENDING`` row (SNOW-1647).

        Args:
            post: The row just written.
            verbosity: The run's verbosity.

        """
        started = briefing_post.dispatch_render(post)
        if started:
            self.tally("render_dispatched")
        self._say(verbosity, "Render started." if started else "Render not started.")

    def _say(self, verbosity: int, line: str, *, level: int = 1) -> None:
        """Write ``line`` when ``verbosity`` reaches ``level``."""
        if verbosity >= level:
            self.stdout.write(line)
