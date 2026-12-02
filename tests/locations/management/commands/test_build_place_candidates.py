"""
tests/locations/management/commands/test_build_place_candidates.py — SNOW-1609.

``build_place_candidates`` offline, on the fixture Overpass answer and
GeoNames dump in ``tests/locations/fixtures/place_candidates/``:

  - A dry run writes nothing; ``--commit`` writes the TSV.
  - The extent: a settlement outside every ``MicroRegion`` is dropped.
  - ``--country`` narrows the Overpass query to that country's sub-region
    boxes, and the GeoNames download to its dump.
  - A failed Overpass or GeoNames request fails the run.
"""

from __future__ import annotations

from io import StringIO
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
import requests
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.locations.management.commands import build_place_candidates as command
from apps.locations.services import place_candidates as pc
from apps.regions.models import SubRegion
from tests.factories import MicroRegionFactory, non_swiss_micro_region

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "place_candidates"
OSM_FILE = FIXTURES / "overpass.json"
GEONAMES_FILE = FIXTURES / "geonames_CH.txt"

# Covers the fixture's settlements up to 46.35 N, so Skiwinkel (46.4 N) is out.
_SQUARE = {
    "type": "Polygon",
    "coordinates": [
        [[7.0, 46.0], [7.5, 46.0], [7.5, 46.35], [7.0, 46.35], [7.0, 46.0]]
    ],
}

pytestmark = pytest.mark.django_db


@pytest.fixture
def swiss_region() -> Any:
    """Return a Swiss micro-region over the fixture, its sub-region boxed."""
    region = MicroRegionFactory.create(region_id="CH-4115", boundary=_SQUARE)
    SubRegion.objects.filter(pk=region.subregion_id).update(
        bbox=[7.0, 46.0, 7.5, 46.35]
    )
    return region


def _run(*args: str) -> str:
    """Run the command offline and return its stdout."""
    out = StringIO()
    call_command(
        "build_place_candidates",
        "--osm-file",
        str(OSM_FILE),
        "--geonames-file",
        str(GEONAMES_FILE),
        *args,
        stdout=out,
    )
    return out.getvalue()


def test_a_dry_run_writes_nothing(swiss_region: Any, tmp_path: Path) -> None:
    """Without --commit the file is not touched."""
    output = tmp_path / "out.tsv"
    text = _run("--country", "CH", "--output", str(output))
    assert "Dry-run" in text
    assert not output.exists()


def test_commit_writes_the_candidates(swiss_region: Any, tmp_path: Path) -> None:
    """The rows in the extent that meet the rule are written, by OSM id."""
    output = tmp_path / "out.tsv"
    _run("--country", "CH", "--output", str(output), "--commit")
    rows = pc.read_tsv(output.read_text())
    assert [row.osm_id for row in rows] == [
        "node/1",
        "node/3",
        "node/5",
        "node/7",
        "node/8",
    ]


def test_a_settlement_outside_every_region_is_dropped(
    swiss_region: Any, tmp_path: Path
) -> None:
    """Skiwinkel qualifies by its ski area but lies in no MicroRegion."""
    output = tmp_path / "out.tsv"
    _run("--output", str(output), "--commit")
    assert "node/4" not in {row.osm_id for row in pc.read_tsv(output.read_text())}


def test_country_narrows_the_query_and_the_download(
    swiss_region: Any, tmp_path: Path
) -> None:
    """--country FR queries only FR's sub-region box and downloads FR.zip."""
    french = non_swiss_micro_region(country="FR", major_prefix="FR-1", boundary=_SQUARE)
    SubRegion.objects.filter(pk=french.subregion_id).update(bbox=[6.0, 45.0, 6.5, 45.5])
    queries: list[str] = []
    downloads: list[str] = []

    def fake_overpass(query: str) -> dict[str, Any]:
        """Record the query and answer nothing."""
        queries.append(query)
        return {"elements": []}

    def fake_download(country: str, directory: Path) -> Path:
        """Record the country and hand back the fixture."""
        downloads.append(country)
        return GEONAMES_FILE

    with (
        mock.patch.object(command, "fetch_overpass", fake_overpass),
        mock.patch.object(command, "download_geonames", fake_download),
    ):
        call_command(
            "build_place_candidates",
            "--country",
            "FR",
            "--delay",
            "0",
            "--output",
            str(tmp_path / "out.tsv"),
            stdout=StringIO(),
        )

    assert len(queries) == 1
    assert "[bbox:45.0,6.0,45.5,6.5]" in queries[0]
    assert downloads == ["FR"]


def test_no_region_in_the_country_fails(swiss_region: Any) -> None:
    """A country this instance holds no regions for is an error, not an empty file."""
    with pytest.raises(CommandError, match="No avalanche region"):
        _run("--country", "IT")


def _answer(status: int, payload: Any = None) -> mock.Mock:
    """Return a fake Overpass response with ``status`` and a JSON body."""
    response = mock.Mock(status_code=status)
    response.json.return_value = payload
    if status >= 400:
        response.raise_for_status.side_effect = requests.HTTPError(str(status))
    return response


def test_an_overpass_failure_fails_the_run() -> None:
    """A connection that keeps dropping is a CommandError after every attempt."""
    with (
        mock.patch.object(
            command.requests, "post", side_effect=requests.ConnectionError("reset")
        ) as post,
        mock.patch.object(command.time, "sleep") as sleep,
        pytest.raises(CommandError, match="after 5 attempts"),
    ):
        command.fetch_overpass("[out:json];")
    assert post.call_count == 5
    assert [call.args[0] for call in sleep.call_args_list] == [15, 30, 60, 120]


@pytest.mark.parametrize("status", [429, 502, 503, 504])
def test_a_busy_overpass_is_retried(status: int) -> None:
    """A busy answer waits and tries again; the next good answer is returned."""
    answers = [_answer(status), _answer(200, {"elements": [1]})]
    with (
        mock.patch.object(command.requests, "post", side_effect=answers) as post,
        mock.patch.object(command.time, "sleep") as sleep,
    ):
        assert command.fetch_overpass("q") == {"elements": [1]}
    assert post.call_count == 2
    sleep.assert_called_once_with(15)


def test_a_timeout_is_retried() -> None:
    """A read timeout counts as busy."""
    answers = [requests.Timeout("slow"), _answer(200, {"elements": []})]
    with (
        mock.patch.object(command.requests, "post", side_effect=answers),
        mock.patch.object(command.time, "sleep"),
    ):
        assert command.fetch_overpass("q") == {"elements": []}


def test_a_bad_query_fails_at_once() -> None:
    """A 400 is the query's fault, so it is not retried."""
    with (
        mock.patch.object(command.requests, "post", return_value=_answer(400)) as post,
        mock.patch.object(command.time, "sleep") as sleep,
        pytest.raises(CommandError, match="Overpass did not answer"),
    ):
        command.fetch_overpass("q")
    assert post.call_count == 1
    sleep.assert_not_called()


def test_fetch_overpass_returns_the_json() -> None:
    """A good answer is decoded."""
    response = _answer(200, {"elements": []})
    with mock.patch.object(command.requests, "post", return_value=response) as post:
        assert command.fetch_overpass("q") == {"elements": []}
    assert post.call_args.kwargs["data"] == {"data": "q"}


def test_download_geonames_writes_the_zip(tmp_path: Path) -> None:
    """The dump is streamed to <CC>.zip."""
    response = mock.MagicMock()
    response.__enter__.return_value = response
    response.iter_content.return_value = [b"PK", b"data"]
    with mock.patch.object(command.requests, "get", return_value=response) as get:
        path = command.download_geonames("CH", tmp_path)
    assert path == tmp_path / "CH.zip"
    assert path.read_bytes() == b"PKdata"
    assert get.call_args.args[0].endswith("/CH.zip")


def test_a_geonames_failure_fails_the_run(tmp_path: Path) -> None:
    """A failed download is a CommandError."""
    with (
        mock.patch.object(
            command.requests, "get", side_effect=requests.ConnectionError("down")
        ),
        pytest.raises(CommandError, match="GeoNames CH"),
    ):
        command.download_geonames("CH", tmp_path)
