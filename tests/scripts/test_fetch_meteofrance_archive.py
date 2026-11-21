"""
tests/scripts/test_fetch_meteofrance_archive.py — The Météo-France season fetcher.

scripts/fetch_meteofrance_archive.py (SNOW-1539) walks the BRA archive day
by day through ``apps.ingest.public.fetch_bulletins`` and writes the bare
CAAML it yields, deduplicated by ``bulletinID`` and sorted by
``validTime.startTime``. The walk is stubbed here: it is
tests/ingest/test_runs.py's subject.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import patch

import pytest

from apps.ingest.public import OUTCOME_FAILED, FetchOutcome, NormalisedBulletin

SCRIPT = (
    Path(__file__).resolve().parents[2] / "scripts" / "fetch_meteofrance_archive.py"
)


@pytest.fixture(scope="module")
def script() -> ModuleType:
    """Import the script as a module."""
    spec = importlib.util.spec_from_file_location("fetch_meteofrance_archive", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["fetch_meteofrance_archive"] = module
    spec.loader.exec_module(module)
    return module


def _bulletin(bulletin_id: str, start: str) -> NormalisedBulletin:
    """Return a walked bulletin with an id and a start time."""
    caaml = {"bulletinID": bulletin_id, "validTime": {"startTime": start}}
    return NormalisedBulletin(bulletin_id, "METEOFRANCE", caaml, lambda: "")


def _walk(items: dict[dt.date, list[Any]]) -> Any:
    """Return a stand-in for fetch_bulletins yielding ``items`` per day."""

    def fake(provider: str, start: dt.date, end: dt.date, **kwargs: Any) -> Iterator:
        """Yield the day's items."""
        assert provider == "METEOFRANCE"
        assert start == end
        yield from items.get(start, [])

    return fake


def test_writes_unique_bulletins_sorted_by_start(
    script: ModuleType, tmp_path: Path
) -> None:
    """A bulletin met on two days is written once; lines sort by start time."""
    day1, day2 = dt.date(2026, 2, 9), dt.date(2026, 2, 10)
    later = _bulletin("FR-01-b", "2026-02-09T14:00:00Z")
    earlier = _bulletin("FR-01-a", "2026-02-08T14:00:00Z")
    walk = _walk({day1: [later, earlier], day2: [later]})
    output = tmp_path / "out.ndjson"

    with (
        patch.object(script, "_bootstrap_django"),
        patch("apps.ingest.public.fetch_bulletins", walk),
    ):
        code = script.main(
            [
                "--start-date",
                "2026-02-09",
                "--end-date",
                "2026-02-10",
                "--output",
                str(output),
            ]
        )

    assert code == 0
    lines = [json.loads(line) for line in output.read_text().splitlines()]
    assert [line["bulletinID"] for line in lines] == ["FR-01-a", "FR-01-b"]


def test_a_failure_writes_nothing(script: ModuleType, tmp_path: Path) -> None:
    """A failed listing or file leaves the output as it was and exits 1."""
    day = dt.date(2026, 2, 9)
    walk = _walk({day: [_bulletin("x", "s"), FetchOutcome(OUTCOME_FAILED)]})
    output = tmp_path / "out.ndjson"

    with (
        patch.object(script, "_bootstrap_django"),
        patch("apps.ingest.public.fetch_bulletins", walk),
    ):
        code = script.main(
            [
                "--start-date",
                "2026-02-09",
                "--end-date",
                "2026-02-09",
                "--output",
                str(output),
            ]
        )

    assert code == 1
    assert not output.exists()


def test_rejects_a_reversed_window(script: ModuleType) -> None:
    """A start after the end is an argument error."""
    assert script.main(["--start-date", "2026-02-10", "--end-date", "2026-02-09"]) == 1


def test_a_day_that_fails_once_is_walked_again(
    script: ModuleType, tmp_path: Path
) -> None:
    """A read timeout on the first walk of a day is retried, not fatal."""
    attempts: list[dt.date] = []

    def flaky(provider: str, start: dt.date, end: dt.date, **kwargs: Any) -> Iterator:
        """Fail the day's first walk, then yield its bulletin."""
        attempts.append(start)
        if len(attempts) == 1:
            yield FetchOutcome(OUTCOME_FAILED)
            return
        yield _bulletin("FR-01-a", "2026-02-08T14:00:00Z")

    output = tmp_path / "out.ndjson"
    with (
        patch.object(script, "_bootstrap_django"),
        patch("apps.ingest.public.fetch_bulletins", flaky),
    ):
        code = script.main(
            [
                "--start-date",
                "2026-02-09",
                "--end-date",
                "2026-02-09",
                "--output",
                str(output),
            ]
        )

    assert code == 0
    assert len(attempts) == 2
    assert json.loads(output.read_text())["bulletinID"] == "FR-01-a"


def test_allow_failures_writes_what_was_read(
    script: ModuleType, tmp_path: Path
) -> None:
    """With --allow-failures a lasting failure is left out, not fatal."""
    day = dt.date(2026, 2, 9)
    walk = _walk({day: [_bulletin("x", "s"), FetchOutcome(OUTCOME_FAILED)]})
    output = tmp_path / "out.ndjson"

    with (
        patch.object(script, "_bootstrap_django"),
        patch("apps.ingest.public.fetch_bulletins", walk),
    ):
        code = script.main(
            [
                "--start-date",
                "2026-02-09",
                "--end-date",
                "2026-02-09",
                "--output",
                str(output),
                "--allow-failures",
            ]
        )

    assert code == 0
    assert json.loads(output.read_text())["bulletinID"] == "x"
