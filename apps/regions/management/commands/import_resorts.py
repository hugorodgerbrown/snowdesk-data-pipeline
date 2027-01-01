"""import_resorts — reconcile the Resort table against the curated sheet.

``apps/regions/data/resorts.tsv`` is **the** file that describes a resort.
SNOW-817 retired ``apps/regions/fixtures/resorts.json``, which had been a
second, partially-overlapping description of the same 164 rows: the sheet
carried the editorial columns, the fixture carried the coordinates placed in
the map editor, and 77 coordinates plus every ``notes`` value existed in only
one of them. This command reads the sheet; ``dump_resorts_sheet`` writes it
back from the database.

The sheet carries ``Resort``'s editorial columns (operator, website, the
``why_it_matters`` line, the map ``tier``, the ``passes`` it is sold on,
elevations, lift/run counts, piste length, typical season dates, ``notes``,
and whether it is ``curated`` — blank or ``true`` for curated, ``false`` for a
resort listed before it is curated, SNOW-1510),
the coordinate pair, and the provenance of that coordinate. This command
reconciles the database against it in up to three modes, selected with
``--mode`` (all three by default):

  ``add``     Create a resort for a live sheet row with no matching ``uuid``.
  ``update``  Overwrite the editorial fields of rows that do match.
  ``retire``  Bring each matching row's retirement in line with the sheet's
              ``status`` (SNOW-1404): retire, re-reason or restore.

**Nothing is ever deleted** (SNOW-1404). Retirement is a state: a retired
resort leaves every public surface and its page answers 410 Gone, but the
row, its pin and every favourite of it are kept.

The ``status`` column is blank for a live resort, or one of
``Resort.RetiredReason``: ``NOT_A_SKI_RESORT`` (a pass, a reservoir, a
valley town, a touring label), ``DUPLICATE``, ``CLOSED`` or ``OTHER``.
Anything else is an error, not a silent "live". Beside it, ``retired_at``
(ISO 8601) and ``retired_note`` record when and why. ``retire``:

* retires a live row whose status is set, at the sheet's ``retired_at``
  when it has one and now otherwise;
* keeps a retired row's ``retired_at`` when the reason is unchanged, and
  restamps it now when the reason changes;
* restores a retired row whose status is blank.

A resort the sheet does not list at all is **reported as "not in sheet" and
left alone** — never retired, never deleted. Production owns the resorts
created there in chat (the ops MCP server's ``create_resort``) or in the map
editor, and they reach the sheet on its next export. A retired sheet row the
database lacks is a record carried forward, and is not created.

``--mode delete`` was the old name of the third mode, which deleted rows;
it is refused with a message naming ``retire``.

Adding requires a ``region`` (a MicroRegion ``region_id`` such as
``CH-4115``), and a ``canton`` when that region is in Switzerland; a resort
in Austria, Italy or France has a blank canton, and a canton given for one
is refused (``validate_canton``, SNOW-1509). The editorial export carries
both columns — a row that must be created without what it needs is reported
as an error rather than guessed at. Every other column is optional.

``region``, ``canton``, the ``latitude``/``longitude`` pair and the three
provenance columns (``geocode_source``, ``geocode_confidence``,
``needs_review``) are **creation-time only**: they are read when a row is
first created and never written again. A resort re-pinned in the map editor
owns its own position afterwards, so re-running the import cannot drag it
back to whatever the sheet happened to say (SNOW-544). The way a coordinate
edit *does* travel between environments is `dump_resorts_sheet` → commit →
a fresh database's first import.

**``--mode pins`` is the one deliberate exception** (SNOW-1786). Named only
explicitly, never part of the default, it places the pin of every live
resort the sheet gives a coordinate and the database has none for, and
moves a pin that sits more than ``PIN_MOVE_TOLERANCE_M`` from the sheet's,
each through ``set_resort_pin`` — the one writer of a pin — and stamps the
row's provenance columns. The resort's region follows the pin: a pin that
lands in another avalanche region re-keys the resort to it, as
``audit_resort_regions --commit`` would. It exists for a curated re-pinning
that has been reviewed and committed to the sheet, such as SNOW-1786's 31
missing and 8 misplaced Swiss pins. Run it only on a sheet that mirrors the target's
current pins (``dump_resorts_sheet``), or it drags an editor's re-pin back.

A resort's ``passes`` cell names passes by slug (SNOW-1083). The passes
themselves are described by a second, smaller sheet beside it,
``apps/regions/data/passes.tsv`` (``slug``, ``name``, ``website``), which
this command reads first and from which it **creates** any pass the
database lacks. It never updates or deletes a pass: a pass is renamed in
the admin, and the resort links are what the sheet owns. A ``passes`` cell
naming a slug that is in neither the database nor ``passes.tsv`` is an
error. The pass sheet travels with the resort sheet rather than through a
data migration so that every path that imports the resort sheet — a fresh
worktree, a test that flushes its database, staging — gets its passes too.

Deliberately *not* wired into ``build.sh`` — see
``docs/decisions/resorts-are-editable-data.md``. Resort rows are editable
data, owned by each environment's database; a deploy that re-imported them
would throw away every admin and map-editor edit.

Safe-by-default (AGENTS.md Option A): read-only unless ``--commit`` is
passed. A bare invocation prints the diff and exits 0.

Usage:
    # Preview a full reconciliation (default — no writes).
    uv run python manage.py import_resorts

    # Apply it.
    uv run python manage.py import_resorts --commit

    # Refresh editorial fields only — create and retire nothing.
    uv run python manage.py import_resorts --mode update --commit

    # Import a different export of the sheet.
    uv run python manage.py import_resorts --file /path/to/resorts.tsv

    # Place and move pins to match the sheet (SNOW-1786) — explicit only.
    uv run python manage.py import_resorts --mode pins --commit
"""

from __future__ import annotations

import csv
import datetime
import enum
import logging
import math
from argparse import ArgumentParser
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from django.core.exceptions import ValidationError
from django.core.management.base import CommandError
from django.db import transaction
from django.utils import timezone

from apps.core.command_register import RegisteredCommand
from apps.regions.models import MicroRegion, Pass, Resort
from apps.regions.services.point_match import region_for_point
from apps.regions.services.resort_edit import validate_canton
from apps.regions.services.resort_pin import set_resort_pin

logger = logging.getLogger(__name__)

DEFAULT_SHEET_PATH = Path(__file__).resolve().parents[2] / "data" / "resorts.tsv"
DEFAULT_PASSES_PATH = DEFAULT_SHEET_PATH.with_name("passes.tsv")

# The non-blank ``status`` values the sheet recognises: each retires the
# resort, for that reason (SNOW-1404 — before it, NOT_A_SKI_RESORT was the
# only one, and it deleted the row).
#
# SNOW-817 gave the marker its own column. It used to be a prefix on the
# ``note`` column, so one cell carried both the curator's prose and a
# machine-read verdict.
STATUSES: tuple[str, ...] = tuple(Resort.RetiredReason.values)


class Mode(enum.StrEnum):
    """Operations ``--mode`` can select. Values are the lowercase CLI names."""

    ADD = "add"
    UPDATE = "update"
    RETIRE = "retire"
    PINS = "pins"


# The mode SNOW-1404 renamed; refused by name so an old habit gets an answer.
_RENAMED_MODES = {"delete": Mode.RETIRE}


_MODE_CHOICES = [mode.value for mode in Mode]

# What a bare run does. ``pins`` is left out on purpose: moving a pin is a
# deliberate act (SNOW-544), so it happens only when named (SNOW-1786).
_DEFAULT_MODES = [Mode.ADD.value, Mode.UPDATE.value, Mode.RETIRE.value]

# How far a pin may sit from the sheet's coordinate before ``--mode pins``
# moves it. Well above the rounding a sheet round trip introduces, well
# below any misplacement worth correcting.
PIN_MOVE_TOLERANCE_M = 50.0

# The mean Earth radius the distance below is measured on.
_EARTH_RADIUS_M = 6_371_000.0

# Sheet column -> model field. The sheet owns only these. ``region``,
# ``canton`` and the coordinate pair are read separately: they are needed to
# create a resort but are never overwritten on one that already exists.
TEXT_FIELDS = (
    "name",
    "name_alt",
    "operator_name",
    "website",
    "why_it_matters",
    "typical_season_open",
    "typical_season_close",
    "notes",
)
INT_FIELDS = ("top_elevation_m", "base_elevation_m", "num_runs", "num_lifts")
FLOAT_FIELDS = ("total_piste_km",)

# Read only when a row is created — see ``_coordinates_from_row``.
COORDINATE_COLUMNS = ("latitude", "longitude")

# Also creation-time only, and for the same reason: after the first save the
# database owns the pin and its provenance. Without these the sheet could
# not say "this coordinate was placed by an operator and reviewed", and
# every import would demote 77 reviewed pins to IMPORT/needs_review.
PROVENANCE_COLUMNS = ("geocode_source", "geocode_confidence", "needs_review")

# Read by ``retire`` beside ``status`` (SNOW-1404); optional, so a sheet
# exported before them still loads.
RETIREMENT_COLUMNS = ("retired_at", "retired_note")

# Without these the sheet cannot be keyed or read at all.
REQUIRED_COLUMNS = ("uuid", "name", "status")


class Command(RegisteredCommand):
    """Reconcile the Resort table against apps/regions/data/resorts.tsv."""

    # Offered to the ops MCP server's run_command (apps.core.remote_commands):
    # it reads the shipped sheet and finishes in seconds. --file and
    # --passes-file are refused there (DENIED_OPTIONS).
    mcp_runnable = True

    help = (
        "Reconcile the Resort table against the curated sheet "
        "(apps/regions/data/resorts.tsv): add rows the DB lacks, update rows it "
        "has, retire or restore rows by their status. Nothing is deleted, and "
        "a resort the sheet does not list is left alone. Select operations "
        f"with --mode ({' | '.join(_MODE_CHOICES)}); add, update and retire by "
        "default. pins (place and move pins to the sheet's) runs only when "
        "named. Read-only unless --commit is passed."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Declare command-line arguments."""
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Apply the changes. Without this flag the command only "
            "reports what would change and exits 0.",
        )
        # No argparse-level ``choices``: an unknown value is validated in
        # ``_resolve_modes`` so the error names every available mode rather
        # than argparse's terse rendering, and so casing can be normalised.
        parser.add_argument(
            "--mode",
            nargs="+",
            metavar="MODE",
            default=_DEFAULT_MODES,
            help=(
                "Operation(s) to perform, case-insensitive and combinable: "
                "add (create resorts the sheet lists but the DB lacks), "
                "update (overwrite editorial fields on rows that exist), "
                "retire (retire or restore rows to match their status; "
                "nothing is deleted), "
                "pins (place or move live resorts' pins to the sheet's "
                "coordinate; only when named). "
                "Default: add update retire."
            ),
        )
        parser.add_argument(
            "--file",
            type=Path,
            default=DEFAULT_SHEET_PATH,
            help=f"Path to the sheet export (default: {DEFAULT_SHEET_PATH}).",
        )
        parser.add_argument(
            "--passes-file",
            type=Path,
            default=DEFAULT_PASSES_PATH,
            help=(
                "Path to the pass sheet the resort sheet's passes column "
                f"names (default: {DEFAULT_PASSES_PATH})."
            ),
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Diff the sheet against the DB and, with ``--commit``, apply it."""
        commit: bool = options["commit"]
        verbosity: int = options.get("verbosity", 1)
        modes = _resolve_modes(options["mode"])

        rows = _read_sheet(options["file"], modes)
        pass_rows = _read_passes_sheet(options["passes_file"])
        plan = _build_plan(rows, modes, pass_rows)
        # Counts for the command run register (SNOW-1190). The plan is
        # applied whole or not at all, so these are both what a dry run
        # would change and what a commit run did.
        self.tally("added", len(plan.additions))
        self.tally("updated", len(plan.updates))
        self.tally("retired", len(plan.retirements))
        self.tally("restored", len(plan.restorations))
        self.tally("not_in_sheet", len(plan.not_in_sheet))
        self.tally("passes_added", len(plan.pass_additions))
        if Mode.PINS in modes:
            self.tally("pins_set", len(plan.pins_to_set))
            self.tally("pins_moved", len(plan.pins_to_move))
        self.tally("invalid_rows", len(plan.errors))

        self._report_plan(plan, modes, verbosity)

        if plan.errors:
            # Rule 5: a partially applicable sheet is a failure, not a
            # warning — exit non-zero so an operator (or CI) notices.
            for message in plan.errors:
                self.stderr.write(self.style.ERROR(message))
            raise CommandError(
                f"{len(plan.errors)} sheet row(s) could not be applied — "
                "nothing was written."
            )

        if not plan.has_changes:
            return

        if not commit:
            if verbosity >= 1:
                self.stdout.write(
                    self.style.WARNING("Dry-run (no --commit) — nothing written.")
                )
            return

        self._apply(plan, verbosity)

    def _report_plan(self, plan: _Plan, modes: set[Mode], verbosity: int) -> None:
        """Print the add/update/delete diff at the requested verbosity."""
        if verbosity < 1:
            return
        if not plan.has_changes and not plan.errors:
            self.stdout.write(
                f"No changes — the DB already matches the sheet "
                f"({'/'.join(sorted(mode.value for mode in modes))})."
            )
            return

        self._report_pass_additions(plan, verbosity)
        self.stdout.write(
            f"{len(plan.additions)} resort(s) to add, "
            f"{len(plan.updates)} to update, "
            f"{len(plan.retirements)} to retire, "
            f"{len(plan.restorations)} to restore; "
            f"{len(plan.not_in_sheet)} not in the sheet (left alone)."
        )
        if Mode.PINS in modes:
            self.stdout.write(
                f"{len(plan.pins_to_set)} pin(s) to place, "
                f"{len(plan.pins_to_move)} to move."
            )
        if verbosity >= 2:
            self._report_details(plan)

    def _report_details(self, plan: _Plan) -> None:
        """Print one line per resort the plan touches, and per changed field."""
        for resort in plan.additions:
            self.stdout.write(f"  + {resort.name}")
        for resort, changes in plan.updates:
            self.stdout.write(f"  ~ {resort.name}")
            for field, (old, new) in sorted(changes.items()):
                self.stdout.write(f"      {field}: {old!r} -> {new!r}")
        for resort, changes in plan.retirements:
            self.stdout.write(f"  x {resort.name} (retire: {resort.retired_reason})")
            for field, (old, new) in sorted(changes.items()):
                self.stdout.write(f"      {field}: {old!r} -> {new!r}")
        for resort in plan.restorations:
            self.stdout.write(f"  ^ {resort.name} (restore)")
        for resort in plan.not_in_sheet:
            self.stdout.write(f"  ? {resort.name} (not in sheet; left alone)")
        self._report_pins(plan)

    def _report_pins(self, plan: _Plan) -> None:
        """Print one line per pin ``--mode pins`` places or moves."""
        for pin in plan.pins:
            self.stdout.write(f"  @ {pin.describe()}")

    def _apply_pins(self, plan: _Plan, verbosity: int) -> None:
        """Write each staged pin, naming it on a ``--commit`` run."""
        for pin in plan.pins:
            _apply_pin(pin)
            if verbosity >= 1:
                self.stdout.write(f"  @ {pin.describe()}")

    def _report_pass_additions(self, plan: _Plan, verbosity: int) -> None:
        """Print the passes ``passes.tsv`` would create, if there are any."""
        if not plan.pass_additions:
            return
        self.stdout.write(f"{len(plan.pass_additions)} pass(es) to add.")
        if verbosity >= 2:
            for ski_pass in plan.pass_additions:
                self.stdout.write(f"  + pass {ski_pass.name} ({ski_pass.slug})")

    def _apply(self, plan: _Plan, verbosity: int) -> None:
        """Persist the plan in a single transaction."""
        with transaction.atomic():
            # Passes first: a resort's links can point at one created here.
            for ski_pass in plan.pass_additions:
                ski_pass.save()
            for resort in plan.additions:
                resort.save()
                if resort.latitude is not None and resort.longitude is not None:
                    # SNOW-1144: the sheet's coordinate becomes the resort's
                    # pin Location through its one writer, so an imported
                    # resort has weather without a separate linking step.
                    set_resort_pin(resort, resort.latitude, resort.longitude)
            for resort, _changes in plan.updates:
                # Deliberately no set_resort_pin here: the coordinate is
                # creation-time only (SNOW-544), so an update never moves a
                # pin — a resort re-pinned in the map editor owns its
                # position, and only additions above set one (SNOW-1144).
                resort.save()
            for resort, passes in plan.pass_links:
                resort.passes.set(passes)
            # The retirement columns only: a row may also be in ``updates``,
            # whose save above already wrote them (they ride on the same
            # instance), so this is a no-op for it and a write for the rest.
            for resort in plan.retiring_rows:
                resort.save(update_fields=[*_RETIREMENT_FIELDS, "updated_at"])
            # Last: a pin is written onto a resort the saves above have
            # already brought up to date (SNOW-1786).
            self._apply_pins(plan, verbosity)

        logger.info(
            "import_resorts: added %d, updated %d, retired %d, restored %d "
            "resort(s); %d not in the sheet",
            len(plan.additions),
            len(plan.updates),
            len(plan.retirements),
            len(plan.restorations),
            len(plan.not_in_sheet),
        )
        if verbosity >= 1:
            self.stdout.write(
                self.style.SUCCESS(
                    f"Added {len(plan.additions)} resort(s), "
                    f"updated {len(plan.updates)}, "
                    f"retired {len(plan.retirements)}, "
                    f"restored {len(plan.restorations)}."
                )
            )


@dataclass
class _PinChange:
    """One pin ``--mode pins`` would place or move (SNOW-1786).

    ``resort`` is the saved resort, with the sheet's provenance columns
    already stamped on it in memory; ``latitude``/``longitude`` is the
    sheet's coordinate; ``moved_m`` is how far the current pin is from it,
    or ``None`` when the resort has no pin yet. ``new_region`` is the
    avalanche region the new pin falls in, when that is not the resort's
    current one.
    """

    resort: Resort
    latitude: float
    longitude: float
    moved_m: float | None
    new_region: MicroRegion | None = None

    def describe(self) -> str:
        """Return a one-line, human-readable account of the change."""
        where = f"({self.latitude:.5f}, {self.longitude:.5f})"
        if self.moved_m is None:
            line = f"{self.resort.name} (id {self.resort.pk}): pin placed at {where}"
        else:
            line = (
                f"{self.resort.name} (id {self.resort.pk}): pin moved "
                f"{self.moved_m:.0f} m to {where}"
            )
        if self.new_region is not None:
            line += f", now in {self.new_region.region_id}"
        return line


class _Plan:
    """The set of changes a sheet implies, computed before anything is written.

    ``additions`` holds unsaved new resorts; ``updates`` holds existing
    resorts with the sheet's values already assigned in memory (but
    unsaved) alongside a field -> ``(old, new)`` map for reporting;
    ``retirements`` holds resorts whose retirement the sheet sets or
    changes, with the same map over the three retirement columns;
    ``restorations`` holds retired resorts the sheet lists as live;
    ``not_in_sheet`` holds the resorts the sheet does not list, which are
    reported and never touched; ``errors``
    holds human-readable reasons the sheet could not be applied in full.
    ``pass_additions`` holds unsaved passes from ``passes.tsv`` the
    database lacks. ``pass_links`` pairs each resort whose links change
    with the passes to set on it: a many-to-many can only be written once
    the resort is saved, so it cannot ride on the unsaved instance the way
    a column does.
    """

    def __init__(self) -> None:
        """Start with an empty plan."""
        self.additions: list[Resort] = []
        self.updates: list[tuple[Resort, dict[str, tuple[Any, Any]]]] = []
        self.retirements: list[tuple[Resort, dict[str, tuple[Any, Any]]]] = []
        self.restorations: list[Resort] = []
        self.not_in_sheet: list[Resort] = []
        self.errors: list[str] = []
        self.pass_links: list[tuple[Resort, list[Pass]]] = []
        self.pass_additions: list[Pass] = []
        self.pins_to_set: list[_PinChange] = []
        self.pins_to_move: list[_PinChange] = []

    @property
    def has_changes(self) -> bool:
        """Return True when the plan would write anything."""
        return bool(
            self.pass_additions
            or self.additions
            or self.updates
            or self.retirements
            or self.restorations
            or self.pins_to_set
            or self.pins_to_move
        )

    @property
    def pins(self) -> list[_PinChange]:
        """Return every pin this plan places or moves, placements first."""
        return self.pins_to_set + self.pins_to_move

    @property
    def retiring_rows(self) -> list[Resort]:
        """Return every resort whose retirement columns this plan changes."""
        return [resort for resort, _changes in self.retirements] + self.restorations


def _resolve_modes(names: list[str]) -> set[Mode]:
    """Return the ``Mode`` set named by ``--mode``, case-insensitively.

    Args:
        names: Raw ``--mode`` values as typed on the command line.

    Returns:
        The selected modes, de-duplicated.

    Raises:
        CommandError: If ``names`` is empty or holds an unknown mode.

    """
    valid = {mode.value: mode for mode in Mode}
    renamed = sorted(
        f"{name!r} is now {_RENAMED_MODES[name.strip().lower()].value!r}"
        for name in names
        if name.strip().lower() in _RENAMED_MODES
    )
    if renamed:
        raise CommandError(
            f"--mode: {'; '.join(renamed)} (SNOW-1404: resorts are retired, "
            "never deleted)."
        )
    selected: set[Mode] = set()
    unknown: list[str] = []
    for name in names:
        mode = valid.get(name.strip().lower())
        if mode is None:
            unknown.append(name)
        else:
            selected.add(mode)
    if unknown:
        raise CommandError(
            f"--mode: unknown mode(s): {', '.join(unknown)}. "
            f"Available: {', '.join(_MODE_CHOICES)}."
        )
    if not selected:
        raise CommandError(f"--mode needs at least one of: {', '.join(_MODE_CHOICES)}.")
    return selected


def _read_sheet(path: Path, modes: set[Mode]) -> list[dict[str, str]]:
    """Return the sheet's rows as dicts keyed by column name.

    Missing optional columns are filled with empty strings, so an export
    that omits a column the caller's modes don't need still loads.

    Args:
        path: Path to the tab-separated export.
        modes: The selected operations — ``add`` additionally requires the
            ``region`` and ``canton`` columns needed to create a row.

    Returns:
        One dict per data row with a non-empty ``uuid``, in sheet order.

    Raises:
        CommandError: If the file is missing, unreadable, or lacks a
            required column.

    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CommandError(f"Failed to read {path}: {exc}") from exc

    reader = csv.DictReader(text.splitlines(), delimiter="\t")
    present = set(reader.fieldnames or [])
    missing = set(REQUIRED_COLUMNS).difference(present)
    if missing:
        raise CommandError(
            f"{path} is missing required column(s): {', '.join(sorted(missing))}"
        )

    optional = (
        *TEXT_FIELDS,
        *INT_FIELDS,
        *FLOAT_FIELDS,
        "passes",
        "curated",
        "region",
        "canton",
        *COORDINATE_COLUMNS,
        *PROVENANCE_COLUMNS,
        *RETIREMENT_COLUMNS,
    )
    rows = []
    for row in reader:
        if not (row.get("uuid") or "").strip():
            continue
        columns = (*present, *optional)
        rows.append({column: (row.get(column) or "") for column in columns})

    if Mode.ADD in modes and "region" not in present:
        # Not fatal on its own — only rows that actually need creating fail,
        # and today's export has none. Warn through the plan instead. A
        # missing canton column fails only the Swiss rows (SNOW-1509).
        logger.info(
            "import_resorts: %s has no region column, so no resort can "
            "be created from it",
            path,
        )
    return rows


def _read_passes_sheet(path: Path) -> list[dict[str, str]]:
    """Return the pass sheet's rows as dicts keyed by column name.

    A missing file is no passes rather than an error, so a resort sheet
    exported to another directory still imports when its rows name only
    passes the database already holds.

    Args:
        path: Path to the tab-separated pass sheet.

    Returns:
        One dict per row with a non-empty ``slug``, values stripped.

    Raises:
        CommandError: If the file exists but cannot be read or lacks the
            ``slug`` or ``name`` column.

    """
    if not path.exists():
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CommandError(f"Failed to read {path}: {exc}") from exc
    reader = csv.DictReader(text.splitlines(), delimiter="\t")
    missing = {"slug", "name"}.difference(reader.fieldnames or [])
    if missing:
        raise CommandError(
            f"{path} is missing required column(s): {', '.join(sorted(missing))}"
        )
    return [
        {key: (value or "").strip() for key, value in row.items() if key}
        for row in reader
        if (row.get("slug") or "").strip()
    ]


def _plan_passes(plan: _Plan, pass_rows: list[dict[str, str]]) -> dict[str, Pass]:
    """Stage the passes ``passes.tsv`` lists that the database lacks.

    Args:
        plan: The plan to record new passes and errors on.
        pass_rows: The pass sheet's rows, from ``_read_passes_sheet``.

    Returns:
        Every pass a resort row may name, keyed by slug: the database's,
        plus the staged (unsaved) new ones.

    """
    passes_by_slug = Pass.objects.by_slugs()
    for row in pass_rows:
        slug = row["slug"].lower()
        if slug in passes_by_slug:
            continue
        ski_pass = Pass(
            slug=slug, name=row.get("name", ""), website=row.get("website", "")
        )
        try:
            ski_pass.full_clean(validate_unique=False, validate_constraints=False)
        except ValidationError as exc:
            plan.errors.append(f"pass {slug}: {exc.message_dict}")
            continue
        plan.pass_additions.append(ski_pass)
        passes_by_slug[slug] = ski_pass
    return passes_by_slug


def _build_plan(
    rows: list[dict[str, str]],
    modes: set[Mode],
    pass_rows: list[dict[str, str]] | None = None,
) -> _Plan:
    """Diff the sheet rows against the current Resort table.

    Args:
        rows: The sheet's data rows, as returned by ``_read_sheet``.
        modes: The operations to plan for; anything not selected is skipped.
        pass_rows: The pass sheet's rows, as returned by
            ``_read_passes_sheet``; passes it lists that the database lacks
            are staged for creation.

    Returns:
        A ``_Plan`` holding the pending additions, updates, retirements,
        restorations, the resorts not in the sheet, and errors.

    """
    plan = _Plan()
    # SNOW-602 exempt: bounded curated data — a few hundred Resort rows,
    # not a growable table. ``all_objects``: a retired row is still the
    # sheet's to update and restore (SNOW-1404).
    by_uuid = {
        str(resort.uuid): resort
        for resort in Resort.all_objects.prefetch_related("passes")
    }
    passes_by_slug = _plan_passes(plan, pass_rows or [])
    listed: set[str] = set()
    now = timezone.now()

    for row in rows:
        uuid = row["uuid"].strip()
        resort = by_uuid.get(uuid)
        listed.add(uuid)

        try:
            status = _status_from_row(row)
            sheet_retired_at = _retired_at_from_row(row)
        except ValueError as exc:
            plan.errors.append(f"{row['name'].strip() or uuid}: {exc}")
            continue

        if resort is None:
            # A retired row the database lacks is a record carried forward,
            # never created; a live one is added.
            if not status and Mode.ADD in modes:
                _plan_addition(plan, row, uuid, passes_by_slug)
            continue
        if Mode.UPDATE in modes:
            _plan_update(plan, resort, row, uuid, passes_by_slug)
        if Mode.RETIRE in modes:
            _plan_retirement(plan, resort, row, status, sheet_retired_at, now)
        if Mode.PINS in modes and not status:
            _plan_pin(plan, resort, row)

    plan.not_in_sheet = sorted(
        (resort for uuid, resort in by_uuid.items() if uuid not in listed),
        key=lambda resort: resort.name,
    )
    return plan


_RETIREMENT_FIELDS = ("retired_at", "retired_reason", "retired_note")


def _plan_retirement(
    plan: _Plan,
    resort: Resort,
    row: dict[str, str],
    status: str,
    sheet_retired_at: datetime.datetime | None,
    now: datetime.datetime,
) -> None:
    """Stage the sheet's retirement state onto an existing resort.

    Args:
        plan: The plan to record the change on.
        resort: The database row the sheet row keys on.
        row: The sheet row.
        status: Its ``status``: blank, or a ``Resort.RetiredReason``.
        sheet_retired_at: Its ``retired_at``, parsed, or None.
        now: The run's one timestamp, for a retirement the sheet leaves undated.

    """
    if not status:
        if resort.is_retired:
            for field in _RETIREMENT_FIELDS:
                setattr(resort, field, None if field == "retired_at" else "")
            plan.restorations.append(resort)
        return
    wanted = {
        "retired_at": _retired_at(resort, status, sheet_retired_at, now),
        "retired_reason": status,
        "retired_note": row["retired_note"].strip(),
    }
    changes: dict[str, tuple[Any, Any]] = {}
    for field, new in wanted.items():
        old = getattr(resort, field)
        if old != new:
            changes[field] = (old, new)
            setattr(resort, field, new)
    if changes:
        plan.retirements.append((resort, changes))


def _plan_addition(
    plan: _Plan, row: dict[str, str], uuid: str, passes_by_slug: dict[str, Pass]
) -> None:
    """Stage a new (unsaved) Resort for a sheet row the DB does not hold."""
    region_id = row["region"].strip()
    canton = row["canton"].strip()
    if not region_id:
        plan.errors.append(
            f"{row['name'].strip() or uuid}: cannot be created — the sheet "
            "has no region for it, and one is required. Create the resort in "
            "the admin, then re-export the sheet."
        )
        return
    region = (
        MicroRegion.objects.select_related("subregion__major")
        .filter(region_id=region_id)
        .first()
    )
    if region is None:
        plan.errors.append(
            f"{row['name'].strip() or uuid}: region {region_id!r} does not exist."
        )
        return
    # SNOW-1509: a canton in Switzerland, none anywhere else.
    try:
        validate_canton(region, canton)
    except ValidationError as exc:
        plan.errors.append(f"{row['name'].strip() or uuid}: {exc.messages[0]}")
        return

    resort = Resort(uuid=uuid, region=region, canton=canton)
    try:
        coordinates = _coordinates_from_row(row)
        if coordinates is not None:
            resort.latitude, resort.longitude = coordinates
            _stamp_provenance(resort, row)
        _apply_row(resort, row)
        passes = _passes_from_row(row, passes_by_slug)
        resort.full_clean(validate_unique=False, validate_constraints=False)
    except ValueError as exc:
        plan.errors.append(f"{row['name'].strip() or uuid}: {exc}")
        return
    except ValidationError as exc:
        plan.errors.append(f"{row['name'].strip() or uuid}: {exc.message_dict}")
        return
    plan.additions.append(resort)
    if passes:
        plan.pass_links.append((resort, passes))


def _retired_at(
    resort: Resort,
    status: str,
    sheet_retired_at: datetime.datetime | None,
    now: datetime.datetime,
) -> datetime.datetime | None:
    """Return when a resort the sheet retires counts as retired.

    Its own date when it is already retired for the same reason; for a
    live one, the sheet's date when it gives one; otherwise now — a new
    reason is a new retirement.
    """
    if resort.is_retired and resort.retired_reason == status:
        return resort.retired_at
    if not resort.is_retired and sheet_retired_at is not None:
        return sheet_retired_at
    return now


def _status_from_row(row: dict[str, str]) -> str:
    """
    Read the sheet's ``status`` cell (SNOW-817, widened by SNOW-1404).

    Blank means a live resort — the overwhelming majority of rows. A
    ``Resort.RetiredReason`` value retires it, for that reason; the row
    stays in the sheet as the record of it.

    An unrecognised value is an error rather than a silent fallback, for
    the reason ``_kind_from_row`` rejects one: a typo resolving quietly to
    "live" would put a retired row back on the map, and one resolving
    quietly to "retired" would take a real resort off it.

    Args:
        row: One sheet row.

    Returns:
        ``""`` for a live row, otherwise the retirement reason.

    Raises:
        ValueError: If the cell holds something that is neither blank nor
            a reason.

    """
    raw = (row.get("status") or "").strip().upper()
    if raw and raw not in STATUSES:
        raise ValueError(
            f"unknown status {raw!r} (expected blank or one of {', '.join(STATUSES)})"
        )
    return raw


def _retired_at_from_row(row: dict[str, str]) -> datetime.datetime | None:
    """Read the sheet's ``retired_at`` cell: ISO 8601 with a timezone, or blank.

    Raises:
        ValueError: The cell is not an ISO 8601 datetime with a timezone.

    """
    raw = (row.get("retired_at") or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.datetime.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(f"retired_at {raw!r} is not ISO 8601") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"retired_at {raw!r} has no timezone")
    return parsed


def _stamp_provenance(resort: Resort, row: dict[str, str]) -> None:
    """
    Record how a newly-created resort's coordinate was obtained (SNOW-817).

    The sheet is a mirror of a real database, so it can say that a pin was
    placed by an operator in the map editor and reviewed. When it does, that
    provenance is carried through verbatim.

    When it does not — a row a curator typed a coordinate into by hand — the
    fallback is the older, more cautious stamp: ``IMPORT`` and
    ``needs_review``. The panel's ``MANUAL`` / ``confidence=1.0`` /
    ``needs_review=False`` combination asserts that somebody placed this pin
    on a map, which is not true of a coordinate that merely arrived as sheet
    data. Flagging it for review is the honest record, and the panel
    re-stamps it on the first save.

    Args:
        resort: The newly-constructed resort, already carrying coordinates.
        row: One sheet row.

    Raises:
        ValueError: If the sheet names a source that is not a
            ``GeocodeSource``, or a confidence that does not parse.

    """
    raw_source = (row.get("geocode_source") or "").strip().upper()
    resort.geocoded_at = timezone.now()

    if not raw_source:
        resort.geocode_source = Resort.GeocodeSource.IMPORT
        resort.needs_review = True
        return

    if raw_source not in Resort.GeocodeSource.values:
        valid = ", ".join(Resort.GeocodeSource.values)
        raise ValueError(
            f"unknown geocode_source {raw_source!r} (expected one of: {valid})"
        )
    resort.geocode_source = raw_source

    raw_confidence = (row.get("geocode_confidence") or "").strip()
    if raw_confidence:
        try:
            resort.geocode_confidence = float(raw_confidence)
        except ValueError as exc:
            raise ValueError(
                f"has a non-numeric geocode_confidence ({raw_confidence!r})"
            ) from exc

    # Anything but an explicit "true" is False — the column is a flag, and a
    # blank cell on a sheet that names a source means "not flagged".
    resort.needs_review = (row.get("needs_review") or "").strip().lower() == "true"


def _coordinates_from_row(row: dict[str, str]) -> tuple[float, float] | None:
    """
    Read the sheet's ``latitude``/``longitude`` pair, if it carries one (SNOW-544).

    Coordinates are optional: the sheet spent most of its life without them,
    and a row that omits them still creates a resort — one with no pin, which
    then needs placing in the edit-resorts panel before it appears on the map.

    A **half-filled** pair is an error rather than a silent single-axis
    value, because a resort at latitude-only is not a location; it would
    save as a null coordinate and look, from every consumer's side,
    identical to a row that never supplied one.

    Args:
        row: One sheet row.

    Returns:
        The ``(latitude, longitude)`` pair, or ``None`` when the row omits
        both.

    Raises:
        ValueError: If exactly one of the two is filled, or either does not
            parse as a float.

    """
    raw_lat = (row.get("latitude") or "").strip()
    raw_lon = (row.get("longitude") or "").strip()
    if not raw_lat and not raw_lon:
        return None
    if not raw_lat or not raw_lon:
        missing = "longitude" if raw_lat else "latitude"
        raise ValueError(f"has a latitude/longitude pair with no {missing}")
    try:
        return float(raw_lat), float(raw_lon)
    except ValueError as exc:
        raise ValueError(
            f"has a non-numeric coordinate ({raw_lat!r}, {raw_lon!r})"
        ) from exc


def _plan_update(
    plan: _Plan,
    resort: Resort,
    row: dict[str, str],
    uuid: str,
    passes_by_slug: dict[str, Pass],
) -> None:
    """Stage the sheet's editorial values onto an existing Resort.

    ``resort`` must come with ``passes`` prefetched: the old set is read
    from that cache, so diffing the links costs no query per row.
    """
    try:
        changes = _apply_row(resort, row)
        passes = _passes_from_row(row, passes_by_slug)
        resort.full_clean(validate_unique=False, validate_constraints=False)
    except ValueError as exc:
        # A non-numeric elevation/count/piste-km cell in the sheet.
        plan.errors.append(f"{resort.name} ({uuid}): {exc}")
        return
    except ValidationError as exc:
        plan.errors.append(f"{resort.name} ({uuid}): {exc.message_dict}")
        return
    old_slugs = sorted(ski_pass.slug for ski_pass in resort.passes.all())
    new_slugs = sorted(ski_pass.slug for ski_pass in passes)
    if old_slugs != new_slugs:
        changes["passes"] = (",".join(old_slugs), ",".join(new_slugs))
        plan.pass_links.append((resort, passes))
    if changes:
        plan.updates.append((resort, changes))


def _kind_from_row(row: dict[str, str]) -> str:
    """
    Read the sheet's ``kind`` cell, defaulting to ``RESORT`` (SNOW-544).

    A blank or absent cell means ``RESORT`` — the overwhelming majority of
    rows, and the shape every row had before the column existed, so the
    sheet does not have to be filled in exhaustively to stay importable.

    An unrecognised value is an error rather than a silent fallback. A typo
    quietly resolving to ``RESORT`` would put lift-less terrain back on the
    map as a resort pin, which is the exact failure this column was added
    to prevent.

    Args:
        row: One sheet row.

    Returns:
        A valid ``Resort.Kind`` value.

    Raises:
        ValueError: If the cell holds something that is not a Kind.

    """
    raw = (row.get("kind") or "").strip().upper()
    if not raw:
        return Resort.Kind.RESORT
    if raw not in Resort.Kind.values:
        valid = ", ".join(Resort.Kind.values)
        raise ValueError(f"unknown kind {raw!r} (expected one of: {valid})")
    return raw


def _tier_from_row(row: dict[str, str]) -> str:
    """
    Read the sheet's ``tier`` cell, defaulting to ``STANDARD`` (SNOW-543).

    A blank or absent cell means ``STANDARD`` — the middle of the three
    tiers and the shape every row had before the column existed, so an
    export that predates it still imports.

    An unrecognised value is an error rather than a silent fallback, for
    the same reason ``_kind_from_row`` rejects one: a typo resolving
    quietly to the default would demote a Core resort to an ordinary pin
    with nothing in the output saying so.

    Args:
        row: One sheet row.

    Returns:
        A valid ``Resort.Tier`` value.

    Raises:
        ValueError: If the cell holds something that is not a Tier.

    """
    raw = (row.get("tier") or "").strip().upper()
    if not raw:
        return Resort.Tier.STANDARD
    if raw not in Resort.Tier.values:
        valid = ", ".join(Resort.Tier.values)
        raise ValueError(f"unknown tier {raw!r} (expected one of: {valid})")
    return raw


def _curated_from_row(row: dict[str, str]) -> bool:
    """
    Read the sheet's ``curated`` cell, defaulting to curated (SNOW-1510).

    A blank or absent cell means curated — every resort before SNOW-1510
    was, and an export that predates the column still imports. ``false``
    lists the resort without curating it: on every resort surface, but its
    pin buys no weather fetch and borrows the nearest fetched forecast
    (``docs/decisions/a-resort-is-listed-before-it-is-curated.md``).

    Anything but blank, ``true`` or ``false`` is an error, for the reason
    ``_kind_from_row`` rejects an unknown kind: a typo resolving quietly to
    either value would start or stop a paid weather fetch unnoticed.

    Args:
        row: One sheet row.

    Returns:
        Whether the resort is curated.

    Raises:
        ValueError: If the cell is not blank, ``true`` or ``false``.

    """
    raw = (row.get("curated") or "").strip().lower()
    if raw in ("", "true"):
        return True
    if raw == "false":
        return False
    raise ValueError(f"unknown curated {raw!r} (expected blank, true or false)")


def _passes_from_row(
    row: dict[str, str], passes_by_slug: dict[str, Pass]
) -> list[Pass]:
    """
    Read the sheet's ``passes`` cell into ``Pass`` rows (SNOW-1083).

    The cell is a comma-separated list of pass slugs (``magic-pass``); a
    blank or absent cell means the resort is on no pass, so an export that
    predates the column still imports. Slugs are matched case-insensitively
    and surrounding spaces are ignored.

    An unknown slug is an error rather than skipped, for the reason
    ``_kind_from_row`` rejects an unknown kind: a typo dropped quietly would
    take a resort off its pass with nothing in the output saying so. A pass
    the sheet needs is added to ``passes.tsv`` (or the admin) first.

    Args:
        row: One sheet row.
        passes_by_slug: Every ``Pass``, keyed by slug.

    Returns:
        The named passes, without duplicates, in sheet order.

    Raises:
        ValueError: If the cell names a slug no ``Pass`` carries.

    """
    passes: list[Pass] = []
    for raw in (row.get("passes") or "").split(","):
        slug = raw.strip().lower()
        if not slug:
            continue
        ski_pass = passes_by_slug.get(slug)
        if ski_pass is None:
            known = ", ".join(sorted(passes_by_slug)) or "none"
            raise ValueError(f"unknown pass {slug!r} (known passes: {known})")
        if ski_pass not in passes:
            passes.append(ski_pass)
    return passes


def _apply_row(resort: Resort, row: dict[str, str]) -> dict[str, tuple[Any, Any]]:
    """Assign the sheet's editorial values onto ``resort`` in memory.

    The resort is not saved — the caller validates first and persists the
    whole plan in one transaction. ``region``, ``canton`` and the
    ``latitude``/``longitude`` pair are not touched here: they are set once
    at creation and owned by the database after that. Coordinates in
    particular must never reach this path — it runs on every update, so
    assigning them here would drag a resort that had been re-pinned in the
    map editor back to the sheet's value on the next import (SNOW-544).

    Args:
        resort: The resort the row keys on — existing or newly constructed.
        row: One sheet row.

    Returns:
        A field -> ``(old, new)`` map of the values that actually changed;
        empty when the row matches the database.

    Raises:
        ValueError: If a numeric cell does not parse.

    """
    values: dict[str, Any] = {field: row[field].strip() for field in TEXT_FIELDS}
    values["kind"] = _kind_from_row(row)
    values["tier"] = _tier_from_row(row)
    values["curated"] = _curated_from_row(row)
    for field in INT_FIELDS:
        raw = row[field].strip()
        values[field] = int(raw) if raw else None
    for field in FLOAT_FIELDS:
        raw = row[field].strip()
        values[field] = float(raw) if raw else None

    changes: dict[str, tuple[Any, Any]] = {}
    for field, new in values.items():
        old = getattr(resort, field)
        if old != new:
            changes[field] = (old, new)
            setattr(resort, field, new)
    return changes


def _distance_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Return the great-circle distance in metres between two WGS-84 points.

    Args:
        a: The first ``(latitude, longitude)``.
        b: The second ``(latitude, longitude)``.

    Returns:
        The haversine distance, in metres.

    """
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * _EARTH_RADIUS_M * math.asin(math.sqrt(h))


def _plan_pin(plan: _Plan, resort: Resort, row: dict[str, str]) -> None:
    """Stage a pin placement or move for one live resort, if the sheet needs one.

    A row with no coordinate is left alone: ``--mode pins`` never clears a
    pin. A pin within ``PIN_MOVE_TOLERANCE_M`` of the sheet's is left alone
    too, so a run over a sheet that mirrors the database changes nothing.

    Args:
        plan: The plan to append to.
        resort: The existing resort the row names.
        row: The resort's sheet row.

    """
    try:
        coordinates = _coordinates_from_row(row)
    except ValueError as exc:
        plan.errors.append(f"{row['name'].strip() or resort.uuid}: {exc}")
        return
    if coordinates is None:
        return
    current = (
        (resort.latitude, resort.longitude)
        if resort.latitude is not None and resort.longitude is not None
        else None
    )
    moved_m = None if current is None else _distance_m(current, coordinates)
    if moved_m is not None and moved_m <= PIN_MOVE_TOLERANCE_M:
        return
    try:
        _stamp_provenance(resort, row)
    except ValueError as exc:
        plan.errors.append(f"{row['name'].strip() or resort.uuid}: {exc}")
        return
    change = _PinChange(resort, coordinates[0], coordinates[1], moved_m)
    # A resort's region is the polygon its pin sits in (audit_resort_regions,
    # test_fixture_consistency). A pin placed for the first time, or moved,
    # can land in another region than the one its row was created with; the
    # region follows the pin, as audit_resort_regions --commit would make it.
    region = region_for_point(*coordinates)
    if region is not None and region.pk != resort.region_id:
        change.new_region = region
    if moved_m is None:
        plan.pins_to_set.append(change)
    else:
        plan.pins_to_move.append(change)


def _apply_pin(pin: _PinChange) -> None:
    """Write one staged pin through ``set_resort_pin``, with provenance and region.

    Args:
        pin: The staged change.

    """
    location = set_resort_pin(pin.resort, pin.latitude, pin.longitude)
    if location is not None and location.elevation_m is not None:
        # set_resort_pin seeds the height from base_elevation_m, which can be
        # the domain's lowest piste rather than this point (Parsenn: 810 m at
        # Küblis against a pin at 1,554 m). Clear it, so
        # fill_location_elevations resolves it from the terrain model.
        location.elevation_m = None
        location.save(update_fields=["elevation_m", "updated_at"])
    fields = [*PROVENANCE_COLUMNS, "geocoded_at", "updated_at"]
    if pin.new_region is not None:
        pin.resort.region = pin.new_region
        fields.append("region")
    pin.resort.save(update_fields=fields)
