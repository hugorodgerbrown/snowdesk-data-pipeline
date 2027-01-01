"""
schedule.py — APScheduler job registry for Snowdesk.

Defines ``build_scheduler()``, which constructs a :class:`BlockingScheduler`
pre-loaded with the recurring data-pipeline jobs:

- **fetch_bulletins** — fires at ``:02`` and ``:07`` of every hour,
  running ``fetch_bulletins --source SLF ALBINA METEOFRANCE --commit``.
  Moved off ``:00``/``:05`` by SNOW-1380: the first run of the hour drew
  three in four of Météo-France's connection refusals. The five-minute gap
  is kept, and even the slowest run seen (about 3 min) ends before
  ``send_bulletin_alerts`` at ``:10``.
- **send_bulletin_alerts** — fires at ``:10`` of every hour, running
  ``send_bulletin_alerts --commit``. After both bulletin fetches, so a new
  issue is announced the hour it lands; it sends only when a place's
  bulletin moved since the send log last recorded it (SNOW-942), and holds
  overnight on its own clock.
- **fetch_weather** — fires at 00:00, 06:00, 12:00 and 18:00 UTC, running
  ``fetch_weather --commit``. Four times a day because a location has no
  live on-demand fetch behind its page render the way a bulletin region
  does: the scheduled batch is the only thing that keeps today's row
  current, and today's row is the one every surface reads. Only enqueues
  since SNOW-1399, one paced task per station.
- **backfill_weather** — fires at :20 every hour, running
  ``backfill_weather --commit``. One budgeted sweep of the missing past
  ``Weather`` days, newest fortnight first (SNOW-1245): the budget is this
  hour's share of what ``fetch_weather`` leaves of Open-Meteo's free daily
  quota, so the two never throttle each other, and each run resumes where
  the last one stopped. At :20 so it never starts beside ``fetch_weather``
  or ``fetch_bulletins``. Since SNOW-1399 it plans and enqueues one task
  per station-block; the budget is the enqueue limit.
- **mirror_reference_data** — fires at :40 every hour, running
  ``mirror_reference_data --commit``. Copies the curated places, passes
  and resorts into the reference-data service's tables, which the v2 data
  feeds serve (SNOW-1271). Hourly because an edit in the resort sheet or
  the map-admin overlays should reach the feed the same hour; a run with
  nothing changed writes nothing. At :40, clear of every other hourly job.
- **import_ski_tours** — fires on Mondays at 02:30 UTC, running
  ``import_ski_tours --commit``. Imports swisstopo's ski-touring network
  and SAC's tours into the reference-data service and applies them here
  (SNOW-1276). Weekly because swisstopo releases the data about once a
  year; a run against an unchanged release writes nothing.
- **import_rest_zones** — fires on Mondays at 02:50 UTC, running
  ``import_rest_zones --commit``. Imports FOEN's wildlife rest zones from
  geo.admin into the reference-data service and applies them here
  (SNOW-1263). Weekly because FOEN edits the zones a few times a year; a
  run against unchanged zones writes nothing, and one whose canton fails
  writes nothing and exits non-zero.
- **purge_request_logs** — fires at 03:30 UTC, running
  ``purge_request_logs --commit``. Enforces the ``RequestLog`` retention
  window the Privacy Policy states (SNOW-775); until this job existed
  nothing deleted a row, while the page claimed fourteen days.
- **fill_what3words** — fires at 04:00 UTC, running
  ``fill_what3words --commit``. Sweeps up locations minted without an
  address: a field observation's, and any row where a mint-time conversion
  failed. A no-op in an environment with no ``WHAT3WORDS_API_KEY``, which
  is why it can be registered unconditionally (SNOW-881). Daily rather than
  hourly because the estate grows with user activity, not with the clock,
  and an address that arrives a few hours late costs nothing — the surface
  renders a coordinate pair until it does. Only enqueues since SNOW-1398,
  one paced task per location.
- **reconcile_slope_samples** — fires at 04:30 UTC, running
  ``backfill_route_slope_samples --commit``, then
  ``backfill_trip_slope_samples --commit``. The safety net for
  a sampling task whose enqueue failed after its route or trip had
  committed (SNOW-1228): the enqueue helpers log such a failure rather
  than raise it, which leaves ``slope_samples`` null, and both commands
  select exactly those rows. Deliberately NOT capped with ``--limit``
  (SNOW-1243): both commands walk newest-first and leave an unsampleable
  row (a route outside terrain coverage) eligible, so a cap would let the
  newest few such rows crowd out older ones whose enqueue really failed.
  Since SNOW-1398 both only enqueue, one task per row, and the commands'
  one-second ``--delay`` paces the tasks on the tile origin's shared slot;
  a row whose task is still waiting is not enqueued again. The
  trip pass runs even if the route pass raises, and the first failure is
  re-raised afterwards, so it still reaches the worker log.
- **render_ski_tours** — fires at 05:30 UTC, running
  ``render_ski_tours --commit`` (SNOW-1316, replacing SNOW-1288's tour pass
  in ``reconcile_slope_samples``). The reference-data service walks the
  terrain under every SAC tour not yet walked from its current line and
  terrain model, stores the walk and the drawing beside the document for
  the v2 ``ski-tours`` feed, and applies them to this host's ``SkiTour``
  rows. Its own job, not part of the weekly import, so a terrain outage
  never fails an import and a builder change is redrawn within a day; on
  a day with nothing new, every tour's fingerprint matches and it writes
  nothing.
- **fetch_storm_grid** — fires at 05:30 UTC, running
  ``fetch_storm_grid --commit`` (SNOW-1641). Enqueues one paced task per
  storm-grid point, each keeping a week of slim daily forecast with the
  steering wind. Once a day, because the grid feeds storm detection, not a
  page; at 05:30 so its ~1,000 half-second-paced requests are done before
  the 06:00 ``fetch_weather`` run on the same Open-Meteo slot. A no-op
  until ``generate_storm_grid --commit`` has made the grid.
- **detect_storms** — fires at 07:00 UTC, running
  ``detect_storms --commit`` (SNOW-1642). Finds the storms one to four
  days ahead in the morning's grid run, on the whole grid, and records
  them for staff; nothing is sent. After the 05:30 grid fetch and the 06:00
  ``fetch_weather`` run whose resort records it counts. Database-only.
- **detect_fronts** — fires at 07:10 UTC, running
  ``detect_fronts --commit`` (SNOW-1676). Finds the warm and cold fronts
  in the grid's latest run, hour by hour, on every forecast day, and
  records them for staff; nothing is sent. After the 05:30 grid fetch and
  the 07:00 ``detect_storms`` run. Database-only.
- **warm_weather_caches** — fires at :25 every hour, running
  ``warm_weather_caches --commit`` (SNOW-1711). Fills the weather page's
  caches for the latest complete run, so no visitor waits for them: within
  the hour of the 05:30 grid fetch, the 07:00 ``detect_storms`` run and any
  release. A run with every cache warm builds nothing. Database and cache
  only; at :25, clear of :20 ``backfill_weather`` and :40.
- **warm_map_feeds** — fires every five minutes, running
  ``warm_map_feeds --commit`` (SNOW-1787), and runs straight after each
  ``fetch_bulletins`` as well. Stores the map's ratings, outlines, problem
  terrain and weather as they are sent, so no visitor waits for a build. Five
  minutes because ``fetch_weather`` only enqueues: its stations finish later
  and out of order. A run with nothing changed reads and builds nothing.
- **fetch_snow_depths** — fires at :35 every hour, running
  ``fetch_snow_depths --commit`` (SNOW-1725). Five requests to SLF's
  public measurement API: every station's latest snow depth, which the
  resort page shows, and each Swiss depth station's daily new snow and
  depth, kept a year (SNOW-1782). At :35, clear of :25 and :40.
- **import_suunto_workouts** — fires at 06:30 UTC, running
  ``import_suunto_workouts --commit`` (SNOW-1652). The daily catch-up on
  Suunto workout webhooks that never arrived: lists each enabled
  connection's last week of workouts and enqueues an import for each snow
  workout the ledger lacks. Off the hour, clear of the 06:00
  ``fetch_weather`` run. A no-op until a reader has the switch on.
- **check_resort_locations** — fires at 05:00 UTC, running
  ``link_resort_locations --check``. The only job here that writes nothing:
  it asks whether any geocoded resort has no ``ResortLocation``, which means
  that resort's page renders no Forecasts section while nothing anywhere
  says so (SNOW-885). It raises on a non-empty answer, so the failure shows
  in the worker log rather than needing somebody to read a count.
- **check_ingest** — fires at :50 every hour, running ``check_ingest``.
  Writes nothing: it raises when any feed in the staff ingest report
  (``/_ingest/``) is red, so a feed that goes quiet without failing reaches
  Sentry (SNOW-1423). At :50, after the :40 mirror and before the next
  hour's fetch.
- **purge_expired_oauth_tokens** — fires at 03:45 UTC, running
  ``purge_expired_oauth_tokens --commit``. Deletes expired MCP OAuth
  tokens and codes with django-oauth-toolkit's ``clear_expired()``
  (SNOW-1193); nothing else removes them, and a Claude connector
  refreshing hourly writes two rows an hour.
- **prepare_social_briefing** — fires at 07:05 Europe/Zurich, running
  ``prepare_social_briefing --commit`` (SNOW-1631): the day's social
  briefing resort and caption, as a ``PENDING`` post for the GitHub Actions
  render job to photograph.
- **publish_social_briefing** — fires at 08:15, 08:35 and 08:55
  Europe/Zurich, running ``publish_social_briefing --commit``; the 08:55 run
  adds ``--final``, which fails a post whose images never arrived. Posts the
  day's ready, unheld briefing to Instagram, then the Facebook Page.
- **check_social_token** — fires at 09:00 Europe/Zurich, running
  ``check_social_token --commit``: mails admins a week before the Meta Page
  token expires, or as soon as it stops working.

The three social jobs are on Swiss wall-clock time, so they keep their hour
across the change to and from summer time; every other job is on UTC. Their
switches deploy OFF: nothing posts until an operator turns them on.

Every job carries guard settings (``coalesce=True``, ``max_instances=1``,
``misfire_grace_time=300``) so a slow run does not stack up duplicate
executions.

Switches (SNOW-1201)
--------------------
Each job checks a waffle switch, ``schedule_<job id>`` (for example
``schedule_fetch_bulletins``), when it fires, and skips that run when the
switch is off, so an operator can pause a job from ``/admin/waffle/switch/``
without a deploy. Each switch is declared in
``apps/core/fixtures/waffle_switches.json`` (``tests/test_schedule.py``
fails a job without one) and created by ``sync_waffle_switches --commit``
on every deploy. A job whose switch row is missing runs and logs a
warning: a deploy that races the sync must never silently stop ingest.

Database connections
--------------------
The worker reads each job's switch over one long-lived connection, and has
no request cycle to call ``close_old_connections`` for it. On 9 Dec 2026
Postgres closed that connection at 06:02 UTC ("terminating connection due
to administrator command") and every job after it failed on the dead
socket until the worker restarted. So ``switched`` calls
``close_old_connections`` before each read: a broken or aged connection is
dropped and the health check runs, so the next job reconnects.

Entry point
-----------
The scheduler is started by the ``run_scheduler`` management command::

    python manage.py run_scheduler

which is the ``startCommand`` for the ``snowdesk-scheduler`` Render
Background Worker (see ``render.yaml``).

Child processes (SNOW-1565)
---------------------------
Every job runs its command in a child process, ``python manage.py <command>``,
through ``run_command_in_child``, not in-process with ``call_command``. The
scheduler lives for days, and CPython rarely hands freed memory back to the
OS, so one large job used to raise the worker's footprint for good and the
next one stacked on top: on 26 Nov 2026 that ran it out of memory. A child's
memory is returned when it exits. The child inherits the worker's
environment, so ``SNOWDESK_INVOKED_VIA=SCHEDULER`` still marks its run in the
command register. The waffle switch is read here, in the parent, so a paused
job starts no process
([why](docs/decisions/scheduled-jobs-run-in-child-processes.md)).

Import safety
-------------
This module is imported before ``django.setup()`` completes in some test
contexts, so **no Django symbols are imported at module level**. The switch
check and ``run_command_in_child`` import what they need lazily, which is
safe because Django's app registry is always fully loaded by the time
APScheduler fires a job (the entry point is a management command, so
``setup()`` runs first).

Platform notes
--------------
APScheduler 3.10+ requires the ``tzdata`` package on Windows for timezone
resolution. Snowdesk runs on Linux (Render) and macOS (development), so no
extra package is needed.
"""

from __future__ import annotations

import datetime as dt
import functools
import logging
import os
import subprocess
import sys
from collections import deque
from collections.abc import Callable
from pathlib import Path
from zoneinfo import ZoneInfo

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

logger = logging.getLogger(__name__)

# The social briefing's clock (SNOW-1631): its jobs are on Swiss wall-clock
# time, as the post is.
SOCIAL_TZ = "Europe/Zurich"

# From this Swiss time on, a publish run is the day's last (the 08:55 one).
# Before 08:55 so a late start still counts, after 08:40 so the 08:35 run,
# even at the end of its misfire grace, never does.
SOCIAL_FINAL_PUBLISH = dt.time(8, 50)

# The prefix of every job's waffle switch (SNOW-1201).
SWITCH_PREFIX = "schedule_"

# The project's manage.py, beside this module; a child runs from its folder.
MANAGE_PY = Path(__file__).resolve().parent / "manage.py"

# How much of a failed child's stderr goes into the error (SNOW-1565). All
# of it reaches the worker log as it is written; this is only the summary.
STDERR_TAIL_LINES = 40


class ScheduledCommandFailed(RuntimeError):
    """A scheduled command's child process exited non-zero (SNOW-1565).

    Raised to APScheduler, which logs it at ERROR as it logged an in-process
    ``CommandError``, so an alarm such as ``check_ingest`` still reaches
    Sentry with the command's own message, from the stderr tail.
    """

    def __init__(self, command: str, returncode: int, stderr_tail: str) -> None:
        """Hold the command, its exit code and the last lines of its stderr."""
        self.command = command
        self.returncode = returncode
        self.stderr_tail = stderr_tail
        super().__init__(
            f"{command} exited {returncode}:\n{stderr_tail}"
            if stderr_tail
            else f"{command} exited {returncode}"
        )


def run_command_in_child(name: str, *args: str) -> None:
    """Run management command ``name`` in a child process (SNOW-1565).

    The child is ``python manage.py name *args`` with this process's
    environment. Its stdout goes straight to the worker's; its stderr is
    written through line by line as it arrives, and the last
    ``STDERR_TAIL_LINES`` lines are kept for the error.

    Args:
        name: The management command.
        *args: Its arguments, as on a command line.

    Raises:
        ScheduledCommandFailed: The child exited non-zero with any code but
            ``REPORTED_RETURNCODE``. That code means a ``ReportedCommandError``,
            already logged at ERROR where it started, so it is logged here at
            WARNING and not raised (SNOW-1425: one Sentry event a failure).

    """
    from apps.core.command_errors import (  # noqa: PLC0415 — lazy import; module is import-safe before django.setup(), see docstring
        REPORTED_RETURNCODE,
    )

    argv = [sys.executable, str(MANAGE_PY), name, *args]
    tail: deque[str] = deque(maxlen=STDERR_TAIL_LINES)
    with subprocess.Popen(  # noqa: S603 — argv is this interpreter, our manage.py and a command name from this module, never user input
        argv,
        cwd=MANAGE_PY.parent,
        env=os.environ.copy(),
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
    ) as child:
        assert child.stderr is not None  # noqa: S101 — narrows the type; stderr=PIPE always sets it
        for line in child.stderr:
            sys.stderr.write(line)
            sys.stderr.flush()
            tail.append(line)
        returncode = child.wait()
    if returncode == 0:
        return
    stderr_tail = "".join(tail).rstrip()
    if returncode == REPORTED_RETURNCODE:
        logger.warning("schedule: %s failed: %s", name, stderr_tail)
        return
    raise ScheduledCommandFailed(name, returncode, stderr_tail)


def switch_name(job_id: str) -> str:
    """Return the waffle switch that turns job ``job_id`` on and off."""
    return f"{SWITCH_PREFIX}{job_id}"


def switched(job_id: str, func: Callable[[], None]) -> Callable[[], None]:
    """Wrap ``func`` so it runs only while its job's switch is on (SNOW-1201).

    The switch is read when the job fires, so a change in the admin applies
    from the next run without restarting the worker.

    Args:
        job_id: The job's APScheduler id.
        func: The job function.

    Returns:
        The wrapped job function.

    """

    @functools.wraps(func)
    def run() -> None:
        """Run the job unless its switch is off; run it if the switch is missing."""
        from django.db import (  # noqa: PLC0415 — lazy import; module is import-safe before django.setup(), see docstring
            close_old_connections,
        )
        from waffle.models import (  # noqa: PLC0415 — lazy import; module is import-safe before django.setup(), see docstring
            Switch,
        )

        # The worker has no request cycle to recycle its connection, so do
        # it here: drop one that died or aged out, and arm the health check
        # (CONN_HEALTH_CHECKS) so a socket Postgres closed reconnects instead
        # of failing this and every later job.
        close_old_connections()
        name = switch_name(job_id)
        switch = Switch.objects.filter(name=name).only("active").first()
        if switch is None:
            logger.warning(
                "schedule: switch %s is missing; running %s (sync_waffle_switches)",
                name,
                job_id,
            )
        elif not switch.active:
            logger.info("schedule: skipping %s, switch %s is off", job_id, name)
            return
        func()

    return run


def _run_fetch_bulletins() -> None:
    """Run the ``fetch_bulletins`` management command for all sources.

    A ``ReportedCommandError`` (every source failure already logged at ERROR)
    exits with ``REPORTED_RETURNCODE``, which ``run_command_in_child`` logs at
    WARNING and does not raise, so APScheduler does not log it a second time
    (SNOW-1425). Any other failure reaches APScheduler as before.

    Then stores the map's feeds (SNOW-1787), whether or not the fetch failed:
    one provider's failure leaves the others' bulletins written. It obeys
    ``warm_map_feeds``' own switch.
    """
    logger.info("schedule: firing fetch_bulletins")
    try:
        run_command_in_child(
            "fetch_bulletins",
            "--source",
            "SLF",
            "ALBINA",
            "METEOFRANCE",
            "--commit",
        )
    finally:
        switched("warm_map_feeds", _run_warm_map_feeds)()


def _run_send_bulletin_alerts() -> None:
    """Invoke the ``send_bulletin_alerts`` management command."""
    logger.info("schedule: firing send_bulletin_alerts")
    run_command_in_child("send_bulletin_alerts", "--commit")


def _run_fetch_weather() -> None:
    """Invoke the ``fetch_weather`` management command for every active location."""
    logger.info("schedule: firing fetch_weather")
    run_command_in_child("fetch_weather", "--commit")


def _run_backfill_weather() -> None:
    """Invoke ``backfill_weather`` for one budgeted sweep (SNOW-1245)."""
    logger.info("schedule: firing backfill_weather")
    run_command_in_child("backfill_weather", "--commit")


def _run_fetch_storm_grid() -> None:
    """Invoke ``fetch_storm_grid``: one fetch per storm-grid point (SNOW-1641)."""
    logger.info("schedule: firing fetch_storm_grid")
    run_command_in_child("fetch_storm_grid", "--commit")


def _run_detect_storms() -> None:
    """Invoke ``detect_storms``: record the grid run's storms (SNOW-1642)."""
    logger.info("schedule: firing detect_storms")
    run_command_in_child("detect_storms", "--commit")


def _run_detect_fronts() -> None:
    """Invoke ``detect_fronts``: record the grid run's fronts (SNOW-1676)."""
    logger.info("schedule: firing detect_fronts")
    run_command_in_child("detect_fronts", "--commit")


def _run_warm_weather_caches() -> None:
    """Invoke ``warm_weather_caches``: the weather page's caches (SNOW-1711)."""
    logger.info("schedule: firing warm_weather_caches")
    run_command_in_child("warm_weather_caches", "--commit")


def _run_warm_map_feeds() -> None:
    """Invoke ``warm_map_feeds``: the map's stored feeds (SNOW-1787)."""
    logger.info("schedule: firing warm_map_feeds")
    run_command_in_child("warm_map_feeds", "--commit")


def _run_fetch_snow_depths() -> None:
    """Invoke ``fetch_snow_depths``: SLF's stations and their depth (SNOW-1725)."""
    logger.info("schedule: firing fetch_snow_depths")
    run_command_in_child("fetch_snow_depths", "--commit")


def _run_mirror_reference_data() -> None:
    """Invoke ``mirror_reference_data``: the estate into the service (SNOW-1271)."""
    logger.info("schedule: firing mirror_reference_data")
    run_command_in_child("mirror_reference_data", "--commit")


def _run_import_ski_tours() -> None:
    """Invoke ``import_ski_tours``: swisstopo's lines into the service (SNOW-1276)."""
    logger.info("schedule: firing import_ski_tours")
    run_command_in_child("import_ski_tours", "--commit")


def _run_import_rest_zones() -> None:
    """Invoke ``import_rest_zones``: FOEN's rest zones into the service (SNOW-1263)."""
    logger.info("schedule: firing import_rest_zones")
    run_command_in_child("import_rest_zones", "--commit")


def _run_purge_request_logs() -> None:
    """Invoke ``purge_request_logs`` to enforce the RequestLog retention window."""
    logger.info("schedule: firing purge_request_logs")
    run_command_in_child("purge_request_logs", "--commit")


def _run_fill_what3words() -> None:
    """Invoke ``fill_what3words`` to address any location still without one."""
    logger.info("schedule: firing fill_what3words")
    run_command_in_child("fill_what3words", "--commit")


def _run_reconcile_slope_samples() -> None:
    """Sample any route or trip whose terrain sampling never ran (SNOW-1228).

    Runs the two slope backfill commands — routes, then trips. SAC's
    tours are the service's own job since SNOW-1316
    (``_run_render_ski_tours``). Each exits non-zero, which
    ``run_command_in_child`` raises, when any row failed;
    every later pass must still run after a failed one, so the first error
    is held and re-raised once all have run.
    """
    logger.info("schedule: firing reconcile_slope_samples")
    first_error: Exception | None = None
    for command in (
        "backfill_route_slope_samples",
        "backfill_trip_slope_samples",
    ):
        try:
            run_command_in_child(command, "--commit")
        except Exception as exc:  # noqa: BLE001 — broad catch intentional: one pass failing must not skip the other; re-raised below
            logger.exception("schedule: %s failed", command)
            if first_error is None:
                first_error = exc
    if first_error is not None:
        raise first_error


def _run_render_ski_tours() -> None:
    """Invoke ``render_ski_tours --commit``: walk and draw tours once (SNOW-1316)."""
    logger.info("schedule: firing render_ski_tours")
    run_command_in_child("render_ski_tours", "--commit")


def _run_import_suunto_workouts() -> None:
    """Invoke ``import_suunto_workouts`` to catch up on missed webhooks."""
    logger.info("schedule: firing import_suunto_workouts")
    run_command_in_child("import_suunto_workouts", "--commit")


def _run_check_resort_locations() -> None:
    """Invoke ``link_resort_locations --check`` to detect unlinked resorts.

    SNOW-885. Writes nothing — it only asks whether any geocoded resort has
    no location link, which means a resort page rendering no Forecasts
    section with nothing anywhere reporting it. A non-zero exit is the point:
    on a non-empty answer the child exits non-zero, and the
    ``ScheduledCommandFailed`` raised here, carrying its message, surfaces in
    the worker log, which is the alarm.
    """
    logger.info("schedule: firing link_resort_locations --check")
    run_command_in_child("link_resort_locations", "--check")


def _run_check_ingest() -> None:
    """Invoke ``check_ingest``: raise when any scheduled feed is red (SNOW-1423).

    Writes nothing. A red feed exits non-zero, raised here as
    ``ScheduledCommandFailed`` with the command's message, which reaches the
    worker log and Sentry; that error is the alert.
    """
    logger.info("schedule: firing check_ingest")
    run_command_in_child("check_ingest")


def _run_purge_expired_oauth_tokens() -> None:
    """Invoke ``purge_expired_oauth_tokens`` to delete expired OAuth tokens."""
    logger.info("schedule: firing purge_expired_oauth_tokens")
    run_command_in_child("purge_expired_oauth_tokens", "--commit")


def _run_prepare_social_briefing() -> None:
    """Invoke ``prepare_social_briefing --commit``: the day's post (SNOW-1631)."""
    logger.info("schedule: firing prepare_social_briefing")
    run_command_in_child("prepare_social_briefing", "--commit")


def is_final_publish(now: dt.datetime) -> bool:
    """Return whether a publish run at ``now`` is the day's last (08:55).

    Args:
        now: An aware datetime.

    Returns:
        True at or after ``SOCIAL_FINAL_PUBLISH`` Swiss time.

    """
    return now.astimezone(ZoneInfo(SOCIAL_TZ)).time() >= SOCIAL_FINAL_PUBLISH


def _run_publish_social_briefing() -> None:
    """Invoke ``publish_social_briefing --commit``, ``--final`` at 08:55 (SNOW-1631)."""
    args = ["--commit"]
    if is_final_publish(dt.datetime.now(dt.UTC)):
        args.append("--final")
    logger.info("schedule: firing publish_social_briefing %s", " ".join(args))
    run_command_in_child("publish_social_briefing", *args)


def _run_check_social_token() -> None:
    """Invoke ``check_social_token --commit``: warn before expiry (SNOW-1631)."""
    logger.info("schedule: firing check_social_token")
    run_command_in_child("check_social_token", "--commit")


def _run_prune_command_runs() -> None:
    """Invoke ``prune_command_runs`` to keep the run register small (SNOW-1189)."""
    logger.info("schedule: firing prune_command_runs")
    run_command_in_child("prune_command_runs", "--commit")


def build_scheduler() -> BlockingScheduler:
    """Build and return a configured :class:`BlockingScheduler`.

    The scheduler is *not* started here — call ``.start()`` on the
    returned instance to begin blocking execution.

    Returns
    -------
    BlockingScheduler
        A scheduler with twenty-five jobs pre-registered:

        ``fetch_bulletins``
            Cron: ``minute=2,7`` (every hour at :02 and :07 UTC, SNOW-1380).
        ``send_bulletin_alerts``
            Cron: ``minute=10`` (every hour, after the fetches, SNOW-942).
        ``fetch_weather``
            Cron: ``hour=0,6,12,18`` (four times a day, on the hour UTC).
        ``backfill_weather``
            Cron: ``minute=20`` (every hour, SNOW-1245).
        ``mirror_reference_data``
            Cron: ``minute=40`` (every hour, SNOW-1271).
        ``warm_weather_caches``
            Cron: ``minute=25`` (every hour, SNOW-1711).
        ``warm_map_feeds``
            Cron: ``minute=*/5`` (every five minutes, SNOW-1787).
        ``fetch_snow_depths``
            Cron: ``minute=35`` (every hour, SNOW-1725).
        ``import_ski_tours``
            Cron: ``day_of_week=mon, hour=2, minute=30`` (weekly, SNOW-1276).
        ``import_rest_zones``
            Cron: ``day_of_week=mon, hour=2, minute=50`` (weekly, SNOW-1263).
        ``purge_request_logs``
            Cron: ``hour=3, minute=30`` (once a day, off the fetch hours).
        ``fill_what3words``
            Cron: ``hour=4`` (once a day, off the fetch hours).
        ``reconcile_slope_samples``
            Cron: ``hour=4, minute=30`` (once a day, SNOW-1228).
        ``import_suunto_workouts``
            Cron: ``hour=6, minute=30`` (once a day, SNOW-1652).
        ``check_resort_locations``
            Cron: ``hour=5`` (once a day; read-only detector, SNOW-885).
        ``render_ski_tours``
            Cron: ``hour=5, minute=30`` (once a day, SNOW-1316).
        ``fetch_storm_grid``
            Cron: ``hour=5, minute=30`` (once a day, SNOW-1641).
        ``detect_storms``
            Cron: ``hour=7`` (once a day, after the grid fetch, SNOW-1642).
        ``detect_fronts``
            Cron: ``hour=7, minute=10`` (once a day, after detect_storms,
            SNOW-1676).
        ``purge_expired_oauth_tokens``
            Cron: ``hour=3, minute=45`` (once a day, SNOW-1035).
        ``prune_command_runs``
            Cron: ``hour=3, minute=50`` (once a day, SNOW-1189).
        ``check_ingest``
            Cron: ``minute=50`` (every hour; read-only alarm, SNOW-1423).
        ``prepare_social_briefing``
            Cron: ``hour=7, minute=5`` Europe/Zurich (daily, SNOW-1631).
        ``publish_social_briefing``
            Cron: ``hour=8, minute=15,35,55`` Europe/Zurich (SNOW-1631).
        ``check_social_token``
            Cron: ``hour=9`` Europe/Zurich (daily, SNOW-1631).

    """
    scheduler = BlockingScheduler(timezone="UTC")

    _common = {
        "coalesce": True,
        "max_instances": 1,
        "misfire_grace_time": 300,
    }

    # SNOW-1380: at :02 and :07, off the top of the hour. Before :10
    # (send_bulletin_alerts) even for the slowest run seen, about 3 min.
    scheduler.add_job(
        switched("fetch_bulletins", _run_fetch_bulletins),
        trigger=CronTrigger(minute="2,7", timezone="UTC"),
        id="fetch_bulletins",
        **_common,
    )

    # SNOW-942: at :10, after both bulletin fetches have landed.
    scheduler.add_job(
        switched("send_bulletin_alerts", _run_send_bulletin_alerts),
        trigger=CronTrigger(minute=10, timezone="UTC"),
        id="send_bulletin_alerts",
        **_common,
    )

    scheduler.add_job(
        switched("fetch_weather", _run_fetch_weather),
        trigger=CronTrigger(hour="0,6,12,18", minute=0, timezone="UTC"),
        id="fetch_weather",
        **_common,
    )

    # SNOW-1245: at :20, clear of fetch_weather at :00 and fetch_bulletins
    # at :02 and :07. The two weather jobs share Open-Meteo's per-IP quota; the
    # sweep's default budget is derived from fetch_weather's share of it
    # (backfill.LIVE_FETCHES_PER_DAY must match the trigger above).
    scheduler.add_job(
        switched("backfill_weather", _run_backfill_weather),
        trigger=CronTrigger(minute=20, timezone="UTC"),
        id="backfill_weather",
        **_common,
    )

    # SNOW-1271: at :40, clear of the :02/:07 fetches and the :20 sweep.
    # Database-only — no upstream call — so it competes for nothing else.
    scheduler.add_job(
        switched("mirror_reference_data", _run_mirror_reference_data),
        trigger=CronTrigger(minute=40, timezone="UTC"),
        id="mirror_reference_data",
        **_common,
    )

    # SNOW-1276: weekly, on the quiet stretch before the 03:xx purges. One
    # 17 MB download and a database reconcile; nothing else competes.
    scheduler.add_job(
        switched("import_ski_tours", _run_import_ski_tours),
        trigger=CronTrigger(day_of_week="mon", hour=2, minute=30, timezone="UTC"),
        id="import_ski_tours",
        **_common,
    )

    # SNOW-1263: after the ski import, still before the 03:xx purges. 26
    # small geo.admin requests and a reconcile of about a thousand zones.
    scheduler.add_job(
        switched("import_rest_zones", _run_import_rest_zones),
        trigger=CronTrigger(day_of_week="mon", hour=2, minute=50, timezone="UTC"),
        id="import_rest_zones",
        **_common,
    )

    # SNOW-775: deliberately at :30 on an hour no fetch job runs. The purge
    # holds a delete transaction over a table the request path writes to, so
    # overlapping it with an ingest run would contend for no reason.
    scheduler.add_job(
        switched("purge_request_logs", _run_purge_request_logs),
        trigger=CronTrigger(hour=3, minute=30, timezone="UTC"),
        id="purge_request_logs",
        **_common,
    )

    # SNOW-881: after the purge, on an hour no fetch job runs. Nothing
    # renders a three word address on a timetable, so the only thing this
    # competes for is the outbound connection pool.
    scheduler.add_job(
        switched("fill_what3words", _run_fill_what3words),
        trigger=CronTrigger(hour=4, minute=0, timezone="UTC"),
        id="fill_what3words",
        **_common,
    )

    # SNOW-1228: after fill_what3words and before the 05:00 detector, on an
    # hour no fetch job runs. Like fill_what3words it competes only for the
    # outbound connection pool, and on most days it has nothing to do.
    scheduler.add_job(
        switched("reconcile_slope_samples", _run_reconcile_slope_samples),
        trigger=CronTrigger(hour=4, minute=30, timezone="UTC"),
        id="reconcile_slope_samples",
        **_common,
    )

    # SNOW-1652: the Suunto catch-up, once a day, clear of the 06:00
    # fetch_weather run. The webhook does the work; this finds what it missed.
    scheduler.add_job(
        switched("import_suunto_workouts", _run_import_suunto_workouts),
        trigger=CronTrigger(hour=6, minute=30, timezone="UTC"),
        id="import_suunto_workouts",
        **_common,
    )

    # SNOW-885: a read-only detector, so it competes for nothing — placed on
    # the same quiet stretch as the other two daily jobs, after them, because
    # `link_resort_locations` is what an operator runs in response and there
    # is no reason for the answer to be fresher than daily.
    scheduler.add_job(
        switched("purge_expired_oauth_tokens", _run_purge_expired_oauth_tokens),
        trigger=CronTrigger(hour=3, minute=45, timezone="UTC"),
        id="purge_expired_oauth_tokens",
        **_common,
    )

    # SNOW-1189: closes run-register rows a killed process left RUNNING and
    # deletes scheduled runs past their retention. One small UPDATE and one
    # DELETE, on the quiet stretch with the other two purges.
    scheduler.add_job(
        switched("prune_command_runs", _run_prune_command_runs),
        trigger=CronTrigger(hour=3, minute=50, timezone="UTC"),
        id="prune_command_runs",
        **_common,
    )

    scheduler.add_job(
        switched("check_resort_locations", _run_check_resort_locations),
        trigger=CronTrigger(hour=5, minute=0, timezone="UTC"),
        id="check_resort_locations",
        **_common,
    )

    # SNOW-1316: after the 04:30 reconcile (which used to walk the tours)
    # and the 05:00 detector, on an hour no fetch job runs. It reaches the
    # tile origin only for a tour not yet walked, so most days it asks
    # nothing.
    scheduler.add_job(
        switched("render_ski_tours", _run_render_ski_tours),
        trigger=CronTrigger(hour=5, minute=30, timezone="UTC"),
        id="render_ski_tours",
        **_common,
    )

    # SNOW-1641: the storm grid, once a day. Beside render_ski_tours, which
    # calls the tile origin rather than Open-Meteo; done before the 06:00
    # fetch_weather run that shares the open-meteo slot.
    scheduler.add_job(
        switched("fetch_storm_grid", _run_fetch_storm_grid),
        trigger=CronTrigger(hour=5, minute=30, timezone="UTC"),
        id="fetch_storm_grid",
        **_common,
    )

    # SNOW-1642: storm detection, once a day after the 05:30 grid fetch
    # and the 06:00 fetch_weather run. Reads the database only.
    scheduler.add_job(
        switched("detect_storms", _run_detect_storms),
        trigger=CronTrigger(hour=7, minute=0, timezone="UTC"),
        id="detect_storms",
        **_common,
    )

    # SNOW-1676: front detection, once a day after the grid fetch and
    # detect_storms. Reads the database only.
    scheduler.add_job(
        switched("detect_fronts", _run_detect_fronts),
        trigger=CronTrigger(hour=7, minute=10, timezone="UTC"),
        id="detect_fronts",
        **_common,
    )

    # SNOW-1711: the weather page's caches, hourly, so no visitor waits
    # for a build after new grid data, detect_storms or a release.
    scheduler.add_job(
        switched("warm_weather_caches", _run_warm_weather_caches),
        trigger=CronTrigger(minute=25, timezone="UTC"),
        id="warm_weather_caches",
        **_common,
    )

    # SNOW-1787: every five minutes, to pick up what fetch_weather's tasks
    # wrote; fetch_bulletins runs it as well. Beside other jobs on purpose:
    # a run with nothing changed is a few dozen short queries.
    scheduler.add_job(
        switched("warm_map_feeds", _run_warm_map_feeds),
        trigger=CronTrigger(minute="*/5", timezone="UTC"),
        id="warm_map_feeds",
        **_common,
    )

    # SNOW-1725: SLF's measured snow depth, hourly at :35, clear of :25
    # (warm_weather_caches) and :40 (mirror_reference_data).
    scheduler.add_job(
        switched("fetch_snow_depths", _run_fetch_snow_depths),
        trigger=CronTrigger(minute=35, timezone="UTC"),
        id="fetch_snow_depths",
        **_common,
    )

    # SNOW-1423: the ingest report's alarm. At :50, after the :40 mirror
    # and before the next hour's :02 fetch, so each hourly feed has run
    # since the last check. Read-only: it competes for nothing.
    scheduler.add_job(
        switched("check_ingest", _run_check_ingest),
        trigger=CronTrigger(minute=50, timezone="UTC"),
        id="check_ingest",
        **_common,
    )

    # SNOW-1631: the social briefing, on Swiss time. Prepare after the 07:02
    # bulletin fetch; the render job runs in GitHub Actions at 07:20; publish
    # at 08:15 and retry twice, the last (08:55) failing a post whose images
    # never arrived; check the Meta token once the morning's post is out.
    scheduler.add_job(
        switched("prepare_social_briefing", _run_prepare_social_briefing),
        trigger=CronTrigger(hour=7, minute=5, timezone=SOCIAL_TZ),
        id="prepare_social_briefing",
        **_common,
    )
    scheduler.add_job(
        switched("publish_social_briefing", _run_publish_social_briefing),
        trigger=CronTrigger(hour=8, minute="15,35,55", timezone=SOCIAL_TZ),
        id="publish_social_briefing",
        **_common,
    )
    scheduler.add_job(
        switched("check_social_token", _run_check_social_token),
        trigger=CronTrigger(hour=9, minute=0, timezone=SOCIAL_TZ),
        id="check_social_token",
        **_common,
    )

    logger.info(
        "schedule: built scheduler with %d jobs: %s",
        len(scheduler.get_jobs()),
        [job.id for job in scheduler.get_jobs()],
    )

    return scheduler
