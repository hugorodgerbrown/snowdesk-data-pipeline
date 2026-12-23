"""
tests/bulletins/management/commands/test_fetch_bulletins.py — Tests for fetch_bulletins.

Covers the unified fetch_bulletins command introduced in SNOW-190:
  * Required --source flag (argparse validation).
  * --source single and multi-provider dispatch.
  * Deduplication and ordering of --source values.
  * --today, --date, --start-date mutual exclusion.
  * --local-mirror flag (replaces old --source local-mirror).
  * --commit / --force / --stash forwarding.
  * Fail-at-end semantics when multiple sources are requested.
  * records_failed > 0 non-zero exit.
  * SLF stash archive round-trip.
  * Argparse rejects --end-date and --source local-mirror.
  * SLF's 2026/27 per-region export end to end through --local-mirror
    (SNOW-998): the twelve-bulletin sentinel slice, its day ratings against
    the aggregated equivalent, and a stale region failing one record.
  * ALBINA's EAWS feed end to end through --local-mirror (SNOW-1458): one
    winter day of the committed archive rates every micro-region the
    eleven non-EUREGIO services name.
  * SLF's tendency step (SNOW-999): its tallies, where it sits in the run,
    the gates that skip it, and its failures. The single-bulletin fetch is
    patched for every test here (``tendency_fetch``), so nothing
    reaches the network.
"""

import json
import logging
from collections.abc import Iterator
from datetime import UTC, date, datetime
from io import StringIO
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import requests
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import RequestFactory, override_settings
from freezegun import freeze_time

from apps.bulletins.dev_views import albina_mirror, slf_mirror
from apps.bulletins.management.commands.fetch_bulletins import (
    Command as FetchBulletinsCommand,
)
from apps.bulletins.models import Bulletin, PipelineRun, RegionDayRating
from apps.core.command_errors import ReportedCommandError
from apps.core.models import CommandRun
from apps.ingest.models import SourceBulletin, SourceDayRating, SourceTendency
from apps.ingest.public import read_slf_archive, write_slf_archive
from tests.factories import BulletinFactory, MicroRegionFactory, PipelineRunFactory

# ---------------------------------------------------------------------------
# Patch targets
# ---------------------------------------------------------------------------

PATCH_SLF = "apps.bulletins.services.slf_fetcher.run_slf_pipeline"
PATCH_ALBINA = "apps.bulletins.services.albina_fetcher.run_albina_pipeline"
PATCH_METEOFRANCE = (
    "apps.bulletins.services.meteofrance_fetcher.run_meteofrance_pipeline"
)
# The registry is built lazily; patch the underlying functions at their
# canonical locations so both the command and the registry pick up the mock.


# SNOW-999: the single-bulletin fetch the SLF tendency step makes.
PATCH_TENDENCY_FETCH = "apps.ingest.sources.slf.fetch_active_bulletins"


@pytest.fixture(autouse=True)
def tendency_fetch() -> Iterator[MagicMock]:
    """Answer SLF's single-bulletin endpoint with nothing, for every test.

    A default SLF run reaches today, so it asks for the tendency bulletins;
    without this every such test would make a live request. A test that
    needs an answer, or a failure, sets this mock's ``return_value`` or
    ``side_effect``.
    """
    with patch(PATCH_TENDENCY_FETCH, return_value=[]) as fetch:
        yield fetch


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_successful_run(**overrides: int) -> PipelineRun:
    """
    Build a PipelineRun in SUCCESS state for mocking pipeline return values.

    Args:
        **overrides: Optional overrides for records_created / records_updated.

    Returns:
        A persisted PipelineRun marked as successful.

    """
    return PipelineRunFactory.create(
        status=PipelineRun.Status.SUCCESS,
        records_created=overrides.get("records_created", 3),
        records_updated=overrides.get("records_updated", 0),
    )


def _make_failed_run(error_message: str = "API timeout") -> PipelineRun:
    """
    Build a PipelineRun in FAILED state.

    Args:
        error_message: The error message to store on the run.

    Returns:
        A persisted PipelineRun marked as failed.

    """
    return PipelineRunFactory.create(
        status=PipelineRun.Status.FAILED,
        error_message=error_message,
    )


def _make_failed_records_run(records_failed: int = 2) -> PipelineRun:
    """
    Build a PARTIAL-state run with a non-zero records_failed counter.

    Since SNOW-1228 a finished run with failed records is PARTIAL, never
    SUCCESS, so that is the state the pipelines hand back.

    Args:
        records_failed: The number of render-model failures to record.

    Returns:
        A persisted PipelineRun with status=PARTIAL and records_failed > 0.

    """
    return PipelineRunFactory.create(
        status=PipelineRun.Status.PARTIAL,
        records_created=5,
        records_updated=0,
        records_failed=records_failed,
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestFetchBulletinsArgparse:
    """Argparse-level validation tests (flag shapes, required args, rejects)."""

    def test_source_required(self) -> None:
        """Missing --source raises a CommandError (argparse error)."""
        with pytest.raises((CommandError, SystemExit)):
            call_command("fetch_bulletins")

    def test_source_rejects_local_mirror_value(self) -> None:
        """--source local-mirror is rejected by argparse (not a valid choice)."""
        with pytest.raises((CommandError, SystemExit)):
            call_command("fetch_bulletins", "--source", "local-mirror")

    def test_end_date_rejected(self, capsys: pytest.CaptureFixture[str]) -> None:
        """--end-date is not a recognised argument (removed in SNOW-190)."""
        with pytest.raises((CommandError, SystemExit)):
            call_command(
                "fetch_bulletins",
                "--source",
                "slf",
                "--end-date",
                "2026-01-01",
            )

    def test_negative_delay_rejected(self) -> None:
        """Negative --delay values are rejected at argparse time."""
        with pytest.raises(CommandError, match="delay must be non-negative"):
            call_command(
                "fetch_bulletins",
                "--source",
                "slf",
                "--date",
                "2026-03-15",
                "--delay",
                "-1",
            )


@pytest.mark.django_db
class TestFetchBulletinsDateResolution:
    """Tests for --today, --date, --start-date mutual exclusion and resolution."""

    @patch(PATCH_SLF)
    def test_today_resolves_to_utc_today(self, mock_run: MagicMock) -> None:
        """--today sets both start and end to today (UTC)."""
        mock_run.return_value = _make_successful_run()

        with patch(
            "apps.bulletins.management.commands.fetch_bulletins.timezone.localdate",
            return_value=date(2026, 4, 16),
        ):
            call_command("fetch_bulletins", "--source", "slf", "--today")

        _, kwargs = mock_run.call_args
        assert kwargs["start"] == date(2026, 4, 16)
        assert kwargs["end"] == date(2026, 4, 16)

    def test_today_mutually_exclusive_with_start_date(self) -> None:
        """--today and --start-date together raise CommandError."""
        with pytest.raises(CommandError, match="mutually exclusive"):
            call_command(
                "fetch_bulletins",
                "--source",
                "slf",
                "--today",
                "--start-date",
                "2026-01-01",
            )

    def test_today_mutually_exclusive_with_date(self) -> None:
        """--today and --date together raise CommandError."""
        with pytest.raises(CommandError, match="mutually exclusive"):
            call_command(
                "fetch_bulletins",
                "--source",
                "slf",
                "--today",
                "--date",
                "2026-01-15",
            )

    def test_date_mutually_exclusive_with_start_date(self) -> None:
        """--date and --start-date together raise CommandError."""
        with pytest.raises(CommandError, match="mutually exclusive"):
            call_command(
                "fetch_bulletins",
                "--source",
                "slf",
                "--date",
                "2026-01-15",
                "--start-date",
                "2026-01-01",
            )

    @patch(PATCH_SLF)
    def test_date_sets_both_start_and_end(self, mock_run: MagicMock) -> None:
        """--date forwards the same value for start and end."""
        mock_run.return_value = _make_successful_run()

        call_command("fetch_bulletins", "--source", "slf", "--date", "2026-01-15")

        _, kwargs = mock_run.call_args
        assert kwargs["start"] == date(2026, 1, 15)
        assert kwargs["end"] == date(2026, 1, 15)

    @override_settings(SEASON_START_DATE=date(2025, 11, 1))
    @patch(PATCH_SLF)
    def test_no_date_flag_empty_db_falls_back_to_season_start(
        self, mock_run: MagicMock, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Empty DB: default start is SEASON_START_DATE."""
        mock_run.return_value = _make_successful_run()

        with patch(
            "apps.bulletins.management.commands.fetch_bulletins.timezone.localdate",
            return_value=date(2026, 4, 16),
        ):
            call_command("fetch_bulletins", "--source", "slf")

        _, kwargs = mock_run.call_args
        assert kwargs["start"] == date(2025, 11, 1)
        assert kwargs["end"] == date(2026, 4, 16)
        assert "SEASON_START_DATE backstop" in capsys.readouterr().out

    @patch(PATCH_SLF)
    def test_no_date_flag_uses_latest_bulletin_valid_from(
        self, mock_run: MagicMock, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Populated DB: default start is the newest bulletin's valid_from day."""
        mock_run.return_value = _make_successful_run()
        BulletinFactory.create(
            issued_at=datetime(2026, 4, 15, 12, 0, tzinfo=UTC),
            valid_from=datetime(2026, 4, 15, 12, 0, tzinfo=UTC),
            valid_to=datetime(2026, 4, 16, 12, 0, tzinfo=UTC),
        )
        BulletinFactory.create(
            issued_at=datetime(2026, 4, 10, 12, 0, tzinfo=UTC),
            valid_from=datetime(2026, 4, 10, 12, 0, tzinfo=UTC),
            valid_to=datetime(2026, 4, 11, 12, 0, tzinfo=UTC),
        )

        with patch(
            "apps.bulletins.management.commands.fetch_bulletins.timezone.localdate",
            return_value=date(2026, 4, 16),
        ):
            call_command("fetch_bulletins", "--source", "slf")

        _, kwargs = mock_run.call_args
        assert kwargs["start"] == date(2026, 4, 15)
        assert kwargs["end"] == date(2026, 4, 16)
        assert "from latest bulletin valid_from day" in capsys.readouterr().out

    @patch(PATCH_ALBINA)
    def test_albina_default_start_is_at_most_three_days_back(
        self, mock_run: MagicMock
    ) -> None:
        """An off-season ALBINA run starts 3 days back, not in May (SNOW-1566)."""
        mock_run.return_value = _make_successful_run()
        BulletinFactory.create(
            source=Bulletin.Source.ALBINA,
            issued_at=datetime(2026, 5, 2, 15, 0, tzinfo=UTC),
            valid_from=datetime(2026, 5, 2, 15, 0, tzinfo=UTC),
            valid_to=datetime(2026, 5, 3, 15, 0, tzinfo=UTC),
        )
        today = date(2026, 11, 26)

        with (
            patch(
                "apps.bulletins.management.commands.fetch_bulletins.timezone.localdate",
                return_value=today,
            ),
            patch(
                "apps.bulletins.services.albina_fetcher.timezone.localdate",
                return_value=today,
            ),
        ):
            call_command("fetch_bulletins", "--source", "albina")

        _, kwargs = mock_run.call_args
        assert kwargs["start"] == date(2026, 11, 23)
        assert kwargs["end"] == today

    @patch(PATCH_SLF)
    def test_explicit_start_date(self, mock_run: MagicMock) -> None:
        """--start-date overrides the default; end is today."""
        mock_run.return_value = _make_successful_run()

        with patch(
            "apps.bulletins.management.commands.fetch_bulletins.timezone.localdate",
            return_value=date(2026, 4, 16),
        ):
            call_command(
                "fetch_bulletins", "--source", "slf", "--start-date", "2026-01-01"
            )

        _, kwargs = mock_run.call_args
        assert kwargs["start"] == date(2026, 1, 1)
        assert kwargs["end"] == date(2026, 4, 16)


@pytest.mark.django_db
class TestFetchBulletinsSourceDispatch:
    """Tests verifying which pipeline functions are called for each --source value."""

    @patch(PATCH_ALBINA)
    @patch(PATCH_SLF)
    def test_source_slf_calls_only_slf_pipeline(
        self, mock_slf: MagicMock, mock_albina: MagicMock
    ) -> None:
        """--source slf calls run_pipeline but not run_albina_pipeline."""
        mock_slf.return_value = _make_successful_run()

        call_command("fetch_bulletins", "--source", "slf", "--date", "2026-03-15")

        mock_slf.assert_called_once()
        mock_albina.assert_not_called()

    @patch(PATCH_ALBINA)
    @patch(PATCH_SLF)
    def test_source_albina_calls_only_albina_pipeline(
        self, mock_slf: MagicMock, mock_albina: MagicMock
    ) -> None:
        """--source albina calls run_albina_pipeline but not run_pipeline."""
        mock_albina.return_value = _make_successful_run()

        call_command("fetch_bulletins", "--source", "albina", "--date", "2026-03-15")

        mock_albina.assert_called_once()
        mock_slf.assert_not_called()

    @patch(PATCH_ALBINA)
    @patch(PATCH_SLF)
    def test_source_slf_albina_space_separated_calls_both(
        self, mock_slf: MagicMock, mock_albina: MagicMock
    ) -> None:
        """--source slf albina calls both pipelines."""
        mock_slf.return_value = _make_successful_run()
        mock_albina.return_value = _make_successful_run()

        call_command(
            "fetch_bulletins",
            "--source",
            "slf",
            "albina",
            "--date",
            "2026-03-15",
        )

        mock_slf.assert_called_once()
        mock_albina.assert_called_once()

    @patch(PATCH_ALBINA)
    @patch(PATCH_SLF)
    def test_source_albina_slf_preserves_order(
        self, mock_slf: MagicMock, mock_albina: MagicMock
    ) -> None:
        """--source albina slf runs ALBINA first, then SLF (AC#5 ordering)."""
        mock_slf.return_value = _make_successful_run()
        mock_albina.return_value = _make_successful_run()

        call_order: list[str] = []

        def _record_slf(**kw: object) -> PipelineRun:
            call_order.append("slf")
            return _make_successful_run()

        def _record_albina(**kw: object) -> PipelineRun:
            call_order.append("albina")
            return _make_successful_run()

        mock_slf.side_effect = _record_slf
        mock_albina.side_effect = _record_albina

        call_command(
            "fetch_bulletins",
            "--source",
            "albina",
            "slf",
            "--date",
            "2026-03-15",
        )

        assert call_order == ["albina", "slf"]

    @patch(PATCH_ALBINA)
    @patch(PATCH_SLF)
    def test_source_repeated_flag_calls_both(
        self, mock_slf: MagicMock, mock_albina: MagicMock
    ) -> None:
        """--source slf --source albina (repeated) is equivalent to space-separated."""
        mock_slf.return_value = _make_successful_run()
        mock_albina.return_value = _make_successful_run()

        call_command(
            "fetch_bulletins",
            "--source",
            "slf",
            "--source",
            "albina",
            "--date",
            "2026-03-15",
        )

        mock_slf.assert_called_once()
        mock_albina.assert_called_once()

    @patch(PATCH_ALBINA)
    @patch(PATCH_SLF)
    def test_duplicate_source_deduped_to_one_call(
        self, mock_slf: MagicMock, mock_albina: MagicMock
    ) -> None:
        """--source slf slf deduplicates to a single SLF pipeline call."""
        mock_slf.return_value = _make_successful_run()

        call_command(
            "fetch_bulletins",
            "--source",
            "slf",
            "slf",
            "--date",
            "2026-03-15",
        )

        mock_slf.assert_called_once()
        mock_albina.assert_not_called()

    @patch(PATCH_ALBINA)
    @patch(PATCH_SLF)
    def test_triggered_by_includes_source_name_slf(
        self, mock_slf: MagicMock, mock_albina: MagicMock
    ) -> None:
        """triggered_by label identifies both the command and the provider."""
        mock_slf.return_value = _make_successful_run()

        call_command("fetch_bulletins", "--source", "slf", "--date", "2026-03-15")

        _, kwargs = mock_slf.call_args
        assert "fetch_bulletins" in kwargs["triggered_by"]
        assert "SLF" in kwargs["triggered_by"]

    @patch(PATCH_ALBINA)
    @patch(PATCH_SLF)
    def test_triggered_by_includes_source_name_albina(
        self, mock_slf: MagicMock, mock_albina: MagicMock
    ) -> None:
        """triggered_by label identifies the albina provider."""
        mock_albina.return_value = _make_successful_run()

        call_command("fetch_bulletins", "--source", "albina", "--date", "2026-03-15")

        _, kwargs = mock_albina.call_args
        assert "fetch_bulletins" in kwargs["triggered_by"]
        assert "ALBINA" in kwargs["triggered_by"]

    @patch(PATCH_METEOFRANCE)
    @patch(PATCH_ALBINA)
    @patch(PATCH_SLF)
    def test_source_meteofrance_calls_only_meteofrance_pipeline(
        self,
        mock_slf: MagicMock,
        mock_albina: MagicMock,
        mock_meteofrance: MagicMock,
    ) -> None:
        """--source meteofrance calls run_meteofrance_pipeline only."""
        mock_meteofrance.return_value = _make_successful_run()

        call_command(
            "fetch_bulletins", "--source", "meteofrance", "--date", "2026-03-15"
        )

        mock_meteofrance.assert_called_once()
        mock_slf.assert_not_called()
        mock_albina.assert_not_called()

    @patch(PATCH_METEOFRANCE)
    @patch(PATCH_ALBINA)
    @patch(PATCH_SLF)
    def test_source_meteofrance_case_insensitive(
        self,
        mock_slf: MagicMock,
        mock_albina: MagicMock,
        mock_meteofrance: MagicMock,
    ) -> None:
        """--source METEOFRANCE / MeteoFrance / meteofrance all resolve."""
        mock_meteofrance.return_value = _make_successful_run()

        for value in ("METEOFRANCE", "MeteoFrance", "meteofrance"):
            mock_meteofrance.reset_mock()
            call_command("fetch_bulletins", "--source", value, "--date", "2026-03-15")
            mock_meteofrance.assert_called_once()

        mock_slf.assert_not_called()
        mock_albina.assert_not_called()

    @patch(PATCH_METEOFRANCE)
    def test_triggered_by_includes_source_name_meteofrance(
        self, mock_meteofrance: MagicMock
    ) -> None:
        """triggered_by label identifies the meteofrance provider."""
        mock_meteofrance.return_value = _make_successful_run()

        call_command(
            "fetch_bulletins", "--source", "meteofrance", "--date", "2026-03-15"
        )

        _, kwargs = mock_meteofrance.call_args
        assert "fetch_bulletins" in kwargs["triggered_by"]
        assert "METEOFRANCE" in kwargs["triggered_by"]

    def test_source_unknown_raises_command_error(self) -> None:
        """An unknown --source value raises CommandError (not argparse error)."""
        with pytest.raises(CommandError, match="Unknown --source value"):
            call_command("fetch_bulletins", "--source", "nope", "--date", "2026-03-15")


@pytest.mark.django_db
class TestFetchBulletinsCommitForce:
    """Tests for --commit and --force flag forwarding."""

    @patch(PATCH_SLF)
    def test_default_is_dry_run(
        self, mock_run: MagicMock, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Bare invocation is read-only."""
        mock_run.return_value = _make_successful_run()

        call_command("fetch_bulletins", "--source", "slf", "--date", "2026-03-15")

        _, kwargs = mock_run.call_args
        assert kwargs["dry_run"] is True
        out = capsys.readouterr().out
        assert "Read-only run complete" in out

    @patch(PATCH_METEOFRANCE)
    def test_a_dry_run_reports_what_it_would_create(
        self, mock_run: MagicMock, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A pipeline's dry-run counts are printed and tallied (SNOW-1538)."""
        run = _make_successful_run(records_created=0)
        run.dry_run_counts = {"created": 2, "skipped": 5, "failed": 0}
        mock_run.return_value = run
        command = FetchBulletinsCommand()
        call_command(command, "--source", "meteofrance", "--date", "2026-03-15")

        out = capsys.readouterr().out
        assert "Would create 2; 5 already stored." in out
        assert command.counts["would_create"] == 2
        assert command.counts["meteofrance_would_create"] == 2
        assert command.counts["skipped"] == 5
        assert command.counts["meteofrance_skipped"] == 5
        assert command.counts["created"] == 0

    @patch(PATCH_SLF)
    def test_a_dry_run_without_counts_reports_none(
        self, mock_run: MagicMock, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A pipeline that does not count its dry run prints no figures."""
        mock_run.return_value = _make_successful_run()
        command = FetchBulletinsCommand()
        call_command(command, "--source", "slf", "--date", "2026-03-15")

        assert "Would create" not in capsys.readouterr().out
        assert "would_create" not in command.counts

    @patch(PATCH_SLF)
    def test_commit_disables_dry_run(
        self, mock_run: MagicMock, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """--commit forwards dry_run=False."""
        mock_run.return_value = _make_successful_run(
            records_created=5, records_updated=2
        )

        call_command(
            "fetch_bulletins", "--source", "slf", "--date", "2026-03-15", "--commit"
        )

        _, kwargs = mock_run.call_args
        assert kwargs["dry_run"] is False
        out = capsys.readouterr().out
        assert "5 created" in out
        assert "Read-only" not in out

    @patch(PATCH_SLF)
    def test_force_flag_forwarded(self, mock_run: MagicMock) -> None:
        """--force forwards force=True to the pipeline."""
        mock_run.return_value = _make_successful_run()

        call_command(
            "fetch_bulletins",
            "--source",
            "slf",
            "--date",
            "2026-03-15",
            "--commit",
            "--force",
        )

        _, kwargs = mock_run.call_args
        assert kwargs["force"] is True

    @patch(PATCH_SLF)
    def test_delay_forwarded(
        self, mock_run: MagicMock, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """--delay forwards a positive float and surfaces in the banner."""
        mock_run.return_value = _make_successful_run()

        call_command(
            "fetch_bulletins",
            "--source",
            "slf",
            "--date",
            "2026-03-15",
            "--delay",
            "2.5",
        )

        _, kwargs = mock_run.call_args
        assert kwargs["delay"] == 2.5
        assert "DELAY=2.5s" in capsys.readouterr().out

    @patch(PATCH_SLF)
    def test_delay_defaults_to_zero(self, mock_run: MagicMock) -> None:
        """Bare invocation forwards delay=0.0."""
        mock_run.return_value = _make_successful_run()

        call_command("fetch_bulletins", "--source", "slf", "--date", "2026-03-15")

        _, kwargs = mock_run.call_args
        assert kwargs["delay"] == 0.0


@pytest.mark.django_db
class TestFetchBulletinsLocalMirror:
    """Tests for --local-mirror flag behaviour."""

    @patch(PATCH_SLF)
    def test_no_local_mirror_passes_none_base_url(self, mock_run: MagicMock) -> None:
        """Without --local-mirror, base_url=None so the live setting wins."""
        mock_run.return_value = _make_successful_run()

        call_command("fetch_bulletins", "--source", "slf", "--date", "2026-03-15")

        _, kwargs = mock_run.call_args
        assert kwargs["base_url"] is None

    @override_settings(
        SLF_API_LOCAL_MIRROR_URL=(
            "http://localhost:8000/dev/slf-mirror/api/bulletin-list/caaml"
        )
    )
    @patch(PATCH_SLF)
    def test_local_mirror_slf_forwards_setting_url(
        self, mock_run: MagicMock, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """--local-mirror --source slf forwards SLF_API_LOCAL_MIRROR_URL."""
        mock_run.return_value = _make_successful_run()

        call_command(
            "fetch_bulletins",
            "--source",
            "slf",
            "--date",
            "2026-03-15",
            "--local-mirror",
        )

        _, kwargs = mock_run.call_args
        assert kwargs["base_url"] == (
            "http://localhost:8000/dev/slf-mirror/api/bulletin-list/caaml"
        )
        assert "LOCAL-MIRROR" in capsys.readouterr().out

    @override_settings(SLF_API_LOCAL_MIRROR_URL="")
    @patch(PATCH_SLF)
    def test_local_mirror_slf_without_setting_raises(self, mock_run: MagicMock) -> None:
        """Empty SLF_API_LOCAL_MIRROR_URL with --local-mirror raises CommandError."""
        with pytest.raises(CommandError, match="SLF_API_LOCAL_MIRROR_URL"):
            call_command(
                "fetch_bulletins",
                "--source",
                "slf",
                "--date",
                "2026-03-15",
                "--local-mirror",
            )
        mock_run.assert_not_called()

    @override_settings(
        ALBINA_API_LOCAL_MIRROR_URL="http://localhost:8000/dev/albina-mirror"
    )
    @patch(PATCH_ALBINA)
    def test_local_mirror_albina_forwards_setting_url(
        self, mock_run: MagicMock
    ) -> None:
        """--local-mirror --source albina forwards ALBINA_API_LOCAL_MIRROR_URL."""
        mock_run.return_value = _make_successful_run()

        call_command(
            "fetch_bulletins",
            "--source",
            "albina",
            "--date",
            "2026-03-15",
            "--local-mirror",
        )

        _, kwargs = mock_run.call_args
        assert kwargs["base_url"] == "http://localhost:8000/dev/albina-mirror"

    @override_settings(METEOFRANCE_API_LOCAL_MIRROR_URL="")
    @patch(PATCH_METEOFRANCE)
    def test_local_mirror_meteofrance_without_setting_raises(
        self, mock_run: MagicMock
    ) -> None:
        """An explicit empty METEOFRANCE_API_LOCAL_MIRROR_URL still raises.

        development.py now defaults it to the committed sample (SNOW-1241),
        so this override is what reproduces an unconfigured environment.
        """
        with pytest.raises(
            CommandError, match="METEOFRANCE_API_LOCAL_MIRROR_URL to be configured"
        ):
            call_command(
                "fetch_bulletins",
                "--source",
                "meteofrance",
                "--date",
                "2026-03-15",
                "--local-mirror",
            )
        mock_run.assert_not_called()

    @override_settings(ALBINA_API_LOCAL_MIRROR_URL=None)
    @patch(PATCH_ALBINA)
    def test_local_mirror_albina_without_setting_raises(
        self, mock_run: MagicMock
    ) -> None:
        """None ALBINA_API_LOCAL_MIRROR_URL with --local-mirror raises CommandError."""
        with pytest.raises(CommandError, match="ALBINA_API_LOCAL_MIRROR_URL"):
            call_command(
                "fetch_bulletins",
                "--source",
                "albina",
                "--date",
                "2026-03-15",
                "--local-mirror",
            )
        mock_run.assert_not_called()


@pytest.mark.django_db
class TestFetchBulletinsErrorHandling:
    """Tests for fail-at-end semantics and non-zero exit conditions."""

    @patch(PATCH_SLF)
    def test_raises_on_failed_run_status(self, mock_run: MagicMock) -> None:
        """CommandError when the pipeline returns status=failed."""
        mock_run.return_value = _make_failed_run("connection refused")

        with pytest.raises(CommandError, match="connection refused"):
            call_command(
                "fetch_bulletins",
                "--source",
                "slf",
                "--date",
                "2026-03-15",
                "--commit",
            )

    @patch(PATCH_SLF)
    def test_raises_on_pipeline_exception(self, mock_run: MagicMock) -> None:
        """CommandError wraps an unexpected exception from the pipeline."""
        mock_run.side_effect = RuntimeError("unexpected error")

        with pytest.raises(CommandError, match="unexpected error"):
            call_command(
                "fetch_bulletins",
                "--source",
                "slf",
                "--date",
                "2026-03-15",
                "--commit",
            )

    @patch(PATCH_SLF)
    def test_raises_when_records_failed_nonzero(self, mock_run: MagicMock) -> None:
        """records_failed > 0 surfaces as a non-zero exit (CommandError)."""
        mock_run.return_value = _make_failed_records_run(records_failed=2)

        with pytest.raises(CommandError, match="render-model"):
            call_command(
                "fetch_bulletins",
                "--source",
                "slf",
                "--date",
                "2026-03-15",
                "--commit",
            )

    @patch(PATCH_SLF)
    def test_partial_run_flushes_the_stash_then_exits_non_zero(
        self, mock_run: MagicMock, tmp_path: Path
    ) -> None:
        """SNOW-1228: PARTIAL is not FAILED — the stash is written, then it raises."""
        mock_run.return_value = _make_failed_records_run(records_failed=1)

        with (
            patch(
                "apps.bulletins.management.commands.fetch_bulletins.Command._flush_stash"
            ) as flush,
            override_settings(SLF_ARCHIVE_PATH=tmp_path / "slf.ndjson"),
            pytest.raises(CommandError, match="1 failed record"),
        ):
            call_command(
                "fetch_bulletins",
                "--source",
                "slf",
                "--date",
                "2026-03-15",
                "--stash",
            )

        flush.assert_called_once()

    @patch(PATCH_SLF)
    def test_failed_records_message_names_the_grouping_outline(
        self, mock_run: MagicMock
    ) -> None:
        """SNOW-1228: a grouping-outline failure also counts, so the text says so."""
        mock_run.return_value = _make_failed_records_run(records_failed=1)

        with pytest.raises(CommandError, match="grouping-outline recompute"):
            call_command(
                "fetch_bulletins",
                "--source",
                "slf",
                "--date",
                "2026-03-15",
                "--commit",
            )

    @patch(PATCH_ALBINA)
    @patch(PATCH_SLF)
    def test_fail_at_end_one_source_raises_other_still_runs(
        self, mock_slf: MagicMock, mock_albina: MagicMock
    ) -> None:
        """SLF pipeline raises → ALBINA still runs → CommandError names both."""
        mock_slf.side_effect = RuntimeError("SLF network error")
        mock_albina.return_value = _make_successful_run()

        with pytest.raises(CommandError, match="(?i)slf"):
            call_command(
                "fetch_bulletins",
                "--source",
                "slf",
                "albina",
                "--date",
                "2026-03-15",
            )

        # ALBINA must still have been called despite SLF failing.
        mock_albina.assert_called_once()

    @patch(PATCH_ALBINA)
    @patch(PATCH_SLF)
    def test_fail_at_end_error_message_names_failed_source(
        self, mock_slf: MagicMock, mock_albina: MagicMock
    ) -> None:
        """The final CommandError message names the failed source."""
        mock_slf.side_effect = RuntimeError("SLF boom")
        mock_albina.return_value = _make_successful_run()

        with pytest.raises(CommandError) as exc_info:
            call_command(
                "fetch_bulletins",
                "--source",
                "slf",
                "albina",
                "--date",
                "2026-03-15",
            )

        assert "slf" in str(exc_info.value).lower()

    @patch(PATCH_ALBINA)
    @patch(PATCH_SLF)
    def test_fail_at_end_records_failed_on_one_source(
        self, mock_slf: MagicMock, mock_albina: MagicMock
    ) -> None:
        """records_failed > 0 on one source causes non-zero exit; other source ran."""
        mock_slf.return_value = _make_failed_records_run(records_failed=1)
        mock_albina.return_value = _make_successful_run()

        with pytest.raises(CommandError, match="(?i)slf"):
            call_command(
                "fetch_bulletins",
                "--source",
                "slf",
                "albina",
                "--date",
                "2026-03-15",
                "--commit",
            )

        # ALBINA ran regardless.
        mock_albina.assert_called_once()

    @patch(PATCH_ALBINA)
    @patch(PATCH_SLF)
    def test_stash_failure_is_per_source_error_other_source_still_runs(
        self,
        mock_slf: MagicMock,
        mock_albina: MagicMock,
        tmp_path: Path,
    ) -> None:
        """Stash writer raising does not abort remaining sources (fail-at-end)."""
        mock_slf.return_value = _make_successful_run()
        mock_albina.return_value = _make_successful_run()

        albina_archive = tmp_path / "albina.ndjson"

        with (
            patch(
                "apps.bulletins.management.commands.fetch_bulletins.Command._flush_stash",
                side_effect=[PermissionError("disk full"), None],
            ),
            override_settings(
                SLF_ARCHIVE_PATH=tmp_path / "slf.ndjson",
                ALBINA_ARCHIVE_PATH=albina_archive,
            ),
            pytest.raises(CommandError) as exc_info,
        ):
            call_command(
                "fetch_bulletins",
                "--source",
                "slf",
                "albina",
                "--date",
                "2026-03-15",
                "--stash",
            )

        # SLF stash failure is named in the final error.
        assert "slf" in str(exc_info.value).lower()
        # ALBINA pipeline was still invoked despite SLF stash failure.
        mock_albina.assert_called_once()


@pytest.mark.django_db
class TestFetchBulletinsStash:
    """Tests for --stash archive writing."""

    @patch(PATCH_SLF)
    def test_stash_off_by_default(self, mock_run: MagicMock) -> None:
        """Without --stash, on_fetched is None."""
        mock_run.return_value = _make_successful_run()

        call_command("fetch_bulletins", "--source", "slf", "--date", "2026-03-15")

        _, kwargs = mock_run.call_args
        assert kwargs["on_fetched"] is None

    @patch(PATCH_SLF)
    def test_stash_collects_and_writes_slf_archive(
        self,
        mock_run: MagicMock,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """--stash --source slf flushes collected records to SLF_ARCHIVE_PATH."""
        archive_path = tmp_path / "archive.ndjson"
        collected_records = [
            {
                "bulletinID": "b1",
                "publicationTime": "2025-03-15T08:00:00Z",
                "validTime": {
                    "startTime": "2025-03-15T17:00:00Z",
                    "endTime": "2025-03-16T17:00:00Z",
                },
            },
            {
                "bulletinID": "b2",
                "publicationTime": "2025-03-16T08:00:00Z",
                "validTime": {
                    "startTime": "2025-03-16T17:00:00Z",
                    "endTime": "2025-03-17T17:00:00Z",
                },
            },
        ]

        def fake_run_pipeline(**kwargs: object) -> PipelineRun:
            """Simulate the pipeline pumping records into on_fetched."""
            on_fetched = kwargs.get("on_fetched")
            if on_fetched is not None:
                for record in collected_records:
                    on_fetched(record)  # type: ignore[operator]
            return _make_successful_run()

        mock_run.side_effect = fake_run_pipeline

        with override_settings(SLF_ARCHIVE_PATH=archive_path):
            call_command(
                "fetch_bulletins", "--source", "slf", "--date", "2026-03-15", "--stash"
            )

        archived = list(read_slf_archive(archive_path))
        assert {r["bulletinID"] for r in archived} == {"b1", "b2"}

        out = capsys.readouterr().out
        assert "Stashed 2 fetched bulletin(s)" in out
        assert "STASH" in out

    @patch(PATCH_SLF)
    def test_stash_merges_with_existing_slf_archive(
        self, mock_run: MagicMock, tmp_path: Path
    ) -> None:
        """--stash overlays new records onto the existing archive (later wins)."""
        archive_path = tmp_path / "archive.ndjson"
        write_slf_archive(
            archive_path,
            [
                {
                    "bulletinID": "old",
                    "publicationTime": "2025-03-10T08:00:00Z",
                    "validTime": {
                        "startTime": "2025-03-10T17:00:00Z",
                        "endTime": "2025-03-11T17:00:00Z",
                    },
                    "lang": "en",
                }
            ],
        )

        new_record = {
            "bulletinID": "new",
            "publicationTime": "2025-03-15T08:00:00Z",
            "validTime": {
                "startTime": "2025-03-15T17:00:00Z",
                "endTime": "2025-03-16T17:00:00Z",
            },
            "lang": "en",
        }

        def fake_run_pipeline(**kwargs: object) -> PipelineRun:
            """Simulate the pipeline yielding one new record."""
            on_fetched = kwargs.get("on_fetched")
            if on_fetched is not None:
                on_fetched(new_record)  # type: ignore[operator]
            return _make_successful_run()

        mock_run.side_effect = fake_run_pipeline

        with override_settings(SLF_ARCHIVE_PATH=archive_path):
            call_command(
                "fetch_bulletins", "--source", "slf", "--date", "2026-03-15", "--stash"
            )

        archived = list(read_slf_archive(archive_path))
        assert [r["bulletinID"] for r in archived] == ["old", "new"]

    @patch(PATCH_ALBINA)
    @patch(PATCH_SLF)
    def test_stash_multi_source_writes_both_archives(
        self,
        mock_slf: MagicMock,
        mock_albina: MagicMock,
        tmp_path: Path,
    ) -> None:
        """--stash --source slf albina invokes both archive writers."""
        slf_archive = tmp_path / "slf.ndjson"
        albina_archive = tmp_path / "albina.ndjson"

        slf_record = {
            "bulletinID": "slf-1",
            "publicationTime": "2026-03-15T08:00:00Z",
            "validTime": {
                "startTime": "2026-03-15T17:00:00Z",
                "endTime": "2026-03-16T17:00:00Z",
            },
        }
        albina_record = {
            "bulletinID": "eu-1",
            "validTime": {
                "startTime": "2026-03-15T16:00:00Z",
                "endTime": "2026-03-16T16:00:00Z",
            },
        }

        def fake_slf(**kwargs: object) -> PipelineRun:
            """SLF pipeline yields one record."""
            on_fetched = kwargs.get("on_fetched")
            if on_fetched is not None:
                on_fetched(slf_record)  # type: ignore[operator]
            return _make_successful_run()

        def fake_albina(**kwargs: object) -> PipelineRun:
            """ALBINA pipeline yields one record."""
            on_fetched = kwargs.get("on_fetched")
            if on_fetched is not None:
                on_fetched(albina_record)  # type: ignore[operator]
            return _make_successful_run()

        mock_slf.side_effect = fake_slf
        mock_albina.side_effect = fake_albina

        with override_settings(
            SLF_ARCHIVE_PATH=slf_archive,
            ALBINA_ARCHIVE_PATH=albina_archive,
        ):
            call_command(
                "fetch_bulletins",
                "--source",
                "slf",
                "albina",
                "--date",
                "2026-03-15",
                "--stash",
            )

        import json

        slf_archived = list(read_slf_archive(slf_archive))
        assert {r["bulletinID"] for r in slf_archived} == {"slf-1"}

        albina_archived = [
            json.loads(line)
            for line in albina_archive.read_text().splitlines()
            if line.strip()
        ]
        assert {r["bulletinID"] for r in albina_archived} == {"eu-1"}


@pytest.mark.django_db
class TestFetchBulletinsStoresThenApplies:
    """SNOW-1250: one run writes ingest's SourceBulletin and the app's Bulletin."""

    @patch("apps.ingest.sources.slf.fetch_bulletin_page")
    def test_a_fetch_writes_both_and_a_second_writes_neither(
        self, fetch_page: MagicMock
    ) -> None:
        """The second run finds the same content and changes nothing."""
        MicroRegionFactory.create(region_id="CH-4115")
        stamp = "2025-03-15T08:00:00Z"
        fetch_page.return_value = [
            {
                "bulletinID": "b-1",
                "publicationTime": stamp,
                "validTime": {"startTime": stamp, "endTime": "2025-03-16T08:00:00Z"},
                "lang": "en",
                "regions": [{"regionID": "CH-4115", "name": "Piz Buin"}],
                "dangerRatings": [],
                "avalancheProblems": [],
                "customData": {"CH": {}},
            }
        ]
        args = ("--source", "slf", "--date", "2025-03-15", "--commit")

        call_command("fetch_bulletins", *args, stdout=StringIO())
        source = SourceBulletin.objects.get(bulletin_id="b-1")
        bulletin = Bulletin.objects.get(bulletin_id="b-1")
        assert bulletin.content_hash == source.content_hash
        assert bulletin.pdf_url == source.pdf_url != ""

        call_command("fetch_bulletins", *args, stdout=StringIO())
        assert SourceBulletin.objects.get().updated_at == source.updated_at
        assert Bulletin.objects.get().updated_at == bulletin.updated_at
        second = PipelineRun.objects.latest("started_at")
        assert (second.records_created, second.records_updated) == (0, 0)

    @patch("apps.ingest.sources.slf.fetch_bulletin_page")
    def test_a_conflicting_bulletin_id_exits_non_zero(
        self, fetch_page: MagicMock
    ) -> None:
        """SNOW-998: one id published with two region sets fails the command."""
        MicroRegionFactory.create(region_id="CH-4222")
        MicroRegionFactory.create(region_id="CH-4223")
        stamp = "2026-09-10T09:00:00Z"
        first = {
            "bulletinID": "shared",
            "publicationTime": stamp,
            "validTime": {"startTime": stamp, "endTime": "2026-09-10T15:00:00Z"},
            "lang": "en",
            "regions": [{"regionID": "CH-4222", "name": "Zermatt"}],
            "dangerRatings": [],
            "avalancheProblems": [],
            "customData": {"CH": {}},
        }
        second = dict(first, regions=[{"regionID": "CH-4223", "name": "Saas Fee"}])
        fetch_page.return_value = [first, second]

        with pytest.raises(CommandError, match="shared"):
            call_command(
                "fetch_bulletins",
                "--source",
                "slf",
                "--date",
                "2026-09-10",
                "--commit",
                stdout=StringIO(),
            )
        assert Bulletin.objects.get(bulletin_id="shared").region_links.count() == 1


# ---------------------------------------------------------------------------
# SNOW-998: the per-region export, end to end through --local-mirror
# ---------------------------------------------------------------------------

_SLICE = (
    Path(__file__).resolve().parents[3]
    / "sentinels"
    / "slf"
    / "per-region-slice.ndjson"
)
_MIRROR_URL = "http://testserver/dev/slf-mirror/api/bulletin-list/caaml"
_SLICE_ARGS = (
    "--source",
    "slf",
    "--local-mirror",
    "--date",
    "2026-09-10",
    "--commit",
)


class _MirrorResponse:
    """The slice of ``requests.Response`` that ``fetch_bulletin_page`` reads."""

    def __init__(self, body: bytes, status: int) -> None:
        """Hold the mirror view's body and status."""
        self._body = body
        self.status_code = status

    def raise_for_status(self) -> None:
        """Raise for a non-2xx status, as requests does."""
        assert self.status_code == 200, self.status_code

    def json(self) -> Any:
        """Decode the body."""
        return json.loads(self._body)


def _get_from_mirror(url: str, params: dict[str, int], timeout: int) -> Any:
    """Route ``requests.get`` into ``dev_views.slf_mirror``.

    The mirror is mounted only under DEBUG, so the view is called directly
    rather than through the URLconf — still the real view, reading the
    real ``SLF_ARCHIVE_PATH`` with the real paging contract.

    Args:
        url: The URL ``fetch_bulletin_page`` built; must be the mirror's.
        params: ``limit`` and ``offset``.
        timeout: Ignored.

    Returns:
        A response-like object carrying the mirror's page.

    """
    assert url == f"{_MIRROR_URL}/en/json", url
    response = slf_mirror(RequestFactory().get("/", params), "en")
    return _MirrorResponse(response.content, response.status_code)


def _slice_bulletins() -> list[dict[str, Any]]:
    """Return the slice's twelve raw bulletins."""
    return [json.loads(line) for line in _SLICE.read_text().splitlines()]


def _write_archive(path: Path, bulletins: list[dict[str, Any]]) -> Path:
    """Write *bulletins* as an NDJSON archive the mirror can serve."""
    path.write_text("".join(json.dumps(b) + "\n" for b in bulletins))
    return path


def _aggregate(bulletins: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge per-region bulletins that say the same thing into one each.

    The inverse of SLF's de-aggregation: entries whose ratings and problems
    are identical become one bulletin covering all their regions, as the
    2025/26 export would have published them. Everything per-region —
    weather, prose — is taken from the first entry, which the day rating
    never reads.

    Args:
        bulletins: Per-region raw bulletins.

    Returns:
        The aggregated raw bulletins.

    """
    groups: dict[str, dict[str, Any]] = {}
    for bulletin in bulletins:
        key = json.dumps(
            [bulletin["dangerRatings"], bulletin["avalancheProblems"]],
            sort_keys=True,
        )
        if key in groups:
            groups[key]["regions"] += bulletin["regions"]
        else:
            merged = json.loads(json.dumps(bulletin))
            merged["bulletinID"] = f"aggregated-{len(groups)}"
            groups[key] = merged
    return list(groups.values())


def _day_ratings() -> dict[str, tuple[Any, ...]]:
    """Return every RegionDayRating as region id → its rating fields."""
    return {
        row.region.region_id: (
            row.date,
            row.min_rating,
            row.min_subdivision,
            row.max_rating,
            row.max_subdivision,
            row.am_rating,
            row.pm_rating,
        )
        for row in RegionDayRating.objects.select_related("region")
    }


@pytest.fixture
def _slice_regions(db: Any) -> Iterator[None]:
    """Create the slice's micro-regions and route SLF's HTTP to the mirror."""
    for bulletin in _slice_bulletins():
        region = bulletin["regions"][0]
        MicroRegionFactory.create(region_id=region["regionID"], name=region["name"])
    with (
        override_settings(SLF_API_LOCAL_MIRROR_URL=_MIRROR_URL),
        patch("apps.ingest.sources.slf.requests.get", side_effect=_get_from_mirror),
    ):
        yield


@pytest.mark.django_db
@pytest.mark.usefixtures("_slice_regions")
class TestFetchBulletinsPerRegionSlice:
    """SNOW-998: SLF's one-bulletin-per-region export, through the real path."""

    @override_settings(SLF_ARCHIVE_PATH=_SLICE)
    def test_the_slice_ingests_one_row_per_region(self) -> None:
        """Twelve bulletins in, twelve of each row out, one region apiece."""
        call_command("fetch_bulletins", *_SLICE_ARGS, stdout=StringIO())

        run = PipelineRun.objects.get()
        assert run.status == PipelineRun.Status.SUCCESS
        assert (run.records_created, run.records_failed) == (12, 0)
        assert SourceBulletin.objects.count() == 12
        assert Bulletin.objects.count() == 12
        for bulletin in Bulletin.objects.prefetch_related("region_links"):
            assert len(bulletin.region_links.all()) == 1, bulletin.bulletin_id

    def test_day_ratings_match_the_aggregated_equivalent(self, tmp_path: Path) -> None:
        """One per-region issue rates every region-day as its aggregate does.

        The changeover-day guarantee: RegionDayRating is computed per region
        across the day's bulletins, so whether SLF sent twelve bulletins or
        the handful they merge into, each region gets the same row.
        """
        per_region = _slice_bulletins()
        aggregated = _aggregate(per_region)
        assert 1 < len(aggregated) < len(per_region)

        with override_settings(SLF_ARCHIVE_PATH=_SLICE):
            call_command("fetch_bulletins", *_SLICE_ARGS, stdout=StringIO())
        from_per_region = _day_ratings()

        RegionDayRating.objects.all().delete()
        Bulletin.objects.all().delete()
        SourceBulletin.objects.all().delete()
        archive = _write_archive(tmp_path / "aggregated.ndjson", aggregated)
        with override_settings(SLF_ARCHIVE_PATH=archive):
            call_command("fetch_bulletins", *_SLICE_ARGS, stdout=StringIO())
        from_aggregated = _day_ratings()

        assert len(from_per_region) == 12
        assert {rating[3] for rating in from_per_region.values()} == {
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.CONSIDERABLE,
        }
        assert from_aggregated == from_per_region

    def test_a_stale_region_fails_only_its_own_record(self, tmp_path: Path) -> None:
        """A one-region bulletin for a region we do not hold fails alone.

        In the per-region export a bulletin's only region being unknown
        leaves nothing to write, so NoResolvableRegionsError fails that
        record; the other eleven still ingest and the command exits
        non-zero, as SNOW-547 set out.
        """
        bulletins = _slice_bulletins()
        bulletins[0]["regions"] = [{"regionID": "CH-0000", "name": "Retired"}]
        archive = _write_archive(tmp_path / "stale.ndjson", bulletins)

        with (
            override_settings(SLF_ARCHIVE_PATH=archive),
            pytest.raises(CommandError, match="1 failed record"),
        ):
            call_command("fetch_bulletins", *_SLICE_ARGS, stdout=StringIO())

        run = PipelineRun.objects.get()
        assert (run.records_created, run.records_failed) == (11, 1)
        assert not Bulletin.objects.filter(
            bulletin_id=bulletins[0]["bulletinID"]
        ).exists()


@pytest.mark.django_db
class TestFetchBulletinsMeteofranceRefusal:
    """A refused Météo-France massif fails alone, not the run (SNOW-1380)."""

    def test_a_refused_massif_fails_one_record_and_the_rest_are_fetched(
        self, settings: Any
    ) -> None:
        """One refusal among three massifs: one failed record, a non-zero exit.

        Before SNOW-1380 the ConnectionError escaped the walk, the pipeline
        run was marked FAILED and the massifs after it were never asked for.
        """
        settings.METEOFRANCE_API_KEY = "test-key"
        settings.METEOFRANCE_API_BASE_URL = "https://mf.example"
        settings.METEOFRANCE_MASSIF_IDS = (1, 2, 3)
        refusal = requests.ConnectionError("[Errno 111] Connection refused")

        # Midday UTC is the same day in Paris. From 23:00 UTC Paris is a day
        # ahead, so `--today` (a UTC date) would also walk the BRA archive
        # for the UTC day and reach data.gouv.fr for real.
        with (
            freeze_time("2026-11-22 12:00:00+00:00", tick=True),
            patch(
                "apps.ingest.sources.meteofrance.fetch_meteofrance_bulletin",
                side_effect=[None, refusal, None],
            ) as fetch,
            pytest.raises(CommandError, match="1 failed record"),
        ):
            call_command(
                "fetch_bulletins",
                "--source",
                "meteofrance",
                "--today",
                "--commit",
                stdout=StringIO(),
            )

        assert [call.args[0] for call in fetch.call_args_list] == [1, 2, 3]
        run = PipelineRun.objects.get()
        assert run.status == PipelineRun.Status.PARTIAL
        assert run.records_failed == 1


_COMMAND_LOGGER = "apps.bulletins.management.commands.fetch_bulletins"


def _error_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """Return the captured records at ERROR or above, from any logger.

    Args:
        caplog: pytest's log capture fixture.

    Returns:
        Every captured record whose level is ERROR or higher.

    """
    return [r for r in caplog.records if r.levelno >= logging.ERROR]


@pytest.mark.django_db
class TestFetchBulletinsReportsEachFailureOnce:
    """A failed source is logged at ERROR once, where it starts (SNOW-1425)."""

    def test_timed_out_provider_logs_exactly_one_error(
        self, settings: Any, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A real ALBINA fetch that times out: one ERROR, then WARNINGs.

        The timeout escapes the walk, ``PipelineRun.mark_failed`` logs it at
        ERROR naming the provider, and the command passes it on at WARNING
        while still failing.
        """
        settings.ALBINA_REGIONS = ("AT-07",)
        timeout = requests.ReadTimeout("Read timed out. (read timeout=30)")

        with (
            patch("apps.ingest.sources.albina.requests.get", side_effect=timeout),
            caplog.at_level(logging.DEBUG),
            pytest.raises(ReportedCommandError, match="ALBINA"),
        ):
            call_command(
                "fetch_bulletins",
                "--source",
                "albina",
                "--date",
                "2026-03-15",
                "--commit",
                stdout=StringIO(),
            )

        errors = _error_records(caplog)
        assert len(errors) == 1, [r.getMessage() for r in errors]
        assert errors[0].name == "apps.bulletins.models"
        assert "[ALBINA]" in errors[0].getMessage()
        assert "Read timed out" in errors[0].getMessage()
        warnings = [
            r
            for r in caplog.records
            if r.name == _COMMAND_LOGGER and r.levelno == logging.WARNING
        ]
        assert len(warnings) == 1
        assert PipelineRun.objects.get().status == PipelineRun.Status.FAILED

    @patch(PATCH_SLF)
    def test_failed_run_status_is_passed_on_at_warning(
        self, mock_run: MagicMock, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A FAILED run adds no ERROR of the command's own, and still fails."""
        mock_run.return_value = _make_failed_run("connection refused")

        with (
            caplog.at_level(logging.DEBUG, logger=_COMMAND_LOGGER),
            pytest.raises(CommandError, match="connection refused"),
        ):
            call_command(
                "fetch_bulletins", "--source", "slf", "--date", "2026-03-15", "--commit"
            )

        own = [r for r in caplog.records if r.name == _COMMAND_LOGGER]
        assert not [r for r in own if r.levelno >= logging.ERROR]
        assert len([r for r in own if r.levelno == logging.WARNING]) == 1

    @patch(PATCH_SLF)
    def test_raising_pipeline_still_logs_an_error(
        self, mock_run: MagicMock, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Nothing else logged an exception the pipeline raised, so ERROR it."""
        mock_run.side_effect = RuntimeError("unexpected error")

        with (
            caplog.at_level(logging.DEBUG, logger=_COMMAND_LOGGER),
            pytest.raises(CommandError),
        ):
            call_command(
                "fetch_bulletins", "--source", "slf", "--date", "2026-03-15", "--commit"
            )

        errors = _error_records(caplog)
        assert len(errors) == 1
        assert errors[0].name == _COMMAND_LOGGER

    @patch(PATCH_SLF)
    def test_failed_records_still_log_an_error(
        self, mock_run: MagicMock, caplog: pytest.LogCaptureFixture
    ) -> None:
        """records_failed > 0 is not reported elsewhere, so it stays at ERROR."""
        mock_run.return_value = _make_failed_records_run(records_failed=2)

        with (
            caplog.at_level(logging.DEBUG, logger=_COMMAND_LOGGER),
            pytest.raises(CommandError),
        ):
            call_command(
                "fetch_bulletins", "--source", "slf", "--date", "2026-03-15", "--commit"
            )

        assert [r.name for r in _error_records(caplog)] == [_COMMAND_LOGGER]

    @patch(PATCH_ALBINA)
    @patch(PATCH_SLF)
    def test_aggregate_is_reported_and_names_every_source(
        self, mock_slf: MagicMock, mock_albina: MagicMock
    ) -> None:
        """The closing error is a ReportedCommandError naming both sources."""
        mock_slf.return_value = _make_failed_run("slf down")
        mock_albina.side_effect = RuntimeError("albina down")

        with pytest.raises(ReportedCommandError) as excinfo:
            call_command(
                "fetch_bulletins",
                "--source",
                "slf",
                "albina",
                "--date",
                "2026-03-15",
                "--commit",
            )

        message = str(excinfo.value)
        assert "SLF: " in message
        assert "slf down" in message
        assert "ALBINA: " in message
        assert "albina down" in message


_MF_ARCHIVE = (
    Path(__file__).resolve().parents[3] / "fixtures" / "meteofrance" / "archive"
)
_MF_PREFIX = "data/BULLETIN/BRA/2026/11/12/"
_MF_KEYS = {
    f"{_MF_PREFIX}xml/Vanoise_20261112160200.xml": "Vanoise_20261112160200.xml",
    f"{_MF_PREFIX}xml/Vanoise_20261112192300.xml": "Vanoise_20261112192300.xml",
}
_MF_PDFS = [
    f"{_MF_PREFIX}pdf/VANOISE_20261112150258.pdf",
    f"{_MF_PREFIX}pdf/VANOISE_20261112182721.pdf",
]


@pytest.mark.django_db
class TestFetchBulletinsMeteofranceArchive:
    """fetch_bulletins reads a past Météo-France day from the BRA archive (SNOW-1538).

    Only the archive's two source calls are stubbed; the pipeline, the
    walk, ingest's store and the apply all run.
    """

    @pytest.fixture(autouse=True)
    def _settings(self, settings: Any) -> None:
        """One massif, a key for the live walk, and an archive file host."""
        settings.METEOFRANCE_API_KEY = "test-key"
        settings.METEOFRANCE_API_BASE_URL = "https://mf.example"
        settings.METEOFRANCE_MASSIF_IDS = (10,)
        settings.METEOFRANCE_ARCHIVE_FILE_URL = "https://files.example/BRA"
        MicroRegionFactory.create(region_id="FR-10", name="Vanoise")

    @staticmethod
    def _file(key: str, session: Any) -> bytes:
        """Answer a file fetch from the fixtures."""
        return (_MF_ARCHIVE / _MF_KEYS[key]).read_bytes()

    def test_a_start_date_reaches_the_archive_and_stores(self) -> None:
        """Both 12 November issues are stored for the 13th, each with its PDF."""
        with (
            patch(
                "apps.ingest.sources.meteofrance.list_archive_day",
                side_effect=lambda day, session: (
                    [*_MF_KEYS, *_MF_PDFS] if day == date(2026, 11, 12) else []
                ),
            ),
            patch(
                "apps.ingest.sources.meteofrance.fetch_archive_file",
                side_effect=self._file,
            ),
            patch(
                "apps.ingest.sources.meteofrance.fetch_meteofrance_bulletin",
                return_value=None,
            ),
        ):
            call_command(
                "fetch_bulletins",
                "--source",
                "meteofrance",
                "--start-date",
                "2026-11-13",
                "--commit",
                stdout=StringIO(),
            )

        stored = dict(
            Bulletin.objects.filter(source=Bulletin.Source.METEOFRANCE).values_list(
                "bulletin_id", "pdf_url"
            )
        )
        assert stored == {
            "FR-10-2026-11-13-20261112150200": (
                "https://files.example/BRA/2026/11/12/pdf/VANOISE_20261112150258.pdf"
            ),
            "FR-10-2026-11-13-20261112182300": (
                "https://files.example/BRA/2026/11/12/pdf/VANOISE_20261112182721.pdf"
            ),
        }
        assert SourceBulletin.objects.count() == 2

    def test_a_failed_listing_day_exits_non_zero(self) -> None:
        """A listing the archive refuses is a failed record, and the run fails."""
        with (
            patch(
                "apps.ingest.sources.meteofrance.list_archive_day",
                side_effect=requests.HTTPError("503"),
            ),
            patch("apps.ingest.sources.meteofrance.fetch_archive_file") as fetch,
            pytest.raises(CommandError, match="failed record"),
        ):
            call_command(
                "fetch_bulletins",
                "--source",
                "meteofrance",
                "--date",
                "2026-11-13",
                "--commit",
                stdout=StringIO(),
            )
        fetch.assert_not_called()
        assert PipelineRun.objects.get().status == PipelineRun.Status.PARTIAL

    def test_an_empty_archive_day_exits_zero(self) -> None:
        """Nothing published yet is not a failure."""
        with patch("apps.ingest.sources.meteofrance.list_archive_day", return_value=[]):
            call_command(
                "fetch_bulletins",
                "--source",
                "meteofrance",
                "--date",
                "2026-11-13",
                "--commit",
                stdout=StringIO(),
            )
        run = PipelineRun.objects.get()
        assert run.status == PipelineRun.Status.SUCCESS
        assert run.records_failed == 0
        assert not Bulletin.objects.exists()


# ---------------------------------------------------------------------------
# ALBINA's EAWS feed through --local-mirror (SNOW-1458)
# ---------------------------------------------------------------------------

_ALBINA_MIRROR_URL = "http://testserver/dev/albina-mirror"
# A winter day on which all eleven services issue inside the run's window.
# Not every day does: the archive keeps a bulletin's last version, so a
# service that re-issued the next morning (Vorarlberg on 2026-02-11, say)
# has nothing issued on the day before.
_ALBINA_DAY = "2026-02-11"
_ALBINA_NEXT_DAY = "2026-02-12"
# The services that write their bulletins in ALBINA itself; every other
# provider in the archive is one of the eleven the EAWS feed added.
_EUREGIO_SERVICES = frozenset(
    {"LWD Tirol", "AINEVA Provinz Bozen / Provincia Bolzano", "AINEVA Trentino"}
)


def _albina_archive_days(*days: str) -> list[dict[str, Any]]:
    """Return the committed ALBINA archive's bulletins for ``days``."""
    from django.conf import settings

    kept: list[dict[str, Any]] = []
    with Path(settings.ALBINA_ARCHIVE_PATH).open(encoding="utf-8") as archive:
        for line in archive:
            if not line.strip():
                continue
            bulletin = json.loads(line)
            main_date = (bulletin.get("customData") or {}).get("ALBINA", {})
            if main_date.get("mainDate") in days:
                kept.append(bulletin)
    return kept


def _get_from_albina_mirror(url: str, timeout: int) -> _MirrorResponse:
    """Route ``requests.get`` into ``dev_views.albina_mirror``.

    The mirror is mounted only under DEBUG, so the view is called directly
    with the date and region parsed out of the EAWS-feed URL the source
    built.

    Args:
        url: ``{mirror}/{date}/{date}-{region}.json``.
        timeout: Ignored.

    Returns:
        A response-like object carrying the mirror's envelope.

    """
    assert url.startswith(f"{_ALBINA_MIRROR_URL}/"), url
    date_str, filename = url.removeprefix(f"{_ALBINA_MIRROR_URL}/").split("/")
    region = filename.removeprefix(f"{date_str}-").removesuffix(".json")
    response = albina_mirror(RequestFactory().get("/"), date_str, region)
    return _MirrorResponse(response.content, response.status_code)


@pytest.mark.django_db
class TestFetchBulletinsAlbinaEawsMirror:
    """SNOW-1458: one winter day of the EAWS feed, through the real path."""

    def test_every_region_the_eleven_services_name_is_rated(
        self, tmp_path: Path
    ) -> None:
        """A one-day run rates every region the non-EUREGIO services name.

        The archive's two files the walk reads (the day and the day after)
        are replayed through the mirror. Every micro-region in them is
        created so that no bulletin fails for want of one; then each region
        named by a bulletin from the eleven services the EAWS feed added,
        issued inside the run's window, has a rated RegionDayRating.
        """
        bulletins = _albina_archive_days(_ALBINA_DAY, _ALBINA_NEXT_DAY)
        archive = _write_archive(tmp_path / "albina.ndjson", bulletins)
        names: dict[str, str] = {}
        for bulletin in bulletins:
            for region in bulletin["regions"]:
                names[region["regionID"]] = region["name"]
        for region_id, name in names.items():
            MicroRegionFactory.create(region_id=region_id, name=name)

        in_window = [
            b for b in bulletins if b["publicationTime"].startswith(_ALBINA_DAY)
        ]
        services = {b["source"]["provider"]["name"] for b in in_window}
        eleven = services - _EUREGIO_SERVICES
        assert len(eleven) == 11, sorted(eleven)
        expected = {
            region["regionID"]
            for b in in_window
            if b["source"]["provider"]["name"] in eleven
            for region in b["regions"]
        }

        with (
            override_settings(
                ALBINA_ARCHIVE_PATH=archive,
                ALBINA_API_LOCAL_MIRROR_URL=_ALBINA_MIRROR_URL,
            ),
            patch(
                "apps.ingest.sources.albina.requests.get",
                side_effect=_get_from_albina_mirror,
            ),
        ):
            call_command(
                "fetch_bulletins",
                "--source",
                "albina",
                "--local-mirror",
                "--date",
                _ALBINA_DAY,
                "--commit",
                stdout=StringIO(),
            )

        run = PipelineRun.objects.get()
        assert run.status == PipelineRun.Status.SUCCESS
        assert run.records_failed == 0
        rated = set(
            RegionDayRating.objects.rated().values_list("region__region_id", flat=True)
        )
        assert expected - rated == set()


# ---------------------------------------------------------------------------
# SNOW-999: SLF's tendency bulletins, after the walk
# ---------------------------------------------------------------------------

_TENDENCY_SAMPLE = (
    Path(__file__).resolve().parents[3] / "sentinels" / "slf" / "tendency-sample.ndjson"
)
_TENDENCY_KEYS = (
    "slf_tendency_created",
    "slf_tendency_updated",
    "slf_tendency_unchanged",
    "slf_tendency_failed",
)


def _tendencies() -> list[dict[str, Any]]:
    """Return the tendency fixture's three bulletins."""
    return [json.loads(line) for line in _TENDENCY_SAMPLE.read_text().splitlines()]


def _tendency_counts(command: FetchBulletinsCommand) -> dict[str, int]:
    """Return the four tendency tallies, KeyError if any is missing."""
    return {key: command.counts[key] for key in _TENDENCY_KEYS}


@pytest.mark.django_db
class TestFetchBulletinsTendencies:
    """The tendency step in the SLF source (SNOW-999)."""

    @patch(PATCH_SLF)
    def test_a_default_run_counts_tendencies_and_writes_nothing(
        self, mock_run: MagicMock, tendency_fetch: MagicMock
    ) -> None:
        """Without --commit the tendencies are counted, zeros included."""
        mock_run.return_value = _make_successful_run()
        tendency_fetch.return_value = _tendencies()
        command = FetchBulletinsCommand()
        out = StringIO()

        call_command(command, "--source", "slf", stdout=out)

        tendency_fetch.assert_called_once()
        assert _tendency_counts(command) == {
            "slf_tendency_created": 3,
            "slf_tendency_updated": 0,
            "slf_tendency_unchanged": 0,
            "slf_tendency_failed": 0,
        }
        assert "Tendencies (would be): 3 created" in out.getvalue()
        assert not SourceTendency.objects.exists()

    @patch(PATCH_SLF)
    def test_a_commit_run_stores_them_and_nothing_else(
        self, mock_run: MagicMock, tendency_fetch: MagicMock
    ) -> None:
        """Three SourceTendency rows; no bulletin, day rating or region rating."""
        mock_run.return_value = _make_successful_run()
        tendency_fetch.return_value = _tendencies()

        call_command(
            "fetch_bulletins", "--source", "slf", "--commit", stdout=StringIO()
        )

        assert SourceTendency.objects.count() == 3
        assert not SourceBulletin.objects.exists()
        assert not SourceDayRating.objects.exists()
        assert not Bulletin.objects.exists()
        assert not RegionDayRating.objects.exists()
        counts = CommandRun.objects.latest("started_at").counts
        assert counts["slf_tendency_created"] == 3

        command = FetchBulletinsCommand()
        call_command(command, "--source", "slf", "--commit", stdout=StringIO())
        assert command.counts["slf_tendency_unchanged"] == 3
        assert command.counts["slf_tendency_created"] == 0

    @patch(PATCH_SLF)
    def test_an_empty_answer_tallies_zeros(self, mock_run: MagicMock) -> None:
        """Every tendency key is in the register, even with nothing fetched."""
        mock_run.return_value = _make_successful_run()
        command = FetchBulletinsCommand()

        call_command(command, "--source", "slf", stdout=StringIO())

        assert set(_tendency_counts(command).values()) == {0}

    @patch(PATCH_SLF)
    def test_it_runs_after_the_outcome_is_reported(
        self, mock_run: MagicMock, tendency_fetch: MagicMock
    ) -> None:
        """The walk's summary line comes first, then the tendencies'."""
        mock_run.return_value = _make_successful_run()
        out = StringIO()

        call_command("fetch_bulletins", "--source", "slf", "--commit", stdout=out)

        text = out.getvalue()
        assert text.index("Done. Run #") < text.index("Tendencies: 0 created")

    @patch(PATCH_SLF)
    def test_a_partial_walk_still_collects_them(
        self, mock_run: MagicMock, tendency_fetch: MagicMock
    ) -> None:
        """records_failed > 0 still raises, but only after the tendencies."""
        mock_run.return_value = _make_failed_records_run(records_failed=1)
        tendency_fetch.return_value = _tendencies()

        with pytest.raises(CommandError, match="1 failed record"):
            call_command(
                "fetch_bulletins", "--source", "slf", "--commit", stdout=StringIO()
            )

        tendency_fetch.assert_called_once()
        assert SourceTendency.objects.count() == 3

    @patch(PATCH_SLF)
    def test_a_failed_walk_skips_them(
        self, mock_run: MagicMock, tendency_fetch: MagicMock
    ) -> None:
        """A FAILED pipeline raises before the tendency step."""
        mock_run.return_value = _make_failed_run()

        with pytest.raises(CommandError, match="API timeout"):
            call_command("fetch_bulletins", "--source", "slf", stdout=StringIO())

        tendency_fetch.assert_not_called()

    @patch(PATCH_SLF)
    def test_a_past_date_makes_no_request(
        self, mock_run: MagicMock, tendency_fetch: MagicMock
    ) -> None:
        """A window ending before today does not ask; it tallies zeros."""
        mock_run.return_value = _make_successful_run()
        command = FetchBulletinsCommand()
        out = StringIO()

        call_command(command, "--source", "slf", "--date", "2026-03-15", stdout=out)

        tendency_fetch.assert_not_called()
        assert set(_tendency_counts(command).values()) == {0}
        assert "Tendencies not fetched: the window ends 2026-03-15" in out.getvalue()

    @override_settings(SLF_API_LOCAL_MIRROR_URL="http://localhost/dev/slf-mirror")
    @patch(PATCH_SLF)
    def test_local_mirror_makes_no_request(
        self, mock_run: MagicMock, tendency_fetch: MagicMock
    ) -> None:
        """A mirror run replays an archive; it never asks the live endpoint."""
        mock_run.return_value = _make_successful_run()
        command = FetchBulletinsCommand()

        call_command(command, "--source", "slf", "--local-mirror", stdout=StringIO())

        tendency_fetch.assert_not_called()
        assert set(_tendency_counts(command).values()) == {0}

    def test_an_override_base_url_skips_them(self) -> None:
        """Any base URL passed to the pipeline is a reason not to ask."""
        reason = FetchBulletinsCommand._tendency_skip_reason(
            date(2099, 1, 1), "https://example.org/caaml"
        )
        assert reason == "a base URL override is in use"
        assert FetchBulletinsCommand._tendency_skip_reason(date(2099, 1, 1), None) == ""

    @override_settings(SLF_API_LEGACY_URL="https://legacy.example/caaml")
    @patch(PATCH_SLF)
    def test_the_legacy_pin_makes_no_request(
        self, mock_run: MagicMock, tendency_fetch: MagicMock
    ) -> None:
        """The legacy export has no tendencies; nothing is asked."""
        mock_run.return_value = _make_successful_run()
        out = StringIO()

        call_command("fetch_bulletins", "--source", "slf", stdout=out)

        tendency_fetch.assert_not_called()
        assert "SLF_API_LEGACY_URL is set" in out.getvalue()

    @patch(PATCH_SLF)
    def test_an_http_failure_fails_the_run_and_leaves_the_walk_alone(
        self, mock_run: MagicMock, tendency_fetch: MagicMock
    ) -> None:
        """Non-zero exit, CommandRun FAILED, the PipelineRun as the walk left it."""
        walk = _make_successful_run()
        mock_run.return_value = walk
        tendency_fetch.side_effect = requests.HTTPError("503 Server Error")

        with pytest.raises(CommandError, match="SLF tendency fetch failed: 503"):
            call_command(
                "fetch_bulletins", "--source", "slf", "--commit", stdout=StringIO()
            )

        run = CommandRun.objects.latest("started_at")
        assert run.status == CommandRun.STATUS.FAILED
        assert run.exit_code != 0
        assert run.counts["slf_tendency_failed"] == 0
        assert run.counts["slf_created"] == 3
        walk.refresh_from_db()
        assert walk.status == PipelineRun.Status.SUCCESS
        assert walk.error_message == ""
        assert not SourceTendency.objects.exists()

    @patch(PATCH_SLF)
    def test_a_tendency_that_cannot_be_stored_fails_the_run(
        self, mock_run: MagicMock, tendency_fetch: MagicMock
    ) -> None:
        """The others are stored; the failure is tallied and exits non-zero."""
        mock_run.return_value = _make_successful_run()
        broken = {**_tendencies()[0], "bulletinID": "broken"}
        del broken["validTime"]
        tendency_fetch.return_value = [broken, *_tendencies()[1:]]

        with pytest.raises(CommandError, match="1 tendency bulletin"):
            call_command(
                "fetch_bulletins", "--source", "slf", "--commit", stdout=StringIO()
            )

        run = CommandRun.objects.latest("started_at")
        assert run.status == CommandRun.STATUS.FAILED
        assert run.counts["slf_tendency_failed"] == 1
        assert run.counts["slf_tendency_created"] == 2
        assert SourceTendency.objects.count() == 2

    @patch(PATCH_ALBINA)
    def test_albina_has_no_tendency_step(
        self, mock_run: MagicMock, tendency_fetch: MagicMock
    ) -> None:
        """Only SLF publishes tendencies: no request, no tally."""
        mock_run.return_value = _make_successful_run()
        command = FetchBulletinsCommand()

        call_command(command, "--source", "albina", stdout=StringIO())

        tendency_fetch.assert_not_called()
        assert "slf_tendency_created" not in command.counts
