"""
apps/core/management/commands/run_scheduler.py — APScheduler command entry point.

Builds the scheduler via :func:`schedule.build_scheduler` and calls
``.start()``, which blocks until the process receives SIGINT or SIGTERM.
APScheduler's :class:`BlockingScheduler` handles both signals cleanly,
logging a shutdown notice before exiting.

Usage::

    python manage.py run_scheduler

No arguments are required. ``--verbosity`` is inherited from
:class:`~django.core.management.base.BaseCommand` and controls Django's
standard log routing; schedule-level logging goes through the Python
``logging`` module (see ``LOGGING`` in ``config/settings/base.py``).

Each job runs its command in a child process (``schedule.run_command_in_child``,
SNOW-1565), so this long-lived process never holds a run's memory.

This command is the ``startCommand`` for the ``snowdesk-scheduler`` Render
Background Worker (see ``render.yaml``).
"""

from __future__ import annotations

import logging
import os
from typing import Any

from apps.core.command_register import RegisteredCommand

logger = logging.getLogger(__name__)


class Command(RegisteredCommand):
    """Start the APScheduler blocking scheduler.

    Blocks until interrupted (SIGINT/SIGTERM). Suitable as a long-running
    Render Background Worker ``startCommand``.

    SNOW-602 exempt: no queryset loop — dispatches cron-scheduled jobs.
    """

    # Not recorded itself (SNOW-1189): it blocks for the life of the worker,
    # so its row would read RUNNING until the next deploy killed it. The
    # commands it dispatches ARE recorded, as SCHEDULER runs.
    record_runs = False

    help = (
        "Start the APScheduler job runner. Blocks until interrupted. "
        "Runs fetch_bulletins and fetch_weather on their configured cron "
        "schedules, each in its own child process (SNOW-1565)."
    )

    def handle(self, *args: Any, **options: Any) -> None:
        """Build the scheduler and start blocking execution."""
        # Alias avoids a name collision if the PyPI ``schedule`` package is ever
        # pulled in transitively alongside the repo-root ``schedule`` module.
        import schedule as schedule_module

        # Every command this process starts is a scheduled run; each runs in
        # a child that inherits this environment, and the register reads it
        # to say so (SNOW-1189, SNOW-1565).
        os.environ.setdefault("SNOWDESK_INVOKED_VIA", "SCHEDULER")

        scheduler = schedule_module.build_scheduler()
        job_ids = [job.id for job in scheduler.get_jobs()]
        logger.info(
            "run_scheduler: starting with %d job(s): %s",
            len(job_ids),
            job_ids,
        )
        if options["verbosity"] >= 1:
            self.stdout.write(
                self.style.SUCCESS(
                    f"Scheduler starting with {len(job_ids)} job(s): "
                    f"{', '.join(job_ids)}"
                )
            )

        try:
            scheduler.start()
        except KeyboardInterrupt, SystemExit:
            logger.info("run_scheduler: shutdown signal received — stopping gracefully")
            if options["verbosity"] >= 1:
                self.stdout.write("Scheduler stopped.")
