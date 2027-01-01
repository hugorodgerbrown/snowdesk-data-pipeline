"""
apps/mcp_server/ops_tools.py — the staff ops MCP tool registry (SNOW-1191).

The tools Claude calls at ``POST /api/mcp/ops/`` to answer an operator's
questions about one environment: what ran, on which build, with what
result, and whether the estate looks healthy. Every tool is read-only
except the two waffle setters, ``set_switch`` and ``set_flag``, the
command runner's ``run_command`` and the resort writes.
The endpoint is staff-only; the public avalanche tools live in
``apps.mcp_server.tools`` and share only the envelope, ``ToolSpec`` and
``ToolError``.

Two families:

* **The command run register** (``CommandRun``, SNOW-1189) —
  ``list_commands``, ``list_command_runs``, ``get_command_run`` and
  ``command_history``.
* **Deploy steps** (SNOW-1192) — ``deploy_steps_status`` checks the
  ``DEPLOY_STEPS`` file ``bin/cut-release`` ships with each release against
  the register.
* **Health** — ``build_info``, ``ingest_status``, ``bulletin_coverage``,
  ``task_queue_health``, ``weather_freshness``, ``location_estate_health``,
  ``ingest_report`` (SNOW-1423) and ``feature_flags``.
* **Storms** (SNOW-1642) — ``storm_candidates`` lists the storms
  ``detect_storms`` found in recent grid runs; ``storm_grid_forecast``
  (SNOW-1654) returns one run's forecast for one day at every grid point;
  ``fronts`` (SNOW-1676) lists the fronts ``detect_fronts`` found in a run,
  each with the storms it approximately crosses.
* **Forecast check** (SNOW-1782) — ``forecast_check`` sets, for one day,
  each Swiss depth station's measured new snow (``SnowStationDay``)
  beside what the forecast said 0 to 6 days before, with totals per lead.
* **Commands** — ``list_runnable_commands``, ``run_command`` (writes:
  queues an ``mcp_runnable`` command on the task worker) and
  ``get_command_task``, defined in ``apps.mcp_server.command_tools`` and
  merged in at the end of this module.
* **Resorts** (SNOW-1401) — ``get_resort``, ``find_resorts``,
  ``update_resort`` and ``create_resort`` (the last two write: preview,
  then a commit quoting the preview's ``updated_at``, audited with a
  source), defined in ``apps.mcp_server.resort_tools`` and merged in at
  the end.
* **Places** (SNOW-1608) — ``create_place`` and ``remove_place`` (both
  write: preview, then commit, audited with a source), from
  ``apps.mcp_server.place_tools`` and merged in at the end.
* **Docs** (SNOW-1393) — ``search_docs``, ``read_doc`` and ``list_docs``
  over the full documentation corpus, from ``apps.mcp_server.docs_tools``
  and also merged in at the end.
* **Waffle writes** — ``set_switch`` and ``set_flag`` turn an existing
  switch or flag on or off. Each needs the name, the state and a reason,
  changes nothing when the row is already in that state, never creates a
  row, and records every change as an admin ``LogEntry`` against the staff
  account that made it (so it shows in the row's admin History) and as a
  WARNING log line.

Each tool is a plain function returning a JSON-safe dict with a one-line
``summary`` (the text Claude reads first), wrapped by a ``_handle_*``
adapter that validates the raw ``arguments``.
"""

from __future__ import annotations

import datetime as dt
import logging
import math
import os
import platform
import re
import shlex
import uuid
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import django
from django.conf import settings
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.contenttypes.models import ContentType
from django.core.management import get_commands
from django.db import DEFAULT_DB_ALIAS, connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.models import Count, Max, Q
from django.utils import timezone

from apps.bulletins.models import Bulletin, PipelineRun, RegionDayRating
from apps.core.command_register import _environment
from apps.core.models import CommandRun
from apps.core.task_queue import task_queue_health
from apps.locations.models import Location
from apps.mcp_server.command_tools import COMMAND_TOOLS
from apps.mcp_server.docs_corpus import ops_corpus
from apps.mcp_server.docs_tools import docs_tools
from apps.mcp_server.place_tools import PLACE_TOOLS
from apps.mcp_server.resolvers import _PROVIDER_BY_COUNTRY
from apps.mcp_server.resort_tools import RESORT_TOOLS
from apps.mcp_server.tools import (
    ToolError,
    ToolSpec,
    _optional_iso_date,
    _require_str,
)
from apps.public.ingest_report import WINDOWS, as_json, build_report, parse_window
from apps.regions.models import MicroRegion
from apps.weather.models import (
    ForecastRecord,
    Front,
    FrontRun,
    GridPoint,
    SnowStation,
    SnowStationDay,
    StormCandidate,
    Weather,
)
from apps.weather.services.front_detection import (
    LINK_LABEL,
    fronts_for_storm,
    storms_for_front,
)
from apps.weather.services.storm_detection import grid_countries

logger = logging.getLogger(__name__)

# Default and ceiling for every list a tool returns. A register lookup is a
# question about a handful of runs; 100 rows is already more than a reply
# can usefully carry.
DEFAULT_LIMIT: int = 20
MAX_LIMIT: int = 100

# How many region ids bulletin_coverage names per provider before it stops
# listing and only counts.
MISSING_REGIONS_SHOWN: int = 50

# The window the health tools call "recent".
RECENT: dt.timedelta = dt.timedelta(hours=24)

# How many recent waffle changes feature_flags returns from the admin log.
RECENT_WAFFLE_CHANGES: int = 10

# storm_candidates' default and longest look back, in daily runs.
STORM_DAYS: int = 7
MAX_STORM_DAYS: int = 90

# storm_grid_forecast's columns, one value per column in every point's row.
GRID_COLUMNS: tuple[str, ...] = (
    "lat",
    "lon",
    "elevation_m",
    "country",
    "snowfall_cm",
    "freezing_level_min_m",
    "temperature_min_c",
    "gust_max_kmh",
    "wind_direction_700_deg",
    "wind_speed_700_kmh",
    "rain_mm",
    # SNOW-1664: appended, so the earlier columns keep their positions.
    "temperature_max_c",
    "freezing_level_max_m",
)
# The last forecast day a grid run holds, in days after the run.
GRID_LAST_LEAD: int = 6

# forecast_check's leads, in days before the measured day: 0 is the
# on-the-day forecast, 6 the furthest a run reaches.
CHECK_LEADS: tuple[int, ...] = tuple(range(GRID_LAST_LEAD + 1))

# The Earth's mean radius, in km, for forecast_check's nearest grid point.
EARTH_RADIUS_KM: float = 6371.0

# The longest reason a waffle setter accepts; LogEntry.change_message is a
# TextField, so this is about a readable History page, not storage.
MAX_REASON_LENGTH: int = 500

# A flag's ``everyone`` per state: on and off override every other rule,
# targeted hands the decision back to its percent, groups and users.
FLAG_STATES: dict[str, bool | None] = {"on": True, "off": False, "targeted": None}
SWITCH_STATES: dict[str, bool] = {"on": True, "off": False}


# ---------------------------------------------------------------------------
# Argument helpers
# ---------------------------------------------------------------------------


def _optional_str(arguments: dict[str, Any], key: str) -> str | None:
    """Return ``arguments[key]`` as a stripped string, or None when absent.

    Args:
        arguments: The raw JSON-RPC ``arguments`` dict.
        key: The optional argument name.

    Returns:
        The value, or None when absent or blank.

    Raises:
        ToolError: The value is present but not a string.

    """
    value = arguments.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ToolError(f"'{key}' must be a string when supplied.")
    return value.strip() or None


def _limit(arguments: dict[str, Any]) -> int:
    """Return the ``limit`` argument, defaulted and clamped to ``MAX_LIMIT``.

    Args:
        arguments: The raw JSON-RPC ``arguments`` dict.

    Returns:
        A limit between 1 and ``MAX_LIMIT``.

    Raises:
        ToolError: ``limit`` is present but not a positive integer.

    """
    value = arguments.get("limit", DEFAULT_LIMIT)
    # bool is an int subclass; True must not read as a limit of one.
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ToolError("'limit' must be a positive integer.")
    return min(value, MAX_LIMIT)


def _choice(arguments: dict[str, Any], key: str, choices: Any) -> str | None:
    """Return an optional TextChoices argument, upper-cased and validated.

    Args:
        arguments: The raw JSON-RPC ``arguments`` dict.
        key: The optional argument name.
        choices: The ``TextChoices`` class the value must belong to.

    Returns:
        The canonical value, or None when absent.

    Raises:
        ToolError: The value is not one of the choices.

    """
    value = _optional_str(arguments, key)
    if value is None:
        return None
    value = value.upper()
    if value not in choices.values:
        raise ToolError(f"'{key}' must be one of {', '.join(choices.values)}.")
    return value


def _iso(value: dt.datetime | dt.date | None) -> str | None:
    """Return an ISO-8601 string for a date or datetime, or None.

    Args:
        value: The value to format.

    Returns:
        The ISO string, or None for None.

    """
    return value.isoformat() if value is not None else None


# ---------------------------------------------------------------------------
# The command run register
# ---------------------------------------------------------------------------


def _run_row(run: CommandRun) -> dict[str, Any]:
    """Return the slim shape of one run used by every list.

    Leaves out the output tail and the traceback; ``get_command_run``
    returns those.

    Args:
        run: The run to serialise.

    Returns:
        A JSON-safe dict.

    """
    duration = run.duration
    return {
        "id": str(run.uuid),
        "command": run.command,
        "mode": run.mode,
        "status": run.status,
        "exit_code": run.exit_code,
        "started_at": _iso(run.started_at),
        "finished_at": _iso(run.finished_at),
        "duration_seconds": round(duration.total_seconds(), 1) if duration else None,
        "counts": run.counts,
        "arguments": run.arguments,
        "invoked_via": run.invoked_via,
        "operator": run.operator,
        "git_sha": run.git_sha,
        "release": run.release,
    }


def list_commands() -> dict[str, Any]:
    """Return every project command with its run count and last run.

    A command with no row is listed under ``never_run``: on a fresh
    environment that is the answer to "has the backfill been run here?".

    Returns:
        ``commands`` (one entry per command that has run, newest first),
        ``never_run`` (project commands with no row) and ``summary``.

    """
    stats = {
        row["command"]: row
        for row in CommandRun.objects.values("command").annotate(
            runs=Count("id"),
            commit_runs=Count("id", filter=Q(mode=CommandRun.MODE.COMMIT)),
            last_started_at=Max("started_at"),
        )
    }
    latest: dict[str, CommandRun] = {}
    # One pass over the newest row per command: order newest first and keep
    # the first seen. The register is small (scheduled rows are pruned at 90
    # days), and only the slim columns are loaded.
    for run in CommandRun.objects.only(
        "uuid", "command", "mode", "status", "started_at", "git_sha", "release"
    ).order_by("-started_at"):
        latest.setdefault(run.command, run)

    commands = [
        {
            "command": name,
            "runs": stats[name]["runs"],
            "commit_runs": stats[name]["commit_runs"],
            "last_run": {
                "id": str(latest[name].uuid),
                "mode": latest[name].mode,
                "status": latest[name].status,
                "started_at": _iso(latest[name].started_at),
                "git_sha": latest[name].git_sha,
                "release": latest[name].release,
            },
        }
        for name in sorted(latest, key=lambda n: latest[n].started_at, reverse=True)
    ]
    project = {name for name, app in get_commands().items() if app.startswith("apps.")}
    never_run = sorted(project - set(latest))
    return {
        "commands": commands,
        "never_run": never_run,
        "summary": (
            f"{len(commands)} command(s) have run here; "
            f"{len(never_run)} project command(s) never have."
        ),
    }


def list_command_runs(
    *,
    command: str | None = None,
    status: str | None = None,
    mode: str | None = None,
    invoked_via: str | None = None,
    release: str | None = None,
    git_sha: str | None = None,
    since: dt.date | None = None,
    limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """Return runs matching every filter given, newest first.

    Args:
        command: Exact command name, e.g. ``rebuild_render_models``.
        status: A ``CommandRun.STATUS`` value.
        mode: A ``CommandRun.MODE`` value.
        invoked_via: A ``CommandRun.INVOKED_VIA`` value.
        release: The release number the run was stamped with, e.g. ``45``.
        git_sha: A git SHA or a prefix of one (at least 7 characters).
        since: Only runs started on or after this day (UTC).
        limit: The most rows to return.

    Returns:
        ``runs``, ``total`` (matches before the limit) and ``summary``.

    """
    runs = CommandRun.objects.all()
    if command:
        runs = runs.for_command(command)
    if status:
        runs = runs.filter(status=status)
    if mode:
        runs = runs.filter(mode=mode)
    if invoked_via:
        runs = runs.filter(invoked_via=invoked_via)
    if release:
        runs = runs.filter(release=release)
    if git_sha:
        runs = runs.filter(git_sha__startswith=git_sha)
    if since:
        start = dt.datetime.combine(since, dt.time.min, tzinfo=dt.UTC)
        runs = runs.filter(started_at__gte=start)
    total = runs.count()
    rows = [_run_row(run) for run in runs.order_by("-started_at")[:limit]]
    return {
        "runs": rows,
        "total": total,
        "summary": f"{total} matching run(s); showing {len(rows)}.",
    }


def _handle_list_command_runs(arguments: dict[str, Any]) -> dict[str, Any]:
    """Validate ``list_command_runs`` arguments and call it."""
    git_sha = _optional_str(arguments, "git_sha")
    if git_sha is not None and len(git_sha) < 7:
        raise ToolError("'git_sha' must be at least 7 characters.")
    return list_command_runs(
        command=_optional_str(arguments, "command"),
        status=_choice(arguments, "status", CommandRun.STATUS),
        mode=_choice(arguments, "mode", CommandRun.MODE),
        invoked_via=_choice(arguments, "invoked_via", CommandRun.INVOKED_VIA),
        release=_optional_str(arguments, "release"),
        git_sha=git_sha,
        since=_optional_iso_date(arguments, "since"),
        limit=_limit(arguments),
    )


def get_command_run(run_id: str) -> dict[str, Any]:
    """Return one run in full: output tail, traceback, host and children.

    Args:
        run_id: The run's ``id`` as the list tools return it (a UUID).

    Returns:
        The run's full record plus ``children`` (runs it started through
        ``call_command``) and ``summary``.

    Raises:
        ToolError: ``run_id`` is not a UUID or names no run.

    """
    try:
        key = uuid.UUID(run_id)
    except ValueError as exc:
        raise ToolError(f"'run_id' is not a run id: {run_id!r}.") from exc
    run = CommandRun.objects.select_related("parent").filter(uuid=key).first()
    if run is None:
        raise ToolError(f"No run with id {run_id!r}.")
    record = _run_row(run)
    record.update(
        {
            "app_label": run.app_label,
            "argv": run.argv,
            "output_tail": run.output_tail,
            "error": run.error,
            "host": run.host,
            "service": run.service,
            "instance": run.instance,
            "environment": run.environment,
            "parent_id": str(run.parent.uuid) if run.parent else None,
            "children": [
                _run_row(child)
                for child in CommandRun.objects.filter(parent=run).order_by(
                    "started_at"
                )
            ],
        }
    )
    record["summary"] = (
        f"{run.command} [{run.mode}] {run.status} on release "
        f"{run.release or '?'} ({run.git_sha[:7] or '?'})."
    )
    return record


def _handle_get_command_run(arguments: dict[str, Any]) -> dict[str, Any]:
    """Validate ``get_command_run`` arguments and call it."""
    run_id = _optional_str(arguments, "run_id")
    if run_id is None:
        raise ToolError("'run_id' is required.")
    return get_command_run(run_id)


def command_history(command: str) -> dict[str, Any]:
    """Return one command's history grouped by the build it ran on.

    Answers "was this committed on the current deploy?": for each git SHA,
    newest first, the latest dry run and the latest commit run, so their
    counts can be compared side by side.

    Args:
        command: Exact command name.

    Returns:
        ``builds`` (one entry per SHA), ``current_git_sha``,
        ``committed_on_current_build`` and ``summary``.

    Raises:
        ToolError: The command has never run here.

    """
    runs = list(CommandRun.objects.for_command(command).order_by("-started_at"))
    if not runs:
        raise ToolError(
            f"{command!r} has never run here. list_commands lists those that have."
        )
    builds: dict[str, dict[str, Any]] = {}
    for run in runs:
        build = builds.setdefault(
            run.git_sha,
            {
                "git_sha": run.git_sha,
                "release": run.release,
                "runs": 0,
                "last_dry_run": None,
                "last_commit_run": None,
            },
        )
        build["runs"] += 1
        slot = {
            CommandRun.MODE.COMMIT: "last_commit_run",
            CommandRun.MODE.DRY_RUN: "last_dry_run",
        }.get(CommandRun.MODE(run.mode))
        if slot and build[slot] is None:
            build[slot] = _run_row(run)

    current = settings.RELEASE_VERSION
    on_current = builds.get(current, {}).get("last_commit_run")
    committed = bool(on_current and on_current["status"] == CommandRun.STATUS.SUCCEEDED)
    return {
        "command": command,
        "current_git_sha": current,
        "committed_on_current_build": committed,
        "builds": list(builds.values()),
        "summary": (
            f"{command}: {len(runs)} run(s) across {len(builds)} build(s); "
            + (
                "committed successfully on the current build."
                if committed
                else "no successful commit run on the current build."
            )
        ),
    }


def _handle_command_history(arguments: dict[str, Any]) -> dict[str, Any]:
    """Validate ``command_history`` arguments and call it."""
    command = _optional_str(arguments, "command")
    if command is None:
        raise ToolError("'command' is required.")
    return command_history(command)


# ---------------------------------------------------------------------------
# Deploy steps
# ---------------------------------------------------------------------------

# The release ordinal in the header bin/cut-release writes.
_STEPS_RELEASE = re.compile(r"release v(\d+)")


def _read_deploy_steps(path: Path) -> tuple[str | None, list[str]] | None:
    """Read a ``DEPLOY_STEPS`` file into its release and its steps.

    Args:
        path: The file to read.

    Returns:
        ``(release, steps)`` — the release named in the header (or None)
        and the non-comment lines — or None when the file is absent.

    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    match = _STEPS_RELEASE.search(text)
    steps = [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    return (match.group(1) if match else None), steps


def _step_status(step: str, release: str, known: set[str]) -> dict[str, Any]:
    """Return one step's state on this release from the register.

    A step that passes ``--commit`` is done only by a successful commit
    run; any other step by any successful run. Only runs stamped with the
    release now deployed count — a run on an earlier build is the step
    rehearsed, not the step done.

    Args:
        step: The step as written, e.g. ``rebuild_track_renders --commit``.
        release: The release now deployed.
        known: The project's command names.

    Returns:
        ``step``, ``command``, ``state`` (``DONE``, ``FAILED``,
        ``DRY_RUN_ONLY``, ``PENDING`` or ``UNKNOWN_COMMAND``) and the
        deciding run, if any.

    """
    try:
        tokens = shlex.split(step)
    except ValueError:
        tokens = step.split()
    command = tokens[0] if tokens else ""
    entry: dict[str, Any] = {"step": step, "command": command, "run": None}
    if command not in known:
        entry["state"] = "UNKNOWN_COMMAND"
        return entry
    runs = CommandRun.objects.for_command(command).filter(release=release)
    if "--commit" in tokens:
        runs = runs.filter(mode=CommandRun.MODE.COMMIT)
    runs = runs.order_by("-started_at")
    done = runs.filter(status=CommandRun.STATUS.SUCCEEDED).first()
    latest = done or runs.first()
    if done:
        entry["state"] = "DONE"
    elif latest:
        entry["state"] = "FAILED"
    elif (
        CommandRun.objects.for_command(command)
        .filter(release=release, mode=CommandRun.MODE.DRY_RUN)
        .exists()
    ):
        entry["state"] = "DRY_RUN_ONLY"
    else:
        entry["state"] = "PENDING"
    entry["run"] = _run_row(latest) if latest else None
    return entry


def deploy_steps_status(path: Path | None = None) -> dict[str, Any]:
    """Return which of this release's deploy steps have run here.

    Reads ``DEPLOY_STEPS`` — written into the release commit by
    ``bin/cut-release`` from the release's ``Deploy-Step:`` trailers — and
    checks each step against the register for the release now deployed.

    Args:
        path: The steps file; defaults to ``DEPLOY_STEPS`` at the repo root.
            A test seam.

    Returns:
        ``release`` (deployed), ``file_release`` (named in the file),
        ``steps`` (one entry per step, see ``_step_status``), ``outstanding``
        and ``summary``.

    """
    release = settings.APP_RELEASE
    parsed = _read_deploy_steps(path or Path(settings.BASE_DIR) / "DEPLOY_STEPS")
    if parsed is None:
        return {
            "release": release,
            "file_release": None,
            "steps": [],
            "outstanding": 0,
            "summary": (
                "This build has no DEPLOY_STEPS file; it predates SNOW-1192 or "
                "was not cut by bin/cut-release."
            ),
        }
    file_release, steps = parsed
    known = {name for name, app in get_commands().items() if app.startswith("apps.")}
    entries = [_step_status(step, release, known) for step in steps]
    outstanding = sum(1 for entry in entries if entry["state"] != "DONE")
    summary = (
        f"Release {release}: {len(entries) - outstanding}/{len(entries)} deploy "
        "step(s) done."
        if entries
        else f"Release {release} ships no deploy steps."
    )
    if file_release and file_release != release:
        # Staging runs main, whose VERSION lags the release being prepared.
        summary += f" The file names release {file_release}, not {release}."
    return {
        "release": release,
        "file_release": file_release,
        "steps": entries,
        "outstanding": outstanding,
        "summary": summary,
    }


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


def _migration_state() -> dict[str, Any]:
    """Return the unapplied migrations on the default database.

    Returns:
        ``unapplied`` (``app.name`` strings) and ``unapplied_count``.

    """
    executor = MigrationExecutor(connections[DEFAULT_DB_ALIAS])
    targets = executor.loader.graph.leaf_nodes()
    plan = executor.migration_plan(targets)
    unapplied = [f"{migration.app_label}.{migration.name}" for migration, _ in plan]
    return {"unapplied": unapplied, "unapplied_count": len(unapplied)}


def build_info() -> dict[str, Any]:
    """Return the build this process serves and when it went live.

    ``released_at`` is the time the build ran (``BUILT_AT``, written by
    ``bin/build.sh``), falling back to boot time where no build wrote it;
    ``booted_at`` is when this process started. A recent boot on an old
    release is a restart, not a deploy.

    Returns:
        Identity, timing, runtime and migration state, plus ``summary``.

    """
    migrations = _migration_state()
    release = settings.APP_RELEASE
    return {
        "git_sha": settings.RELEASE_VERSION,
        "release": release,
        "released_at": settings.APP_RELEASED_AT,
        "booted_at": settings.APP_BOOTED_AT,
        "site_environment": settings.SITE_ENVIRONMENT,
        "settings_overlay": _environment(),
        "render_service": os.environ.get("RENDER_SERVICE_NAME", ""),
        "render_instance": os.environ.get("RENDER_INSTANCE_ID", ""),
        "python": platform.python_version(),
        "django": django.get_version(),
        "debug": settings.DEBUG,
        **migrations,
        "summary": (
            f"Release {release or '?'} ({settings.RELEASE_VERSION[:7]}) released "
            f"{settings.APP_RELEASED_AT}; {migrations['unapplied_count']} "
            "unapplied migration(s)."
        ),
    }


def ingest_status(*, now: dt.datetime | None = None) -> dict[str, Any]:
    """Return how fresh each provider's bulletins are, and the fetch's health.

    Args:
        now: The reference time; defaults to now. A test seam.

    Returns:
        ``providers`` (per source: bulletin count, latest issue and target
        date, last stored), ``last_fetch`` (the newest ``fetch_bulletins``
        run), ``pipeline_runs_24h`` (by status) and ``summary``.

    """
    now = now or timezone.now()
    providers = []
    for source in Bulletin.Source:
        latest = Bulletin.objects.filter(source=source).aggregate(
            bulletins=Count("id"),
            latest_issued_at=Max("issued_at"),
            latest_target_date=Max("target_date"),
            last_stored_at=Max("updated_at"),
        )
        issued = latest["latest_issued_at"]
        providers.append(
            {
                "source": source.value,
                "bulletins": latest["bulletins"],
                "latest_issued_at": _iso(issued),
                "hours_since_issue": (
                    round((now - issued).total_seconds() / 3600, 1) if issued else None
                ),
                "latest_target_date": _iso(latest["latest_target_date"]),
                "last_stored_at": _iso(latest["last_stored_at"]),
            }
        )
    last_fetch = (
        CommandRun.objects.for_command("fetch_bulletins")
        .order_by("-started_at")
        .first()
    )
    recent = Counter(
        PipelineRun.objects.filter(started_at__gte=now - RECENT).values_list(
            "status", flat=True
        )
    )
    stalest = max(
        (p for p in providers if p["hours_since_issue"] is not None),
        key=lambda p: p["hours_since_issue"],
        default=None,
    )
    return {
        "providers": providers,
        "last_fetch": _run_row(last_fetch) if last_fetch else None,
        "pipeline_runs_24h": dict(recent),
        "summary": (
            "No bulletins stored."
            if stalest is None
            else (
                f"Stalest provider {stalest['source']}: last issue "
                f"{stalest['hours_since_issue']}h ago; "
                f"{recent.get(PipelineRun.Status.FAILED, 0)} failed and "
                f"{recent.get(PipelineRun.Status.PARTIAL, 0)} partial pipeline "
                "run(s) in 24h."
            )
        ),
    }


def bulletin_coverage(day: dt.date) -> dict[str, Any]:
    """Return, per provider, which of its regions have a rating for a day.

    A region counts as rated when its ``RegionDayRating`` for the day
    carries a rating other than ``no_rating``. A region split into finer
    ones (``AT-03-01`` into ``AT-03-01-01`` and ``AT-03-01-02``) is no
    longer published, so it is not expected (SNOW-1458).

    Args:
        day: The day to check.

    Returns:
        ``providers`` (per source: expected, rated, and up to
        ``MISSING_REGIONS_SHOWN`` missing region ids), ``date`` and
        ``summary``.

    """
    rated = set(
        RegionDayRating.objects.filter(date=day)
        .exclude(max_rating=RegionDayRating.Rating.NO_RATING)
        .values_list("region__region_id", flat=True)
    )
    providers = []
    for source in Bulletin.Source:
        countries = [c for c, p in _PROVIDER_BY_COUNTRY.items() if p == source.value]
        expected = _published_regions(
            MicroRegion.objects.filter(
                subregion__major__country__in=countries
            ).values_list("region_id", flat=True)
        )
        missing = sorted(expected - rated)
        providers.append(
            {
                "source": source.value,
                "expected": len(expected),
                "rated": len(expected & rated),
                "missing_count": len(missing),
                "missing": missing[:MISSING_REGIONS_SHOWN],
            }
        )
    gaps = [p for p in providers if p["missing_count"]]
    return {
        "date": day.isoformat(),
        "providers": providers,
        "summary": (
            f"{day}: every provider's regions are rated."
            if not gaps
            else f"{day}: "
            + "; ".join(
                f"{p['source']} {p['rated']}/{p['expected']} rated" for p in gaps
            )
            + "."
        ),
    }


def _published_regions(region_ids: Iterable[str]) -> set[str]:
    """Drop every region another region's id extends, a split region's parent.

    The EAWS keeps a retired region beside the regions that replaced it,
    and the fixtures keep its row because ratings and resorts point at it;
    a provider no longer rates it, so counting it would report a gap that
    is not one.

    Args:
        region_ids: Micro-region ids.

    Returns:
        The ids that no other id in ``region_ids`` begins with ``id + "-"``.

    """
    ids = set(region_ids)
    prefixes = {
        "-".join(parts[:end])
        for parts in (region_id.split("-") for region_id in ids)
        for end in range(1, len(parts))
    }
    return ids - prefixes


def _handle_bulletin_coverage(arguments: dict[str, Any]) -> dict[str, Any]:
    """Validate ``bulletin_coverage`` arguments and call it."""
    return bulletin_coverage(
        _optional_iso_date(arguments, "date") or timezone.localdate()
    )


def ingest_report(window: str = "24h") -> dict[str, Any]:
    """Return what each scheduled feed pulled in over a window (SNOW-1423).

    The same report as the staff page at ``/_ingest/``.

    Args:
        window: ``1h``, ``24h`` or ``7d``.

    Returns:
        The report from ``apps.public.ingest_report.build_report``, with
        every datetime as an ISO string; its ``summary`` names the red feeds.

    """
    return as_json(build_report(window, now=timezone.now()))


def _handle_ingest_report(arguments: dict[str, Any]) -> dict[str, Any]:
    """Validate ``ingest_report`` arguments and call it."""
    try:
        window = parse_window(_optional_str(arguments, "window"))
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    return ingest_report(window)


def weather_freshness(*, today: dt.date | None = None) -> dict[str, Any]:
    """Return whether every active location has today's weather row.

    Args:
        today: The day to check; defaults to today. A test seam.

    Returns:
        ``active_locations``, ``with_today``, ``missing_today``,
        ``last_fetched_at``, ``last_fetch`` (the newest ``fetch_weather``
        run) and ``summary``.

    """
    today = today or timezone.localdate()
    active = Location.objects.active()
    total = active.count()
    with_today = active.filter(weather__observed_on=today).count()
    last_fetched = Weather.objects.aggregate(last=Max("fetched_at"))["last"]
    last_fetch = (
        CommandRun.objects.for_command("fetch_weather").order_by("-started_at").first()
    )
    return {
        "date": today.isoformat(),
        "active_locations": total,
        "with_today": with_today,
        "missing_today": total - with_today,
        "last_fetched_at": _iso(last_fetched),
        "last_fetch": _run_row(last_fetch) if last_fetch else None,
        "summary": (
            f"{with_today}/{total} active location(s) have weather for {today}; "
            f"last fetched {_iso(last_fetched) or 'never'}."
        ),
    }


def _storm_row(candidate: StormCandidate) -> dict[str, Any]:
    """Return one storm candidate as a JSON-safe dict.

    Args:
        candidate: The candidate to serialise.

    Returns:
        Its run, window, pattern, resorts and regions.

    """
    return {
        "countries": list(candidate.countries or []),
        "run": _iso(candidate.forecast_on),
        "first_day": _iso(candidate.first_day),
        "last_day": _iso(candidate.last_day),
        "pattern": candidate.pattern,
        "pattern_label": candidate.get_pattern_display(),
        "confirmed": candidate.confirmed,
        "runs_seen": candidate.runs_seen,
        "resorts": f"{candidate.resorts_hit} of {candidate.resorts_total} resorts",
        "resorts_hit": candidate.resorts_hit,
        "resorts_total": candidate.resorts_total,
        "threshold_cm": candidate.threshold_cm,
        "grid_share": candidate.grid_share,
        "points_total": candidate.points_total,
        "steering_direction_deg": candidate.steering_direction_deg,
        "freezing_level_drop_m": candidate.freezing_level_drop_m,
        "regions": candidate.regions,
        "fronts": _fronts_summary(candidate),
    }


def _fronts_summary(candidate: StormCandidate) -> dict[str, Any]:
    """Return the fronts that approximately cross a storm, counted by kind.

    Args:
        candidate: The storm candidate.

    Returns:
        ``link`` (the caveat), ``total`` and ``by_kind``, zeros included.

    """
    by_kind = dict.fromkeys(Front.Kind.values, 0)
    matching = fronts_for_storm(candidate)
    for front in matching:
        by_kind[front.kind] += 1
    return {"link": LINK_LABEL, "total": len(matching), "by_kind": by_kind}


def storm_candidates(
    *,
    country: str | None = None,
    confirmed_only: bool = False,
    days: int = STORM_DAYS,
    today: dt.date | None = None,
) -> dict[str, Any]:
    """Return the storms ``detect_storms`` found in recent grid runs (SNOW-1642).

    A storm lists every country it covers (SNOW-1694). ``country`` keeps
    the storms that list it, matched in Python (``countries`` is a JSON
    list, portable to SQLite) before the slice, so ``total`` counts every
    match.

    Args:
        country: Only the storms covering this ISO country code.
        confirmed_only: Only the storms two runs in a row have found.
        days: How many daily runs back to look, today's included.
        today: The day to count back from; defaults to today (UTC). A test
            seam.

    Returns:
        ``candidates`` (newest run first, at most ``MAX_LIMIT``), ``total``
        and ``summary``.

    """
    today = today or timezone.now().astimezone(dt.UTC).date()
    since = today - dt.timedelta(days=days - 1)
    candidates = StormCandidate.objects.filter(forecast_on__gte=since)
    if confirmed_only:
        candidates = candidates.confirmed()
    matching = list(candidates.order_by("-forecast_on", "first_day"))
    if country:
        code = country.upper()
        matching = [c for c in matching if code in (c.countries or [])]
    total = len(matching)
    rows = [_storm_row(candidate) for candidate in matching[:MAX_LIMIT]]
    kind = "confirmed storm candidate(s)" if confirmed_only else "storm candidate(s)"
    where = f" in {country.upper()}" if country else ""
    return {
        "since": since.isoformat(),
        "candidates": rows,
        "total": total,
        "summary": f"{total} {kind}{where} in the runs since {since}.",
    }


def _handle_storm_candidates(arguments: dict[str, Any]) -> dict[str, Any]:
    """Validate ``storm_candidates`` arguments and call it."""
    country = _optional_str(arguments, "country")
    if country is not None and len(country) != 2:
        raise ToolError("'country' must be a two-letter ISO code, e.g. 'CH'.")
    confirmed_only = arguments.get("confirmed_only", False)
    if not isinstance(confirmed_only, bool):
        raise ToolError("'confirmed_only' must be true or false.")
    days = arguments.get("days", STORM_DAYS)
    if isinstance(days, bool) or not isinstance(days, int) or days < 1:
        raise ToolError("'days' must be a positive integer.")
    return storm_candidates(
        country=country,
        confirmed_only=confirmed_only,
        days=min(days, MAX_STORM_DAYS),
    )


def _front_row(front: Front) -> dict[str, Any]:
    """Return one front snapshot as a JSON-safe dict, with its matching storms.

    Args:
        front: The front.

    Returns:
        Its run, hours, kind, countries, direction, change, points and the
        storms it approximately crosses (``[]`` when none).

    """
    return {
        "kind": front.kind,
        "kind_label": front.get_kind_display(),
        "run": _iso(front.forecast_on),
        "valid_from": _iso(front.valid_from),
        "valid_to": _iso(front.valid_to),
        "countries": list(front.countries or []),
        "direction_deg": front.mean_direction_deg,
        "mean_change_c": front.mean_change_c,
        "point_count": front.point_count,
        "points": front.points,
        "storm_link": LINK_LABEL,
        "matching_storms": [
            {
                "countries": list(storm.countries or []),
                "first_day": _iso(storm.first_day),
                "last_day": _iso(storm.last_day),
                "pattern": storm.pattern,
                "pattern_label": storm.get_pattern_display(),
            }
            for storm in storms_for_front(front)
        ],
    }


def fronts(
    *,
    day: dt.date | None = None,
    kind: str | None = None,
    country: str | None = None,
) -> dict[str, Any]:
    """Return the fronts ``detect_fronts`` found in one run (SNOW-1676).

    The run is the newest one reconciled, or with ``day`` the newest on or
    before it: the freshest forecast for that day. ``country`` keeps the
    fronts that list it, matched in Python (``countries`` is a JSON list)
    before the slice, so ``total`` counts every match.

    Args:
        day: Only the fronts whose snapshot ends on this UTC day.
        kind: Only fronts of this ``Front.Kind``.
        country: Only the fronts crossing this ISO country code.

    Returns:
        ``run``, ``fronts`` (by ``valid_to``, at most ``MAX_LIMIT``),
        ``total`` and ``summary``.

    """
    markers = FrontRun.objects.order_by("-forecast_on")
    if day is not None:
        markers = markers.filter(forecast_on__lte=day)
    run = markers.values_list("forecast_on", flat=True).first()
    if run is None:
        return {
            "run": None,
            "fronts": [],
            "total": 0,
            "summary": "No front run recorded"
            + (f" on or before {day}." if day else "."),
        }
    rows = Front.objects.for_run(run)
    if day is not None:
        start = dt.datetime.combine(day, dt.time(), tzinfo=dt.UTC)
        rows = rows.filter(
            valid_to__gte=start, valid_to__lt=start + dt.timedelta(days=1)
        )
    if kind:
        rows = rows.of_kind(kind)
    matching = list(rows.order_by("valid_to", "kind", "anchor_latitude"))
    if country:
        code = country.upper()
        matching = [front for front in matching if code in (front.countries or [])]
    total = len(matching)
    what = f"{Front.Kind(kind).label.lower()} front(s)" if kind else "front(s)"
    where = f" crossing {country.upper()}" if country else ""
    when = f" ending on {day}" if day else ""
    return {
        "run": run.isoformat(),
        "fronts": [_front_row(front) for front in matching[:MAX_LIMIT]],
        "total": total,
        "summary": f"{total} {what}{where}{when} in the {run} run.",
    }


def _handle_fronts(arguments: dict[str, Any]) -> dict[str, Any]:
    """Validate ``fronts`` arguments and call it."""
    country = _optional_str(arguments, "country")
    if country is not None and len(country) != 2:
        raise ToolError("'country' must be a two-letter ISO code, e.g. 'CH'.")
    return fronts(
        day=_optional_date(arguments, "day"),
        kind=_choice(arguments, "kind", Front.Kind),
        country=country,
    )


def _rounded(value: float | None, places: int = 1) -> float | None:
    """Return ``value`` rounded to ``places``, or None when it is None.

    Args:
        value: The figure, or None.
        places: Decimal places to keep.

    Returns:
        The rounded figure, or None.

    """
    return None if value is None else round(value, places)


def storm_grid_forecast(
    *,
    run: dt.date | None = None,
    day: dt.date | None = None,
    country: str | None = None,
    min_snow_cm: float | None = None,
    today: dt.date | None = None,
) -> dict[str, Any]:
    """Return one grid run's forecast for one day at every grid point (SNOW-1654).

    Each point's row follows ``GRID_COLUMNS``. ``countries`` counts, per
    country, the points at ``STORM_POINT_SNOW_CM`` or more out of the
    country's grid points, before ``min_snow_cm`` filters. It describes
    where it snows; ``detect_storms`` no longer reads a country's share,
    but connected areas on the whole grid (SNOW-1694).

    Args:
        run: The grid run (the UTC day it was fetched); defaults to today.
        day: The forecast day; defaults to the day after the run.
        country: Only this ISO country code.
        min_snow_cm: Only points forecast at least this much new snow.
        today: The day ``run`` defaults to; defaults to today (UTC). A test
            seam.

    Returns:
        ``run``, ``day``, ``columns``, ``points``, ``countries`` and
        ``summary``.

    """
    run = run or today or timezone.now().astimezone(dt.UTC).date()
    day = day or run + dt.timedelta(days=1)
    records = (
        ForecastRecord.objects.filter(
            source=ForecastRecord.Source.LIVE,
            grid_point__isnull=False,
            forecast_on=run,
            observed_on=day,
        )
        .select_related("grid_point")
        .order_by("grid_point_id")
    )
    if country:
        records = records.filter(grid_point__country=country.upper())
    threshold = settings.STORM_POINT_SNOW_CM
    totals = grid_countries(country)
    significant: Counter[str] = Counter()
    points: list[list[Any]] = []
    read = 0
    for record in records:
        read += 1
        point = record.grid_point
        if point is None:  # filtered out above; narrows the type
            continue
        snow = record.snowfall_cm
        if point.country and snow is not None and snow >= threshold:
            significant[point.country] += 1
        if min_snow_cm is not None and (snow is None or snow < min_snow_cm):
            continue
        points.append(
            [
                round(point.latitude, 4),
                round(point.longitude, 4),
                _rounded(point.elevation_m, 0),
                point.country,
                _rounded(snow),
                _rounded(record.freezing_level_min_m, 0),
                _rounded(record.temperature_min_c),
                _rounded(record.gust_max_kmh, 0),
                _rounded(record.wind_direction_700_deg, 0),
                _rounded(record.wind_speed_700_kmh, 0),
                _rounded(record.rain_mm),
                _rounded(record.temperature_max_c),
                _rounded(record.freezing_level_max_m, 0),
            ]
        )
    countries = {
        code: {
            "significant": significant[code],
            "total": total,
            "share": round(significant[code] / total, 3) if total else 0.0,
        }
        for code, total in sorted(totals.items())
    }
    where = f" in {country.upper()}" if country else ""
    if not read:
        summary = (
            f"No grid records for the {run} run on {day}{where}: "
            "the grid run hasn't landed."
        )
        countries = {}
    else:
        shares = ", ".join(
            f"{code} {row['significant']} of {row['total']}"
            for code, row in countries.items()
        )
        summary = (
            f"{len(points)} grid point(s){where}, {run} run, {day}. "
            f"At {threshold:g} cm or more: {shares}."
        )
    return {
        "run": run.isoformat(),
        "day": day.isoformat(),
        "columns": list(GRID_COLUMNS),
        "points": points,
        "countries": countries,
        "summary": summary,
    }


def _optional_date(arguments: dict[str, Any], key: str) -> dt.date | None:
    """Return ``arguments[key]`` as an ISO date, or None when absent.

    Args:
        arguments: The raw JSON-RPC ``arguments`` dict.
        key: The optional argument name.

    Returns:
        The date, or None when absent or blank.

    Raises:
        ToolError: The value is not an ISO date.

    """
    value = _optional_str(arguments, key)
    if value is None:
        return None
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        raise ToolError(f"'{key}' must be an ISO date, e.g. '2026-12-10'.") from None


def _handle_storm_grid_forecast(arguments: dict[str, Any]) -> dict[str, Any]:
    """Validate ``storm_grid_forecast`` arguments and call it."""
    run = _optional_date(arguments, "run")
    day = _optional_date(arguments, "day")
    if day is not None:
        start = run or timezone.now().astimezone(dt.UTC).date()
        if not 0 <= (day - start).days <= GRID_LAST_LEAD:
            raise ToolError(
                f"'day' must be the run's day or up to {GRID_LAST_LEAD} days after it."
            )
    country = _optional_str(arguments, "country")
    if country is not None and len(country) != 2:
        raise ToolError("'country' must be a two-letter ISO code, e.g. 'CH'.")
    min_snow_cm = arguments.get("min_snow_cm")
    if min_snow_cm is not None and (
        isinstance(min_snow_cm, bool)
        or not isinstance(min_snow_cm, int | float)
        or min_snow_cm < 0
    ):
        raise ToolError("'min_snow_cm' must be a number, zero or more.")
    return storm_grid_forecast(
        run=run, day=day, country=country, min_snow_cm=min_snow_cm
    )


def _equirectangular_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return the equirectangular distance between two points, in km.

    Close enough at the scale of a 10 km grid, and cheaper than haversine
    over every grid point in a country.

    Args:
        lat1: The first point's latitude, degrees.
        lon1: The first point's longitude, degrees.
        lat2: The second point's latitude, degrees.
        lon2: The second point's longitude, degrees.

    Returns:
        The distance, in km.

    """
    mean_lat = math.radians((lat1 + lat2) / 2)
    x = math.radians(lon2 - lon1) * math.cos(mean_lat)
    y = math.radians(lat2 - lat1)
    return EARTH_RADIUS_KM * math.hypot(x, y)


def _nearest_grid_point(
    station: SnowStation, points: list[GridPoint]
) -> tuple[GridPoint, float] | None:
    """Return the grid point nearest a station, and how far it is.

    Args:
        station: The station.
        points: The candidate grid points.

    Returns:
        ``(point, distance_km)``, or None when there are no points.

    """
    best: tuple[GridPoint, float] | None = None
    for point in points:
        distance = _equirectangular_km(
            station.latitude, station.longitude, point.latitude, point.longitude
        )
        if best is None or distance < best[1]:
            best = (point, distance)
    return best


def _forecast_source(
    station: SnowStation, grid_points: list[GridPoint]
) -> tuple[tuple[str, int], dict[str, Any]] | None:
    """Return where a station's forecast is read, as a lookup key and its description.

    The station's current weather point when it has one, otherwise the
    nearest grid point.

    Args:
        station: The station, its ``location`` selected.
        grid_points: The grid points in the station's country.

    Returns:
        ``((kind, owner id), forecast_from)``, or None with neither a
        weather point nor a grid point.

    """
    if station.location_id is not None:
        label = station.location.name if station.location else ""
        return (
            ("location", station.location_id),
            {"kind": "location", "location_id": station.location_id, "label": label},
        )
    nearest = _nearest_grid_point(station, grid_points)
    if nearest is None:
        return None
    point, distance = nearest
    return (
        ("grid_point", point.pk),
        {
            "kind": "grid_point",
            "grid_point_id": point.pk,
            "distance_km": round(distance, 1),
        },
    )


def _check_forecasts(
    day: dt.date, keys: Iterable[tuple[str, int]]
) -> dict[tuple[str, int, int], float | None]:
    """Return the live forecast snowfall for ``day`` at each owner and lead.

    Args:
        day: The forecast day.
        keys: ``(kind, owner id)`` pairs, kind ``location`` or ``grid_point``.

    Returns:
        ``(kind, owner id, lead)`` → snowfall in cm (None when the record
        carries none). A missing record is absent.

    """
    keys = list(keys)
    location_ids = {owner for kind, owner in keys if kind == "location"}
    grid_point_ids = {owner for kind, owner in keys if kind == "grid_point"}
    records = (
        ForecastRecord.objects.filter(
            source=ForecastRecord.Source.LIVE,
            observed_on=day,
            lead_days__in=CHECK_LEADS,
        )
        .filter(Q(location_id__in=location_ids) | Q(grid_point_id__in=grid_point_ids))
        .only("location_id", "grid_point_id", "lead_days", "snowfall_cm")
    )
    forecasts: dict[tuple[str, int, int], float | None] = {}
    for record in records:
        if record.location_id is not None:
            key = ("location", record.location_id, record.lead_days)
        else:
            key = ("grid_point", record.grid_point_id or 0, record.lead_days)
        forecasts[key] = record.snowfall_cm
    return forecasts


def forecast_check(day: dt.date, country: str = "CH") -> dict[str, Any]:
    """Return one day's measured new snow beside the forecasts for it (SNOW-1782).

    One row per ``SnowStationDay`` on ``day`` at a depth station in
    ``country``, ordered by network then code. Each row's forecast is read
    from the station's **current** weather point (``SnowStation.location``)
    when it has one, otherwise from the nearest grid point in the same
    country by equirectangular distance, whether or not that point has
    records. Leads 0 to 6 are the live ``ForecastRecord`` rows for ``day``
    made that many days before; a missing record or a null snowfall is
    None. Lead 0 is the on-the-day forecast storm scoring uses as its
    stand-in for real snow.

    ``network`` says what the measured figure is: ``IMIS`` is modelled by
    SNOWPACK from the measured depth; ``STUDY_PLOT`` is an observer's.

    Args:
        day: The day the snow fell.
        country: The stations' ISO country code.

    Returns:
        ``day``, ``country``, ``stations``, ``totals`` (per lead, the sums
        over stations where both figures are known, and their count) and
        ``summary``.

    """
    country = country.upper()
    rows = list(
        SnowStationDay.objects.for_day(day)
        .filter(station__in=SnowStation.objects.depth_capable().filter(country=country))
        .select_related("station", "station__location")
        .order_by("station__network", "station__code")
    )
    grid_points = list(
        GridPoint.objects.in_country(country).only("id", "latitude", "longitude")
    )
    sources = [_forecast_source(row.station, grid_points) for row in rows]
    forecasts = _check_forecasts(day, (src[0] for src in sources if src))
    totals = {
        str(lead): {"forecast_cm": 0.0, "measured_cm": 0.0, "stations": 0}
        for lead in CHECK_LEADS
    }
    stations: list[dict[str, Any]] = []
    for row, source in zip(rows, sources, strict=True):
        leads: dict[str, float | None] = {}
        for lead in CHECK_LEADS:
            forecast = forecasts.get((*source[0], lead)) if source else None
            leads[str(lead)] = _rounded(forecast)
            if forecast is not None and row.new_snow_cm is not None:
                total = totals[str(lead)]
                total["forecast_cm"] += forecast
                total["measured_cm"] += row.new_snow_cm
                total["stations"] += 1
        stations.append(
            {
                "network": row.station.network,
                "code": row.station.code,
                "label": row.station.label,
                "elevation_m": round(row.station.elevation_m),
                "new_snow_cm": _rounded(row.new_snow_cm),
                "snow_depth_cm": _rounded(row.snow_depth_cm),
                "forecast_from": source[1] if source else None,
                "leads": leads,
            }
        )
    for total in totals.values():
        total["forecast_cm"] = round(total["forecast_cm"], 1)
        total["measured_cm"] = round(total["measured_cm"], 1)
    ahead = totals["1"]
    summary = (
        f"{len(stations)} station(s) in {country} on {day}. A day ahead, "
        f"{ahead['stations']} with both figures: forecast "
        f"{ahead['forecast_cm']:g} cm, measured {ahead['measured_cm']:g} cm."
        if stations
        else f"No measured days for {country} on {day}."
    )
    return {
        "day": day.isoformat(),
        "country": country,
        "stations": stations,
        "totals": totals,
        "summary": summary,
    }


def _handle_forecast_check(arguments: dict[str, Any]) -> dict[str, Any]:
    """Validate ``forecast_check`` arguments and call it."""
    day = _optional_date(arguments, "day")
    if day is None:
        raise ToolError("'day' is required, an ISO date, e.g. '2026-12-25'.")
    country = _optional_str(arguments, "country") or "CH"
    if len(country) != 2:
        raise ToolError("'country' must be a two-letter ISO code, e.g. 'CH'.")
    return forecast_check(day, country)


def location_estate_health() -> dict[str, Any]:
    """Return the gaps in the Location estate the fill commands close.

    Returns:
        ``total``, ``by_kind``, ``named``, ``active``, and the work left for
        ``fill_location_elevations`` (``missing_elevation``),
        ``fill_what3words`` (``missing_what3words``) and
        ``prune_orphan_locations`` (``orphaned``), plus ``summary``.

    """
    locations = Location.objects.all()
    by_kind = dict(locations.order_by().values_list("kind").annotate(n=Count("id")))
    report = {
        "total": locations.count(),
        "by_kind": by_kind,
        "named": Location.objects.named().count(),
        "active": Location.objects.active().count(),
        "missing_elevation": Location.objects.unresolved().count(),
        "missing_what3words": Location.objects.unaddressed().count(),
        "orphaned": Location.objects.orphaned().count(),
    }
    report["summary"] = (
        f"{report['total']} location(s): {report['missing_elevation']} without "
        f"elevation, {report['missing_what3words']} without a what3words "
        f"address, {report['orphaned']} orphaned."
    )
    return report


def feature_flags() -> dict[str, Any]:
    """Return every waffle flag, switch and sample, and drift from the manifest.

    ``sync_waffle_flags`` creates and deletes rows to match
    ``apps/core/fixtures/waffle_flags.json`` but never edits one, so a
    flag's live targeting is whatever the admin (or ``set_flag``) last set.

    Returns:
        ``flags``, ``switches``, ``samples``, ``not_in_manifest``,
        ``missing_from_db``, ``recent_changes`` and ``summary``.

    """
    # Imported here so this module loads without waffle's models in a
    # context that never calls the tool.
    from waffle.models import Flag, Sample, Switch

    from apps.core.management.commands.sync_waffle_flags import (
        DEFAULT_MANIFEST_PATH,
    )
    from apps.core.services.waffle_sync import load_manifest

    flags = [
        {
            "name": flag.name,
            "everyone": flag.everyone,
            "percent": float(flag.percent) if flag.percent is not None else None,
            "superusers": flag.superusers,
            "staff": flag.staff,
            "authenticated": flag.authenticated,
            "groups": sorted(group.name for group in flag.groups.all()),
            "users": flag.users.count(),
            "note": flag.note,
        }
        # A query per flag for its groups: a handful of flags, and
        # django-stubs cannot type a prefetch through waffle's abstract base.
        for flag in Flag.objects.order_by("name")
    ]
    switches = [
        {"name": switch.name, "active": switch.active, "note": switch.note}
        for switch in Switch.objects.order_by("name")
    ]
    samples = [
        {"name": sample.name, "percent": float(sample.percent), "note": sample.note}
        for sample in Sample.objects.order_by("name")
    ]
    manifest = {spec.name for spec in load_manifest(DEFAULT_MANIFEST_PATH)}
    live = {flag["name"] for flag in flags}
    on_for_everyone = sum(1 for flag in flags if flag["everyone"])
    switches_on = sum(1 for switch in switches if switch["active"])
    return {
        "flags": flags,
        "switches": switches,
        "samples": samples,
        "not_in_manifest": sorted(live - manifest),
        "missing_from_db": sorted(manifest - live),
        "recent_changes": _recent_waffle_changes(),
        "summary": (
            f"{len(flags)} flag(s), {on_for_everyone} on for everyone; "
            f"{switches_on}/{len(switches)} switch(es) on; "
            f"{len(samples)} sample(s); "
            f"{len(live ^ manifest)} flag(s) differ from the manifest."
        ),
    }


def _recent_waffle_changes() -> list[dict[str, Any]]:
    """Return the latest admin-log entries on any waffle flag, switch or sample.

    The same rows the admin's History page shows, whether the change came
    from the admin or from ``set_switch`` / ``set_flag``.

    Returns:
        Up to ``RECENT_WAFFLE_CHANGES`` entries, newest first.

    """
    from waffle.models import Flag, Sample, Switch

    content_types = ContentType.objects.get_for_models(Flag, Switch, Sample)
    kinds = {ct.pk: model.__name__.lower() for model, ct in content_types.items()}
    entries = (
        LogEntry.objects.filter(content_type_id__in=kinds)
        .select_related("user")
        .order_by("-action_time")[:RECENT_WAFFLE_CHANGES]
    )
    return [
        {
            "at": _iso(entry.action_time),
            # content_type is nullable on LogEntry; the filter rules out None.
            "kind": kinds.get(entry.content_type_id or 0, ""),
            "name": entry.object_repr,
            "by": entry.user.get_username(),
            "change": entry.get_change_message(),
        }
        for entry in entries
    ]


def _reason(arguments: dict[str, Any]) -> str:
    """Return the required ``reason`` argument, bounded in length.

    Args:
        arguments: The raw ``arguments`` dict.

    Returns:
        The stripped reason.

    Raises:
        ToolError: The reason is missing, blank or too long.

    """
    reason = _require_str(arguments, "reason").strip()
    if len(reason) > MAX_REASON_LENGTH:
        raise ToolError(f"'reason' must be at most {MAX_REASON_LENGTH} characters.")
    return reason


def _state(arguments: dict[str, Any], states: dict[str, Any]) -> str:
    """Return the required ``state`` argument, validated against ``states``.

    Args:
        arguments: The raw ``arguments`` dict.
        states: The accepted states.

    Returns:
        The state, lower-cased.

    Raises:
        ToolError: The state is missing or not one of ``states``.

    """
    state = _require_str(arguments, "state").strip().lower()
    if state not in states:
        raise ToolError(f"'state' must be one of: {', '.join(states)}.")
    return state


def _flag_state(everyone: bool | None) -> str:
    """Return the state name for a flag's ``everyone`` value.

    Args:
        everyone: ``Flag.everyone``.

    Returns:
        ``on``, ``off`` or ``targeted``.

    """
    return next(state for state, value in FLAG_STATES.items() if value is everyone)


def _audit(actor: Any, row: Any, change: str) -> LogEntry:
    """Record one waffle change in the admin log and the application log.

    Args:
        actor: The staff user who made the change.
        row: The flag or switch changed (already saved).
        change: What changed and why, as the History page should read it.

    Returns:
        The new ``LogEntry``.

    """
    entry: LogEntry = LogEntry.objects.log_actions(
        user_id=actor.pk,
        queryset=[row],
        action_flag=CHANGE,
        change_message=change,
        single_object=True,
    )
    logger.warning(
        "ops_mcp: %s changed waffle %s %r: %s",
        actor.get_username(),
        type(row).__name__.lower(),
        row.name,
        change,
    )
    return entry


def set_switch(name: str, state: str, reason: str, actor: Any) -> dict[str, Any]:
    """Turn an existing waffle switch on or off, and audit the change.

    A switch already in ``state`` is left alone and nothing is logged. A
    name with no row is an error: the switch manifest creates rows, this
    never does.

    Args:
        name: The switch's exact name.
        state: ``on`` or ``off``.
        reason: Why, recorded with the change.
        actor: The staff user making the change.

    Returns:
        ``name``, ``previous``, ``state``, ``changed``, ``log_entry_id``
        and ``summary``.

    Raises:
        ToolError: No switch has that name.

    """
    from waffle.models import Switch

    active = SWITCH_STATES[state]
    with transaction.atomic():
        switch = Switch.objects.select_for_update().filter(name=name).first()
        if switch is None:
            raise ToolError(f"No switch named {name!r}; feature_flags lists them.")
        previous = "on" if switch.active else "off"
        entry = None
        if switch.active is not active:
            switch.active = active
            # save() also flushes waffle's cache of the switch.
            switch.save()
            entry = _audit(
                actor,
                switch,
                f"Switch turned {state} (was {previous}) via the ops MCP "
                f"server: {reason}",
            )
    changed = entry is not None
    return {
        "name": name,
        "previous": previous,
        "state": state,
        "changed": changed,
        "log_entry_id": entry.pk if entry else None,
        "summary": (
            f"Switch {name} turned {state} (was {previous})."
            if changed
            else f"Switch {name} was already {state}; nothing changed."
        ),
    }


def set_flag(name: str, state: str, reason: str, actor: Any) -> dict[str, Any]:
    """Set an existing waffle flag on, off or back to its targeting.

    Only ``Flag.everyone`` is written: ``on`` and ``off`` override the
    flag's other rules for every request, ``targeted`` clears the override
    so its percent, staff, groups and users decide again. A flag already in
    ``state`` is left alone and nothing is logged; an unknown name is an
    error, never a new row.

    Args:
        name: The flag's exact name.
        state: ``on``, ``off`` or ``targeted``.
        reason: Why, recorded with the change.
        actor: The staff user making the change.

    Returns:
        ``name``, ``previous``, ``state``, ``changed``, ``log_entry_id``
        and ``summary``.

    Raises:
        ToolError: No flag has that name.

    """
    from waffle.models import Flag

    everyone = FLAG_STATES[state]
    with transaction.atomic():
        flag = Flag.objects.select_for_update().filter(name=name).first()
        if flag is None:
            raise ToolError(f"No flag named {name!r}; feature_flags lists them.")
        previous = _flag_state(flag.everyone)
        entry = None
        if flag.everyone is not everyone:
            flag.everyone = everyone
            # save() also flushes waffle's cache of the flag.
            flag.save()
            entry = _audit(
                actor,
                flag,
                f"Flag set {state} (was {previous}) via the ops MCP server: {reason}",
            )
    changed = entry is not None
    return {
        "name": name,
        "previous": previous,
        "state": state,
        "changed": changed,
        "log_entry_id": entry.pk if entry else None,
        "summary": (
            f"Flag {name} set {state} (was {previous})."
            if changed
            else f"Flag {name} was already {state}; nothing changed."
        ),
    }


def _handle_set_switch(arguments: dict[str, Any], actor: Any) -> dict[str, Any]:
    """Validate ``set_switch`` arguments and call it."""
    return set_switch(
        _require_str(arguments, "name").strip(),
        _state(arguments, SWITCH_STATES),
        _reason(arguments),
        actor,
    )


def _handle_set_flag(arguments: dict[str, Any], actor: Any) -> dict[str, Any]:
    """Validate ``set_flag`` arguments and call it."""
    return set_flag(
        _require_str(arguments, "name").strip(),
        _state(arguments, FLAG_STATES),
        _reason(arguments),
        actor,
    )


def _no_arguments(tool: Any) -> Any:
    """Wrap a no-argument tool as a ``ToolSpec`` handler.

    Args:
        tool: The tool function.

    Returns:
        A handler that ignores ``arguments`` and calls the tool.

    """

    def handler(arguments: dict[str, Any]) -> dict[str, Any]:  # noqa: ARG001 — the tool takes none
        """Call the tool."""
        result: dict[str, Any] = tool()
        return result

    return handler


_NO_ARGUMENTS: dict[str, Any] = {"type": "object", "properties": {}}

_LIMIT_SCHEMA: dict[str, Any] = {
    "type": "integer",
    "description": f"Most rows to return (default {DEFAULT_LIMIT}, max {MAX_LIMIT}).",
}


OPS_TOOLS: dict[str, ToolSpec] = {
    "list_commands": ToolSpec(
        name="list_commands",
        description=(
            "List every management command that has run on this environment "
            "with its run count and last run (mode, status, release), and "
            "the project commands that never have. Start here for 'has X "
            "been run?'."
        ),
        input_schema=_NO_ARGUMENTS,
        handler=_no_arguments(list_commands),
    ),
    "list_command_runs": ToolSpec(
        name="list_command_runs",
        description=(
            "List management-command runs from the register, newest first, "
            "filtered by any of command, status, mode, how it was invoked, "
            "release, git SHA and start day. Each row carries its counts "
            "(records changed), arguments, operator and build."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "Exact command name, e.g. 'fetch_bulletins'.",
                },
                "status": {
                    "type": "string",
                    "enum": list(CommandRun.STATUS.values),
                },
                "mode": {"type": "string", "enum": list(CommandRun.MODE.values)},
                "invoked_via": {
                    "type": "string",
                    "enum": list(CommandRun.INVOKED_VIA.values),
                },
                "release": {
                    "type": "string",
                    "description": "Release number, e.g. '45'.",
                },
                "git_sha": {
                    "type": "string",
                    "description": "Git SHA or a prefix of at least 7 characters.",
                },
                "since": {
                    "type": "string",
                    "description": (
                        "ISO date YYYY-MM-DD; runs started that day or later."
                    ),
                },
                "limit": _LIMIT_SCHEMA,
            },
        },
        handler=_handle_list_command_runs,
    ),
    "get_command_run": ToolSpec(
        name="get_command_run",
        description=(
            "Return one run in full: arguments, argv, counts, the last 16 KB "
            "of output, the traceback of a failure, host and Render "
            "instance, and the runs it started."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "run_id": {
                    "type": "string",
                    "description": "A run id from list_command_runs.",
                }
            },
            "required": ["run_id"],
        },
        handler=_handle_get_command_run,
    ),
    "command_history": ToolSpec(
        name="command_history",
        description=(
            "Return one command's runs grouped by the build they ran on, "
            "with the latest dry run and commit run per build side by side, "
            "and whether it has been committed successfully on the build "
            "now deployed."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "Exact command name.",
                }
            },
            "required": ["command"],
        },
        handler=_handle_command_history,
    ),
    "deploy_steps_status": ToolSpec(
        name="deploy_steps_status",
        description=(
            "Return the deploy steps the current release shipped with (its "
            "Deploy-Step trailers) and, for each, whether it has run "
            "successfully on this release: DONE, FAILED, DRY_RUN_ONLY, "
            "PENDING or UNKNOWN_COMMAND, with the deciding run."
        ),
        input_schema=_NO_ARGUMENTS,
        handler=_no_arguments(deploy_steps_status),
    ),
    "build_info": ToolSpec(
        name="build_info",
        description=(
            "Return the build this environment serves: git SHA, release "
            "number, when it was released and when the process booted, "
            "Python and Django versions, and any unapplied migrations."
        ),
        input_schema=_NO_ARGUMENTS,
        handler=_no_arguments(build_info),
    ),
    "ingest_status": ToolSpec(
        name="ingest_status",
        description=(
            "Return, per bulletin provider, the latest issue time, target "
            "date and hours since issue, plus the last fetch_bulletins run "
            "and the past 24 hours of pipeline runs by status."
        ),
        input_schema=_NO_ARGUMENTS,
        handler=_no_arguments(ingest_status),
    ),
    "bulletin_coverage": ToolSpec(
        name="bulletin_coverage",
        description=(
            "Return, per provider, how many of its regions have a danger "
            "rating for a day and which are missing. Defaults to today."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "date": {
                    "type": "string",
                    "description": "ISO date YYYY-MM-DD. Defaults to today.",
                }
            },
        },
        handler=_handle_bulletin_coverage,
    ),
    "task_queue_health": ToolSpec(
        name="task_queue_health",
        description=(
            "Return the background task queue's backlog by status, the age "
            "of the oldest waiting task and the past 24 hours of failures."
        ),
        input_schema=_NO_ARGUMENTS,
        handler=_no_arguments(task_queue_health),
    ),
    "weather_freshness": ToolSpec(
        name="weather_freshness",
        description=(
            "Return how many active locations have today's weather row, "
            "when weather was last fetched, and the last fetch_weather run."
        ),
        input_schema=_NO_ARGUMENTS,
        handler=_no_arguments(weather_freshness),
    ),
    "ingest_report": ToolSpec(
        name="ingest_report",
        description=(
            "Return what each scheduled feed pulled in over the last hour, "
            "day or week: bulletins per provider, weather, the backfill, "
            "the estate mirror, SAC tours, tour drawings and rest zones. "
            "Per feed: status (ok, warn, red, off), its figures, its runs, "
            "the newest data and the next run; plus the runs that changed "
            "something or failed, and the task queue."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "window": {
                    "type": "string",
                    "enum": list(WINDOWS),
                    "description": "How far back to look; default 24h.",
                },
            },
        },
        handler=_handle_ingest_report,
    ),
    "storm_candidates": ToolSpec(
        name="storm_candidates",
        description=(
            "List the storms detect_storms found in the storm grid's recent "
            "daily runs (a staff-only shadow run; nothing is sent): per "
            "candidate the countries it covers (one storm across a border), "
            "run, first and last day, pattern (Nordstau, Südstau, Westlage, "
            "other), whether two "
            "runs in a row confirmed it, how many resorts it brings 20 cm "
            "to ('18 of 41 resorts') and the avalanche regions they lie in."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "country": {
                    "type": "string",
                    "description": (
                        "Two-letter ISO code, e.g. 'CH': the storms covering "
                        "it. Default: all."
                    ),
                },
                "confirmed_only": {
                    "type": "boolean",
                    "description": "Only storms two runs in a row found.",
                },
                "days": {
                    "type": "integer",
                    "description": (
                        f"Daily runs to look back, today's included (default "
                        f"{STORM_DAYS}, max {MAX_STORM_DAYS})."
                    ),
                },
            },
        },
        handler=_handle_storm_candidates,
    ),
    "storm_grid_forecast": ToolSpec(
        name="storm_grid_forecast",
        description=(
            "Return one storm grid run's forecast for one day at every grid "
            "point, to map a storm point by point. The grid has one point per "
            "10 km square of the Alps, the sample nearest 2,250 m inside "
            "2,000-2,500 m. Each point: lat, lon, elevation, country, new "
            "snow, lowest freezing level, overnight low, gusts, 700 hPa wind "
            "direction and speed, rain, daytime high, highest freezing level "
            "(see 'columns'). 'countries' gives the "
            "points at the detector's 10 cm bar out of each country's total. "
            "detect_storms itself looks for connected areas of such points "
            "on the whole grid, borders aside (a storm's grid_share is its "
            "largest area's share of every grid point)."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "run": {
                    "type": "string",
                    "description": "The run's day, ISO. Default: today (UTC).",
                },
                "day": {
                    "type": "string",
                    "description": (
                        "The forecast day, ISO, up to 6 days after the run. "
                        "Default: the day after the run."
                    ),
                },
                "country": {
                    "type": "string",
                    "description": "Two-letter ISO code, e.g. 'CH'. Default: all.",
                },
                "min_snow_cm": {
                    "type": "number",
                    "description": "Only points forecast this much new snow or more.",
                },
            },
        },
        handler=_handle_storm_grid_forecast,
    ),
    "forecast_check": ToolSpec(
        name="forecast_check",
        description=(
            "Set one day's measured new snow at each SLF depth station beside "
            "what the forecast said 0 to 6 days before, to check a forecast "
            "against the snow that fell. Each station: network (IMIS new snow "
            "is modelled by SNOWPACK from measured depth; STUDY_PLOT is an "
            "observer's morning reading, stored as the day before), code, "
            "label, elevation, measured new snow and depth, where its forecast "
            "is read (its linked weather point, or the nearest storm-grid point "
            "with the distance) and 'leads': the forecast new snow by days "
            "ahead, null where no record. 'totals' sums, per lead, the stations "
            "with both figures. Lead 0 is the on-the-day forecast storm "
            "scoring uses as its stand-in. Records are kept for a season."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "day": {
                    "type": "string",
                    "description": "The day the snow fell, ISO, e.g. '2026-12-25'.",
                },
                "country": {
                    "type": "string",
                    "description": "Two-letter ISO code. Default: 'CH'.",
                },
            },
            "required": ["day"],
        },
        handler=_handle_forecast_check,
    ),
    "fronts": ToolSpec(
        name="fronts",
        description=(
            "List the warm and cold fronts detect_fronts found on the storm "
            "grid (a staff-only shadow run; nothing is sent), from the newest "
            "run, or the newest on or before 'day'. Each front is one 6-hour "
            "snapshot: kind, run, valid_from and valid_to (UTC), the countries "
            "it crosses, the direction it moves towards, the mean 850 hPa "
            "change, its leading-edge grid points, and matching_storms: the "
            "storms of the same run, day and country (approximate), or []."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "day": {
                    "type": "string",
                    "description": (
                        "ISO date: the fronts whose snapshot ends that UTC day, "
                        "from the newest run on or before it. Default: every "
                        "front of the newest run."
                    ),
                },
                "kind": {
                    "type": "string",
                    "enum": list(Front.Kind.values),
                    "description": "Only fronts of this kind. Default: all.",
                },
                "country": {
                    "type": "string",
                    "description": (
                        "Two-letter ISO code, e.g. 'CH': the fronts crossing "
                        "it. Default: all."
                    ),
                },
            },
        },
        handler=_handle_fronts,
    ),
    "location_estate_health": ToolSpec(
        name="location_estate_health",
        description=(
            "Return the Location estate's size by kind and the work left for "
            "the fill commands: rows without elevation, without a what3words "
            "address, and orphaned."
        ),
        input_schema=_NO_ARGUMENTS,
        handler=_no_arguments(location_estate_health),
    ),
    "feature_flags": ToolSpec(
        name="feature_flags",
        description=(
            "Return every waffle feature flag's live targeting, every "
            "switch's on/off state and note, every sample's percent, the "
            "flags that differ from the committed manifest, and the last "
            "few changes from the admin log (who, when, why)."
        ),
        input_schema=_NO_ARGUMENTS,
        handler=_no_arguments(feature_flags),
    ),
    "set_switch": ToolSpec(
        name="set_switch",
        description=(
            "Turn an existing waffle switch on or off on this environment, "
            "e.g. a schedule_<job> switch to pause or resume a scheduled "
            "job. Takes effect at once for every request. Confirm the name "
            "and state with the operator before calling; the change and "
            "reason are recorded against their account in the admin "
            "History. A switch already in that state is left alone."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Exact switch name, from feature_flags.",
                },
                "state": {"type": "string", "enum": list(SWITCH_STATES)},
                "reason": {
                    "type": "string",
                    "description": "Why, in a sentence; recorded with the change.",
                },
            },
            "required": ["name", "state", "reason"],
        },
        handler=_handle_set_switch,
        writes=True,
    ),
    "set_flag": ToolSpec(
        name="set_flag",
        description=(
            "Set an existing waffle flag on or off for everyone on this "
            "environment, or 'targeted' to clear that override so its "
            "percent, staff, groups and users decide again. Takes effect at "
            "once. Confirm the name and state with the operator before "
            "calling; the change and reason are recorded against their "
            "account in the admin History. A flag already in that state is "
            "left alone."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Exact flag name, from feature_flags.",
                },
                "state": {"type": "string", "enum": list(FLAG_STATES)},
                "reason": {
                    "type": "string",
                    "description": "Why, in a sentence; recorded with the change.",
                },
            },
            "required": ["name", "state", "reason"],
        },
        handler=_handle_set_flag,
        writes=True,
    ),
}

# The command runner (list_runnable_commands, run_command, get_command_task).
OPS_TOOLS.update(COMMAND_TOOLS)
# The resort tools (get_resort, find_resorts, update_resort, create_resort).
OPS_TOOLS.update(RESORT_TOOLS)
# The place tools (create_place, remove_place; SNOW-1608).
OPS_TOOLS.update(PLACE_TOOLS)
OPS_TOOLS.update(
    docs_tools(
        ops_corpus,
        "every doc, decision record, runbook and AGENTS.md in the repo, "
        "plus the help pages and explainers",
    )
)
