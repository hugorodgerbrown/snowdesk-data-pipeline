"""
apps/core/management/commands/monitor_query_counts.py — Query-count monitor.

Hits a fixed list of representative URLs via the Django test client,
counts the SQL statements each one executes, and compares the numbers
against the committed baseline in ``perf/query_counts.txt``. This is the
SNOW-13 lightweight-monitoring tool — we store the numbers in-repo so a
PR diff surfaces any query-count regression the same way Lighthouse
diffs surface score regressions.

Read-only by default (per the project-wide management command
convention). ``--commit`` rewrites the baseline file; any other mismatch
exits non-zero so CI fails on an un-approved regression.

Typical use::

    # CI / local gate: fail on regression.
    uv run python manage.py monitor_query_counts

    # After an intentional change to a monitored page:
    uv run python manage.py monitor_query_counts --commit

The URL list is built by ``_build_monitored_urls()`` below — add an entry
there when introducing a new page whose query count is worth watching. It is
a function rather than a constant because several of the URLs are reversed
against rows the database has to be queried for.
"""

from __future__ import annotations

import datetime
import logging
from argparse import ArgumentParser
from pathlib import Path
from typing import Any

from django.apps import apps
from django.conf import settings
from django.core.cache import cache
from django.core.management.base import CommandError
from django.db import connection, transaction
from django.test import Client
from django.test.utils import CaptureQueriesContext

from apps.core.command_register import RegisteredCommand

logger = logging.getLogger(__name__)


# Each tuple is (name, url_path). Names must be unique, stable, and safe
# for plain-text keys (no spaces). URLs are hit as-is; redirects are not
# followed so the measured count is for the immediate response only.
#
# Bulletin URLs MUST be the canonical form-3 URL (lowercase region_id,
# name-derived slug, fixture-backed date). Any other shape regresses the
# query count to one of two unstable paths:
#
# * Today URLs (form 1 ``/<region_id>/`` or form 2
#   ``/<region_id>/<slug>/``) hit the empty-state render branch on CI
#   because the committed fixture has no "today" data — local devs see
#   the full-render branch because they fetch live bulletins, so the
#   counts diverge by ~2 queries (the ``region_name_at_time`` and
#   prev-nav lookups skipped on empty state).
# * Non-canonical form-3 URLs (preserved-case region_id, stale slug)
#   short-circuit at the canonical-redirect, measuring redirect
#   overhead (~3 queries) rather than the render path.
#
# The canonical historic URL below renders the full bulletin against
# fixture data on both local and CI, so the count is stable.
#
# ``api_ratings`` uses today's date at command runtime so the cold-open
# call shape (``?d=<today>&country=ch``) is exercised rather than the
# full season payload path. The ``?d=`` filter keeps the query count
# deterministic regardless of how much historical data is stored.
def _build_monitored_urls() -> list[tuple[str, str]]:
    """Return the list of ``(name, url_path)`` tuples to monitor."""
    today = datetime.date.today().isoformat()
    return [
        ("home", "/"),
        ("map", "/map/"),
        ("api_ratings", f"/api/ratings/?d={today}&country=ch"),
        ("api_resorts_by_region", "/api/resorts-by-region/"),
        ("api_regions_geojson", "/api/regions.geojson?country=ch"),
        # SNOW-953: the download planner's endpoint. Measured because it is
        # the one endpoint this project added that walks EVERY micro-region's
        # boundary to answer — memoised for a day, so what this baseline
        # pins is the cold-cache walk. A box over the Valais, which is
        # covered by the committed fixture on both local and CI.
        ("api_area_content", "/api/area-content/?bbox=7.0,46.0,7.2,46.2"),
        # SNOW-79: ``api_offline_manifest_map`` was retired with the rest of
        # the precache feature. The route 404s now and the 404 path runs ~4
        # middleware queries — tracking that against a "0 queries" target
        # would be monitoring the 404 handler, not a Snowdesk endpoint.
        ("bulletin_historic", "/ch-4115/martigny-verbier/2026-04-02/"),
        # SNOW-768: the map's weather feed. The seed gives two public places
        # a week of rows (the CH-4115 centroid and a resort pin), so a query
        # per row or per place shows here; the cache is cleared before every
        # monitored URL, so this is the cold-cache build.
        ("api_weather_geojson", "/api/weather.geojson"),
    ]


BASELINE_PATH = Path(settings.BASE_DIR) / "perf" / "query_counts.txt"

BASELINE_HEADER = (
    "# SNOW-13 query-count baseline — committed artefact.\n"
    "# Do not edit by hand; regenerate with:\n"
    "#   uv run python manage.py monitor_query_counts --commit\n"
    "# Format: <name> <count>\n"
)


def _display_path(path: Path) -> str:
    """Return ``path`` relative to the repo root when possible."""
    try:
        return str(path.relative_to(settings.BASE_DIR))
    except ValueError:
        return str(path)


class Command(RegisteredCommand):
    """Measure per-URL query counts; compare to or overwrite the baseline.

    SNOW-602 exempt: no queryset loop — walks a fixed list of monitored URLs.
    """

    help = (
        "Measure the SQL query count for a fixed list of monitored URLs "
        "and compare against perf/query_counts.txt. Read-only unless "
        "--commit is passed; any mismatch exits non-zero so CI fails on "
        "a query-count regression."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register command-line arguments."""
        parser.add_argument(
            "--commit",
            action="store_true",
            help=(
                "Overwrite perf/query_counts.txt with the newly measured "
                "counts. Without this flag the command is read-only and "
                "exits non-zero on any mismatch against the baseline."
            ),
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Run the monitor and print a per-URL comparison report."""
        commit: bool = options["commit"]

        measured = self._measure_all()
        baseline = self._load_baseline()

        self._print_report(measured, baseline)

        if commit:
            self._write_baseline(measured)
            self.stdout.write(
                self.style.SUCCESS(
                    f"Wrote {len(measured)} entries to {_display_path(BASELINE_PATH)}."
                )
            )
            return

        if baseline is None:
            raise CommandError(
                f"No baseline at {_display_path(BASELINE_PATH)}. "
                "Run with --commit to create it."
            )

        regressions = self._regressions(measured, baseline)
        if regressions:
            raise CommandError(
                f"{len(regressions)} URL(s) differ from the baseline. "
                "Fix the regression, or re-run with --commit to accept "
                "the new numbers."
            )

        self.stdout.write(self.style.SUCCESS("All counts match the baseline."))

    def _measure_all(self) -> dict[str, int]:
        """Hit every monitored URL and return ``{name: query_count}``."""
        # ``localhost`` is the universally-allowed host across our settings
        # modules; the test-client default of ``testserver`` is rejected
        # by ``CommonMiddleware`` under non-dev settings.
        client = Client(HTTP_HOST="localhost")
        results: dict[str, int] = {}
        for name, url in _build_monitored_urls():
            # Clear cache so the count is for a cold request; otherwise
            # the second run in a row would see fewer queries than the
            # first, making the baseline order-sensitive.
            cache.clear()
            # Rolled back, so what a view stores (the map's feeds, SNOW-1787)
            # neither outlives this read-only run nor warms the next one.
            with transaction.atomic():
                # A database whose map has been opened holds some feeds already
                # and would measure lower than a fresh one.
                apps.get_model("map", "FeedBody").objects.all().delete()
                with CaptureQueriesContext(connection) as ctx:
                    response = client.get(url, follow=False)
                transaction.set_rollback(True)
            results[name] = len(ctx)
            logger.info(
                "monitor_query_counts: %s -> %s queries (status=%d)",
                name,
                len(ctx),
                response.status_code,
            )
        return results

    def _load_baseline(self) -> dict[str, int] | None:
        """
        Parse ``perf/query_counts.txt`` into a ``{name: count}`` dict.

        Returns ``None`` if the file does not exist. Blank lines and
        lines starting with ``#`` are ignored.
        """
        if not BASELINE_PATH.exists():
            return None
        baseline: dict[str, int] = {}
        for raw in BASELINE_PATH.read_text().splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            name, _, count_str = line.partition(" ")
            if not name or not count_str:
                raise CommandError(f"Malformed line in {BASELINE_PATH}: {raw!r}")
            baseline[name] = int(count_str.strip())
        return baseline

    def _write_baseline(self, measured: dict[str, int]) -> None:
        """Overwrite the baseline file with ``measured``."""
        BASELINE_PATH.parent.mkdir(parents=True, exist_ok=True)
        lines = [BASELINE_HEADER]
        for name, count in measured.items():
            lines.append(f"{name} {count}\n")
        BASELINE_PATH.write_text("".join(lines))

    def _regressions(
        self,
        measured: dict[str, int],
        baseline: dict[str, int],
    ) -> list[tuple[str, int | None, int]]:
        """
        Return ``(name, baseline, measured)`` for every differing URL.

        A URL is considered regressed if: the name is not in the baseline,
        the name is not in ``measured`` (URL was removed), or the counts
        differ. Any of these is grounds to require ``--commit``.
        """
        diffs: list[tuple[str, int | None, int]] = []
        for name, count in measured.items():
            if baseline.get(name) != count:
                diffs.append((name, baseline.get(name), count))
        for name in baseline:
            if name not in measured:
                diffs.append((name, baseline[name], 0))
        return diffs

    def _print_report(
        self,
        measured: dict[str, int],
        baseline: dict[str, int] | None,
    ) -> None:
        """Print a per-URL comparison table to stdout."""
        width = max((len(n) for n in measured), default=10)
        self.stdout.write(f"{'url':<{width}}  {'baseline':>9}  {'measured':>9}  status")
        self.stdout.write("-" * (width + 30))
        for name, count in measured.items():
            base = baseline.get(name) if baseline else None
            if base is None:
                status = "NEW"
            elif base == count:
                status = "OK"
            elif count > base:
                status = f"+{count - base}"
            else:
                status = f"-{base - count}"
            base_str = str(base) if base is not None else "—"
            self.stdout.write(f"{name:<{width}}  {base_str:>9}  {count:>9}  {status}")
