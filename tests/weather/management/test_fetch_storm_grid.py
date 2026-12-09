"""
tests/weather/management/test_fetch_storm_grid.py — the storm grid's daily fetch (SNOW-1641).

The command contract: it runs with no arguments and enqueues nothing
without ``--commit``, enqueues one task per grid point with it, and exits
non-zero when a task run inline failed. The task itself is covered in
``tests/weather/services/test_grid_tasks.py``.
"""

from __future__ import annotations

from io import StringIO
from unittest import mock

import pytest
import requests
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core.models import CommandRun
from apps.weather.models import ForecastRecord
from tests.factories import GridPointFactory

GET = "apps.ingest.sources.open_meteo.requests.get"


def _counts() -> dict[str, int]:
    """Return the tallies of the last fetch_storm_grid run."""
    run = CommandRun.objects.filter(command="fetch_storm_grid").latest("started_at")
    counts: dict[str, int] = run.counts
    return counts


@pytest.mark.django_db
class TestFetchStormGrid:
    """Enqueue counts and the exit status."""

    def test_a_dry_run_counts_and_asks_nothing(self) -> None:
        """Without --commit every point is counted, none fetched."""
        GridPointFactory.create()
        GridPointFactory.create()
        out = StringIO()
        with mock.patch(GET) as get:
            call_command("fetch_storm_grid", stdout=out)
        get.assert_not_called()
        assert "2 grid point(s) would be enqueued" in out.getvalue()
        assert "[READ-ONLY]" in out.getvalue()
        assert _counts() == {"enqueued": 2, "already_queued": 0, "failed": 0}
        assert not ForecastRecord.objects.exists()

    def test_commit_enqueues_one_task_per_point(self) -> None:
        """Each point's task runs inline here and asks once."""
        GridPointFactory.create()
        GridPointFactory.create()
        GridPointFactory.create()
        response = mock.Mock()
        response.json.return_value = {"hourly": {"time": []}}
        response.raise_for_status.return_value = None
        with mock.patch(GET, return_value=response) as get:
            call_command("fetch_storm_grid", "--commit", stdout=StringIO())
        assert get.call_count == 3
        assert _counts() == {"enqueued": 3, "already_queued": 0, "failed": 0}

    def test_a_failed_point_exits_non_zero(self) -> None:
        """A task that raises fails the run."""
        GridPointFactory.create()
        refused = requests.HTTPError("400", response=mock.Mock(status_code=400))
        with (
            mock.patch(GET, side_effect=refused),
            pytest.raises(CommandError, match="1 grid point failure"),
        ):
            call_command("fetch_storm_grid", "--commit", stdout=StringIO())
        assert _counts()["failed"] == 1

    def test_no_points_is_a_clean_run(self) -> None:
        """An environment with no grid yet enqueues nothing and succeeds."""
        call_command("fetch_storm_grid", "--commit", stdout=StringIO())
        assert _counts() == {"enqueued": 0, "already_queued": 0, "failed": 0}
