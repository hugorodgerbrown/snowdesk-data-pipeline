"""
tests/bulletins/management/commands/test_reload_meteofrance_from_xml.py — The reload.

reload_meteofrance_from_xml (SNOW-1539): read-only by default, counting the
days it would enqueue and the French rows held in the window, from PDFs
and from XML; ``--commit`` enqueues one ``load_meteofrance_day_task`` per
day, newest first, and exits non-zero when a task run inline fails. Tests
run under ``ImmediateBackend``, so each task runs as it is enqueued; the
pipeline is stubbed, and the task itself is
tests/bulletins/services/test_meteofrance_xml_reload.py's subject.
"""

from __future__ import annotations

import datetime as dt
from io import StringIO
from typing import Any
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.bulletins.models import PipelineRun
from apps.core.command_tasks import clear_back_off
from apps.core.models import CommandRun
from tests.factories import PipelineRunFactory, SourceBulletinFactory

pytestmark = pytest.mark.django_db

_COMMAND = "apps.bulletins.management.commands.reload_meteofrance_from_xml"
_SERVICE = "apps.bulletins.services.meteofrance_xml_reload"
_DAYS = [dt.date(2026, 2, 10), dt.date(2026, 2, 9)]


@pytest.fixture(autouse=True)
def _short_unpaced_window() -> Any:
    """Walk two days with no pacing, and a closed breaker."""
    clear_back_off("meteofrance-archive")
    with (
        patch(f"{_COMMAND}.reload_days", return_value=_DAYS),
        patch(f"{_COMMAND}.RELOAD_PACE_S", 0.0),
        patch(f"{_SERVICE}.RELOAD_PACE_S", 0.0),
    ):
        yield


def _run(*args: str) -> str:
    """Call the command and return its stdout."""
    out = StringIO()
    call_command("reload_meteofrance_from_xml", *args, stdout=out, stderr=StringIO())
    return out.getvalue()


def _french(day: dt.date, *, pdf: bool) -> None:
    """Hold one French row on ``day``, PDF-scraped or from XML."""
    mf: dict[str, Any] = {"source_file": "BRA.X.pdf"} if pdf else {}
    SourceBulletinFactory.create(
        provider="METEOFRANCE", target_date=day, caaml={"customData": {"MF": mf}}
    )


def test_runs_with_no_arguments_and_enqueues_nothing() -> None:
    """The bare run counts the days and the held rows, and runs no pipeline."""
    _french(dt.date(2026, 2, 9), pdf=True)
    _french(dt.date(2026, 2, 9), pdf=True)
    _french(dt.date(2026, 2, 9), pdf=False)
    _french(dt.date(2026, 11, 1), pdf=False)  # outside the window

    with patch(f"{_SERVICE}.run_meteofrance_pipeline") as pipeline:
        out = _run()

    pipeline.assert_not_called()
    assert "READ-ONLY" in out
    assert "2 from PDFs, 1 from XML" in out
    assert "Would enqueue 2 day(s)" in out
    counts = CommandRun.objects.get(command="reload_meteofrance_from_xml").counts
    assert counts["enqueued"] == 2
    assert counts["pdf_rows"] == 2
    assert counts["xml_rows"] == 1
    assert counts["failed"] == 0


def test_commit_reloads_each_day_newest_first() -> None:
    """One pipeline run per day, each over that one day."""
    run = PipelineRunFactory.create(status=PipelineRun.Status.SUCCESS)
    with patch(f"{_SERVICE}.run_meteofrance_pipeline", return_value=run) as pipeline:
        out = _run("--commit")

    assert [c.args for c in pipeline.call_args_list] == [(d, d) for d in _DAYS]
    assert "Enqueued 2 day(s)" in out


def test_a_failed_day_fails_the_command() -> None:
    """A day whose run counted a failed record is a non-zero exit."""
    run = PipelineRunFactory.create(status=PipelineRun.Status.PARTIAL, records_failed=1)
    with (
        patch(f"{_SERVICE}.run_meteofrance_pipeline", return_value=run),
        pytest.raises(CommandError, match="2 day reload"),
    ):
        _run("--commit")


def test_is_offered_to_the_ops_server() -> None:
    """The command enqueues, so it finishes in minutes and is MCP-runnable."""
    from apps.bulletins.management.commands.reload_meteofrance_from_xml import (
        Command,
    )

    assert Command.mcp_runnable is True
