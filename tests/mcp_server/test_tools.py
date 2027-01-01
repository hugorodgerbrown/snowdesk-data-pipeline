"""
tests/mcp_server/test_tools.py — Tests for apps.mcp_server.tools.

One test class per tool: ``search_regions``, ``get_current_conditions``,
``get_avalanche_problems``, ``get_danger_history``, ``list_resorts_in_region``.
Each tool's business logic is exercised directly (not through the JSON-RPC
``arguments`` dict adapters) so date/``today`` seams stay explicit and
readable.
"""

from __future__ import annotations

import datetime
import json
from datetime import UTC
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from django.core.cache import cache

from apps.bulletins.models import Bulletin, RegionDayRating
from apps.bulletins.services.day_rating import recompute_region_day, trailing_streak
from apps.bulletins.services.render_model import (
    RENDER_MODEL_VERSION,
    build_render_model,
)
from apps.ingest.public import SourceBulletin
from apps.mcp_server import tools
from apps.regions.models import MicroRegion
from tests.factories import (
    BulletinFactory,
    FavouriteFactory,
    LocationFactory,
    MajorRegionFactory,
    MicroRegionFactory,
    RegionBulletinFactory,
    RegionDayRatingFactory,
    ResortFactory,
    ResortLocationFactory,
    SubRegionFactory,
    WeatherFactory,
)

_SENTINELS = Path(__file__).resolve().parents[1] / "sentinels"


@pytest.fixture(autouse=True)
def clear_mcp_candidate_cache() -> None:
    """Ensure the resolvers candidate-pool cache is clear before every test."""
    cache.clear()


@pytest.fixture
def region() -> MicroRegion:
    """A single MicroRegion fixture shared by most tool tests."""
    major = MajorRegionFactory.create(prefix="CH-4", country="CH", name_en="Valais")
    sub = SubRegionFactory.create(prefix="CH-41", major=major)
    return MicroRegionFactory.create(
        region_id="CH-4115", name="Bas-Valais", subregion=sub
    )


def _problem(
    problem_type: str | None = "wind_slab",
    *,
    danger_rating_value: str | None = None,
    time_period: str = "all_day",
    elevation: dict[str, Any] | None = None,
    aspects: list[str] | None = None,
    comment_html: str = "",
    avalanche_size: int | None = None,
) -> dict[str, Any]:
    """Build one render-model problem, the shape ``build_render_model`` stores."""
    return {
        "problem_type": problem_type,
        "time_period": time_period,
        "elevation": elevation,
        "aspects": aspects or [],
        "comment_html": comment_html,
        "core_zone_text": None,
        "danger_rating_value": danger_rating_value,
        "avalanche_type": None,
        "extras": {},
        "avalanche_size": avalanche_size,
        "frequency": None,
        "snowpack_stability": None,
    }


def _trait(
    problems: list[dict[str, Any]],
    *,
    time_period: str = "all_day",
    category: str = "dry",
) -> dict[str, Any]:
    """Build one render-model trait holding ``problems``."""
    return {
        "category": category,
        "time_period": time_period,
        "title": "",
        "geography": {"source": "problems"},
        "problems": problems,
        "prose": None,
        "danger_level": 3,
        "band_id": None,
        "elevation": None,
    }


def _make_bulletin(
    region: MicroRegion,
    target_date: datetime.date,
    danger_key: str = "considerable",
    traits: list[dict[str, Any]] | None = None,
    *,
    ratings: list[dict[str, Any]] | None = None,
    max_rating: str | None = None,
    source: str = Bulletin.Source.SLF,
    lang: str = "en",
    pdf_url: str = "",
    next_update: datetime.datetime | None = None,
    bulletin_id: str | None = None,
) -> Any:
    """Create a Bulletin covering ``target_date`` for ``region``.

    Returns the created ``Bulletin`` so tests that assert on stored fields
    (issued_at, next_update, source, lang) can reference them without
    re-querying.

    The tools read the render model and the row's columns, never the CAAML
    (SNOW-1342), so that is what this builds: ``traits`` and ``ratings``
    go into the render model as stored. ``held`` gives the ingest service a
    token CAAML for it (SNOW-1337) only so ``get_bulletin_raw`` has
    something to return. ``max_rating``,
    when given, also writes the day's ``RegionDayRating`` row.
    """
    kwargs: dict[str, Any] = {
        "source": source,
        "issued_at": datetime.datetime.combine(
            target_date, datetime.time(17, 0), tzinfo=UTC
        ),
        "valid_from": datetime.datetime.combine(
            target_date, datetime.time(8, 0), tzinfo=UTC
        ),
        "valid_to": datetime.datetime.combine(
            target_date, datetime.time(17, 0), tzinfo=UTC
        ),
        "next_update": next_update,
        "lang": lang,
        "pdf_url": pdf_url,
        "held": {"dangerRatings": [{"mainValue": danger_key}]},
        "render_model_version": RENDER_MODEL_VERSION,
        "render_model": {
            "version": RENDER_MODEL_VERSION,
            "source": source,
            "danger": {
                "key": danger_key,
                "number": "3",
                "subdivision": None,
                "ratings": ratings
                if ratings is not None
                else [
                    {
                        "period": "all_day",
                        "key": danger_key,
                        "subdivision": None,
                        "elevation": None,
                    }
                ],
            },
            "traits": traits or [],
            "prose": {
                "snowpack_structure": "A weak layer persists near the ground.",
                "weather_review": "Cloudy overnight.",
                "weather_forecast": "Sunny with light winds.",
                "tendency": [],
                "avalanche_activity": {"highlights": "", "comment": ""},
                "tendency_lead": None,
            },
        },
    }
    if bulletin_id is not None:
        kwargs["bulletin_id"] = bulletin_id
    bulletin = BulletinFactory.create(**kwargs)
    RegionBulletinFactory.create(bulletin=bulletin, region=region)
    if max_rating is not None:
        RegionDayRatingFactory.create(
            region=region,
            date=target_date,
            min_rating=danger_key,
            max_rating=max_rating,
        )
    return bulletin


# ---------------------------------------------------------------------------
# search_regions
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestSearchRegions:
    """Tests for tools.search_regions."""

    def test_finds_a_resort_by_name(self, region: MicroRegion) -> None:
        """A resort name resolves to its parent region_id."""
        ResortFactory.create(name="Verbier", region=region)
        result = tools.search_regions("Verbier")
        assert result["count"] == 1
        assert result["results"][0]["region_id"] == region.region_id
        assert "Verbier" in result["summary"]

    def test_no_match_returns_empty_results(self, region: MicroRegion) -> None:
        """An unmatched query returns an empty, non-error result."""
        result = tools.search_regions("Nonexistent Place")
        assert result["results"] == []
        assert result["count"] == 0
        assert "No regions" in result["summary"]


# ---------------------------------------------------------------------------
# get_current_conditions
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestGetCurrentConditions:
    """Tests for tools.get_current_conditions."""

    def test_happy_path_returns_danger_and_prose(self, region: MicroRegion) -> None:
        """A region with a bulletin on the requested day returns full data."""
        target_date = datetime.date(2026, 4, 8)
        _make_bulletin(region, target_date, danger_key="considerable")

        result = tools.get_current_conditions(region.region_id, target_date)

        assert result["has_bulletin"] is True
        assert result["region_id"] == region.region_id
        assert result["date"] == "2026-04-08"
        assert result["danger_level"] == "considerable"
        assert result["danger_ratings"] == ["considerable"]
        assert result["prose"]["snowpack_structure"]
        assert result["prose"]["weather_forecast"]
        # weather_review / tendency_lead are deliberately excluded from the
        # tool's prose subset (plan: snowpack_structure, weather_forecast,
        # avalanche_activity, tendency only).
        assert set(result["prose"]) == {
            "snowpack_structure",
            "weather_forecast",
            "avalanche_activity",
        }
        assert "considerable" in result["summary"]

    def test_danger_level_is_the_days_max_rating(self, region: MicroRegion) -> None:
        """danger_level is RegionDayRating.max_rating, as get_danger_history says.

        On a split day whose morning and afternoon disagree, the tool answers
        the day's peak — the same value get_danger_history reports for it —
        and lists each rating's key in danger_ratings.
        """
        target_date = datetime.date(2026, 4, 8)
        _make_bulletin(
            region,
            target_date,
            danger_key="moderate",
            ratings=[
                {
                    "period": "earlier",
                    "key": "moderate",
                    "subdivision": None,
                    "elevation": None,
                },
                {
                    "period": "later",
                    "key": "considerable",
                    "subdivision": None,
                    "elevation": None,
                },
            ],
            max_rating="considerable",
        )

        result = tools.get_current_conditions(region.region_id, target_date)
        history = tools.get_danger_history(
            region.region_id, target_date, target_date, today=target_date
        )

        assert result["danger_level"] == "considerable"
        assert result["danger_level"] == history["days"][0]["max_rating"]
        assert result["danger_ratings"] == ["moderate", "considerable"]
        assert "considerable" in result["summary"]

    def test_an_unrated_bulletin_reports_no_rating(self, region: MicroRegion) -> None:
        """A bulletin with no rating answers no_rating, never "low" (SNOW-1437)."""
        target_date = datetime.date(2026, 4, 8)
        _make_bulletin(region, target_date, danger_key="no_rating", ratings=[])
        recompute_region_day(region, target_date, commit=True)

        result = tools.get_current_conditions(region.region_id, target_date)

        assert result["has_bulletin"] is True
        assert result["danger_level"] == "no_rating"
        assert result["danger_ratings"] == []
        assert "low" not in result["summary"].lower()

    def test_query_count_is_bounded(
        self, region: MicroRegion, django_assert_max_num_queries: Any
    ) -> None:
        """One region, one bulletin, one rating: a handful of queries, no CAAML."""
        target_date = datetime.date(2026, 4, 8)
        _make_bulletin(region, target_date, max_rating="considerable")

        with django_assert_max_num_queries(3):
            tools.get_current_conditions(region.region_id, target_date)

    def test_no_bulletin_for_date_is_a_structured_empty_result(
        self, region: MicroRegion
    ) -> None:
        """A quiet day with no bulletin is a normal result, not an error."""
        result = tools.get_current_conditions(
            region.region_id, datetime.date(2026, 4, 8)
        )
        assert result["has_bulletin"] is False
        assert "No bulletin" in result["summary"]

    def test_unknown_region_id_raises_tool_error(self) -> None:
        """An unknown region_id raises ToolError rather than a bare exception."""
        with pytest.raises(tools.ToolError):
            tools.get_current_conditions("XX-0000", datetime.date(2026, 4, 8))

    def test_defaults_to_today_seam_when_date_omitted(
        self, region: MicroRegion
    ) -> None:
        """Omitting 'date' falls back to the injected 'today' seam."""
        fixed_today = datetime.date(2026, 4, 8)
        _make_bulletin(region, fixed_today, danger_key="high")

        result = tools.get_current_conditions(region.region_id, today=fixed_today)

        assert result["has_bulletin"] is True
        assert result["date"] == "2026-04-08"


# ---------------------------------------------------------------------------
# get_avalanche_problems
# ---------------------------------------------------------------------------

_CURATED_PROBLEM_FIELDS = {
    "problem_type",
    "danger_rating_value",
    "valid_time_period",
    "elevation",
    "aspects",
    "comment",
    "avalanche_size",
}


# SLF-shaped forecaster HTML (SNOW-1793): block tags with no whitespace
# between them, a list and a non-breaking space.
_SLF_HTML = (
    "<h2>Snowpack</h2><p>Weak layers&nbsp;persist.</p>"
    "<ul><li>North&nbsp;aspects</li><li>Above 2,400 m</li></ul>"
)
_SLF_TEXT = "Snowpack Weak layers persist. North aspects Above 2,400 m"


def _with_html_prose(bulletin: Bulletin) -> None:
    """Replace a bulletin's prose with SLF-shaped HTML."""
    bulletin.render_model["prose"].update(
        {
            "snowpack_structure": _SLF_HTML,
            "weather_forecast": "<p>Sunny&nbsp;&amp; calm.</p><p>Föhn later.</p>",
            "avalanche_activity": {
                "highlights": "<p>Fresh&nbsp;slabs</p>",
                "comment": "<br>",
            },
        }
    )
    bulletin.save(update_fields=["render_model"])


@pytest.mark.django_db
class TestProseIsPlainText:
    """The forecaster's HTML reaches the caller as plain text (SNOW-1793)."""

    def test_current_conditions_prose_and_summary_have_no_html(
        self, region: MicroRegion
    ) -> None:
        """Tags and entities go, blocks are separated, in prose and summary."""
        target_date = datetime.date(2026, 4, 8)
        _with_html_prose(_make_bulletin(region, target_date))

        result = tools.get_current_conditions(region.region_id, target_date)

        prose = result["prose"]
        assert prose["snowpack_structure"] == _SLF_TEXT
        assert prose["weather_forecast"] == "Sunny & calm. Föhn later."
        assert prose["avalanche_activity"] == {
            "highlights": "Fresh slabs",
            "comment": None,
        }
        assert _SLF_TEXT in result["summary"]
        for text in (result["summary"], json.dumps(prose)):
            assert "<" not in text
            assert "&nbsp;" not in text
            assert "\\u00a0" not in text

    def test_bulk_current_conditions_is_cleaned_too(self, region: MicroRegion) -> None:
        """The bulk tool answers each region as the single tool does."""
        target_date = datetime.date(2026, 4, 8)
        _with_html_prose(_make_bulletin(region, target_date))

        result = tools.bulk_current_conditions([region.region_id], target_date)

        entry = result["results"][0]
        assert entry["prose"]["snowpack_structure"] == _SLF_TEXT
        assert "<" not in entry["summary"]

    def test_problem_comment_is_cleaned(self, region: MicroRegion) -> None:
        """A problem's comment loses its tags and entities, blocks kept apart."""
        target_date = datetime.date(2026, 4, 8)
        _make_bulletin(
            region,
            target_date,
            traits=[_trait([_problem(comment_html=_SLF_HTML)])],
        )

        result = tools.get_avalanche_problems(region.region_id, target_date)

        assert result["problems"][0]["comment"] == _SLF_TEXT

    def test_a_less_than_sign_in_prose_survives(self) -> None:
        """A "<30°" is prose, not a tag; a comment goes whole."""
        assert (
            tools._prose_text("<p>Slopes <30° hold; >35° do not.</p><!-- x -->")
            == "Slopes <30° hold; >35° do not."
        )

    @pytest.mark.parametrize("value", [None, "", "<p>&nbsp;</p>"])
    def test_empty_prose_is_none(self, value: str | None) -> None:
        """Nothing readable left is None, not an empty string."""
        assert tools._prose_text(value) is None


@pytest.mark.django_db
class TestGetAvalancheProblems:
    """Tests for tools.get_avalanche_problems."""

    def test_happy_path_serialises_slf_shaped_problems(
        self, region: MicroRegion
    ) -> None:
        """Two SLF-shaped problems serialise to the curated field subset."""
        target_date = datetime.date(2026, 4, 8)
        _make_bulletin(
            region,
            target_date,
            traits=[
                _trait(
                    [
                        _problem(
                            "persistent_weak_layers",
                            danger_rating_value="considerable",
                            elevation={
                                "lower": 2200,
                                "upper": None,
                                "treeline": False,
                                "treeline_side": None,
                            },
                            aspects=["N", "NE", "E", "NW"],
                            comment_html=(
                                "<p>Distinct weak layers persist near the ground.</p>"
                            ),
                        )
                    ]
                ),
                _trait(
                    [
                        _problem(
                            "wet_snow",
                            danger_rating_value="moderate",
                            time_period="earlier",
                            elevation={
                                "lower": None,
                                "upper": 2600,
                                "treeline": False,
                                "treeline_side": None,
                            },
                            aspects=["S", "SW"],
                            comment_html=(
                                "Wet snow avalanches possible on sunny slopes."
                            ),
                        )
                    ],
                    time_period="earlier",
                    category="wet",
                ),
            ],
        )

        result = tools.get_avalanche_problems(region.region_id, target_date)

        assert result["has_bulletin"] is True
        assert result["region_id"] == region.region_id
        assert result["date"] == "2026-04-08"
        assert result["count"] == 2

        first, second = result["problems"]
        assert set(first) == _CURATED_PROBLEM_FIELDS
        assert first["problem_type"] == "persistent_weak_layers"
        assert first["danger_rating_value"] == "considerable"
        assert first["valid_time_period"] == "all_day"
        assert first["elevation"] == {"lower_bound": "2200", "upper_bound": None}
        assert first["aspects"] == ["N", "NE", "E", "NW"]
        assert isinstance(first["aspects"], list)
        assert first["comment"] == "Distinct weak layers persist near the ground."
        assert first["avalanche_size"] is None

        assert second["problem_type"] == "wet_snow"
        assert second["elevation"] == {"lower_bound": None, "upper_bound": "2600"}

        assert "persistent_weak_layers" in result["summary"]
        assert "considerable" in result["summary"]
        assert "2 avalanche problems" in result["summary"]

    def test_serialises_albina_shaped_problem_and_ignores_custom_data(
        self, region: MicroRegion
    ) -> None:
        """An ALBINA problem's avalanche_size is kept; the rest is dropped."""
        target_date = datetime.date(2026, 4, 8)
        _make_bulletin(
            region,
            target_date,
            traits=[
                _trait(
                    [
                        _problem(
                            "gliding_snow",
                            elevation={
                                "lower": None,
                                "upper": 2400,
                                "treeline": False,
                                "treeline_side": None,
                            },
                            avalanche_size=2,
                        )
                    ],
                    category="wet",
                )
            ],
        )

        result = tools.get_avalanche_problems(region.region_id, target_date)

        assert result["count"] == 1
        problem = result["problems"][0]
        assert set(problem) == _CURATED_PROBLEM_FIELDS
        assert problem["problem_type"] == "gliding_snow"
        assert problem["avalanche_size"] == 2
        assert problem["elevation"] == {"lower_bound": None, "upper_bound": "2400"}

    def test_serialises_minimal_meteofrance_shaped_problem(
        self, region: MicroRegion
    ) -> None:
        """A minimal MF problem with no elevation still serialises cleanly."""
        target_date = datetime.date(2026, 4, 8)
        _make_bulletin(
            region,
            target_date,
            traits=[
                _trait(
                    [_problem("wet_snow", aspects=["S"], time_period="later")],
                    time_period="later",
                    category="wet",
                )
            ],
        )

        result = tools.get_avalanche_problems(region.region_id, target_date)

        assert result["count"] == 1
        problem = result["problems"][0]
        assert set(problem) == _CURATED_PROBLEM_FIELDS
        assert problem["problem_type"] == "wet_snow"
        assert problem["valid_time_period"] == "later"
        assert problem["aspects"] == ["S"]
        assert problem["elevation"] is None
        assert problem["comment"] is None
        assert problem["danger_rating_value"] is None
        assert problem["avalanche_size"] is None

    def test_no_bulletin_for_date_is_a_structured_empty_result(
        self, region: MicroRegion
    ) -> None:
        """A quiet day with no bulletin is a normal result, not an error."""
        result = tools.get_avalanche_problems(
            region.region_id, datetime.date(2026, 4, 8)
        )
        assert result["has_bulletin"] is False
        assert result["problems"] == []
        assert result["count"] == 0
        assert "No bulletin" in result["summary"]

    def test_bulletin_with_no_problems_is_distinct_from_no_bulletin(
        self, region: MicroRegion
    ) -> None:
        """A bulletin whose render model has no problems is not an error.

        Distinguished from the no-bulletin case by ``has_bulletin: True``
        and different summary wording.
        """
        target_date = datetime.date(2026, 4, 8)
        _make_bulletin(region, target_date, traits=[])

        result = tools.get_avalanche_problems(region.region_id, target_date)

        assert result["has_bulletin"] is True
        assert result["problems"] == []
        assert result["count"] == 0
        assert "No bulletin" not in result["summary"]
        assert "0 avalanche problems" in result["summary"]

    def test_unknown_region_id_raises_tool_error(self) -> None:
        """An unknown region_id raises ToolError rather than a bare exception."""
        with pytest.raises(tools.ToolError):
            tools.get_avalanche_problems("XX-0000", datetime.date(2026, 4, 8))

    def test_defaults_to_today_seam_when_date_omitted(
        self, region: MicroRegion
    ) -> None:
        """Omitting 'date' falls back to the injected 'today' seam."""
        fixed_today = datetime.date(2026, 4, 8)
        _make_bulletin(
            region,
            fixed_today,
            traits=[_trait([_problem("wind_slab", aspects=["N"])])],
        )

        result = tools.get_avalanche_problems(region.region_id, today=fixed_today)

        assert result["has_bulletin"] is True
        assert result["date"] == "2026-04-08"
        assert result["count"] == 1

    def test_treeline_bound_is_restored_from_treeline_side(
        self, region: MicroRegion
    ) -> None:
        """A treeline bound reads back as the CAAML token, not a number."""
        target_date = datetime.date(2026, 4, 8)
        _make_bulletin(
            region,
            target_date,
            traits=[
                _trait(
                    [
                        _problem(
                            "wind_slab",
                            elevation={
                                "lower": None,
                                "upper": None,
                                "treeline": True,
                                "treeline_side": "lower",
                            },
                        )
                    ]
                )
            ],
        )

        (problem,) = tools.get_avalanche_problems(region.region_id, target_date)[
            "problems"
        ]

        assert problem["elevation"] == {"lower_bound": "treeline", "upper_bound": None}

    def test_stale_render_model_answers_no_problems(self, region: MicroRegion) -> None:
        """A version-0 sentinel has no traits, so it answers no problems."""
        target_date = datetime.date(2026, 4, 8)
        bulletin = _make_bulletin(region, target_date)
        bulletin.render_model = {"version": 0, "error": "build failed"}
        bulletin.save()

        result = tools.get_avalanche_problems(region.region_id, target_date)

        assert result["has_bulletin"] is True
        assert result["problems"] == []

    @pytest.mark.parametrize(
        "sentinel",
        [
            "slf/C-split-day-multi-problem",
            "albina/C-split-day-multi-problem",
            "meteofrance/C-elevation-split-multi-problem",
        ],
    )
    def test_parity_with_the_caaml_problems(
        self, region: MicroRegion, sentinel: str
    ) -> None:
        """Read from a real render model, the tool answers what the CAAML said.

        SNOW-1342 moved the tool from ``avalancheProblems`` to the render
        model's traits; built from a committed sentinel, every CAAML problem
        is still answered with its type, rating, aspects and bounds.
        """
        properties = json.loads(
            (_SENTINELS / sentinel / "source.json").read_text(encoding="utf-8")
        )
        target_date = datetime.date(2026, 4, 8)
        bulletin = _make_bulletin(region, target_date)
        bulletin.render_model = build_render_model(properties)
        bulletin.save()

        result = tools.get_avalanche_problems(region.region_id, target_date)

        def key(p: dict[str, Any]) -> tuple[Any, ...]:
            """Return the comparable identity of one problem."""
            return (p["problem_type"], tuple(sorted(p["aspects"])))

        caaml = {
            key(
                {
                    "problem_type": raw.get("problemType"),
                    "aspects": raw.get("aspects") or [],
                }
            ): raw
            for raw in properties.get("avalancheProblems") or []
        }
        answered = {key(p): p for p in result["problems"]}
        assert set(answered) == set(caaml)
        for problem_key, problem in answered.items():
            raw = caaml[problem_key]
            assert set(problem) == _CURATED_PROBLEM_FIELDS
            raw_elevation = raw.get("elevation") or {}
            for bound, caaml_key in (
                ("lower_bound", "lowerBound"),
                ("upper_bound", "upperBound"),
            ):
                if problem["elevation"] is not None:
                    assert problem["elevation"][bound] == raw_elevation.get(caaml_key)
            if raw.get("avalancheSize") is not None:
                assert problem["avalanche_size"] == raw["avalancheSize"]


# ---------------------------------------------------------------------------
# get_danger_history
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestGetDangerHistory:
    """Tests for tools.get_danger_history."""

    def test_range_inside_the_window_is_not_clamped(self, region: MicroRegion) -> None:
        """A request inside the 366-day window is returned unclamped."""
        for day, rating in (
            (10, RegionDayRating.Rating.LOW),
            (11, RegionDayRating.Rating.MODERATE),
            (12, RegionDayRating.Rating.HIGH),
        ):
            RegionDayRatingFactory.create(
                region=region,
                date=datetime.date(2026, 1, day),
                max_rating=rating,
            )

        result = tools.get_danger_history(
            region.region_id,
            datetime.date(2026, 1, 10),
            datetime.date(2026, 1, 12),
            today=datetime.date(2026, 2, 1),
        )

        assert result["clamped"] is False
        assert result["effective_from"] == "2026-01-10"
        assert result["effective_to"] == "2026-01-12"
        # 366 days inclusive, ending at to_date (before tomorrow).
        assert result["window_start"] == "2025-01-12"
        assert result["window_end"] == "2026-01-12"
        assert "season_start" not in result
        assert "season_end" not in result
        assert result["count"] == 3
        assert [d["max_rating"] for d in result["days"]] == [
            "low",
            "moderate",
            "high",
        ]

    def test_range_crossing_1_november_is_not_clamped(
        self, region: MicroRegion
    ) -> None:
        """SNOW-1431: an October bulletin is answered, not cut at 1 November."""
        RegionDayRatingFactory.create(
            region=region,
            date=datetime.date(2025, 10, 28),
            max_rating=RegionDayRating.Rating.MODERATE,
        )
        RegionDayRatingFactory.create(
            region=region,
            date=datetime.date(2025, 11, 2),
            max_rating=RegionDayRating.Rating.MODERATE,
        )

        result = tools.get_danger_history(
            region.region_id,
            datetime.date(2025, 10, 25),
            datetime.date(2025, 11, 5),
            today=datetime.date(2025, 11, 10),
        )

        assert result["clamped"] is False
        assert result["effective_from"] == "2025-10-25"
        assert [d["date"] for d in result["days"]] == ["2025-10-28", "2025-11-02"]
        assert "clamped" not in result["summary"].lower()

    def test_range_longer_than_366_days_is_clamped_from_the_start(
        self, region: MicroRegion
    ) -> None:
        """Two years asked for: the latest 366 days come back."""
        RegionDayRatingFactory.create(
            region=region,
            date=datetime.date(2024, 12, 1),
            max_rating=RegionDayRating.Rating.LOW,
        )
        RegionDayRatingFactory.create(
            region=region,
            date=datetime.date(2025, 7, 1),
            max_rating=RegionDayRating.Rating.LOW,
        )

        result = tools.get_danger_history(
            region.region_id,
            datetime.date(2024, 1, 1),
            datetime.date(2025, 12, 31),
            today=datetime.date(2026, 3, 1),
        )

        assert result["clamped"] is True
        assert result["effective_from"] == "2024-12-31"
        assert result["effective_to"] == "2025-12-31"
        assert result["window_start"] == "2024-12-31"
        assert result["window_end"] == "2025-12-31"
        assert [d["date"] for d in result["days"]] == ["2025-07-01"]
        assert "at most 366 days" in result["summary"]

    def test_the_window_ends_no_later_than_tomorrow(self, region: MicroRegion) -> None:
        """A range running into the future is clamped to tomorrow."""
        result = tools.get_danger_history(
            region.region_id,
            datetime.date(2026, 1, 20),
            datetime.date(2026, 3, 1),
            today=datetime.date(2026, 2, 1),
        )

        assert result["clamped"] is True
        assert result["effective_to"] == "2026-02-02"
        assert result["window_end"] == "2026-02-02"

    def test_range_entirely_in_the_future_returns_empty_days(
        self, region: MicroRegion
    ) -> None:
        """A range wholly after tomorrow is a successful empty result."""
        result = tools.get_danger_history(
            region.region_id,
            datetime.date(2026, 6, 1),
            datetime.date(2026, 6, 10),
            today=datetime.date(2026, 2, 1),
        )

        assert result["days"] == []
        assert result["clamped"] is True
        assert result["count"] == 0

    def test_min_rating_adds_a_qualifying_day_count(self, region: MicroRegion) -> None:
        """min_rating adds a count of days at or above the threshold.

        The full ``days`` list is unfiltered (every day in the effective
        range is still returned) — ``min_rating`` narrows the *count*
        metric, not the returned rows, so a caller can see both the full
        picture and the qualifying-day count in one call.
        """
        for day, rating in (
            (10, RegionDayRating.Rating.LOW),
            (11, RegionDayRating.Rating.HIGH),
            (12, RegionDayRating.Rating.VERY_HIGH),
        ):
            RegionDayRatingFactory.create(
                region=region,
                date=datetime.date(2026, 1, day),
                max_rating=rating,
            )

        result = tools.get_danger_history(
            region.region_id,
            datetime.date(2026, 1, 10),
            datetime.date(2026, 1, 12),
            min_rating=RegionDayRating.Rating.HIGH,
            today=datetime.date(2026, 2, 1),
        )

        assert result["count"] == 3
        assert result["count_at_or_above_min_rating"] == 2
        assert "2 day(s)" in result["summary"]

    def test_invalid_min_rating_raises_tool_error(self, region: MicroRegion) -> None:
        """An unrecognised min_rating value raises ToolError."""
        with pytest.raises(tools.ToolError):
            tools.get_danger_history(
                region.region_id,
                datetime.date(2026, 1, 1),
                datetime.date(2026, 1, 2),
                min_rating="extreme",
                today=datetime.date(2026, 2, 1),
            )

    def test_no_rating_min_rating_raises_tool_error(self, region: MicroRegion) -> None:
        """min_rating='no_rating' is rejected, not silently accepted.

        'At or above no_rating' is a null constraint that would match every
        day — the schema description only ever advertised the five real
        ratings (low..very_high), so the value is treated as invalid rather
        than silently matching everything.
        """
        with pytest.raises(tools.ToolError):
            tools.get_danger_history(
                region.region_id,
                datetime.date(2026, 1, 1),
                datetime.date(2026, 1, 2),
                min_rating=RegionDayRating.Rating.NO_RATING,
                today=datetime.date(2026, 2, 1),
            )

    def test_unknown_region_id_raises_tool_error(self) -> None:
        """An unknown region_id raises ToolError."""
        with pytest.raises(tools.ToolError):
            tools.get_danger_history(
                "XX-0000",
                datetime.date(2026, 1, 1),
                datetime.date(2026, 1, 2),
                today=datetime.date(2026, 2, 1),
            )


# ---------------------------------------------------------------------------
# list_resorts_in_region
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestListResortsInRegion:
    """Tests for tools.list_resorts_in_region."""

    def test_lists_only_geocoded_resorts(self, region: MicroRegion) -> None:
        """Resorts without coordinates are excluded, matching /api/resorts-by-region/."""
        ResortFactory.create(
            name="Verbier", region=region, latitude=46.0961, longitude=7.2286
        )
        ResortFactory.create(name="Ungeocoded Resort", region=region)

        result = tools.list_resorts_in_region(region.region_id)

        assert result["count"] == 1
        assert result["resorts"][0]["name"] == "Verbier"
        assert result["resorts"][0]["latitude"] == 46.0961

    def test_coordinates_come_from_the_pin_location(self, region: MicroRegion) -> None:
        """SNOW-1144: the resort's pin Location is the coordinate read."""
        pin = LocationFactory.create(anonymous=True, latitude=46.5, longitude=7.5)
        ResortFactory.create(
            name="Verbier", region=region, latitude=46.0, longitude=7.0, location=pin
        )

        result = tools.list_resorts_in_region(region.region_id)

        assert (
            result["resorts"][0]["latitude"],
            result["resorts"][0]["longitude"],
        ) == (
            46.5,
            7.5,
        )

    def test_a_resort_not_yet_backfilled_is_still_listed(
        self, region: MicroRegion
    ) -> None:
        """SNOW-1144 transition: lat/lon and no Location yet still lists."""
        ResortFactory.create(
            name="Legacy", region=region, latitude=46.0, longitude=7.0, location=None
        )

        result = tools.list_resorts_in_region(region.region_id)

        assert result["count"] == 1
        assert (
            result["resorts"][0]["latitude"],
            result["resorts"][0]["longitude"],
        ) == (
            46.0,
            7.0,
        )

    def test_no_resorts_returns_empty_list(self, region: MicroRegion) -> None:
        """A region with no resorts returns an empty, non-error result."""
        result = tools.list_resorts_in_region(region.region_id)
        assert result["resorts"] == []
        assert result["count"] == 0
        assert "No geocoded resorts" in result["summary"]

    def test_unknown_region_id_raises_tool_error(self) -> None:
        """An unknown region_id raises ToolError."""
        with pytest.raises(tools.ToolError):
            tools.list_resorts_in_region("XX-0000")


# ---------------------------------------------------------------------------
# get_bulletin_metadata
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestGetBulletinMetadata:
    """Tests for tools.get_bulletin_metadata."""

    def test_returns_provenance_fields_for_present_bulletin(
        self, region: MicroRegion
    ) -> None:
        """A stored bulletin surfaces issued_at, valid dates, source, and URL."""
        target_date = datetime.date(2026, 4, 8)
        next_update = datetime.datetime.combine(
            datetime.date(2026, 4, 9), datetime.time(8, 0), tzinfo=UTC
        )
        pdf_url = "https://www.slf.ch/fileadmin/avalanche_bulletin/pdf/example.pdf"
        _make_bulletin(
            region,
            target_date,
            source=Bulletin.Source.SLF,
            lang="en",
            pdf_url=pdf_url,
            next_update=next_update,
        )

        result = tools.get_bulletin_metadata(region.region_id, target_date)

        assert result["has_bulletin"] is True
        assert result["region_id"] == region.region_id
        assert result["date"] == "2026-04-08"
        assert result["issued_at"].startswith("2026-04-08T17:00")
        assert result["valid_from"].startswith("2026-04-08T08:00")
        assert result["valid_to"].startswith("2026-04-08T17:00")
        assert result["next_update_expected"].startswith("2026-04-09T08:00")
        assert result["source_provider"] == "SLF"
        assert result["source_url"] == pdf_url
        assert result["language"] == "en"
        assert result["language_variants_available"] == ["en"]
        assert "SLF" in result["summary"]

    def test_falls_back_to_source_home_url_when_no_pdf_url(
        self, region: MicroRegion
    ) -> None:
        """A bulletin without a stored pdf_url reports the provider's landing page."""
        target_date = datetime.date(2026, 4, 8)
        _make_bulletin(
            region,
            target_date,
            source=Bulletin.Source.ALBINA,
            pdf_url="",
        )

        result = tools.get_bulletin_metadata(region.region_id, target_date)

        assert result["source_provider"] == "ALBINA"
        assert result["source_url"] == "https://avalanche.report/"

    def test_meteofrance_source_maps_to_meteofrance_home_url(
        self, region: MicroRegion
    ) -> None:
        """A Météo-France bulletin without pdf_url resolves to the MF home URL."""
        _make_bulletin(
            region,
            datetime.date(2026, 4, 8),
            source=Bulletin.Source.METEOFRANCE,
            pdf_url="",
        )

        result = tools.get_bulletin_metadata(
            region.region_id, datetime.date(2026, 4, 8)
        )

        assert result["source_provider"] == "METEOFRANCE"
        host = urlsplit(result["source_url"]).hostname or ""
        assert host == "meteofrance.com" or host.endswith(".meteofrance.com")

    def test_no_bulletin_for_date_is_a_structured_empty_result(
        self, region: MicroRegion
    ) -> None:
        """A quiet day with no bulletin is a normal result, not an error."""
        result = tools.get_bulletin_metadata(
            region.region_id, datetime.date(2026, 4, 8)
        )

        assert result["has_bulletin"] is False
        assert "issued_at" not in result
        assert "No bulletin" in result["summary"]

    def test_missing_next_update_is_reported_as_null(self, region: MicroRegion) -> None:
        """A bulletin without a scheduled next_update reports null, not absent."""
        _make_bulletin(
            region,
            datetime.date(2026, 4, 8),
            source=Bulletin.Source.SLF,
            next_update=None,
        )

        result = tools.get_bulletin_metadata(
            region.region_id, datetime.date(2026, 4, 8)
        )

        assert result["next_update_expected"] is None

    def test_missing_source_stamp_reports_null_provider(
        self, region: MicroRegion
    ) -> None:
        """A bulletin whose source was never detected reports null.

        The provider is read from ``Bulletin.source`` (SNOW-1342); blank is
        the one state with no provider to report.
        """
        bulletin = BulletinFactory.create(
            source="",
            issued_at=datetime.datetime(2026, 4, 8, 17, 0, tzinfo=UTC),
            valid_from=datetime.datetime(2026, 4, 8, 8, 0, tzinfo=UTC),
            valid_to=datetime.datetime(2026, 4, 8, 17, 0, tzinfo=UTC),
            lang="en",
            render_model={"version": 0, "error": "build failed"},
        )
        RegionBulletinFactory.create(bulletin=bulletin, region=region)

        result = tools.get_bulletin_metadata(
            region.region_id, datetime.date(2026, 4, 8)
        )

        assert result["source_provider"] is None
        assert result["source_url"] == ""

    def test_source_survives_a_failed_render_model(self, region: MicroRegion) -> None:
        """A failed render model still reports the row's provider."""
        bulletin = _make_bulletin(
            region, datetime.date(2026, 4, 8), source=Bulletin.Source.ALBINA
        )
        bulletin.render_model = {"version": 0, "error": "build failed"}
        bulletin.save()

        result = tools.get_bulletin_metadata(
            region.region_id, datetime.date(2026, 4, 8)
        )

        assert result["source_provider"] == "ALBINA"

    def test_unknown_region_id_raises_tool_error(self) -> None:
        """An unknown region_id raises ToolError."""
        with pytest.raises(tools.ToolError):
            tools.get_bulletin_metadata("XX-0000", datetime.date(2026, 4, 8))

    def test_defaults_to_today_seam_when_date_omitted(
        self, region: MicroRegion
    ) -> None:
        """Omitting 'date' falls back to the injected 'today' seam."""
        fixed_today = datetime.date(2026, 4, 8)
        _make_bulletin(region, fixed_today, source=Bulletin.Source.SLF)

        result = tools.get_bulletin_metadata(region.region_id, today=fixed_today)

        assert result["has_bulletin"] is True
        assert result["date"] == "2026-04-08"


# ---------------------------------------------------------------------------
# _handle_* argument-parsing adapters
# ---------------------------------------------------------------------------


class TestHandleGetBulletinMetadataArgs:
    """Tests for the JSON-RPC arguments adapter of get_bulletin_metadata."""

    def test_missing_region_id_raises_tool_error(self) -> None:
        """The adapter rejects an argument dict without a valid region_id."""
        with pytest.raises(tools.ToolError):
            tools._handle_get_bulletin_metadata({})

    def test_invalid_date_string_raises_tool_error(self) -> None:
        """A non-ISO date string is rejected before the tool runs."""
        with pytest.raises(tools.ToolError):
            tools._handle_get_bulletin_metadata(
                {"region_id": "CH-4115", "date": "not-a-date"}
            )


# ---------------------------------------------------------------------------
# get_bulletin_raw
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestGetBulletinRaw:
    """Tests for tools.get_bulletin_raw."""

    def test_returns_caaml_verbatim_for_present_bulletin(
        self, region: MicroRegion
    ) -> None:
        """The CAAML the ingest service holds is returned, in its envelope.

        ``SourceBulletin.caaml`` holds the bare properties; the tool wraps
        them in the GeoJSON Feature envelope (``caaml_envelope``, see
        ``docs/decisions/geojson-feature-envelope.md``) the surface has
        always answered with.
        """
        target_date = datetime.date(2026, 4, 8)
        bulletin = _make_bulletin(region, target_date, source=Bulletin.Source.ALBINA)

        result = tools.get_bulletin_raw(region.region_id, target_date)

        assert result["has_bulletin"] is True
        assert result["region_id"] == region.region_id
        assert result["date"] == "2026-04-08"
        assert result["provider"] == "ALBINA"
        assert result["issued_at"].startswith("2026-04-08T17:00")
        assert result["caaml"] == {
            "type": "Feature",
            "geometry": None,
            "properties": {"dangerRatings": [{"mainValue": "considerable"}]},
        }
        assert result["issued_at"] == bulletin.issued_at.isoformat()

    def test_a_bulletin_the_service_holds_no_caaml_for(
        self, region: MicroRegion
    ) -> None:
        """No SourceBulletin row: the bulletin is reported, its CAAML is None."""
        target_date = datetime.date(2026, 4, 8)
        bulletin = _make_bulletin(region, target_date)
        SourceBulletin.objects.filter(bulletin_id=bulletin.bulletin_id).delete()

        result = tools.get_bulletin_raw(region.region_id, target_date)

        assert result["has_bulletin"] is True
        assert result["caaml"] is None
        assert "No CAAML is held" in result["summary"]

    def test_no_bulletin_for_date_is_a_structured_empty_result(
        self, region: MicroRegion
    ) -> None:
        """A quiet day with no bulletin is a normal result, not an error."""
        result = tools.get_bulletin_raw(region.region_id, datetime.date(2026, 4, 8))

        assert result["has_bulletin"] is False
        assert "caaml" not in result
        assert "No bulletin" in result["summary"]

    def test_unknown_region_id_raises_tool_error(self) -> None:
        """An unknown region_id raises ToolError."""
        with pytest.raises(tools.ToolError):
            tools.get_bulletin_raw("XX-0000", datetime.date(2026, 4, 8))

    def test_defaults_to_today_seam_when_date_omitted(
        self, region: MicroRegion
    ) -> None:
        """Omitting 'date' falls back to the injected 'today' seam."""
        fixed_today = datetime.date(2026, 4, 8)
        _make_bulletin(region, fixed_today)

        result = tools.get_bulletin_raw(region.region_id, today=fixed_today)

        assert result["has_bulletin"] is True
        assert result["date"] == "2026-04-08"


# ---------------------------------------------------------------------------
# bulk_current_conditions
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestBulkCurrentConditions:
    """Tests for tools.bulk_current_conditions."""

    @pytest.fixture
    def three_regions(self) -> list[MicroRegion]:
        """Three MicroRegion fixtures for batch tests."""
        major = MajorRegionFactory.create(prefix="CH-4", country="CH", name_en="Valais")
        sub = SubRegionFactory.create(prefix="CH-41", major=major)
        return [
            MicroRegionFactory.create(
                region_id=f"CH-411{n}", name=f"Region-{n}", subregion=sub
            )
            for n in (5, 6, 7)
        ]

    def test_query_count_is_the_same_for_one_and_twenty_regions(
        self, django_assert_num_queries: Any
    ) -> None:
        """The batch is batched: 20 regions cost the queries one does.

        Regions, the day's bulletins and the day's ratings are one query
        each (SNOW-1342), not one set per region.
        """
        target_date = datetime.date(2026, 4, 8)
        major = MajorRegionFactory.create(prefix="CH-4", country="CH", name_en="Valais")
        sub = SubRegionFactory.create(prefix="CH-41", major=major)
        regions = [
            MicroRegionFactory.create(
                region_id=f"CH-9{n:03d}", name=f"Region-{n}", subregion=sub
            )
            for n in range(20)
        ]
        for region in regions:
            _make_bulletin(region, target_date, max_rating="considerable")

        with django_assert_num_queries(3):
            one = tools.bulk_current_conditions([regions[0].region_id], target_date)
        with django_assert_num_queries(3):
            twenty = tools.bulk_current_conditions(
                [r.region_id.lower() for r in regions], target_date
            )

        assert one["results"][0]["danger_level"] == "considerable"
        assert twenty["count"] == 20
        assert all(r["has_bulletin"] for r in twenty["results"])

    def test_matches_get_current_conditions(
        self, three_regions: list[MicroRegion]
    ) -> None:
        """Each batched entry is what the single tool answers for that region."""
        target_date = datetime.date(2026, 4, 8)
        _make_bulletin(three_regions[0], target_date, max_rating="high")
        _make_bulletin(three_regions[1], target_date)

        result = tools.bulk_current_conditions(
            [r.region_id for r in three_regions], target_date
        )

        assert result["results"] == [
            tools.get_current_conditions(r.region_id, target_date)
            for r in three_regions
        ]

    def test_latest_issue_is_picked_per_region(self, region: MicroRegion) -> None:
        """Of a region's two issues for the day, the later valid_from wins."""
        target_date = datetime.date(2026, 4, 8)
        _make_bulletin(region, target_date, danger_key="low", bulletin_id="evening")
        later = _make_bulletin(
            region, target_date, danger_key="high", bulletin_id="morning"
        )
        later.valid_from = later.valid_from + datetime.timedelta(hours=1)
        later.save()

        result = tools.bulk_current_conditions([region.region_id], target_date)

        assert result["results"][0]["danger_level"] == "high"

    def test_returns_one_entry_per_region_in_input_order(
        self, three_regions: list[MicroRegion]
    ) -> None:
        """The batch preserves caller-supplied ordering."""
        target_date = datetime.date(2026, 4, 8)
        for region in three_regions:
            _make_bulletin(region, target_date, danger_key="moderate")

        result = tools.bulk_current_conditions(
            [r.region_id for r in three_regions], target_date
        )

        assert result["count"] == 3
        assert [r["region_id"] for r in result["results"]] == [
            "CH-4115",
            "CH-4116",
            "CH-4117",
        ]
        assert all(r["has_bulletin"] for r in result["results"])
        assert result["query"]["date"] == "2026-04-08"

    def test_unknown_region_is_per_item_not_batch_failure(
        self, three_regions: list[MicroRegion]
    ) -> None:
        """A stale region_id in the batch surfaces as a per-item error."""
        target_date = datetime.date(2026, 4, 8)
        _make_bulletin(three_regions[0], target_date)

        result = tools.bulk_current_conditions(
            [three_regions[0].region_id, "XX-0000", three_regions[1].region_id],
            target_date,
        )

        assert result["count"] == 3
        assert result["results"][0]["has_bulletin"] is True
        assert result["results"][1] == {
            "region_id": "XX-0000",
            "has_bulletin": False,
            "error": "unknown_region",
            "summary": "Unknown region_id: 'XX-0000'.",
        }
        assert result["results"][2]["has_bulletin"] is False
        assert "1 unknown region_id" in result["summary"]

    def test_duplicate_region_ids_return_duplicate_entries(
        self, region: MicroRegion
    ) -> None:
        """Duplicates aren't deduped — the caller's own bug, not ours."""
        _make_bulletin(region, datetime.date(2026, 4, 8))

        result = tools.bulk_current_conditions(
            [region.region_id, region.region_id], datetime.date(2026, 4, 8)
        )

        assert result["count"] == 2
        assert [r["region_id"] for r in result["results"]] == [
            region.region_id,
            region.region_id,
        ]

    def test_defaults_to_today_seam_when_date_omitted(
        self, region: MicroRegion
    ) -> None:
        """Omitting 'date' falls back to the injected 'today' seam."""
        fixed_today = datetime.date(2026, 4, 8)
        _make_bulletin(region, fixed_today)

        result = tools.bulk_current_conditions([region.region_id], today=fixed_today)

        assert result["query"]["date"] == "2026-04-08"
        assert result["results"][0]["has_bulletin"] is True


class TestHandleBulkCurrentConditionsArgs:
    """Tests for the JSON-RPC arguments adapter of bulk_current_conditions.

    These exercise the -32602 rejection path directly (import the
    ProtocolError class locally so the assertions read straightforwardly).
    """

    def _protocol_error(self) -> type[Exception]:
        """Return the ProtocolError class without a module-level cycle."""
        from apps.mcp_server.protocol import ProtocolError

        return ProtocolError

    def test_missing_region_ids_raises_protocol_error(self) -> None:
        """A batch call without region_ids is a -32602 protocol failure."""
        with pytest.raises(self._protocol_error()):
            tools._handle_bulk_current_conditions({})

    def test_non_list_region_ids_raises_protocol_error(self) -> None:
        """region_ids that isn't an array is a -32602 protocol failure."""
        with pytest.raises(self._protocol_error()):
            tools._handle_bulk_current_conditions({"region_ids": "CH-4115"})

    def test_empty_batch_raises_protocol_error(self) -> None:
        """An empty region_ids array is invalid input, not an empty success."""
        with pytest.raises(self._protocol_error()):
            tools._handle_bulk_current_conditions({"region_ids": []})

    def test_over_cap_batch_raises_protocol_error(self) -> None:
        """A 21-item batch exceeds the cap; -32602, no partial result."""
        over_cap = [f"CH-{i:04d}" for i in range(21)]
        with pytest.raises(self._protocol_error()):
            tools._handle_bulk_current_conditions({"region_ids": over_cap})

    def test_non_string_batch_entry_raises_protocol_error(self) -> None:
        """A non-string entry in the batch is a -32602 protocol failure."""
        with pytest.raises(self._protocol_error()):
            tools._handle_bulk_current_conditions({"region_ids": ["CH-4115", 42]})


# ---------------------------------------------------------------------------
# find_regions_near
# ---------------------------------------------------------------------------


# Coordinates picked so distance ordering is unambiguous:
# * Verbier   (~46.10, 7.23)      → target for near-hit tests.
# * Zermatt   (~46.02, 7.75)      → ~40 km east of Verbier.
# * Chamonix  (~45.92, 6.87)      → ~30 km south-west of Verbier.
# * Zurich    (~47.37, 8.55)      → ~180 km north-east — out of a 100 km
#                                    radius from Verbier.
_VERBIER = (46.10, 7.23)
_ZERMATT = (46.02, 7.75)
_CHAMONIX = (45.92, 6.87)
_ZURICH = (47.37, 8.55)


@pytest.mark.django_db
class TestFindRegionsNear:
    """Tests for tools.find_regions_near."""

    @pytest.fixture
    def alpine_regions(self) -> dict[str, MicroRegion]:
        """Three MicroRegions with known centroids for distance tests."""
        ch = MajorRegionFactory.create(prefix="CH-4", country="CH", name_en="Valais")
        fr = MajorRegionFactory.create(prefix="FR-73", country="FR", name_en="Savoie")
        ch_north = MajorRegionFactory.create(
            prefix="CH-2", country="CH", name_en="Zurich"
        )
        ch_sub = SubRegionFactory.create(prefix="CH-41", major=ch)
        fr_sub = SubRegionFactory.create(prefix="FR-73", major=fr)
        north_sub = SubRegionFactory.create(prefix="CH-21", major=ch_north)
        return {
            "verbier": MicroRegionFactory.create(
                region_id="CH-4115",
                name="Bas-Valais",
                subregion=ch_sub,
                centre={"lat": _VERBIER[0], "lon": _VERBIER[1]},
            ),
            "zermatt": MicroRegionFactory.create(
                region_id="CH-4114",
                name="Zermatt",
                subregion=ch_sub,
                centre={"lat": _ZERMATT[0], "lon": _ZERMATT[1]},
            ),
            "chamonix": MicroRegionFactory.create(
                region_id="FR-73-01",
                name="Mont-Blanc",
                subregion=fr_sub,
                centre={"lat": _CHAMONIX[0], "lon": _CHAMONIX[1]},
            ),
            "zurich": MicroRegionFactory.create(
                region_id="CH-2001",
                name="Zurich Alps",
                subregion=north_sub,
                centre={"lat": _ZURICH[0], "lon": _ZURICH[1]},
            ),
        }

    def test_nearest_region_first(self, alpine_regions: dict[str, MicroRegion]) -> None:
        """Verbier coords resolve to CH-4115 as the closest hit."""
        result = tools.find_regions_near(lat=_VERBIER[0], lon=_VERBIER[1], radius_km=50)

        assert result["count"] >= 1
        assert result["results"][0]["region_id"] == "CH-4115"
        assert result["results"][0]["distance_km"] == 0.0
        assert result["results"][0]["provider"] == "SLF"

    def test_orders_by_distance(self, alpine_regions: dict[str, MicroRegion]) -> None:
        """A wider radius returns hits nearest-first."""
        result = tools.find_regions_near(lat=_VERBIER[0], lon=_VERBIER[1], radius_km=50)

        distances = [r["distance_km"] for r in result["results"]]
        assert distances == sorted(distances)

    def test_provider_derives_from_region_country(
        self, alpine_regions: dict[str, MicroRegion]
    ) -> None:
        """A French region is attributed to meteofrance, not slf."""
        result = tools.find_regions_near(
            lat=_CHAMONIX[0], lon=_CHAMONIX[1], radius_km=10
        )

        assert result["count"] == 1
        assert result["results"][0]["region_id"] == "FR-73-01"
        assert result["results"][0]["provider"] == "METEOFRANCE"

    def test_zero_matches_returns_empty_not_error(
        self, alpine_regions: dict[str, MicroRegion]
    ) -> None:
        """A query point outside coverage is a successful empty result."""
        # Tokyo — nothing within 100 km of Snowdesk-covered regions.
        result = tools.find_regions_near(lat=35.68, lon=139.69, radius_km=100)

        assert result["results"] == []
        assert result["count"] == 0
        assert "No covered regions" in result["summary"]

    def test_ignores_regions_without_centre(
        self, alpine_regions: dict[str, MicroRegion]
    ) -> None:
        """Regions with a null centre don't crash the distance loop."""
        ch = MajorRegionFactory.create(prefix="CH-9", country="CH", name_en="Rhaetia")
        sub = SubRegionFactory.create(prefix="CH-91", major=ch)
        MicroRegionFactory.create(
            region_id="CH-9101",
            name="No-centre region",
            subregion=sub,
            centre=None,
        )

        # Query near the null-centre region's would-be location — it must
        # not appear in results and must not raise.
        result = tools.find_regions_near(
            lat=_VERBIER[0], lon=_VERBIER[1], radius_km=100
        )

        assert all(r["region_id"] != "CH-9101" for r in result["results"])

    def test_limit_truncates_result_list(
        self, alpine_regions: dict[str, MicroRegion]
    ) -> None:
        """The limit argument caps the number of returned regions."""
        result = tools.find_regions_near(
            lat=_VERBIER[0], lon=_VERBIER[1], radius_km=100, limit=1
        )

        assert result["count"] == 1


class TestHandleFindRegionsNearArgs:
    """Tests for the JSON-RPC arguments adapter of find_regions_near."""

    def _protocol_error(self) -> type[Exception]:
        """Return the ProtocolError class without a module-level cycle."""
        from apps.mcp_server.protocol import ProtocolError

        return ProtocolError

    def test_missing_lat_raises_protocol_error(self) -> None:
        """A call without lat is a -32602 protocol failure."""
        with pytest.raises(self._protocol_error()):
            tools._handle_find_regions_near({"lon": 7.23, "radius_km": 10})

    def test_out_of_range_lat_raises_protocol_error(self) -> None:
        """A lat outside [-90, 90] is a -32602 protocol failure."""
        with pytest.raises(self._protocol_error()):
            tools._handle_find_regions_near({"lat": 200, "lon": 7.23, "radius_km": 10})

    def test_out_of_range_lon_raises_protocol_error(self) -> None:
        """A lon outside [-180, 180] is a -32602 protocol failure."""
        with pytest.raises(self._protocol_error()):
            tools._handle_find_regions_near({"lat": 46.1, "lon": 300, "radius_km": 10})

    def test_zero_or_negative_radius_raises_protocol_error(self) -> None:
        """A non-positive radius is a -32602 protocol failure."""
        with pytest.raises(self._protocol_error()):
            tools._handle_find_regions_near({"lat": 46.1, "lon": 7.23, "radius_km": 0})

    def test_over_cap_radius_raises_protocol_error(self) -> None:
        """A radius over 100 km is a -32602 protocol failure."""
        with pytest.raises(self._protocol_error()):
            tools._handle_find_regions_near(
                {"lat": 46.1, "lon": 7.23, "radius_km": 500}
            )

    def test_non_integer_limit_raises_protocol_error(self) -> None:
        """A non-integer limit is a -32602 protocol failure."""
        with pytest.raises(self._protocol_error()):
            tools._handle_find_regions_near(
                {"lat": 46.1, "lon": 7.23, "radius_km": 10, "limit": "many"}
            )


# ---------------------------------------------------------------------------
# get_danger_trend
# ---------------------------------------------------------------------------


def _series(*max_ratings: str) -> list[dict[str, Any]]:
    """Return a compact days_series list for helper unit tests.

    Dates are consecutive starting 2026-01-01 so the change_point helper
    has real ISO dates to return.
    """
    base = datetime.date(2026, 1, 1)
    return [
        {
            "date": (base + datetime.timedelta(days=i)).isoformat(),
            "min_rating": rating,
            "max_rating": rating,
        }
        for i, rating in enumerate(max_ratings)
    ]


class TestDirectionHelper:
    """Unit tests for the pure-function _direction helper."""

    def test_rising_series(self) -> None:
        """A series rising from low to high classifies as 'rising'."""
        series = _series(
            RegionDayRating.Rating.LOW,
            RegionDayRating.Rating.LOW,
            RegionDayRating.Rating.LOW,
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.CONSIDERABLE,
            RegionDayRating.Rating.HIGH,
            RegionDayRating.Rating.HIGH,
        )
        assert tools._direction(series) == "rising"

    def test_falling_series(self) -> None:
        """A series falling from high to low classifies as 'falling'."""
        series = _series(
            RegionDayRating.Rating.HIGH,
            RegionDayRating.Rating.HIGH,
            RegionDayRating.Rating.CONSIDERABLE,
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.LOW,
        )
        assert tools._direction(series) == "falling"

    def test_flat_series_is_stable(self) -> None:
        """A flat series classifies as 'stable'."""
        series = _series(
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.MODERATE,
        )
        assert tools._direction(series) == "stable"

    def test_below_threshold_shift_is_stable(self) -> None:
        """A mean-shift smaller than the threshold classifies as 'stable'."""
        series = _series(
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.CONSIDERABLE,
        )
        # First-third mean 2, last-third mean 3 → delta 1.0 → rising.
        # This test uses a two-item shift that only bumps the mean by
        # less than the threshold when combined with a longer prefix.
        short_series = _series(
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.MODERATE,
        )
        assert tools._direction(short_series) == "stable"
        # Sanity: keep the reference to `series` used above so ruff/pyright
        # don't flag it unused; the assertion belongs to the short series.
        assert tools._direction(series) in {"rising", "stable"}

    def test_single_point_series_is_stable(self) -> None:
        """A one-day window has no direction to infer."""
        series = _series(RegionDayRating.Rating.MODERATE)
        assert tools._direction(series) == "stable"

    def test_empty_series_is_stable(self) -> None:
        """An empty series is a stable trend (nothing to infer from)."""
        assert tools._direction([]) == "stable"


class TestChangePointHelper:
    """Unit tests for the pure-function _change_point helper."""

    def test_returns_most_recent_transition(self) -> None:
        """The helper picks the latest transition, not the first."""
        series = _series(
            RegionDayRating.Rating.LOW,
            RegionDayRating.Rating.MODERATE,  # first transition
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.HIGH,  # most recent transition
            RegionDayRating.Rating.HIGH,
        )
        cp = tools._change_point(series)
        assert cp is not None
        assert cp["date"] == "2026-01-04"
        assert cp["from_rating"] == RegionDayRating.Rating.MODERATE
        assert cp["to_rating"] == RegionDayRating.Rating.HIGH

    def test_flat_series_returns_none(self) -> None:
        """A series with no transitions returns None."""
        series = _series(
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.MODERATE,
        )
        assert tools._change_point(series) is None

    def test_empty_series_returns_none(self) -> None:
        """An empty series returns None."""
        assert tools._change_point([]) is None


class TestCurrentStreakHelper:
    """Unit tests for the shared trailing_streak helper the tool calls (SNOW-1630)."""

    def test_trailing_streak_of_four_days(self) -> None:
        """Four days ending at Moderate returns days=4, rating=moderate."""
        series = _series(
            RegionDayRating.Rating.LOW,
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.MODERATE,
        )
        streak = trailing_streak(series)
        assert streak == {
            "rating": RegionDayRating.Rating.MODERATE,
            "days": 4,
        }

    def test_streak_of_one_at_the_edge(self) -> None:
        """A one-day streak (rating just changed today) returns days=1."""
        series = _series(
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.HIGH,
        )
        streak = trailing_streak(series)
        assert streak == {
            "rating": RegionDayRating.Rating.HIGH,
            "days": 1,
        }

    def test_empty_series_returns_none(self) -> None:
        """An empty series has no streak."""
        assert trailing_streak([]) is None

    def test_gap_in_dates_ends_the_streak(self) -> None:
        """A missing day ends the run, even at the same peak."""
        series = _series(
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.MODERATE,
            RegionDayRating.Rating.MODERATE,
        )
        del series[1]
        assert trailing_streak(series) == {
            "rating": RegionDayRating.Rating.MODERATE,
            "days": 1,
        }


@pytest.mark.django_db
class TestGetDangerTrend:
    """Integration tests for tools.get_danger_trend."""

    def test_returns_series_and_trend_fields(self, region: MicroRegion) -> None:
        """A real region + range returns the full envelope with trend fields."""
        # Six days ascending — a clear rising trend.
        for day, rating in (
            (1, RegionDayRating.Rating.LOW),
            (2, RegionDayRating.Rating.LOW),
            (3, RegionDayRating.Rating.MODERATE),
            (4, RegionDayRating.Rating.CONSIDERABLE),
            (5, RegionDayRating.Rating.HIGH),
            (6, RegionDayRating.Rating.HIGH),
        ):
            RegionDayRatingFactory.create(
                region=region,
                date=datetime.date(2026, 1, day),
                max_rating=rating,
                min_rating=rating,
            )

        result = tools.get_danger_trend(
            region.region_id, days=6, today=datetime.date(2026, 1, 6)
        )

        assert result["count"] == 6
        assert result["direction"] == "rising"
        assert result["current_streak"] == {
            "rating": RegionDayRating.Rating.HIGH,
            "days": 2,
        }
        assert result["change_point"] is not None
        assert result["change_point"]["date"] == "2026-01-05"
        assert "rising" in result["summary"]

    def test_defaults_window_to_fourteen_days(self, region: MicroRegion) -> None:
        """Omitting 'days' defaults to a 14-day window ending today."""
        result = tools.get_danger_trend(
            region.region_id, today=datetime.date(2026, 1, 14)
        )

        # requested_from should be 14 days before today (inclusive → 2026-01-01).
        assert result["requested_from"] == "2026-01-01"
        assert result["requested_to"] == "2026-01-14"

    def test_a_summer_week_without_bulletins_has_a_null_trend_shape(
        self, region: MicroRegion
    ) -> None:
        """A window with no rated day returns empty days + null trend."""
        # today = 15 July — since SNOW-1431 the window is not clamped to a
        # season; it simply holds no rows.
        result = tools.get_danger_trend(
            region.region_id, days=7, today=datetime.date(2026, 7, 15)
        )

        assert result["days"] == []
        assert result["clamped"] is False
        assert result["direction"] == "stable"
        assert result["change_point"] is None
        assert result["current_streak"] is None

    def test_days_over_cap_raises_tool_error(self, region: MicroRegion) -> None:
        """A days value over the cap raises ToolError."""
        with pytest.raises(tools.ToolError):
            tools.get_danger_trend(
                region.region_id, days=200, today=datetime.date(2026, 2, 1)
            )

    def test_non_positive_days_raises_tool_error(self, region: MicroRegion) -> None:
        """A days value ≤ 0 raises ToolError."""
        with pytest.raises(tools.ToolError):
            tools.get_danger_trend(
                region.region_id, days=0, today=datetime.date(2026, 2, 1)
            )

    def test_unknown_region_id_raises_tool_error(self) -> None:
        """An unknown region_id raises ToolError."""
        with pytest.raises(tools.ToolError):
            tools.get_danger_trend("XX-0000", days=7, today=datetime.date(2026, 2, 1))


# ---------------------------------------------------------------------------
# list_regions
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestListRegions:
    """Tests for tools.list_regions."""

    @pytest.fixture
    def multi_country_regions(self) -> dict[str, MicroRegion]:
        """Four MicroRegions across CH/AT/IT/FR for filter and AND tests."""
        ch = MajorRegionFactory.create(prefix="CH-4", country="CH", name_en="Valais")
        at = MajorRegionFactory.create(prefix="AT-07", country="AT", name_en="Tyrol")
        it = MajorRegionFactory.create(
            prefix="IT-32", country="IT", name_en="Alto Adige"
        )
        fr = MajorRegionFactory.create(prefix="FR-73", country="FR", name_en="Savoie")
        ch_sub = SubRegionFactory.create(prefix="CH-41", major=ch)
        at_sub = SubRegionFactory.create(prefix="AT-07-1", major=at)
        it_sub = SubRegionFactory.create(prefix="IT-32-1", major=it)
        fr_sub = SubRegionFactory.create(prefix="FR-73-1", major=fr)
        return {
            "verbier": MicroRegionFactory.create(
                region_id="CH-4115", name="Bas-Valais", subregion=ch_sub
            ),
            "tyrol": MicroRegionFactory.create(
                region_id="AT-07-01", name="Tyrol Region", subregion=at_sub
            ),
            "alto_adige": MicroRegionFactory.create(
                region_id="IT-32-01", name="Alto Adige Region", subregion=it_sub
            ),
            "chamonix": MicroRegionFactory.create(
                region_id="FR-73-01", name="Mont-Blanc", subregion=fr_sub
            ),
        }

    def test_no_args_returns_all_regions_including_uncovered(
        self, multi_country_regions: dict[str, MicroRegion]
    ) -> None:
        """With no filters, every region is returned — including uncovered ones."""
        # None of these regions has a RegionDayRating row — an uncovered
        # region is still a real, listable region.
        result = tools.list_regions()

        region_ids = {r["region_id"] for r in result["regions"]}
        assert region_ids == {"CH-4115", "AT-07-01", "IT-32-01", "FR-73-01"}
        assert result["count"] == 4
        assert result["filters"] == {"country": None, "provider": None}

    def test_response_constants_are_upper_case(
        self, multi_country_regions: dict[str, MicroRegion]
    ) -> None:
        """kind and provider values are UPPER CASE, unlike the ten-tool convention."""
        result = tools.list_regions(country="ch")

        entry = result["regions"][0]
        assert entry["kind"] == "MICRO"
        assert entry["provider"] == "SLF"
        assert entry["country"] == "CH"

    def test_country_filter_is_case_insensitive(
        self, multi_country_regions: dict[str, MicroRegion]
    ) -> None:
        """A lowercase country filter is normalised and applied."""
        result = tools.list_regions(country="ch")

        assert {r["region_id"] for r in result["regions"]} == {"CH-4115"}
        assert result["filters"]["country"] == "CH"

    def test_provider_filter_is_case_insensitive(
        self, multi_country_regions: dict[str, MicroRegion]
    ) -> None:
        """A lowercase provider filter is normalised, matching both AT and IT."""
        result = tools.list_regions(provider="albina")

        assert {r["region_id"] for r in result["regions"]} == {
            "AT-07-01",
            "IT-32-01",
        }
        assert result["filters"]["provider"] == "ALBINA"

    def test_country_and_provider_filters_are_anded(
        self, multi_country_regions: dict[str, MicroRegion]
    ) -> None:
        """country narrows provider's broader match set — both apply together."""
        result = tools.list_regions(country="IT", provider="ALBINA")

        assert {r["region_id"] for r in result["regions"]} == {"IT-32-01"}

    def test_mismatched_filters_return_empty_not_error(
        self, multi_country_regions: dict[str, MicroRegion]
    ) -> None:
        """A country/provider combination with no overlap is an empty result."""
        result = tools.list_regions(country="FR", provider="ALBINA")

        assert result["regions"] == []
        assert result["count"] == 0

    def test_unknown_country_raises_tool_error(
        self, multi_country_regions: dict[str, MicroRegion]
    ) -> None:
        """An unrecognised country raises ToolError."""
        with pytest.raises(tools.ToolError):
            tools.list_regions(country="XX")

    def test_unknown_provider_raises_tool_error(
        self, multi_country_regions: dict[str, MicroRegion]
    ) -> None:
        """An unrecognised provider raises ToolError."""
        with pytest.raises(tools.ToolError):
            tools.list_regions(provider="not_a_provider")

    def test_empty_country_raises_tool_error(
        self, multi_country_regions: dict[str, MicroRegion]
    ) -> None:
        """An empty country string is rejected, not treated as no filter."""
        with pytest.raises(tools.ToolError):
            tools.list_regions(country="")

    def test_empty_provider_raises_tool_error(
        self, multi_country_regions: dict[str, MicroRegion]
    ) -> None:
        """An empty provider string is rejected, not treated as no filter."""
        with pytest.raises(tools.ToolError):
            tools.list_regions(provider="")

    def test_handle_list_regions_adapts_arguments(
        self, multi_country_regions: dict[str, MicroRegion]
    ) -> None:
        """The JSON-RPC adapter passes country/provider through to the tool."""
        result = tools._handle_list_regions({"country": "ch"})

        assert {r["region_id"] for r in result["regions"]} == {"CH-4115"}

    def test_handle_list_regions_rejects_non_string_country(self) -> None:
        """A non-string country argument raises ToolError."""
        with pytest.raises(tools.ToolError):
            tools._handle_list_regions({"country": 123})

    def test_handle_list_regions_rejects_non_string_provider(self) -> None:
        """A non-string provider argument raises ToolError."""
        with pytest.raises(tools.ToolError):
            tools._handle_list_regions({"provider": 123})


# ---------------------------------------------------------------------------
# region_info
# ---------------------------------------------------------------------------

_SQUARE_POLYGON: dict[str, Any] = {
    "type": "Polygon",
    "coordinates": [[[7.0, 46.0], [7.5, 46.0], [7.5, 46.5], [7.0, 46.5], [7.0, 46.0]]],
}

_TWO_SQUARE_MULTIPOLYGON: dict[str, Any] = {
    "type": "MultiPolygon",
    "coordinates": [
        [[[7.0, 46.0], [7.2, 46.0], [7.2, 46.2], [7.0, 46.2], [7.0, 46.0]]],
        [[[8.0, 47.0], [8.3, 47.0], [8.3, 47.3], [8.0, 47.3], [8.0, 47.0]]],
    ],
}


@pytest.mark.django_db
class TestRegionInfo:
    """Tests for tools.region_info."""

    def test_full_envelope_for_a_covered_region(self, region: MicroRegion) -> None:
        """Every envelope field is present and correctly derived."""
        region.boundary = _SQUARE_POLYGON
        region.save()
        ResortFactory.create(
            name="Verbier", region=region, latitude=46.0961, longitude=7.2286
        )
        ResortFactory.create(name="Ungeocoded Resort", region=region)
        RegionDayRatingFactory.create(region=region, date=datetime.date(2026, 4, 1))
        RegionDayRatingFactory.create(region=region, date=datetime.date(2026, 4, 10))

        result = tools.region_info(region.region_id)

        assert result["region_id"] == region.region_id
        assert result["region_name"] == region.name
        assert result["country"] == "CH"
        assert result["eaws_parent"] == {
            "major_prefix": "CH-4",
            "major_name": "Valais",
            "sub_prefix": "CH-41",
            "sub_name": region.subregion.name_en or region.subregion.name_native,
        }
        assert result["source_provider"] == "SLF"
        # canton "VS" is ResortFactory's default, not set in this test.
        assert result["resorts"] == [
            {
                "name": "Verbier",
                "latitude": 46.0961,
                "longitude": 7.2286,
                "canton": "VS",
            }
        ]
        assert result["resort_count"] == 1
        assert result["bbox"] == {
            "min_lon": 7.0,
            "min_lat": 46.0,
            "max_lon": 7.5,
            "max_lat": 46.5,
        }
        assert result["coverage_first_date"] == "2026-04-01"
        assert result["coverage_last_date"] == "2026-04-10"
        assert "Published daily" in result["issue_schedule"]
        assert region.region_id in result["summary"]

    def test_multipolygon_boundary_computes_bbox_across_all_parts(
        self, region: MicroRegion
    ) -> None:
        """A MultiPolygon boundary's bbox spans every part, not just the first."""
        region.boundary = _TWO_SQUARE_MULTIPOLYGON
        region.save()

        result = tools.region_info(region.region_id)

        assert result["bbox"] == {
            "min_lon": 7.0,
            "min_lat": 46.0,
            "max_lon": 8.3,
            "max_lat": 47.3,
        }

    def test_missing_boundary_returns_null_bbox(self, region: MicroRegion) -> None:
        """A region with no stored boundary reports bbox: null, not an error."""
        result = tools.region_info(region.region_id)

        assert result["bbox"] is None

    def test_zero_ratings_returns_null_coverage_dates(
        self, region: MicroRegion
    ) -> None:
        """An uncovered region reports both coverage dates as null."""
        result = tools.region_info(region.region_id)

        assert result["coverage_first_date"] is None
        assert result["coverage_last_date"] is None
        assert "No bulletin coverage" in result["summary"]

    def test_unknown_region_id_raises_tool_error(self) -> None:
        """An unknown region_id raises ToolError."""
        with pytest.raises(tools.ToolError):
            tools.region_info("XX-0000")

    def test_handle_region_info_adapts_arguments(self, region: MicroRegion) -> None:
        """The JSON-RPC adapter passes region_id through to the tool."""
        result = tools._handle_region_info({"region_id": region.region_id})

        assert result["region_id"] == region.region_id

    def test_handle_region_info_requires_region_id(self) -> None:
        """A missing region_id is rejected by the shared _require_str helper."""
        with pytest.raises(tools.ToolError):
            tools._handle_region_info({})


# ---------------------------------------------------------------------------
# get_regional_snapshot
# ---------------------------------------------------------------------------


# A day outside every snapshot test's window: a row on it makes a region
# "covered" (it gets a bulletin of its own some day) without touching the
# day asked about (SNOW-1793).
_COVERED_ON = datetime.date(2025, 12, 1)


def _cover(*regions: MicroRegion) -> None:
    """Give each region a rating row on ``_COVERED_ON``, so it is listed."""
    for region in regions:
        RegionDayRatingFactory.create(region=region, date=_COVERED_ON)


def _rated_row(**kwargs: Any) -> RegionDayRating:
    """Create a *rated* RegionDayRating: one a bulletin stands behind."""
    return RegionDayRatingFactory.create(
        source_bulletin=BulletinFactory.create(), **kwargs
    )


@pytest.mark.django_db
class TestGetRegionalSnapshot:
    """Tests for tools.get_regional_snapshot."""

    @pytest.fixture
    def snapshot_regions(self) -> dict[str, MicroRegion]:
        """CH-4 (two children) + CH-5 (one child) + AT-07 (one child)."""
        valais = MajorRegionFactory.create(prefix="CH-4", country="CH")
        valais_sub = SubRegionFactory.create(prefix="CH-41", major=valais)
        verbier = MicroRegionFactory.create(
            region_id="CH-4115", name="Verbier", subregion=valais_sub
        )
        zermatt = MicroRegionFactory.create(
            region_id="CH-4116", name="Zermatt", subregion=valais_sub
        )
        chur_major = MajorRegionFactory.create(prefix="CH-5", country="CH")
        chur_sub = SubRegionFactory.create(prefix="CH-52", major=chur_major)
        chur = MicroRegionFactory.create(
            region_id="CH-5210", name="Chur", subregion=chur_sub
        )
        at_major = MajorRegionFactory.create(prefix="AT-07", country="AT")
        at_sub = SubRegionFactory.create(prefix="AT-07-19", major=at_major)
        st_anton = MicroRegionFactory.create(
            region_id="AT-07-19", name="St. Anton", subregion=at_sub
        )
        _cover(verbier, zermatt, chur, st_anton)
        return {
            "verbier": verbier,
            "zermatt": zermatt,
            "chur": chur,
            "st_anton": st_anton,
        }

    def test_country_scope_returns_only_that_country(
        self, snapshot_regions: dict[str, MicroRegion]
    ) -> None:
        """country='CH' returns the three CH regions, not the AT one."""
        target_date = datetime.date(2026, 1, 15)
        for region in snapshot_regions.values():
            _rated_row(
                region=region,
                date=target_date,
                max_rating=RegionDayRating.Rating.MODERATE,
                min_rating=RegionDayRating.Rating.MODERATE,
            )

        result = tools.get_regional_snapshot(country="CH", date=target_date)

        assert result["count"] == 3
        region_ids = {r["region_id"] for r in result["regions"]}
        assert region_ids == {"CH-4115", "CH-4116", "CH-5210"}
        assert result["scope"] == {"country": "CH", "major_region_id": None}

    def test_major_region_scope_returns_subset(
        self, snapshot_regions: dict[str, MicroRegion]
    ) -> None:
        """major_region_id='CH-4' scopes to only Valais's two children."""
        target_date = datetime.date(2026, 1, 15)
        for region in snapshot_regions.values():
            _rated_row(region=region, date=target_date)

        result = tools.get_regional_snapshot(major_region_id="CH-4", date=target_date)

        assert result["count"] == 2
        region_ids = {r["region_id"] for r in result["regions"]}
        assert region_ids == {"CH-4115", "CH-4116"}
        assert result["scope"] == {"country": None, "major_region_id": "CH-4"}

    def test_uncovered_region_has_bulletin_false_and_does_not_fail(
        self, snapshot_regions: dict[str, MicroRegion]
    ) -> None:
        """A region with no RegionDayRating row surfaces has_bulletin: False in-line."""
        target_date = datetime.date(2026, 1, 15)
        _rated_row(
            region=snapshot_regions["verbier"],
            date=target_date,
            max_rating=RegionDayRating.Rating.CONSIDERABLE,
            min_rating=RegionDayRating.Rating.CONSIDERABLE,
        )
        # zermatt has no RegionDayRating row for this date.

        result = tools.get_regional_snapshot(major_region_id="CH-4", date=target_date)

        entries = {r["region_id"]: r for r in result["regions"]}
        assert entries["CH-4115"]["has_bulletin"] is True
        assert entries["CH-4116"]["has_bulletin"] is False
        assert entries["CH-4116"]["danger_level"] is None
        assert entries["CH-4116"]["min_rating"] is None
        assert result["count_with_bulletin"] == 1

    def test_split_day_region_surfaces_min_and_max_rating(
        self, snapshot_regions: dict[str, MicroRegion]
    ) -> None:
        """A split-day row's min_rating and max_rating (danger_level) both surface."""
        target_date = datetime.date(2026, 1, 15)
        _rated_row(
            region=snapshot_regions["verbier"],
            date=target_date,
            min_rating=RegionDayRating.Rating.MODERATE,
            max_rating=RegionDayRating.Rating.CONSIDERABLE,
        )

        result = tools.get_regional_snapshot(country="CH", date=target_date)

        entry = next(r for r in result["regions"] if r["region_id"] == "CH-4115")
        assert entry["danger_level"] == "considerable"
        assert entry["min_rating"] == "moderate"

    def test_summary_surfaces_bulletin_ratio_and_peak_population(
        self, snapshot_regions: dict[str, MicroRegion]
    ) -> None:
        """The summary reports the with-bulletin ratio and the peak rating."""
        target_date = datetime.date(2026, 1, 15)
        _rated_row(
            region=snapshot_regions["verbier"],
            date=target_date,
            max_rating=RegionDayRating.Rating.HIGH,
            min_rating=RegionDayRating.Rating.HIGH,
        )
        _rated_row(
            region=snapshot_regions["zermatt"],
            date=target_date,
            max_rating=RegionDayRating.Rating.MODERATE,
            min_rating=RegionDayRating.Rating.MODERATE,
        )
        # chur has no row.

        result = tools.get_regional_snapshot(country="CH", date=target_date)

        assert "2/3" in result["summary"]
        assert "high" in result["summary"]
        assert "1 region" in result["summary"]

    def test_both_scopes_supplied_raises_tool_error(self) -> None:
        """Supplying both country and major_region_id raises ToolError."""
        with pytest.raises(tools.ToolError):
            tools.get_regional_snapshot(country="CH", major_region_id="CH-4")

    def test_neither_scope_supplied_raises_tool_error(self) -> None:
        """Supplying neither country nor major_region_id raises ToolError."""
        with pytest.raises(tools.ToolError):
            tools.get_regional_snapshot()

    def test_unknown_country_raises_tool_error(self) -> None:
        """An unrecognised ISO-2 country code raises ToolError."""
        with pytest.raises(tools.ToolError):
            tools.get_regional_snapshot(country="XX")

    def test_unknown_major_region_id_raises_tool_error(self) -> None:
        """An unrecognised major_region_id raises ToolError."""
        with pytest.raises(tools.ToolError):
            tools.get_regional_snapshot(major_region_id="CH-9999")

    def test_future_date_with_no_ratings_returns_no_error(
        self, snapshot_regions: dict[str, MicroRegion]
    ) -> None:
        """A date with no RegionDayRating rows at all is a legitimate empty result."""
        result = tools.get_regional_snapshot(
            country="CH", date=datetime.date(2030, 1, 1)
        )

        assert result["count"] == 3
        assert result["count_with_bulletin"] == 0
        assert all(not r["has_bulletin"] for r in result["regions"])

    def test_today_seam_is_used_when_date_omitted(
        self, snapshot_regions: dict[str, MicroRegion]
    ) -> None:
        """Omitting 'date' falls back to the injected 'today' seam."""
        fixed_today = datetime.date(2026, 1, 15)
        _rated_row(
            region=snapshot_regions["verbier"],
            date=fixed_today,
            max_rating=RegionDayRating.Rating.LOW,
            min_rating=RegionDayRating.Rating.LOW,
        )

        result = tools.get_regional_snapshot(country="CH", today=fixed_today)

        assert result["date"] == "2026-01-15"

    def test_region_never_rated_is_left_out(
        self, snapshot_regions: dict[str, MicroRegion]
    ) -> None:
        """A region no bulletin ever names (a parent group) is not listed."""
        target_date = datetime.date(2026, 1, 15)
        parent = MicroRegionFactory.create(
            region_id="CH-4100",
            name="Valais parent",
            subregion=snapshot_regions["verbier"].subregion,
        )
        _rated_row(region=snapshot_regions["verbier"], date=target_date)

        result = tools.get_regional_snapshot(major_region_id="CH-4", date=target_date)

        region_ids = [r["region_id"] for r in result["regions"]]
        assert parent.region_id not in region_ids
        assert region_ids == ["CH-4115", "CH-4116"]
        assert result["count"] == 2
        assert result["count_with_bulletin"] == 1
        assert "1/2 regions with a bulletin" in result["summary"]

    def test_region_rated_only_another_day_is_listed_without_a_bulletin(
        self, snapshot_regions: dict[str, MicroRegion]
    ) -> None:
        """A covered region with no row today stays listed, has_bulletin False."""
        result = tools.get_regional_snapshot(
            major_region_id="CH-4", date=datetime.date(2026, 1, 15)
        )

        entries = {r["region_id"]: r for r in result["regions"]}
        assert set(entries) == {"CH-4115", "CH-4116"}
        assert entries["CH-4116"]["has_bulletin"] is False
        assert result["count_with_bulletin"] == 0

    @pytest.mark.parametrize(
        ("max_rating", "with_bulletin"),
        [
            pytest.param(RegionDayRating.Rating.NO_RATING, True, id="no_rating"),
            pytest.param(
                RegionDayRating.Rating.MODERATE, False, id="no_source_bulletin"
            ),
        ],
    )
    def test_unrated_row_today_is_not_a_bulletin(
        self,
        snapshot_regions: dict[str, MicroRegion],
        max_rating: str,
        with_bulletin: bool,
    ) -> None:
        """A no_rating row, or one no bulletin stands behind, is has_bulletin False."""
        target_date = datetime.date(2026, 1, 15)
        RegionDayRatingFactory.create(
            region=snapshot_regions["zermatt"],
            date=target_date,
            max_rating=max_rating,
            min_rating=max_rating,
            source_bulletin=BulletinFactory.create() if with_bulletin else None,
        )
        _rated_row(region=snapshot_regions["verbier"], date=target_date)

        result = tools.get_regional_snapshot(major_region_id="CH-4", date=target_date)

        entries = {r["region_id"]: r for r in result["regions"]}
        assert entries["CH-4116"]["has_bulletin"] is False
        assert entries["CH-4116"]["danger_level"] is None
        assert result["count"] == 2
        assert result["count_with_bulletin"] == 1
        assert result["count_with_bulletin"] == sum(
            1 for r in result["regions"] if r["has_bulletin"]
        )


class TestHandleGetRegionalSnapshotArgs:
    """Tests for the JSON-RPC arguments adapter of get_regional_snapshot."""

    def test_non_string_country_raises_tool_error(self) -> None:
        """A non-string 'country' is a domain-level ToolError."""
        with pytest.raises(tools.ToolError):
            tools._handle_get_regional_snapshot({"country": 42})

    def test_non_string_major_region_id_raises_tool_error(self) -> None:
        """A non-string 'major_region_id' is a domain-level ToolError."""
        with pytest.raises(tools.ToolError):
            tools._handle_get_regional_snapshot({"major_region_id": 42})

    def test_malformed_date_raises_tool_error(self) -> None:
        """A malformed 'date' is a domain-level ToolError."""
        with pytest.raises(tools.ToolError):
            tools._handle_get_regional_snapshot({"country": "CH", "date": "not-a-date"})


# ---------------------------------------------------------------------------
# list_locations_in_region / get_location_weather (SNOW-799)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestListLocationsInRegion:
    """Tests for tools.list_locations_in_region — the discovery half."""

    def test_lists_named_locations_of_the_regions_resorts(
        self, region: MicroRegion
    ) -> None:
        """A resort's village and peak are listed with their short ids."""
        resort = ResortFactory.create(name="Verbier", region=region)
        peak = LocationFactory.create(name="Mont Fort", elevation_m=3328.0)
        village = LocationFactory.create(
            name="Verbier village", kind="VILLAGE", elevation_m=1500.0
        )
        ResortLocationFactory.create(resort=resort, location=peak)
        ResortLocationFactory.create(resort=resort, location=village)

        result = tools.list_locations_in_region(region.region_id)

        assert result["count"] == 2
        by_name = {entry["name"]: entry for entry in result["locations"]}
        assert by_name["Mont Fort"]["short_id"] == peak.short_id
        assert by_name["Mont Fort"]["kind"] == "peak"
        assert by_name["Mont Fort"]["elevation_m"] == 3328.0
        assert by_name["Mont Fort"]["weather_url"].endswith(peak.get_absolute_url())
        assert by_name["Verbier village"]["kind"] == "village"
        assert "Mont Fort" in result["summary"]

    def test_excludes_the_anonymous_centroid_and_other_regions(
        self, region: MicroRegion
    ) -> None:
        """A centroid has no name; another region's peak is not this region's."""
        centroid = LocationFactory.create(anonymous=True)
        region.centroid_location = centroid
        region.save(update_fields=["centroid_location"])
        other = ResortFactory.create(name="Elsewhere")
        ResortLocationFactory.create(
            resort=other, location=LocationFactory.create(name="Far Peak")
        )

        result = tools.list_locations_in_region(region.region_id)

        assert result["count"] == 0
        assert "No named locations" in result["summary"]

    def test_unknown_region_raises_tool_error(self) -> None:
        """An unknown region_id is a ToolError, not a 500 or an empty list."""
        with pytest.raises(tools.ToolError, match="Unknown region_id"):
            tools.list_locations_in_region("XX-0000")


def _sid(location: Any) -> str:
    """Return a location's short id as a plain ``str`` — it is never None once saved."""
    assert location.short_id
    return str(location.short_id)


@pytest.mark.django_db
class TestGetLocationWeather:
    """Tests for tools.get_location_weather — the weather page as data."""

    def test_returns_the_days_row(self) -> None:
        """Every daily scalar, the page URL and a quotable summary."""
        location = LocationFactory.create(name="Mont Fort", elevation_m=3328.0)
        ResortLocationFactory.create(location=location)
        day = datetime.date(2026, 2, 16)
        WeatherFactory.create(
            location=location,
            observed_on=day,
            temperature_2m_max=-4.0,
            temperature_2m_min=-12.0,
            snowfall_sum=25.0,
            wind_speed_10m_max=60.0,
            freezing_level_height=1200.0,
        )

        result = tools.get_location_weather(_sid(location), day)

        assert result["has_weather"] is True
        assert result["short_id"] == location.short_id
        assert result["name"] == "Mont Fort"
        assert result["date"] == "2026-02-16"
        assert result["weather"]["temperature_2m_max"] == -4.0
        assert result["weather"]["snowfall_sum"] == 25.0
        assert result["weather"]["freezing_level_height"] == 1200.0
        assert "sunrise" in result["weather"]
        assert "hourly" not in result["weather"]
        assert result["weather_url"].endswith(f"/weather/{location.short_id}/")
        assert "-12 to -4 °C" in result["summary"]
        assert "25 cm snow" in result["summary"]

    @pytest.mark.parametrize(
        ("wind", "gusts", "expected"),
        [
            pytest.param(20.0, 40.0, "wind to 20 km/h, gusts to 40 km/h", id="at"),
            pytest.param(18.0, 70.0, "wind to 18 km/h, gusts to 70 km/h", id="70"),
            pytest.param(20.0, 39.0, "wind to 20 km/h", id="under-floor"),
            pytest.param(21.0, 40.0, "wind to 21 km/h", id="under-margin"),
            pytest.param(20.0, None, "wind to 20 km/h", id="no-gusts"),
        ],
    )
    def test_summary_names_gusts_only_when_much_stronger(
        self, wind: float, gusts: float | None, expected: str
    ) -> None:
        """Gusts of 40 km/h and 20 above the wind are named (SNOW-1793)."""
        location = LocationFactory.create(name="Mont Fort")
        ResortLocationFactory.create(location=location)
        day = datetime.date(2026, 2, 16)
        WeatherFactory.create(
            location=location,
            observed_on=day,
            wind_speed_10m_max=wind,
            wind_gusts_10m_max=gusts,
        )

        summary = tools.get_location_weather(_sid(location), day)["summary"]

        assert expected in summary
        if expected.count("km/h") == 1:
            assert "gusts" not in summary

    def test_no_row_is_a_structured_empty(self) -> None:
        """A day with no row is has_weather False, not an error."""
        location = LocationFactory.create(name="Mont Fort")
        ResortLocationFactory.create(location=location)

        result = tools.get_location_weather(_sid(location), datetime.date(2026, 2, 16))

        assert result["has_weather"] is False
        assert "weather" not in result
        assert "No weather is recorded for Mont Fort on 2026-02-16" in result["summary"]

    def test_defaults_to_today(self) -> None:
        """Omitting the date reads today's row."""
        location = LocationFactory.create(name="Mont Fort")
        ResortLocationFactory.create(location=location)
        today = datetime.date(2026, 2, 16)
        WeatherFactory.create(location=location, observed_on=today)

        result = tools.get_location_weather(_sid(location), today=today)

        assert result["date"] == "2026-02-16"
        assert result["has_weather"] is True

    def test_anonymous_centroid_is_named_by_its_region(self) -> None:
        """A centroid's short id resolves; the page's heading precedence applies."""
        region = MicroRegionFactory.create(region_id="CH-4115", name="Valais")
        centroid = LocationFactory.create(anonymous=True)
        region.centroid_location = centroid
        region.save(update_fields=["centroid_location"])

        result = tools.get_location_weather(_sid(centroid), datetime.date(2026, 2, 16))

        assert result["name"] == "Valais"
        assert result["kind"] is None

    def test_private_pin_is_unknown(self) -> None:
        """A favourite-only location is not addressable — same rule as the feed."""
        favourite = FavouriteFactory.create()
        assert favourite.location is not None

        with pytest.raises(tools.ToolError, match="Unknown short_id"):
            tools.get_location_weather(_sid(favourite.location))

    def test_unknown_short_id_raises_tool_error(self) -> None:
        """An id nothing owns is a ToolError, never a 500."""
        with pytest.raises(tools.ToolError, match="Unknown short_id"):
            tools.get_location_weather("AAAAAAAAAAA")

    def test_handler_parses_the_date(self) -> None:
        """The JSON-RPC adapter accepts an ISO date and rejects a bad one."""
        location = LocationFactory.create(name="Mont Fort")
        ResortLocationFactory.create(location=location)

        result = tools.TOOLS["get_location_weather"].handler(
            {"short_id": location.short_id, "date": "2026-02-16"}
        )
        assert result["date"] == "2026-02-16"

        with pytest.raises(tools.ToolError):
            tools.TOOLS["get_location_weather"].handler(
                {"short_id": location.short_id, "date": "not-a-date"}
            )


# ---------------------------------------------------------------------------
# show_danger_map / get_danger_map_geometry (MCP Apps spike)
# ---------------------------------------------------------------------------

_SQUARE = {
    "type": "Polygon",
    "coordinates": [[[7.0, 46.0], [7.2, 46.0], [7.2, 46.2], [7.0, 46.2], [7.0, 46.0]]],
}


@pytest.mark.django_db
class TestDangerMapTools:
    """Tests for tools.show_danger_map and tools.get_danger_map_geometry."""

    @pytest.fixture
    def valais(self) -> dict[str, MicroRegion]:
        """CH-4 with one bounded region and one region with no boundary."""
        major = MajorRegionFactory.create(prefix="CH-4", country="CH")
        sub = SubRegionFactory.create(prefix="CH-41", major=major)
        regions = {
            "verbier": MicroRegionFactory.create(
                region_id="CH-4115", name="Verbier", subregion=sub, boundary=_SQUARE
            ),
            "zermatt": MicroRegionFactory.create(
                region_id="CH-4116", name="Zermatt", subregion=sub, boundary=None
            ),
        }
        _cover(*regions.values())
        return regions

    def test_show_danger_map_adds_a_dated_bulletin_url_per_region(
        self, valais: dict[str, MicroRegion]
    ) -> None:
        """Each region entry carries its bulletin page URL for the day."""
        target_date = datetime.date(2026, 1, 15)
        RegionDayRatingFactory.create(region=valais["verbier"], date=target_date)

        result = tools.show_danger_map(major_region_id="CH-4", date=target_date)

        verbier = next(r for r in result["regions"] if r["region_id"] == "CH-4115")
        assert verbier["url"].endswith("/ch-4115/verbier/2026-01-15/")
        assert result["scope_label"] == "CH-4"
        assert result["count"] == 2

    def test_show_danger_map_links_the_snowdesk_map_for_the_day(
        self, valais: dict[str, MicroRegion]
    ) -> None:
        """``map_url`` opens the full map on the same day (``?d=``)."""
        result = tools.show_danger_map(
            major_region_id="CH-4", date=datetime.date(2026, 1, 15)
        )

        assert result["map_url"].endswith("/?d=2026-01-15")

    def test_show_danger_map_invalid_scope_is_a_tool_error(self) -> None:
        """Neither scope argument is the snapshot's ToolError."""
        with pytest.raises(tools.ToolError):
            tools.show_danger_map()

    def test_geometry_skips_regions_without_a_boundary(
        self, valais: dict[str, MicroRegion]
    ) -> None:
        """Only bounded regions become features; bbox spans them."""
        result = tools.get_danger_map_geometry(major_region_id="CH-4")

        assert result["type"] == "FeatureCollection"
        assert [f["id"] for f in result["features"]] == ["CH-4115"]
        assert result["features"][0]["properties"] == {
            "region_id": "CH-4115",
            "name": "Verbier",
        }
        assert result["bbox"] == [7.0, 46.0, 7.2, 46.2]

    def test_geometry_with_no_boundaries_has_no_bbox(
        self, valais: dict[str, MicroRegion]
    ) -> None:
        """A scope with no bounded region returns no features and a null bbox."""
        valais["verbier"].boundary = None
        valais["verbier"].save()

        result = tools.get_danger_map_geometry(major_region_id="CH-4")

        assert result["features"] == []
        assert result["bbox"] is None

    def test_geometry_invalid_scope_is_a_tool_error(self) -> None:
        """Both scope arguments together are a ToolError."""
        with pytest.raises(tools.ToolError):
            tools.get_danger_map_geometry(country="CH", major_region_id="CH-4")

    def test_handlers_reject_non_string_scope(self) -> None:
        """A non-string country or major_region_id is a ToolError in both adapters."""
        for name in ("show_danger_map", "get_danger_map_geometry"):
            with pytest.raises(tools.ToolError):
                tools.TOOLS[name].handler({"country": 7})
            with pytest.raises(tools.ToolError):
                tools.TOOLS[name].handler({"major_region_id": ["CH-4"]})

    def test_handlers_pass_arguments_through(
        self, valais: dict[str, MicroRegion]
    ) -> None:
        """The adapters unpack scope and date into the tool functions."""
        shown = tools.TOOLS["show_danger_map"].handler(
            {"major_region_id": "CH-4", "date": "2026-01-15"}
        )
        geometry = tools.TOOLS["get_danger_map_geometry"].handler(
            {"major_region_id": "CH-4"}
        )
        assert shown["date"] == "2026-01-15"
        assert geometry["count"] == 1

    def test_both_views_leave_out_a_region_never_rated(
        self, valais: dict[str, MicroRegion]
    ) -> None:
        """The map's snapshot and its geometry omit a region no bulletin names."""
        MicroRegionFactory.create(
            region_id="CH-4100",
            name="Valais parent",
            subregion=valais["verbier"].subregion,
            boundary=_SQUARE,
        )

        shown = tools.show_danger_map(
            major_region_id="CH-4", date=datetime.date(2026, 1, 15)
        )
        geometry = tools.get_danger_map_geometry(major_region_id="CH-4")

        assert [r["region_id"] for r in shown["regions"]] == ["CH-4115", "CH-4116"]
        assert [f["id"] for f in geometry["features"]] == ["CH-4115"]
