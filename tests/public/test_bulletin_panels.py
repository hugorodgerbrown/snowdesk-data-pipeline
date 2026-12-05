"""
tests/public/test_bulletin_panels.py — The bulletin render layer's public API.

SNOW-1426 moved the render layer out of ``apps/public/views.py`` into
``apps/public/bulletin_panels.py`` (docs/decisions/public-splits-by-surface.md).
The map sheets, favourites and the MCP server import these names, so each
must be importable from the new module, and ``views.py`` must not define a
second copy. Behaviour is covered where it always was, in the bulletin page,
detail, sheet and favourites tests, except the since strip's ledger
helpers (``_since_rows``, ``_since_direction``, ``headline_tile``), which are
unit-tested at the foot of this file.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest

from apps.bulletins.services.bulletin_change import (
    BulletinState,
    ProblemState,
    summarise_change,
)
from apps.public import bulletin_panels

VIEWS = Path(bulletin_panels.__file__).with_name("views.py")

PUBLIC_API = (
    "BULLETIN_SOURCE_LINKS",
    "COUNTRY_NAMES",
    "DANGER_ORDER",
    "DANGER_PANEL_META",
    "ELEVATION_LOWER",
    "ELEVATION_UPPER",
    "PROBLEM_LABELS",
    "PROVIDER_BY_COUNTRY",
    "ElevationBounds",
    "build_bulletin_body",
    "build_resort_body",
    "enrich_render_model",
    "get_render_model",
    "plain_text",
    "problem_cards_for_bulletin",
    "resolve_region_for_bulletin",
    "resolve_selected_pick",
    "rm_elevation_bounds",
)


def _defined_in_views() -> set[str]:
    """Return every top-level name ``views.py`` defines or assigns.

    Returns:
        Function, class and assigned names; imported names are excluded.

    """
    names: set[str] = set()
    for node in ast.parse(VIEWS.read_text()).body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    return names


@pytest.mark.parametrize("name", PUBLIC_API)
def test_name_is_importable(name: str) -> None:
    """Each public name exists on the module."""
    assert hasattr(bulletin_panels, name)


def test_views_defines_none_of_them() -> None:
    """``views.py`` imports the render layer; it keeps no copy of it."""
    assert _defined_in_views().isdisjoint(PUBLIC_API)


def test_the_old_private_names_are_gone() -> None:
    """The underscore spellings were renamed, not aliased."""
    old = {
        "_DANGER_PANEL_META",
        "_PROBLEM_LABELS",
        "_DANGER_ORDER",
        "_get_render_model",
        "_plain_text",
        "_resolve_selected_pick",
        "_resolve_region_for_bulletin",
        "_rm_elevation_bounds",
        "_PROVIDER_BY_COUNTRY",
    }
    assert not old & set(dir(bulletin_panels))
    assert not old & _defined_in_views()


# ---------------------------------------------------------------------------
# The since strip's ledger (SNOW-1328, Hugo's redesign 2026-11-18)
# ---------------------------------------------------------------------------


def _problem(problem_type: str, **kwargs: Any) -> ProblemState:
    """Return a problem state on N above 2,200 m unless told otherwise."""
    return ProblemState(
        problem_type=problem_type,
        aspects=kwargs.get("aspects", ("N",)),
        lower=kwargs.get("lower", 2200),
        rating=kwargs.get("rating", "considerable"),
    )


def _state(
    level: str, *problems: ProblemState, sub: str | None = None
) -> BulletinState:
    """Return a bulletin state at ``level`` naming ``problems``."""
    return BulletinState(rating=level, subdivision=sub, problems=problems)


class TestSinceRows:
    """``_since_rows``: what came, changed or went, and the tag it carries."""

    def test_orders_new_changed_gone(self) -> None:
        """Added first, then changed, then gone."""
        change = summarise_change(
            _state("considerable", _problem("wind_slab"), _problem("wet_snow")),
            _state(
                "considerable",
                _problem("wind_slab", aspects=("N", "NE")),
                _problem("new_snow"),
            ),
        )
        rows = bulletin_panels._since_rows(change)
        assert [(r["problem_type"], r["status"]) for r in rows] == [
            ("new_snow", "new"),
            ("wind_slab", "changed"),
            ("wet_snow", "gone"),
        ]
        assert [str(r["tag"]) for r in rows] == ["New", "Conditions changed", "Gone"]

    @pytest.mark.parametrize(
        "after",
        [
            {"aspects": ("N", "E")},
            {"lower": 2400},
            {"rating": "high"},
            {"aspects": ("N", "E"), "lower": 2400},
            {"aspects": ("N", "E"), "rating": "high"},
            {"lower": 2400, "rating": "high"},
            {"aspects": ("N", "E"), "lower": 2400, "rating": "high"},
        ],
    )
    def test_one_tag_whatever_moved(self, after: dict[str, Any]) -> None:
        """Every change carries one constant-width tag (SNOW-1530)."""
        change = summarise_change(
            _state("moderate", _problem("wind_slab")),
            _state("moderate", _problem("wind_slab", **after)),
        )
        (row,) = bulletin_panels._since_rows(change)
        assert row["status"] == "changed"
        assert str(row["tag"]) == "Conditions changed"

    def test_nothing_moved(self) -> None:
        """A quiet day has no rows."""
        state = _state("moderate", _problem("wind_slab"))
        assert bulletin_panels._since_rows(summarise_change(state, state)) == []


class TestSinceDirection:
    """``_since_direction``: up, down or held, sub-ratings included."""

    @pytest.mark.parametrize(
        ("before", "after", "expected"),
        [
            (("moderate", None), ("considerable", None), "up"),
            (("considerable", None), ("moderate", None), "down"),
            (("considerable", "-"), ("considerable", None), "up"),
            (("considerable", "+"), ("considerable", None), "down"),
            (("considerable", None), ("considerable", None), "held"),
        ],
    )
    def test_direction(
        self,
        before: tuple[str, str | None],
        after: tuple[str, str | None],
        expected: str,
    ) -> None:
        """The level, then the sub-rating, decides the direction."""
        change = summarise_change(
            _state(before[0], sub=before[1]), _state(after[0], sub=after[1])
        )
        assert bulletin_panels._since_direction(change) == expected


class TestSinceTile:
    """``headline_tile``: the render model's level, in the danger tile's shape."""

    def test_keeps_the_neutral_sub_rating(self) -> None:
        """SLF's "=" reaches the tile, as on the problem cards."""
        tile = bulletin_panels.headline_tile(
            {"danger": {"key": "considerable", "subdivision": "="}}
        )
        assert tile == {"max_rating": "considerable", "max_subdivision": "="}

    def test_no_sub_rating(self) -> None:
        """No sub-rating reads as the bare digit."""
        tile = bulletin_panels.headline_tile({"danger": {"key": "low"}})
        assert tile == {"max_rating": "low", "max_subdivision": ""}

    @pytest.mark.parametrize("danger", [{}, {"key": "no_rating"}])
    def test_unrated(self, danger: dict[str, Any]) -> None:
        """An unrated bulletin draws the "–" tile."""
        assert bulletin_panels.headline_tile({"danger": danger}) is None


@pytest.mark.django_db
class TestResortIsIndexable:
    """Hugo, 5 Dec 2026: an undescribed listed resort is not indexed."""

    @pytest.mark.parametrize(
        ("fields", "expected"),
        [
            ({"curated": True}, True),
            ({"curated": False}, False),
            ({"curated": False, "website": ""}, False),
            ({"curated": False, "why_it_matters": "Steep north faces."}, True),
            ({"curated": False, "num_lifts": 0}, True),
            ({"curated": False, "typical_season_open": "12-01"}, True),
        ],
    )
    def test_instance_and_filter_agree(
        self, fields: dict[str, Any], expected: bool
    ) -> None:
        """The page rule and the sitemap filter give the same answer."""
        from apps.regions.models import Resort
        from tests.factories import ResortFactory

        resort = ResortFactory.create(**fields)

        assert bulletin_panels.resort_is_indexable(resort) is expected
        in_filter = (
            Resort.objects.filter(bulletin_panels.indexable_resorts_q())
            .filter(pk=resort.pk)
            .exists()
        )
        assert in_filter is expected
