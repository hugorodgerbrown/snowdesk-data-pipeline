"""
tests/track/test_render.py — the render's fingerprint (SNOW-1316).

``render_fingerprint`` names everything ``build_track_render`` reads, and
``same_render`` compares two renders by it, so a writer can skip an UPDATE
that would write what is already there. The builder's output itself is
``tests/routes/test_track_render.py``'s subject.
"""

from __future__ import annotations

from decimal import Decimal

from track.render import (
    TRACK_RENDER_VERSION,
    build_track_render,
    render_fingerprint,
    same_render,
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
