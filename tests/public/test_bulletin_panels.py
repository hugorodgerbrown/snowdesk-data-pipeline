"""
tests/public/test_bulletin_panels.py — The bulletin render layer's public API.

SNOW-1426 moved the render layer out of ``apps/public/views.py`` into
``apps/public/bulletin_panels.py`` (docs/decisions/public-splits-by-surface.md).
The map sheets, favourites and the MCP server import these names, so each
must be importable from the new module, and ``views.py`` must not define a
second copy. Behaviour is covered where it always was, in the bulletin page,
detail, sheet and favourites tests, except the since strip's ledger
helpers (``_since_rows``, ``_since_direction``, ``headline_tile``), which are
unit-tested at the foot of this file, with the resort page's own section
builders (SNOW-1627: ``resort_lede``, ``resort_breadcrumb``,
``resort_glance_facts``, ``resort_about_facts``, ``resort_nearby``), and
the resort body's snow week with yesterday's row kept apart (SNOW-1636).
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest
from freezegun import freeze_time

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


# ---------------------------------------------------------------------------
# The resort page's own sections (SNOW-1627)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestResortLede:
    """resort_lede: the write-up, or a sentence built from the facts."""

    def test_the_write_up_wins(self) -> None:
        """A curated why-it-matters line is the lede, whatever the facts."""
        from tests.factories import ResortFactory

        resort = ResortFactory.create(
            why_it_matters="  Car-free village under the Matterhorn.  ",
            base_elevation_m=1620,
            top_elevation_m=3899,
        )

        lede = bulletin_panels.resort_lede(resort, resort.region, "SLF")

        assert lede == "Car-free village under the Matterhorn."

    def test_the_facts_build_a_sentence(self) -> None:
        """Area, country, elevation range and the bulletin that covers it."""
        from tests.factories import MicroRegionFactory, ResortFactory

        region = MicroRegionFactory.create(name="Zermatt")
        resort = ResortFactory.create(
            name="Zermatt",
            region=region,
            canton="VS",
            base_elevation_m=1620,
            top_elevation_m=3899,
        )

        lede = bulletin_panels.resort_lede(resort, region, "SLF")

        assert lede == (
            "Zermatt is a ski resort in Valais, Switzerland, between 1,620 and "
            "3,899 m. Avalanche danger comes from SLF's Zermatt bulletin."
        )

    def test_no_elevation_range_drops_the_clause(self) -> None:
        """One end of the range is not a range, so neither is said."""
        from tests.factories import ResortFactory

        resort = ResortFactory.create(name="Arolla", base_elevation_m=2000)

        lede = bulletin_panels.resort_lede(resort, resort.region, "SLF")

        assert lede.startswith("Arolla is a ski resort in Valais, Switzerland. ")
        assert "between" not in lede

    def test_touring_terrain_is_a_touring_area(self) -> None:
        """Lift-less terrain is never called a ski resort."""
        from apps.regions.models import Resort
        from tests.factories import ResortFactory

        resort = ResortFactory.create(
            name="Haute Route", kind=Resort.Kind.TOURING_TERRAIN
        )

        lede = bulletin_panels.resort_lede(resort, resort.region, "SLF")

        assert lede.startswith("Haute Route is a touring area in Valais")
        assert "ski resort" not in lede

    def test_no_provider_names_the_bulletin_alone(self) -> None:
        """A region never rated has no provider to name."""
        from tests.factories import MicroRegionFactory, ResortFactory

        region = MicroRegionFactory.create(name="Saas")
        resort = ResortFactory.create(region=region)

        lede = bulletin_panels.resort_lede(resort, region, "")

        assert lede.endswith("Avalanche danger comes from the Saas bulletin.")

    def test_outside_switzerland_names_the_major_region(self) -> None:
        """An Austrian resort's area is its major region (SNOW-1509)."""
        from tests.factories import ResortFactory, non_swiss_micro_region

        resort = ResortFactory.create(
            name="Ischgl", region=non_swiss_micro_region(), canton=""
        )

        lede = bulletin_panels.resort_lede(resort, resort.region, "ALBINA")

        assert lede.startswith("Ischgl is a ski resort in Tyrol, Austria.")


class TestTrimDescription:
    """trim_description: a search snippet's length, cut at a word."""

    def test_short_text_is_untouched(self) -> None:
        """Text inside the budget comes back as it is, whitespace squished."""
        assert bulletin_panels.trim_description("A  short\nline.") == "A short line."

    def test_long_text_is_cut_at_a_word(self) -> None:
        """Over the budget, whole words up to it, then an ellipsis."""
        text = "word " * 60
        trimmed = bulletin_panels.trim_description(text, limit=30)
        assert len(trimmed) <= 30
        assert trimmed.endswith("word…")


@pytest.mark.django_db
class TestResortBreadcrumb:
    """resort_breadcrumb: Resorts › country › area, each to /resorts/."""

    def test_a_swiss_resort_names_its_country_and_canton(self) -> None:
        """The country and the canton link to their headings on the index."""
        from tests.factories import ResortFactory

        resort = ResortFactory.create(canton="VS")

        assert bulletin_panels.resort_breadcrumb(resort) == [
            {"label": "Resorts", "href": "/resorts/"},
            {"label": "Switzerland", "href": "/resorts/#country-ch"},
            {"label": "Valais", "href": "/resorts/#area-ch-valais"},
        ]

    def test_touring_terrain_links_to_the_touring_list(self) -> None:
        """The index lists touring terrain apart from the areas."""
        from apps.regions.models import Resort
        from tests.factories import ResortFactory

        resort = ResortFactory.create(kind=Resort.Kind.TOURING_TERRAIN)

        crumbs = bulletin_panels.resort_breadcrumb(resort)

        assert crumbs[-1]["href"] == "/resorts/#resorts-touring-heading"

    def test_an_unknown_country_is_left_out(self) -> None:
        """A code COUNTRY_NAMES does not know is not shown raw."""
        from tests.factories import ResortFactory, non_swiss_micro_region

        region = non_swiss_micro_region(
            country="XX", major_prefix="XX-1", name_en="Nowhere"
        )
        resort = ResortFactory.create(region=region, canton="")

        labels = [crumb["label"] for crumb in bulletin_panels.resort_breadcrumb(resort)]

        assert labels == ["Resorts", "Nowhere"]


@pytest.mark.django_db
class TestResortGlanceAndAbout:
    """The glance strip's four cells, and the About card's rows."""

    def test_every_cell_is_drawn_and_a_missing_fact_is_none(self) -> None:
        """The strip keeps its shape; a blank fact is None (a dash)."""
        from tests.factories import ResortFactory

        resort = ResortFactory.create(num_lifts=51, total_piste_km=322)

        cells = bulletin_panels.resort_glance_facts(resort)

        assert [(c["key"], c["value"]) for c in cells] == [
            ("elevation", None),
            ("lifts", "51"),
            ("piste", "322 km"),
            ("season", None),
        ]

    def test_about_lists_operator_other_names_and_website_never_notes(self) -> None:
        """Staff notes never reach the page (SNOW-1627)."""
        from tests.factories import ResortFactory

        resort = ResortFactory.create(
            operator_name="Zermatt Bergbahnen AG",
            name_alt="Matterhorn Paradise",
            website="https://www.matterhornparadise.ch",
            notes="Staff only: check the lift count.",
            num_lifts=51,
        )

        rows = bulletin_panels.resort_about_facts(resort)

        assert [row.key for row in rows] == ["operator", "other_names", "website"]
        assert rows[1].value == "Matterhorn Paradise"


@pytest.mark.django_db
class TestResortNearby:
    """resort_nearby: the nearest live resorts, each with today's level."""

    def test_four_nearest_live_resorts_without_itself(self) -> None:
        """At most four, nearest first; the resort and retired ones are out."""
        import datetime

        from tests.factories import (
            BulletinFactory,
            RegionDayRatingFactory,
            ResortFactory,
        )

        day = datetime.date(2026, 12, 6)
        resort = ResortFactory.create(name="Here", latitude=46.0, longitude=7.0)
        ResortFactory.create(
            name="Retired", retired=True, latitude=46.001, longitude=7.0
        )
        near = [
            ResortFactory.create(
                name=f"Near {n}", latitude=46.0 + n / 100, longitude=7.0
            )
            for n in range(1, 6)
        ]
        ResortFactory.create(name="Far", latitude=47.0, longitude=7.0)
        RegionDayRatingFactory.create(
            region=near[0].region,
            date=day,
            max_rating="considerable",
            source_bulletin=BulletinFactory.create(),
        )
        # A rating no bulletin produced is not a level (as the callout reads).
        RegionDayRatingFactory.create(region=near[1].region, date=day)

        rows = bulletin_panels.resort_nearby(resort, day)

        assert [row["resort"] for row in rows] == near[:4]
        assert rows[0]["distance_km"] == 1
        assert rows[0]["area"] == "Valais"
        assert rows[0]["day_rating"].max_rating == "considerable"
        assert rows[0]["level_label"]
        assert rows[1]["day_rating"] is None

    def test_a_resort_with_no_pin_has_no_neighbours(self) -> None:
        """No pin, no distance to measure."""
        import datetime

        from tests.factories import ResortFactory

        resort = ResortFactory.create()

        assert bulletin_panels.resort_nearby(resort, datetime.date(2026, 12, 6)) == []


@pytest.mark.django_db
class TestResortBodySnowWeek:
    """SNOW-1636: build_resort_body's snow week, and yesterday kept apart."""

    def _resort_with_yesterday_only(self) -> Any:
        """Return a resort whose Top holds only yesterday's row."""
        import datetime

        from django.utils import timezone

        from tests.factories import (
            LocationFactory,
            ResortFactory,
            ResortLocationFactory,
            WeatherFactory,
        )

        resort = ResortFactory.create()
        location = LocationFactory.create(elevation_m=3000.0)
        ResortLocationFactory.create(resort=resort, location=location, role="TOP")
        WeatherFactory.create(
            location=location,
            observed_on=timezone.localdate() - datetime.timedelta(days=1),
            snowfall_sum=8.0,
        )
        return resort

    def test_yesterday_alone_is_no_forecast_and_no_card(self) -> None:
        """Yesterday's row is the week's, never the Weather card's today."""
        from django.utils import timezone

        resort = self._resort_with_yesterday_only()

        body = bulletin_panels.build_resort_body(resort, timezone.localdate())

        assert body["forecast_available"] is False
        assert body["forecast_updated_at"] is None
        assert body["snow_week"] is not None
        assert body["snow_week"].state == "no_data"
        assert not body["snow_week"].shows

    def test_another_day_has_no_week(self) -> None:
        """Only today's body carries a snow week."""
        import datetime

        from django.utils import timezone

        resort = self._resort_with_yesterday_only()
        day = timezone.localdate() + datetime.timedelta(days=2)

        assert bulletin_panels.build_resort_body(resort, day)["snow_week"] is None

    def test_split_week_partitions_by_day(self) -> None:
        """Rows before today go to yesterday; today on, to the week."""
        import datetime
        from collections import defaultdict
        from types import SimpleNamespace

        today = datetime.date(2026, 12, 8)
        rows = [
            SimpleNamespace(location_id=1, observed_on=today + datetime.timedelta(n))
            for n in (-2, -1, 0, 1)
        ]
        week: defaultdict[int, list[Any]] = defaultdict(list)
        past: defaultdict[int, list[Any]] = defaultdict(list)

        bulletin_panels._split_week(rows, today, week, past)  # type: ignore[arg-type]

        assert past[1] == rows[:2]
        assert week[1] == rows[2:]

    @freeze_time("2026-12-08T12:00:00+00:00")
    def test_the_backward_48_hours_reach_the_day_before_yesterday(self) -> None:
        """The query reads two days back, so the 48 h total is whole."""
        import datetime

        from tests.factories import (
            LocationFactory,
            ResortFactory,
            ResortLocationFactory,
            WeatherFactory,
        )

        today = datetime.date(2026, 12, 8)
        resort = ResortFactory.create()
        location = LocationFactory.create(elevation_m=3000.0)
        ResortLocationFactory.create(resort=resort, location=location, role="TOP")
        for offset in (-2, -1, 0):
            day = today + datetime.timedelta(days=offset)
            WeatherFactory.create(
                location=location,
                observed_on=day,
                snowfall_sum=24.0,
                hourly=[
                    {"time": f"{day.isoformat()}T{hour:02d}:00", "snowfall": 1.0}
                    for hour in range(24)
                ],
            )

        week = bulletin_panels.build_resort_body(resort, today)["snow_week"]

        assert week is not None
        assert week.last_48h_cm == 48.0
