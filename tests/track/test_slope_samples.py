"""
tests/track/test_slope_samples.py — the terrain walk of a kept line with gaps (SNOW-1732).

A gap adds no metre to the walk's distances, the walk runs stretch by
stretch so no segment is sampled across a gap, and the joined record
splits back into the stretches it was joined from.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.track.gapped import BREAKS, FIRST, LINE, SECOND, joined_record, record
from track import slope_samples
from track.slope_samples import (
    GAP_REASON,
    build_slope_samples,
    cumulative_distances,
    join_records,
    split_record,
)


def test_a_gap_adds_no_length() -> None:
    """The kept line is as long as its two stretches."""
    gapped = cumulative_distances(LINE, BREAKS)
    assert gapped[-1] == pytest.approx(
        cumulative_distances(FIRST)[-1] + cumulative_distances(SECOND)[-1]
    )
    assert gapped[BREAKS[0]] == gapped[BREAKS[0] - 1]
    assert cumulative_distances(LINE)[-1] > gapped[-1] + 7000


class TestJoinRecords:
    """One record for a line walked stretch by stretch."""

    def test_one_gap_segment_between_the_stretches(self) -> None:
        """N + 1 boundaries to N segments; the gap carries its reason."""
        first, second = record(FIRST), record(SECOND)
        joined = join_records([first, second])
        assert len(joined["points"]) == len(joined["segments"]) + 1
        assert joined["breaks"] == [len(first["points"])]
        gap = joined["segments"][joined["breaks"][0] - 1]
        assert gap == {"unknown": GAP_REASON}
        assert joined["heights"] == first["heights"] + second["heights"]
        assert joined["steepest"][joined["breaks"][0] - 1] is None
        assert len(joined["steepest"]) == len(joined["segments"])

    def test_the_summary_counts_no_metre_of_the_gap(self) -> None:
        """Sampled metres are the two stretches' lengths."""
        joined = joined_record()
        expected = cumulative_distances(FIRST)[-1] + cumulative_distances(SECOND)[-1]
        assert joined["summary"]["sampled_m"] == pytest.approx(expected, abs=0.2)

    def test_one_record_is_itself(self) -> None:
        """Nothing to join."""
        only = record(FIRST)
        assert join_records([only]) is only

    def test_a_list_missing_on_one_stretch_is_dropped(self) -> None:
        """Heights and steepest are kept only when every stretch has them."""
        second = record(SECOND)
        del second["heights"], second["steepest"]
        joined = join_records([record(FIRST), second])
        assert "heights" not in joined
        assert "steepest" not in joined


class TestSplitRecord:
    """The joined record, back as one record per stretch."""

    def test_round_trip(self) -> None:
        """Each part is the stretch's own walk."""
        parts = split_record(joined_record(), 2)
        for part, stretch in zip(parts, (FIRST, SECOND), strict=True):
            own = record(stretch)
            assert part is not None
            assert part["points"] == own["points"]
            assert part["segments"] == own["segments"]
            assert part["heights"] == own["heights"]
            assert part["steepest"] == own["steepest"]

    def test_a_record_of_another_line_is_no_record(self) -> None:
        """A walk with no gaps does not describe two stretches."""
        assert split_record(record(FIRST), 2) == [None, None]
        assert split_record(None, 2) == [None, None]

    def test_a_record_with_no_gap_is_its_own_part(self) -> None:
        """One stretch, one record."""
        only = record(FIRST)
        assert split_record(only, 1) == [only]


class TestBuildSlopeSamples:
    """The walk goes stretch by stretch."""

    def test_each_stretch_is_walked_alone(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Two walks, joined; no stride crosses the gap."""
        walked: list[list[Any]] = []

        def fake_walk(points: list[list[Any]], label: str, **_: Any) -> dict[str, Any]:
            """Record the stretch and answer its record."""
            walked.append(points)
            return record(points)

        monkeypatch.setattr(slope_samples, "_walk", fake_walk)
        joined = build_slope_samples(LINE, "test", grid=None, breaks=BREAKS)
        assert walked == [FIRST, SECOND]
        assert joined is not None
        assert joined["breaks"] == [len(record(FIRST)["points"])]

    def test_a_stretch_that_learns_nothing_stores_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An outage on either stretch leaves the row a candidate."""
        answers = iter([record(FIRST), None])
        monkeypatch.setattr(slope_samples, "_walk", lambda *_, **__: next(answers))
        assert build_slope_samples(LINE, "test", grid=None, breaks=BREAKS) is None

    def test_no_gap_is_one_walk(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A line with no break is walked whole, as before."""
        walked: list[int] = []

        def walk(points: list[Any], *_args: Any, **_kwargs: Any) -> dict[str, bool]:
            """Record the stretch walked and answer a stub record."""
            walked.append(len(points))
            return {"ok": True}

        monkeypatch.setattr(slope_samples, "_walk", walk)
        assert build_slope_samples(LINE, "test", grid=None) == {"ok": True}
        assert walked == [len(LINE)]
