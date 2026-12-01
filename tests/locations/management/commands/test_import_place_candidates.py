"""
tests/locations/management/commands/test_import_place_candidates.py — SNOW-1609.

``import_place_candidates`` loads ``place_candidates.tsv`` into the review
queue, keyed by OSM id:

  - A dry run writes nothing; ``--commit`` writes.
  - A refresh updates rather than duplicates, and re-scores a pending
    candidate, so a resort added since moves it.
  - A dropped candidate stays dropped, including one dropped by staff
    while the import runs.
  - An approved candidate keeps its staff-renamed name while its place's
    point (through ``move_to``, clearing derived fields) and alternate
    names update.
  - A point in no region is skipped and counted.
  - The committed file is readable.
"""

from __future__ import annotations

import datetime
from io import StringIO
from pathlib import Path
from typing import Any

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from apps.core.models import CommandRun
from apps.locations.management.commands import import_place_candidates as command
from apps.locations.models import PlaceCandidate
from apps.locations.services import place_candidates as pc
from tests.factories import (
    LocationFactory,
    MicroRegionFactory,
    PlaceCandidateFactory,
    ResortFactory,
)

_SQUARE = {
    "type": "Polygon",
    "coordinates": [[[7.0, 46.0], [7.5, 46.0], [7.5, 46.5], [7.0, 46.5], [7.0, 46.0]]],
}

pytestmark = pytest.mark.django_db


@pytest.fixture
def region() -> Any:
    """Return a Swiss region whose polygon covers (46.0–46.5 N, 7.0–7.5 E)."""
    return MicroRegionFactory.create(region_id="CH-4115", boundary=_SQUARE)


def _row(**overrides: Any) -> pc.CandidateRow:
    """Return one candidate row inside the square."""
    values: dict[str, Any] = {
        "osm_id": "node/1",
        "name": "Bruson",
        "latitude": 46.2,
        "longitude": 7.2,
        "settlement": "VILLAGE",
        "alt_names": (),
        "nearest_lift_name": "Bruson gondola",
        "nearest_lift_m": 250,
        "qualified_by": "lift within 250 m",
        **overrides,
    }
    return pc.CandidateRow(**values)


def _run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    rows: list[pc.CandidateRow],
    *args: str,
) -> str:
    """Write ``rows`` as the file, run the command and return its stdout."""
    path = tmp_path / "place_candidates.tsv"
    with path.open("w", encoding="utf-8") as handle:
        pc.write_tsv(rows, handle)
    monkeypatch.setattr(command, "DEFAULT_PATH", path)
    out = StringIO()
    call_command("import_place_candidates", *args, stdout=out)
    return out.getvalue()


def _counts() -> dict[str, int]:
    """Return the latest run's tallies."""
    run = CommandRun.objects.filter(command="import_place_candidates").latest("id")
    counts: dict[str, int] = run.counts
    return counts


def test_a_dry_run_writes_nothing(
    region: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Without --commit the run is rolled back, its counts kept."""
    text = _run(monkeypatch, tmp_path, [_row()])
    assert "Dry-run" in text
    assert not PlaceCandidate.objects.exists()
    assert _counts()["created"] == 1


def test_commit_creates_a_scored_pending_candidate(
    region: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A new row becomes a pending candidate in its region, with its lift."""
    _run(monkeypatch, tmp_path, [_row(alt_names=("Brusong",))], "--commit")
    candidate = PlaceCandidate.objects.get()
    assert candidate.osm_id == "node/1"
    assert candidate.micro_region == region
    assert candidate.status == PlaceCandidate.STATUS.PENDING
    assert candidate.alt_names == ["Brusong"]
    assert (candidate.nearest_lift_name, candidate.nearest_lift_m) == (
        "Bruson gondola",
        250,
    )
    assert candidate.match_score == 0


def test_a_near_certain_match_is_left_out(
    region: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A village that is plainly a resort is matched, not pending."""
    resort = ResortFactory.create(
        name="Bruson", region=region, latitude=46.2, longitude=7.2
    )
    _run(monkeypatch, tmp_path, [_row()], "--commit")
    candidate = PlaceCandidate.objects.get()
    assert candidate.status == PlaceCandidate.STATUS.MATCHED
    assert candidate.matched_resort == resort
    assert candidate.match_score >= 90


def test_a_refresh_updates_rather_than_duplicates(
    region: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The second run refreshes the row the first created."""
    _run(monkeypatch, tmp_path, [_row()], "--commit")
    _run(monkeypatch, tmp_path, [_row(name="Bruson-Dessus")], "--commit")
    assert PlaceCandidate.objects.count() == 1
    assert PlaceCandidate.objects.get().name == "Bruson-Dessus"
    assert _counts()["updated"] == 1

    _run(monkeypatch, tmp_path, [_row(name="Bruson-Dessus")], "--commit")
    assert _counts()["unchanged"] == 1


def test_a_refresh_rescores_a_pending_candidate(
    region: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A resort added since the last run moves a pending candidate."""
    _run(monkeypatch, tmp_path, [_row()], "--commit")
    ResortFactory.create(name="Bruson", region=region, latitude=46.2, longitude=7.2)
    _run(monkeypatch, tmp_path, [_row()], "--commit")
    assert PlaceCandidate.objects.get().status == PlaceCandidate.STATUS.MATCHED


def test_a_candidate_the_file_no_longer_lists_is_rescored(
    region: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The pending rows outside the file are streamed and scored again."""
    gone = PlaceCandidateFactory.create(
        osm_id="node/9", name="Bruson", micro_region=region
    )
    ResortFactory.create(name="Bruson", region=region, latitude=46.2, longitude=7.2)
    _run(monkeypatch, tmp_path, [], "--commit")
    gone.refresh_from_db()
    assert gone.status == PlaceCandidate.STATUS.MATCHED
    assert _counts()["rescored"] == 1


def test_a_dropped_candidate_stays_dropped(
    region: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Staff said no; a refresh does not bring it back."""
    dropped = PlaceCandidateFactory.create(
        osm_id="node/1",
        name="Bruson",
        micro_region=region,
        status=PlaceCandidate.STATUS.DROPPED,
    )
    _run(monkeypatch, tmp_path, [_row(name="Bruson-Dessus")], "--commit")
    dropped.refresh_from_db()
    assert dropped.status == PlaceCandidate.STATUS.DROPPED
    assert dropped.name == "Bruson"
    assert _counts()["kept_dropped"] == 1


def _drop_while_scoring(
    monkeypatch: pytest.MonkeyPatch, candidate: PlaceCandidate
) -> None:
    """Make staff drop ``candidate`` after the import has read it, as it scores it."""
    real = pc.match_score

    def score_and_drop(*args: Any, **kwargs: Any) -> pc.Match:
        PlaceCandidate.objects.filter(pk=candidate.pk).update(
            status=PlaceCandidate.STATUS.DROPPED
        )
        return real(*args, **kwargs)

    monkeypatch.setattr(pc, "match_score", score_and_drop)


def test_a_drop_during_the_import_is_kept(
    region: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A candidate dropped after the import read it is not written back to pending."""
    candidate = PlaceCandidateFactory.create(
        osm_id="node/1",
        name="Bruson",
        micro_region=region,
        status=PlaceCandidate.STATUS.MATCHED,
        match_score=95,
    )
    _drop_while_scoring(monkeypatch, candidate)
    _run(monkeypatch, tmp_path, [_row(name="Bruson-Dessus")], "--commit")
    candidate.refresh_from_db()
    assert candidate.status == PlaceCandidate.STATUS.DROPPED
    assert candidate.name == "Bruson"
    assert _counts()["updated"] == 0


def test_a_drop_during_the_rescore_is_kept(
    region: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The rescore of rows outside the file never overwrites a fresh drop."""
    candidate = PlaceCandidateFactory.create(
        osm_id="node/9",
        name="Bruson",
        micro_region=region,
        status=PlaceCandidate.STATUS.MATCHED,
        match_score=95,
    )
    _drop_while_scoring(monkeypatch, candidate)
    _run(monkeypatch, tmp_path, [], "--commit")
    candidate.refresh_from_db()
    assert candidate.status == PlaceCandidate.STATUS.DROPPED
    assert _counts()["rescored"] == 0


def test_an_approved_place_keeps_its_rename_and_takes_the_new_point(
    region: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The staff name stays; the point moves through move_to; alternates update."""
    place = LocationFactory.create(
        place=True,
        name="Bruson (Bagnes)",
        osm_id="node/1",
        latitude=46.2,
        longitude=7.2,
        elevation_m=1050.0,
        what3words="filled.count.soap",
        what3words_fetched_at=timezone.now() - datetime.timedelta(days=1),
    )
    PlaceCandidateFactory.create(
        osm_id="node/1",
        name="Bruson",
        micro_region=region,
        status=PlaceCandidate.STATUS.APPROVED,
        location=place,
    )
    _run(
        monkeypatch,
        tmp_path,
        [_row(latitude=46.21, longitude=7.21, alt_names=("Brusong",))],
        "--commit",
    )
    place.refresh_from_db()
    assert place.name == "Bruson (Bagnes)"
    assert (place.latitude, place.longitude) == (46.21, 7.21)
    assert place.alt_names == ["Brusong"]
    assert place.elevation_m is None
    assert place.what3words is None
    assert PlaceCandidate.objects.get().status == PlaceCandidate.STATUS.APPROVED
    assert _counts()["approved_updated"] == 1


def test_a_curated_place_keeps_its_point(
    region: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Once a resort pins the place, the resort owns where it is."""
    place = LocationFactory.create(
        place=True, osm_id="node/1", latitude=46.2, longitude=7.2
    )
    ResortFactory.create(location=place, region=region)
    PlaceCandidateFactory.create(
        osm_id="node/1",
        micro_region=region,
        status=PlaceCandidate.STATUS.APPROVED,
        location=place,
    )
    _run(
        monkeypatch,
        tmp_path,
        [_row(latitude=46.21, alt_names=("Brusong",))],
        "--commit",
    )
    place.refresh_from_db()
    assert place.latitude == 46.2
    assert place.alt_names == ["Brusong"]


def test_a_point_in_no_region_is_skipped_and_counted(
    region: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Outside every region there is no bulletin, so no candidate."""
    _run(
        monkeypatch,
        tmp_path,
        [_row(), _row(osm_id="node/2", latitude=47.9, longitude=9.9)],
        "--commit",
    )
    assert list(PlaceCandidate.objects.values_list("osm_id", flat=True)) == ["node/1"]
    assert _counts()["skipped_no_region"] == 1


def test_an_unreadable_file_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A file without the columns exits non-zero."""
    path = tmp_path / "bad.tsv"
    path.write_text("osm_id\n")
    monkeypatch.setattr(command, "DEFAULT_PATH", path)
    with pytest.raises(CommandError, match="missing column"):
        call_command("import_place_candidates", stdout=StringIO())


def test_a_repeated_osm_id_fails_cleanly(
    region: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The same OSM id twice exits non-zero and writes nothing."""
    with pytest.raises(CommandError, match="node/1 is already on line 2"):
        _run(monkeypatch, tmp_path, [_row(), _row(name="Twice")], "--commit")
    assert not PlaceCandidate.objects.exists()


def test_the_committed_file_is_readable() -> None:
    """The file in the repo parses, so the deployed import does not fail."""
    rows = pc.read_tsv(command.DEFAULT_PATH.read_text(encoding="utf-8"))
    assert len({row.osm_id for row in rows}) == len(rows)
