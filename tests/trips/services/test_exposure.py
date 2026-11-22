"""
tests/trips/services/test_exposure.py — Tests for apps.trips.services.exposure (SNOW-1512).

The classifier's three states over a line's steep ground and their
precedence (decided beats undecided, an empty aspect list matches every
aspect), the two no-data answers, unrated ground, and ``day_rules`` reading
the day's built bulletins only.
"""

from __future__ import annotations

import datetime
from typing import Any

import pytest

from apps.bulletins.services.render_model import RENDER_MODEL_VERSION
from apps.ingest.public import TerrainRule
from apps.trips.services import exposure
from tests.factories import BulletinFactory, MicroRegionFactory, RegionBulletinFactory

# Octant indices.
N, NE, E, SE, S, SW, W, NW = range(8)


def _record(
    segments: list[dict[str, Any]], heights: list[float | None] | None = None
) -> dict[str, Any]:
    """Return a terrain record of ``segments``, each about 111 m long, going north."""
    points = [[7.4, 46.0 + i * 0.001] for i in range(len(segments) + 1)]
    record: dict[str, Any] = {"points": points, "segments": segments}
    if heights is not None:
        record["heights"] = heights
    return record


def _steep(aspect_deg: float, angle_deg: float = 35.0) -> dict[str, Any]:
    """Return one steep segment facing ``aspect_deg``."""
    return {"angle_deg": angle_deg, "aspect_deg": aspect_deg}


def _rule(
    rating: int = 3,
    aspects: list[int] | None = None,
    lower: int | None = None,
    upper: int | None = None,
    *,
    decided: bool = True,
) -> TerrainRule:
    """Return one terrain rule."""
    return {
        "rating": rating,
        "aspects": aspects if aspects is not None else [],
        "lower": lower,
        "upper": upper,
        "decided": decided,
    }


def _render_model() -> dict[str, Any]:
    """Return a built render model with one wind slab, N and NE above 2,400 m."""
    return {
        "version": RENDER_MODEL_VERSION,
        "source": "slf",
        "danger": {"key": "considerable", "number": "3", "subdivision": None},
        "danger_patterns": [],
        "traits": [
            {
                "category": "dry",
                "time_period": "all_day",
                "title": "Dry avalanches",
                "geography": {"source": "problems"},
                "problems": [
                    {
                        "problem_type": "wind_slab",
                        "aspects": ["N", "NE"],
                        "elevation": {"lower": "2400", "upper": None},
                        "danger_rating_value": "considerable",
                    }
                ],
                "danger_level": 3,
            }
        ],
        "metadata": {"lang": "en", "unscheduled": False},
        "prose": {},
    }


def _measured(
    record: dict[str, Any], rules: list[TerrainRule]
) -> exposure.TrackExposure:
    """Measure ``record`` with ``rules`` for every segment, asserting a figure."""
    result = exposure.measure(record, [rules] * len(record["segments"]))
    assert isinstance(result, exposure.TrackExposure)
    return result


class TestClassify:
    """The per-segment classifier, the map's precedence."""

    def test_a_decided_rule_inside_its_aspects_and_heights_describes(self) -> None:
        """North at 2,600 m, a rule for N above 2,400 m: described at its rating."""
        rules = [_rule(3, [N], lower=2400)]
        assert exposure.classify(rules, 2600, N) == (exposure.DESCRIBED, 3)

    def test_outside_every_rule_is_undescribed(self) -> None:
        """South-facing ground under a north rule is steep ground not described."""
        rules = [_rule(3, [N])]
        assert exposure.classify(rules, 2600, S) == (exposure.UNDESCRIBED, None)

    def test_below_the_lower_bound_is_undescribed(self) -> None:
        """The lower bound is inclusive and a point under it is not admitted."""
        rules = [_rule(3, [N], lower=2400)]
        assert exposure.classify(rules, 2400, N)[0] == exposure.DESCRIBED
        assert exposure.classify(rules, 2399, N)[0] == exposure.UNDESCRIBED

    def test_at_the_upper_bound_is_undescribed(self) -> None:
        """The upper bound is exclusive, as the tiles test it."""
        rules = [_rule(2, upper=2000)]
        assert exposure.classify(rules, 1999, E)[0] == exposure.DESCRIBED
        assert exposure.classify(rules, 2000, E)[0] == exposure.UNDESCRIBED

    def test_only_an_undecided_rule_admitting_it_is_undecided(self) -> None:
        """A treeline or prose-only rule cannot place the ground."""
        rules = [_rule(3, [N], decided=False)]
        assert exposure.classify(rules, 2600, N) == (exposure.UNDECIDED, None)

    def test_decided_beats_undecided(self) -> None:
        """A decided rule admitting the ground wins over an undecided one."""
        rules = [_rule(4, [N], decided=False), _rule(2, [N])]
        assert exposure.classify(rules, 2600, N) == (exposure.DESCRIBED, 2)

    def test_the_highest_decided_rating_wins(self) -> None:
        """Two decided rules admit it: the higher rating is the one given."""
        rules = [_rule(2, []), _rule(3, [N])]
        assert exposure.classify(rules, 2600, N) == (exposure.DESCRIBED, 3)

    def test_an_empty_aspect_list_matches_every_aspect(self) -> None:
        """``aspects: []`` names every aspect."""
        rules = [_rule(3, [])]
        for octant in range(8):
            assert exposure.classify(rules, 2600, octant)[0] == exposure.DESCRIBED

    def test_an_unknown_height_cannot_be_placed_by_a_bounded_rule(self) -> None:
        """A height bound on ground of no known height is "cannot tell"."""
        rules = [_rule(3, [N], lower=2400)]
        assert exposure.classify(rules, None, N) == (exposure.UNDECIDED, None)

    def test_an_unknown_height_still_tests_an_unbounded_rule(self) -> None:
        """A rule with no height bounds needs only the aspect."""
        rules = [_rule(3, [N])]
        assert exposure.classify(rules, None, N) == (exposure.DESCRIBED, 3)
        assert exposure.classify(rules, None, S)[0] == exposure.UNDESCRIBED

    def test_no_rules_is_undescribed(self) -> None:
        """A bulletin with no rules (a low day) describes no ground."""
        assert exposure.classify([], 2600, N) == (exposure.UNDESCRIBED, None)


class TestMeasure:
    """Measuring a whole record."""

    def test_described_undecided_and_undescribed_metres(self) -> None:
        """Each steep segment lands in its state; gentle ground is not counted."""
        record = _record(
            [
                _steep(0),  # N, described
                _steep(90),  # E, undecided
                _steep(180),  # S, undescribed
                {"angle_deg": 12.0, "aspect_deg": 0.0},  # gentle
            ],
            heights=[2600.0] * 5,
        )
        rules = [_rule(3, [N]), _rule(2, [E], decided=False)]
        result = _measured(record, rules)
        assert round(result.steep_m) == 334
        assert round(result.described_m) == 111
        assert round(result.undecided_m) == 111
        assert round(result.undescribed_m) == 111
        assert result.peak_rating == 3
        assert result.described_share == pytest.approx(1 / 3)
        assert result.facing_m([N, NE]) == 111
        assert result.as_dict()["steep_by_aspect_m"] == {"N": 111, "E": 111, "S": 111}
        assert "111 m of 334 m steep ground (33%)" in result.sentence()
        assert "(peak 3)" in result.sentence()

    def test_heights_come_from_the_record(self) -> None:
        """A segment's height is the mean of its two ends' terrain heights."""
        record = _record([_steep(0), _steep(0)], heights=[2300.0, 2500.0, 2700.0])
        result = _measured(record, [_rule(3, [N], lower=2450)])
        # First segment at 2,400 m is under the bound, the second at 2,600 m.
        assert round(result.described_m) == 111
        assert round(result.undescribed_m) == 111

    def test_unknown_segments_are_counted_apart(self) -> None:
        """A segment the terrain model did not answer is unknown, not steep."""
        record = _record([_steep(0), {"unknown": "outside_coverage"}])
        result = _measured(record, [_rule(3, [])])
        assert round(result.steep_m) == 111
        assert round(result.unknown_m) == 111

    def test_a_region_no_bulletin_rated_is_unrated(self) -> None:
        """None for a segment's rules: unrated, never undescribed."""
        record = _record([_steep(0), _steep(0)])
        result = exposure.measure(record, [[_rule(3, [N])], None])
        assert isinstance(result, exposure.TrackExposure)
        assert round(result.described_m) == 111
        assert round(result.unrated_m) == 111
        assert round(result.undescribed_m) == 0
        assert "not yet rated" in result.sentence()

    def test_a_day_no_bulletin_rated_says_so(self) -> None:
        """Every steep metre unrated: the sentence says the terrain is not known."""
        record = _record([_steep(0)])
        result = exposure.measure(record, [None])
        assert isinstance(result, exposure.TrackExposure)
        assert "no bulletin rates this day yet" in result.sentence()

    def test_a_line_with_no_steep_ground(self) -> None:
        """Measured, and nothing of 30° or more: a figure, not a no-data answer."""
        record = _record([{"angle_deg": 20.0, "aspect_deg": 0.0}])
        result = _measured(record, [_rule(3, [])])
        assert result.steep_m == 0
        assert result.sentence() == "No ground of 30° or more on this line."

    def test_gentle_where_known_is_not_gentle_everywhere(self) -> None:
        """No steep ground measured but some unmeasured: the sentence says so."""
        record = _record(
            [{"angle_deg": 20.0, "aspect_deg": 0.0}, {"unknown": "outside_coverage"}]
        )
        result = _measured(record, [_rule(3, [])])
        assert result.steep_m == 0
        assert round(result.unknown_m) == 111
        assert result.sentence() == (
            "No ground of 30° or more where the terrain is known; "
            "111 m of the line has no terrain data."
        )

    def test_unmeasured_ground_is_named_beside_steep_ground(self) -> None:
        """Steep ground and unmeasured ground: both in the sentence."""
        record = _record([_steep(0), {"unknown": "outside_coverage"}])
        assert (
            "111 m with no terrain data" in _measured(record, [_rule(3, [])]).sentence()
        )
        unrated = exposure.measure(record, [None, None])
        assert isinstance(unrated, exposure.TrackExposure)
        assert "111 m has no terrain data" in unrated.sentence()

    def test_no_slope_samples_is_none_with_a_reason(self) -> None:
        """A line never sampled has no exposure, and says why."""
        result = exposure.measure(None, [])
        assert isinstance(result, exposure.NoExposure)
        assert result.reason == exposure.NOT_SAMPLED
        assert "not been measured" in result.message

    def test_no_answered_ground_is_no_terrain_data(self) -> None:
        """Outside the terrain model (outside Switzerland): no exposure, said so."""
        record = _record([{"unknown": "outside_coverage"}] * 3)
        result = exposure.measure(record, [[_rule(3, [])]] * 3)
        assert isinstance(result, exposure.NoExposure)
        assert result.reason == exposure.NO_TERRAIN_DATA
        assert "does not reach this ground" in result.message
        assert "Switzerland" not in result.message
        assert str(result) == "no exposure (no_terrain_data)"

    def test_level_ground_with_no_aspect_is_undescribed(self) -> None:
        """A steep segment with no aspect cannot be tested on one."""
        record = _record([{"angle_deg": 31.0, "aspect_deg": None}])
        result = _measured(record, [_rule(3, [])])
        assert round(result.undescribed_m) == 111

    def test_segment_midpoints(self) -> None:
        """One (lat, lon) per segment, halfway between its ends."""
        record = _record([_steep(0), _steep(0)])
        mids = exposure.segment_midpoints(record)
        assert mids[0] == pytest.approx((46.0005, 7.4))
        assert len(mids) == 2
        assert exposure.segment_midpoints(None) == []

    def test_str_is_the_headline(self) -> None:
        """``__str__`` names the described and steep metres."""
        record = _record([_steep(0)])
        assert str(_measured(record, [_rule(3, [N])])) == "111/111 m described"


def test_reordering_by_avoided_aspects_never_drops_an_option() -> None:
    """Sorting options by their steep metres on avoided aspects keeps them all."""
    north = _measured(_record([_steep(0)] * 3), [_rule(3, [N])])
    south = _measured(_record([_steep(180)]), [_rule(3, [N])])
    options = [("north", north), ("south", south)]
    reordered = sorted(options, key=lambda pair: pair[1].facing_m([N, NE, NW]))
    assert [name for name, _ in reordered] == ["south", "north"]
    assert len(reordered) == len(options)


@pytest.mark.django_db
class TestDayRules:
    """Reading the day's rules for a set of regions."""

    def test_reads_each_regions_built_bulletin(self) -> None:
        """A built bulletin's stored rules, keyed by region id."""
        day = datetime.date(2026, 3, 14)
        rated = MicroRegionFactory.create(region_id="CH-4115")
        failed = MicroRegionFactory.create(region_id="CH-4116")
        empty = MicroRegionFactory.create(region_id="CH-4117")
        built = BulletinFactory.create(
            target_date=day,
            render_model=_render_model(),
            render_model_version=RENDER_MODEL_VERSION,
        )
        RegionBulletinFactory.create(bulletin=built, region=rated)
        RegionBulletinFactory.create(
            bulletin=BulletinFactory.create(target_date=day), region=failed
        )
        found = exposure.day_rules([rated, failed, empty], day)
        assert list(found) == ["CH-4115"]
        assert found["CH-4115"] == [
            {
                "rating": 3,
                "aspects": [N, NE],
                "lower": 2400,
                "upper": None,
                "decided": True,
            }
        ]

    def test_no_regions_is_no_query(self, django_assert_num_queries: Any) -> None:
        """Nothing to look up asks the database nothing."""
        with django_assert_num_queries(0):
            assert exposure.day_rules([], datetime.date(2026, 3, 14)) == {}
