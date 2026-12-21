"""
tests/ingest/normalise/test_problem_terrain.py — a bulletin's problems as
the map's problem-terrain rules (apps.ingest.normalise.problem_terrain,
SNOW-979).

Covers the rules the map paints from: aspects to octant indices, the
elevation band to whole-metre bounds, a missing problem rating falling back
to the trait's level, treeline and prose-only problems as undecided,
problems that describe no ground dropped, morning and afternoon issues
flattened (the peak rule), duplicates collapsed, highest rating first.

Also ``core_zone`` (SNOW-1719): the danger as a continuous number, the
level-1 default, tied worst problems merged, and every case with no zone.
"""

from __future__ import annotations

from typing import Any

import pytest

from apps.ingest.normalise.problem_terrain import (
    OCTANTS,
    core_zone,
    problems_at,
    terrain_rules,
)
from track.geo import OCTANTS as CORE_OCTANTS


def _problem(**overrides: Any) -> dict[str, Any]:
    """A render-model problem: a considerable wind slab, N–NE above 2400 m."""
    problem: dict[str, Any] = {
        "problem_type": "wind_slab",
        "aspects": ["N", "NE"],
        "elevation": {"lower": 2400, "upper": None, "treeline": False},
        "danger_rating_value": "considerable",
    }
    problem.update(overrides)
    return problem


def _trait(*problems: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    """A render-model trait holding ``problems``."""
    trait: dict[str, Any] = {
        "category": "dry",
        "time_period": "all_day",
        "geography": {"source": "problems"},
        "problems": list(problems),
        "danger_level": 3,
        "elevation": None,
    }
    trait.update(overrides)
    return trait


def _model(*traits: dict[str, Any]) -> dict[str, Any]:
    """A render model with ``traits``."""
    return {"traits": list(traits)}


class TestTerrainRules:
    """terrain_rules reads one rule per problem off the render model."""

    def test_no_render_model_is_no_rules(self) -> None:
        """A day with no bulletin paints nothing."""
        assert terrain_rules(None) == []
        assert terrain_rules({}) == []

    def test_one_problem_is_one_decided_rule(self) -> None:
        """Aspects become octant indices; the band becomes metre bounds."""
        assert terrain_rules(_model(_trait(_problem()))) == [
            {
                "rating": 3,
                "aspects": [0, 1],
                "lower": 2400,
                "upper": None,
                "decided": True,
            }
        ]

    def test_aspects_are_sorted_and_unknown_ones_dropped(self) -> None:
        """NW before N in the bulletin is still [0, 7]; CAAML's n/a is ignored."""
        rules = terrain_rules(_model(_trait(_problem(aspects=["NW", "n/a", "n", "N"]))))
        assert rules[0]["aspects"] == [0, 7]

    def test_empty_aspects_stay_empty_meaning_every_aspect(self) -> None:
        """The client reads [] as every aspect, so nothing is invented here."""
        rules = terrain_rules(_model(_trait(_problem(aspects=[]))))
        assert rules[0]["aspects"] == []

    def test_string_bounds_are_read_as_metres(self) -> None:
        """SLF's bounds arrive as strings; an unusable one is no bound."""
        elevation = {"lower": "2200", "upper": "2800", "treeline": False}
        rules = terrain_rules(_model(_trait(_problem(elevation=elevation))))
        assert (rules[0]["lower"], rules[0]["upper"]) == (2200, 2800)
        rules = terrain_rules(_model(_trait(_problem(elevation={"lower": "high"}))))
        assert rules[0]["lower"] is None

    def test_no_elevation_is_every_height(self) -> None:
        """A problem with no band has no bounds."""
        rules = terrain_rules(_model(_trait(_problem(elevation=None))))
        assert (rules[0]["lower"], rules[0]["upper"]) == (None, None)

    def test_albina_band_on_the_trait_is_the_fallback(self) -> None:
        """ALBINA carries the band on the trait when the problem has none."""
        trait = _trait(
            _problem(elevation=None),
            elevation={"lower": 2000, "upper": None, "treeline": False},
        )
        assert terrain_rules(_model(trait))[0]["lower"] == 2000

    def test_treeline_band_is_undecided(self) -> None:
        """No treeline height exists, so the pixel test cannot place it."""
        elevation = {"lower": None, "upper": None, "treeline": True}
        rule = terrain_rules(_model(_trait(_problem(elevation=elevation))))[0]
        assert rule["decided"] is False
        assert (rule["lower"], rule["upper"]) == (None, None)

    def test_treeline_token_without_the_flag_is_undecided(self) -> None:
        """A raw "treeline" bound is read as the treeline too."""
        elevation = {"lower": "treeline", "upper": None}
        rule = terrain_rules(_model(_trait(_problem(elevation=elevation))))[0]
        assert rule["decided"] is False

    def test_prose_only_trait_is_undecided(self) -> None:
        """Aspects that came from prose are described, but not placed."""
        trait = _trait(_problem(), geography={"source": "prose_only"})
        assert terrain_rules(_model(trait))[0]["decided"] is False

    def test_problem_without_rating_takes_the_traits_level(self) -> None:
        """The trait's level is the fallback; with neither, no rule."""
        trait = _trait(_problem(danger_rating_value=None), danger_level=2)
        assert terrain_rules(_model(trait))[0]["rating"] == 2
        trait = _trait(_problem(danger_rating_value=None), danger_level=None)
        assert terrain_rules(_model(trait)) == []

    def test_problems_that_describe_no_ground_make_no_rule(self) -> None:
        """No distinct problem and a favourable situation paint nothing."""
        trait = _trait(
            _problem(problem_type="no_distinct_avalanche_problem"),
            _problem(problem_type="favourable_situation"),
        )
        assert terrain_rules(_model(trait)) == []

    def test_both_periods_are_kept_highest_rating_first(self) -> None:
        """Morning and afternoon are flattened: the map draws the worse."""
        morning = _trait(
            _problem(danger_rating_value="moderate"), time_period="earlier"
        )
        afternoon = _trait(
            _problem(
                problem_type="wet_snow", aspects=["S"], danger_rating_value="high"
            ),
            category="wet",
            time_period="later",
        )
        rules = terrain_rules(_model(morning, afternoon))
        assert [r["rating"] for r in rules] == [4, 2]

    def test_identical_rules_collapse(self) -> None:
        """The same problem in two traits is one rule."""
        rules = terrain_rules(_model(_trait(_problem()), _trait(_problem())))
        assert len(rules) == 1


def test_the_octants_match_the_cores() -> None:
    """Ingest's copy of the octant order is the same as track.geo's."""
    assert OCTANTS == CORE_OCTANTS


class TestProblemsAt:
    """problems_at tests one point of ground as the map's layer tests a pixel (SNOW-1395)."""

    def _at(
        self, model: dict[str, Any], height: float, octant: int, band: int = 6
    ) -> list[str]:
        """The problem types admitting the point."""
        return [
            p["problem_type"]
            for p in problems_at(model, height_m=height, octant=octant, slope_band=band)
        ]

    def test_inside_a_decided_rule(self) -> None:
        """NE at 2,410 m on 30° ground is inside N–NE above 2,400 m."""
        found = problems_at(
            _model(_trait(_problem())), height_m=2410, octant=1, slope_band=6
        )
        assert found == [
            {"problem_type": "wind_slab", "rating": 3, "lower": 2400, "upper": None}
        ]

    def test_below_the_lower_bound(self) -> None:
        assert self._at(_model(_trait(_problem())), 2399, 1) == []

    def test_the_lower_bound_is_inclusive(self) -> None:
        assert self._at(_model(_trait(_problem())), 2400, 1) == ["wind_slab"]

    def test_the_upper_bound_is_exclusive(self) -> None:
        model = _model(
            _trait(
                _problem(elevation={"lower": None, "upper": 1800, "treeline": False})
            )
        )
        assert self._at(model, 1799, 1) == ["wind_slab"]
        assert self._at(model, 1800, 1) == []

    def test_an_aspect_the_problem_does_not_name(self) -> None:
        assert self._at(_model(_trait(_problem())), 2500, 4) == []

    def test_no_aspects_names_every_aspect(self) -> None:
        assert self._at(_model(_trait(_problem(aspects=[]))), 2500, 4) == ["wind_slab"]

    def test_gentle_ground_is_never_inside(self) -> None:
        """Under 30° the map paints nothing, and the sheet says nothing."""
        assert self._at(_model(_trait(_problem())), 2500, 1, band=5) == []

    def test_an_undecided_rule_says_nothing(self) -> None:
        """A treeline band is the map's hatch, not a match."""
        model = _model(
            _trait(_problem(elevation={"lower": "treeline", "treeline": True}))
        )
        assert self._at(model, 2500, 1) == []

    def test_prose_only_geography_says_nothing(self) -> None:
        model = _model(_trait(_problem(), geography={"source": "prose_only"}))
        assert self._at(model, 2500, 1) == []

    def test_highest_rating_first_one_per_type(self) -> None:
        """Morning and afternoon issues of one type are one entry, at the worse."""
        model = _model(
            _trait(_problem(danger_rating_value="moderate", problem_type="wet_snow")),
            _trait(_problem()),
            _trait(_problem(danger_rating_value="high")),
        )
        found = problems_at(model, height_m=2500, octant=0, slope_band=7)
        assert [(p["problem_type"], p["rating"]) for p in found] == [
            ("wind_slab", 4),
            ("wet_snow", 2),
        ]

    def test_no_render_model(self) -> None:
        assert self._at({}, 2500, 1) == []

    def test_agrees_with_the_maps_rules(self) -> None:
        """Every point problems_at admits, some rule terrain_rules gives admits."""
        model = _model(_trait(_problem()), _trait(_problem(aspects=["S"])))
        rules = terrain_rules(model)
        for octant in range(8):
            for height in (2000, 2400, 3000):
                inside = bool(self._at(model, height, octant))
                ruled = any(
                    (not r["aspects"] or octant in r["aspects"])
                    and (r["lower"] is None or height >= r["lower"])
                    for r in rules
                )
                assert inside == ruled


def _slf(
    *traits: dict[str, Any], number: str = "3", subdivision: str | None = None
) -> dict[str, Any]:
    """An SLF render model at a danger level, with ``traits``."""
    return {
        "source": "SLF",
        "danger": {"number": number, "subdivision": subdivision},
        "traits": list(traits),
    }


def _band(lower: int | None = None, upper: int | None = None) -> dict[str, Any]:
    """A problem's elevation band."""
    return {"lower": lower, "upper": upper, "treeline": False}


class TestCoreZone:
    """core_zone reads one danger number and one zone per SLF bulletin (SNOW-1719)."""

    def test_one_problem_is_its_own_zone(self) -> None:
        """The worst problem's aspects and lower bound."""
        assert core_zone(_slf(_trait(_problem()), subdivision="+")) == {
            "level": 3.333,
            "aspects": [0, 1],
            "elevation": 2400,
            "above": True,
            "source": "bulletin",
        }

    @pytest.mark.parametrize(
        ("subdivision", "level"),
        [("-", 1.667), ("=", 2.0), ("+", 2.333), (None, 2.0)],
    )
    def test_sub_levels_are_thirds(self, subdivision: str | None, level: float) -> None:
        """2−, 2=, 2+ and a level with no sub-level."""
        zone = core_zone(_slf(_trait(_problem()), number="2", subdivision=subdivision))
        assert zone is not None
        assert zone["level"] == level

    def test_no_rating_has_no_zone(self) -> None:
        """A bulletin that rates nothing gives no danger number."""
        assert core_zone(_slf(_trait(_problem()), number="0")) is None

    @pytest.mark.parametrize("traits", [[], [_trait(_problem())]])
    def test_level_1_is_the_papers_default(self, traits: list[dict[str, Any]]) -> None:
        """West through north to south-east, above 2,000 m."""
        assert core_zone(_slf(*traits, number="1")) == {
            "level": 1.0,
            "aspects": [0, 1, 2, 3, 6, 7],
            "elevation": 2000,
            "above": True,
            "source": "default_level_1",
        }

    @pytest.mark.parametrize("number", ["1", "3"])
    @pytest.mark.parametrize("kind", ["wet_snow", "gliding_snow"])
    def test_wet_at_its_worst_has_no_zone(self, kind: str, number: str) -> None:
        """The model covers dry slabs, at level 1 too."""
        trait = _trait(_problem(problem_type=kind))
        assert core_zone(_slf(trait, number=number)) is None

    @pytest.mark.parametrize("kind", ["wet_snow", "gliding_snow"])
    def test_a_wet_problem_tied_with_a_dry_one_has_no_zone(self, kind: str) -> None:
        """Hugo, 21 Dec 2026: no core zone, rather than the dry problem's."""
        trait = _trait(_problem(), _problem(problem_type=kind))
        assert core_zone(_slf(trait)) is None

    def test_a_lower_rated_problem_is_ignored(self) -> None:
        """A wet one included: only the worst-rated problems count."""
        lesser = _problem(
            problem_type="wet_snow",
            aspects=["S"],
            elevation=_band(1000),
            danger_rating_value="moderate",
        )
        zone = core_zone(_slf(_trait(_problem(), lesser)))
        assert zone is not None
        assert (zone["aspects"], zone["elevation"]) == ([0, 1], 2400)

    def test_tied_problems_are_merged(self) -> None:
        """Every aspect either names, above the lower of the two heights."""
        other = _problem(
            problem_type="persistent_weak_layers",
            aspects=["NW", "N"],
            elevation=_band(2200),
        )
        zone = core_zone(_slf(_trait(_problem(), other)))
        assert zone is not None
        assert (zone["aspects"], zone["elevation"], zone["above"]) == (
            [0, 1, 7],
            2200,
            True,
        )

    def test_a_tied_problem_on_every_aspect_makes_the_zone_every_aspect(self) -> None:
        """An empty list is every aspect, not none."""
        zone = core_zone(_slf(_trait(_problem(), _problem(aspects=[]))))
        assert zone is not None
        assert zone["aspects"] == []

    def test_upper_bounds_alone_put_the_danger_below(self) -> None:
        """The highest of them, so the zone covers both."""
        trait = _trait(
            _problem(elevation=_band(upper=1800)),
            _problem(elevation=_band(upper=2000)),
        )
        zone = core_zone(_slf(trait))
        assert zone is not None
        assert (zone["elevation"], zone["above"]) == (2000, False)

    def test_a_band_with_both_bounds_counts_by_its_lower(self) -> None:
        """The zone has one critical height."""
        zone = core_zone(_slf(_trait(_problem(elevation=_band(2000, 2600)))))
        assert zone is not None
        assert (zone["elevation"], zone["above"]) == (2000, True)

    def test_one_above_and_one_below_have_no_common_height(self) -> None:
        trait = _trait(
            _problem(elevation=_band(2400)), _problem(elevation=_band(upper=1800))
        )
        assert core_zone(_slf(trait)) is None

    @pytest.mark.parametrize(
        "unplaced",
        [
            {"elevation": {"lower": "treeline", "upper": None, "treeline": True}},
            {"elevation": None},
            {"elevation": None, "aspects": []},
        ],
        ids=["treeline", "aspects-only", "prose-in-a-mixed-trait"],
    )
    def test_a_problem_that_cannot_be_placed_has_no_zone(
        self, unplaced: dict[str, Any]
    ) -> None:
        """Alone, or tied with one that can be."""
        problem = _problem(**unplaced)
        assert core_zone(_slf(_trait(problem))) is None
        assert core_zone(_slf(_trait(_problem(), problem))) is None

    def test_a_mixed_trait_still_makes_a_decided_rule(self) -> None:
        """Today's paint keeps its reading of a problem with no geography."""
        prose = _problem(elevation=None, aspects=[], danger_rating_value="high")
        rules = terrain_rules(_slf(_trait(prose, _problem())))
        assert rules[0] == {
            "rating": 4,
            "aspects": [],
            "lower": None,
            "upper": None,
            "decided": True,
        }

    def test_a_prose_only_trait_has_no_zone(self) -> None:
        trait = _trait(_problem(), geography={"source": "prose_only"})
        assert core_zone(_slf(trait)) is None

    def test_no_problem_above_level_1_has_no_zone(self) -> None:
        """A problem that describes no ground counts as none."""
        assert core_zone(_slf()) is None
        quiet = _trait(_problem(problem_type="no_distinct_avalanche_problem"))
        assert core_zone(_slf(quiet, number="2")) is None

    def test_the_worse_period_wins(self) -> None:
        """The afternoon's problem, as elsewhere on the map."""
        morning = _trait(
            _problem(danger_rating_value="moderate"), time_period="earlier"
        )
        afternoon = _trait(
            _problem(aspects=["S"], elevation=_band(2000)), time_period="later"
        )
        zone = core_zone(_slf(morning, afternoon))
        assert zone is not None
        assert (zone["aspects"], zone["elevation"]) == ([4], 2000)

    @pytest.mark.parametrize("source", ["ALBINA", "METEOFRANCE", "", None])
    def test_only_slf_bulletins_have_one(self, source: str | None) -> None:
        assert core_zone({**_slf(_trait(_problem())), "source": source}) is None

    def test_no_render_model(self) -> None:
        assert core_zone(None) is None
        assert core_zone({}) is None
