"""
apps/core/command_errors.py — Command errors that carry how they were reported.

A failure should reach Sentry once, from the place it started (SNOW-1425).
``LoggingIntegration`` turns every ERROR log into an event, so a failure that
is logged where it starts and again by each layer that passes it on files
one event per layer: a timed-out ALBINA fetch filed three.

``ReportedCommandError`` is a ``CommandError`` that says "this has already
been logged at ERROR". A caller that catches it logs at WARNING instead, and
still fails: the subclass keeps ``CommandError``'s non-zero exit, and the
command register records the run as FAILED as it does for any
``CommandError``.

It exits with its own code, ``REPORTED_RETURNCODE``, so the scheduler, which
runs each command in a child process (SNOW-1565), can tell it from any other
failure by the exit code alone.
"""

from __future__ import annotations

import logging

from django.core.management.base import CommandError

logger = logging.getLogger(__name__)

# The exit code of a ``ReportedCommandError`` (SNOW-1565). Not 1, which every
# other ``CommandError`` uses, nor 2, which argparse uses for bad arguments.
REPORTED_RETURNCODE = 3


class ReportedCommandError(CommandError):
    """A command failure already logged at ERROR where it started.

    Raise it instead of ``CommandError`` when the cause has been logged at
    ERROR already (for example by ``PipelineRun.mark_failed``). Catch it to
    log at WARNING; log any other ``CommandError`` at ERROR. It exits with
    ``REPORTED_RETURNCODE`` unless given another ``returncode``.
    """

    def __init__(self, *args: object, returncode: int = REPORTED_RETURNCODE) -> None:
        """Default the exit code to ``REPORTED_RETURNCODE`` (SNOW-1565)."""
        super().__init__(*args, returncode=returncode)
