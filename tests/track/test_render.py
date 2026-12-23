"""
tests/track/test_render.py — the render's fingerprint (SNOW-1316).

``render_fingerprint`` names everything ``build_track_render`` reads, and
``same_render`` compares two renders by it, so a writer can skip an UPDATE
that would write what is already there. The builder's output itself is
``tests/routes/test_track_render.py``'s subject.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from tests.track.gapped import BREAKS, FIRST, LINE, SECOND, joined_record, record
from track.render import (
    TRACK_RENDER_VERSION,
    build_track_render,
    render_fingerprint,
    same_render,
    stretch_renders,
)
from track.slope_samples import cumulative_distances

POINTS: list[list[float | None]] = [[7.0, 46.0, 2000.0], [7.01, 46.01, 2100.0]]


def test_the_same_inputs_fingerprint_the_same() -> None:
    """Deterministic, and a Decimal reads as its float."""
    one = render_fingerprint(POINTS, None, ascent_m=100.0, descent_m=0.0)
    two = render_fingerprint(
        [list(p) for p in POINTS], None, ascent_m=Decimal(100), descent_m=Decimal(0)
    )
    assert one == two
    assert len(one) == 64


def test_any_input_moves_the_fingerprint() -> None:
    """Points, samples and either figure each count."""
    base = render_fingerprint(POINTS, None, ascent_m=100.0, descent_m=None)
    assert base != render_fingerprint(POINTS[:1], None, ascent_m=100.0, descent_m=None)
    assert base != render_fingerprint(POINTS, {}, ascent_m=100.0, descent_m=None)
    assert base != render_fingerprint(POINTS, None, ascent_m=101.0, descent_m=None)
    assert base != render_fingerprint(POINTS, None, ascent_m=100.0, descent_m=0.0)


def test_a_render_carries_its_fingerprint() -> None:
    """The builder stamps what it was built from, and its version."""
    render = build_track_render(POINTS, None, ascent_m=None, descent_m=None)
    assert render["v"] == TRACK_RENDER_VERSION
    assert render["fp"] == render_fingerprint(
        POINTS, None, ascent_m=None, descent_m=None
    )


def test_same_render_compares_fingerprints() -> None:
    """Equal fp is the same; none stored, or none on the stored, is not."""
    built = build_track_render(POINTS, None, ascent_m=None, descent_m=None)
    assert same_render(dict(built), built)
    assert not same_render(None, built)
    assert not same_render({k: v for k, v in built.items() if k != "fp"}, built)
    assert not same_render({**built, "fp": "0" * 64}, built)


LIFT = [{"from_m": 0.0, "to_m": 1000.0, "kind": "gondola", "duration_s": 420}]


def test_lifts_add_their_ranges_and_move_the_fingerprint() -> None:
    """SNOW-994: a ride is wired and hashed."""
    render = build_track_render(POINTS, None, ascent_m=100.0, descent_m=0.0, lifts=LIFT)
    plain = build_track_render(POINTS, None, ascent_m=100.0, descent_m=0.0)

    assert render["lift_ranges"][0]["kind"] == "gondola"
    assert render["lift_ranges"][0]["duration_s"] == 420
    assert render["fp"] != plain["fp"]


def test_a_ride_between_two_vertices_is_drawn_over_its_own_ground() -> None:
    """Codex's case: the map line, the profile and the card read one stretch."""
    top = 46.0 + 0.01
    line: list[list[float | None]] = [[7.0, 46.0, 2000.0], [7.0, top, 2000.0]]
    ride = [{"from_m": 111.0, "to_m": 334.0, "kind": None, "duration_s": 60}]

    render = build_track_render(line, None, ascent_m=0.0, descent_m=0.0, lifts=ride)

    (wired,) = render["lift_ranges"]
    cumulative = cumulative_distances(render["geometry"])
    assert round(cumulative[wired["point_from"]]) == 111
    assert round(cumulative[wired["point_to"]]) == 334
    assert (wired["from"], wired["to"]) == (4, 12)


def test_no_lifts_render_as_before() -> None:
    """None and an empty list both omit the key and leave the hash alone."""
    plain = build_track_render(POINTS, None, ascent_m=100.0, descent_m=0.0)
    empty = build_track_render(POINTS, None, ascent_m=100.0, descent_m=0.0, lifts=[])

    assert "lift_ranges" not in plain
    assert empty == plain
    assert plain["fp"] == render_fingerprint(
        POINTS, None, ascent_m=100.0, descent_m=0.0, lifts=None
    )


class TestAKeptLineWithGaps:
    """SNOW-1732: a gapped line is rendered stretch by stretch."""

    def test_the_render_is_the_two_stretches_joined(self) -> None:
        """Geometry, legs and rows per stretch; ``breaks`` at the join."""
        render = build_track_render(
            LINE, joined_record(), ascent_m=None, descent_m=None, breaks=BREAKS
        )
        first = build_track_render(FIRST, record(FIRST), ascent_m=None, descent_m=None)
        second = build_track_render(
            SECOND, record(SECOND), ascent_m=None, descent_m=None
        )
        assert render["geometry"] == first["geometry"] + second["geometry"]
        assert render["breaks"] == [len(first["geometry"])]
        # No climb, no drop and no slope segment across the gap.
        assert render["ascent_m"] == first["ascent_m"] + second["ascent_m"]
        assert render["descent_m"] == first["descent_m"] + second["descent_m"]
        gap = len(first["slope"]["angles"])
        assert render["slope"]["gaps"] == [gap]
        assert render["slope"]["angles"][gap] is None
        assert len(render["slope"]["angles"]) == len(
            first["slope"]["angles"]
        ) + 1 + len(second["slope"]["angles"])
        # No leg runs across the gap.
        for leg in render["legs"]:
            assert not leg["point_from"] < render["breaks"][0] <= leg["point_to"]
            assert not leg["from"] <= gap <= leg["to"]
        # A row per segment, one of no length for the gap.
        assert len(render["rows"]) == len(render["slope"]["angles"])
        assert render["rows"][gap]["length_m"] == 0.0
        assert render["rows"][-1]["from_m"] + render["rows"][-1]["length_m"] == (
            pytest.approx(cumulative_distances(LINE, BREAKS)[-1], abs=1.0)
        )

    def test_an_unsampled_gapped_line_is_cut_as_its_record_will_be(self) -> None:
        """No slope: legs on each stretch's stride walk, a segment for the gap."""
        render = build_track_render(
            LINE, None, ascent_m=80.0, descent_m=0.0, breaks=BREAKS
        )
        assert "slope" not in render
        assert render["breaks"] == [len(FIRST)]
        assert render["ascent_m"] == 80.0
        first, second = render["legs"]
        assert second["from"] == first["to"] + 2
        assert (first["point_to"], second["point_from"]) == (4, 5)
        assert render["rows"] == []

    def test_breaks_move_the_fingerprint_and_none_leave_it(self) -> None:
        """A line with no gap hashes as it did before SNOW-1732."""
        plain = render_fingerprint(LINE, None, ascent_m=None, descent_m=None)
        assert plain == render_fingerprint(
            LINE, None, ascent_m=None, descent_m=None, breaks=[]
        )
        assert plain != render_fingerprint(
            LINE, None, ascent_m=None, descent_m=None, breaks=BREAKS
        )
        assert "breaks" not in build_track_render(
            LINE, None, ascent_m=None, descent_m=None, breaks=[]
        )

    def test_a_ride_stays_on_its_stretch(self) -> None:
        """A ride in the second stretch is drawn on it, re-indexed."""
        length = cumulative_distances(FIRST)[-1]
        rides = [{"from_m": length + 50.0, "to_m": length + 300.0, "kind": None}]
        render = build_track_render(
            LINE, None, ascent_m=None, descent_m=None, lifts=rides, breaks=BREAKS
        )
        (ride,) = render["lift_ranges"]
        assert ride["point_from"] >= render["breaks"][0]

    def test_stretch_renders_undo_the_join(self) -> None:
        """Each part is its stretch, legs moved back to its own start."""
        render = build_track_render(
            LINE, joined_record(), ascent_m=None, descent_m=None, breaks=BREAKS
        )
        first, second = stretch_renders(render)
        assert first["offset"] == {"segment": 0, "point": 0}
        assert second["offset"]["point"] == render["breaks"][0]
        assert second["offset"]["segment"] == render["slope"]["gaps"][0] + 1
        assert second["legs"][0]["from"] == 0
        assert second["legs"][0]["point_from"] == 0
        assert stretch_renders(first) == [first]

    def test_stretch_renders_of_an_unsampled_line(self) -> None:
        """No slope: the second stretch starts where its first leg does."""
        render = build_track_render(
            LINE, None, ascent_m=None, descent_m=None, breaks=BREAKS
        )
        _, second = stretch_renders(render)
        assert second["offset"]["segment"] == render["legs"][1]["from"]
