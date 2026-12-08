"""
tests/public/test_social_briefing.py — The daily social briefing builder (SNOW-1630).

Covers ``apps/public/social_briefing.py``:
  - the problems, their names, aspect wording and elevation bands;
  - the sky word's thresholds (0.75 and 0.4 exactly) and no word without
    sun data;
  - the weekday from the date, and the issue time in Europe/Zurich in both
    the briefing and the caption;
  - the snowpack and problem quotes as visible text, for SLF, ALBINA and
    Météo-France bulletins;
  - the region named beside the level, with its streak;
  - a missing Weather row and a missing value rendering as "–";
  - ``None`` with no bulletin;
  - the caption's text, line by line;
  - the cover photograph and its fallback.

``verbier_day`` is the shared scene: a Verbier-like resort with Base, Mid
and Top points in the Martigny-Verbier region, an SLF bulletin for 7 Dec
2026 and a run of Moderate days. ``tests/public/test_briefing_views.py``
uses it too.
"""

from __future__ import annotations

import datetime
import json
from dataclasses import dataclass
from datetime import UTC
from pathlib import Path
from typing import Any

import pytest
from django.utils import timezone

from apps.bulletins.models import Bulletin, RegionDayRating
from apps.bulletins.services.render_model import RENDER_MODEL_VERSION
from apps.locations.models import Location, ResortLocation
from apps.public.social_briefing import (
    HERO_FALLBACK,
    MISSING,
    build_briefing,
    build_caption,
    hero_path,
    sky_word,
)
from apps.regions.models import Resort
from tests.factories import (
    BulletinFactory,
    LocationFactory,
    MicroRegionFactory,
    RegionBulletinFactory,
    RegionDayRatingFactory,
    ResortFactory,
    ResortLocationFactory,
    WeatherFactory,
)

DAY = datetime.date(2026, 12, 7)
SENTINELS = Path(__file__).resolve().parents[1] / "sentinels"

GLIDE_NOTE = (
    "<p>On steep grassy slopes individual gliding avalanches are possible.</p>"
    "\n  <p>Caution is to be exercised in   areas with glide cracks.</p>"
)
SNOWPACK = (
    '<h1 contenteditable="false">Snowpack</h1><p>At elevated altitudes, snow '
    "depths are well above average.</p>\n<p>The snow layering is <b>mostly</b> "
    "favourable.</p>"
)


def verbier_render_model() -> dict[str, Any]:
    """Return a current render model shaped like SLF's Verbier day."""
    return {
        "version": RENDER_MODEL_VERSION,
        "source": "SLF",
        "danger": {"key": "moderate", "number": 2, "subdivision": None, "ratings": []},
        "traits": [
            {
                "category": "wet",
                "time_period": "all_day",
                "problems": [
                    {
                        "problem_type": "gliding_snow",
                        "aspects": ["E", "SE", "S", "SW", "W"],
                        "elevation": {
                            "lower": None,
                            "upper": 2600,
                            "treeline": False,
                            "treeline_side": None,
                        },
                        "comment_html": GLIDE_NOTE,
                    }
                ],
            },
            {
                "category": "dry",
                "time_period": "all_day",
                "problems": [
                    {
                        "problem_type": "no_distinct_avalanche_problem",
                        "aspects": ["N", "NE", "E", "W", "NW"],
                        "elevation": {
                            "lower": 2200,
                            "upper": None,
                            "treeline": False,
                            "treeline_side": None,
                        },
                        "comment_html": "",
                    }
                ],
            },
        ],
        "prose": {"snowpack_structure": SNOWPACK},
        "metadata": {},
    }


def briefing_bulletin(
    region: Any, render_model: dict[str, Any], **kwargs: Any
) -> Bulletin:
    """Create a bulletin forecasting ``DAY`` for ``region``, issued Sun 6 Dec 17:00 CET."""
    bulletin = BulletinFactory.create(
        render_model=render_model,
        render_model_version=RENDER_MODEL_VERSION,
        issued_at=datetime.datetime(2026, 12, 6, 16, 0, tzinfo=UTC),
        valid_from=datetime.datetime(2026, 12, 6, 16, 0, tzinfo=UTC),
        valid_to=datetime.datetime(2026, 12, 7, 16, 0, tzinfo=UTC),
        **kwargs,
    )
    RegionBulletinFactory.create(bulletin=bulletin, region=region)
    return bulletin


@dataclass
class Scene:
    """The Verbier-like scene the briefing tests build on."""

    resort: Resort
    base: Location
    mid: Location
    top: Location
    bulletin: Bulletin


def _sun(day: datetime.date, hour: int, minute: int) -> datetime.datetime:
    """Return a CET wall-clock instant on ``day``."""
    return datetime.datetime(
        day.year,
        day.month,
        day.day,
        hour,
        minute,
        tzinfo=datetime.timezone(datetime.timedelta(hours=1)),
    )


def verbier_scene(*, weather: bool = True) -> Scene:
    """Build Verbier in the Martigny-Verbier region, rated Moderate for 11 days."""
    region = MicroRegionFactory.create(region_id="CH-4115", name="Martigny-Verbier")
    resort = ResortFactory.create(name="Verbier", region=region)
    points = {}
    for role, name, height in (
        (ResortLocation.ROLE.BASE, "Verbier", 1494.0),
        (ResortLocation.ROLE.MID, "Ruinettes", 2177.0),
        (ResortLocation.ROLE.TOP, "Mont Fort", 3292.0),
    ):
        location = LocationFactory.create(name=name, elevation_m=height)
        ResortLocationFactory.create(resort=resort, location=location, role=role)
        points[role] = location
    if weather:
        for role, high, low, gust in (
            (ResortLocation.ROLE.BASE, 4.4, -1.2, 10.0),
            (ResortLocation.ROLE.MID, 2.0, -1.0, 27.0),
            (ResortLocation.ROLE.TOP, -4.6, -7.0, 26.0),
        ):
            WeatherFactory.create(
                location=points[role],
                observed_on=DAY,
                temperature_2m_max=high,
                temperature_2m_min=low,
                wind_gusts_10m_max=gust,
                wind_direction_10m_dominant=90.0,
                sunrise=_sun(DAY, 8, 0),
                sunset=_sun(DAY, 17, 0),
                sunshine_duration=29000.0,
                freezing_level_height=2870.0,
                snowfall_sum=0.0,
            )
    for offset in range(11):
        RegionDayRatingFactory.create(
            region=region,
            date=DAY - datetime.timedelta(days=offset),
            max_rating=RegionDayRating.Rating.MODERATE,
            min_rating=RegionDayRating.Rating.MODERATE,
        )
    RegionDayRatingFactory.create(
        region=region,
        date=DAY - datetime.timedelta(days=11),
        max_rating=RegionDayRating.Rating.CONSIDERABLE,
    )
    bulletin = briefing_bulletin(region, verbier_render_model())
    # The day's rating names its bulletin, as recompute_region_day writes it.
    RegionDayRating.objects.filter(region=region, date=DAY).update(
        source_bulletin=bulletin
    )
    return Scene(
        resort=Resort.objects.select_related("region", "location").get(pk=resort.pk),
        base=points[ResortLocation.ROLE.BASE],
        mid=points[ResortLocation.ROLE.MID],
        top=points[ResortLocation.ROLE.TOP],
        bulletin=bulletin,
    )


@pytest.fixture
def verbier_day(db: None) -> Scene:
    """Return the Verbier scene with weather at every point."""
    return verbier_scene()


# ---------------------------------------------------------------------------
# sky_word
# ---------------------------------------------------------------------------


class TestSkyWord:
    """The sky word reads the sunshine share of the daylight."""

    SUNRISE = datetime.datetime(2026, 12, 7, 8, 0, tzinfo=UTC)
    SUNSET = datetime.datetime(2026, 12, 7, 18, 0, tzinfo=UTC)  # 36,000 s

    @pytest.mark.parametrize(
        ("sunshine", "word"),
        [
            (36000.0, "Sunny"),
            (27000.0, "Sunny"),  # 0.75 exactly
            (26999.0, "Sunny spells"),
            (14400.0, "Sunny spells"),  # 0.4 exactly
            (14399.0, "Cloudy"),
            (0.0, "Cloudy"),
        ],
    )
    def test_thresholds(self, sunshine: float, word: str) -> None:
        """At 0.75 and over Sunny, at 0.4 and over Sunny spells, else Cloudy."""
        sky = sky_word(sunshine, self.SUNRISE, self.SUNSET)
        assert sky is not None
        assert sky.word == word

    def test_icon_follows_the_word(self) -> None:
        """Each word has its weather icon."""
        sky = sky_word(36000.0, self.SUNRISE, self.SUNSET)
        assert sky is not None
        assert sky.icon.endswith("clear-day.svg")

    @pytest.mark.parametrize("missing", ["sunshine", "sunrise", "sunset"])
    def test_no_word_without_sun_data(self, missing: str) -> None:
        """A missing sunshine, sunrise or sunset gives no word."""
        args: dict[str, Any] = {
            "sunshine_s": 30000.0,
            "sunrise": self.SUNRISE,
            "sunset": self.SUNSET,
        }
        args[{"sunshine": "sunshine_s"}.get(missing, missing)] = None
        assert sky_word(**args) is None

    def test_no_word_without_daylight(self) -> None:
        """A sunset at or before sunrise is no day to share."""
        assert sky_word(100.0, self.SUNSET, self.SUNRISE) is None


# ---------------------------------------------------------------------------
# build_briefing
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestBuildBriefing:
    """build_briefing assembles the day from the site's own data."""

    def test_none_without_a_bulletin(self, verbier_day: Scene) -> None:
        """A day the region has no bulletin for has no briefing."""
        assert (
            build_briefing(verbier_day.resort, DAY + datetime.timedelta(days=3)) is None
        )

    def test_weekday_from_the_date(self, verbier_day: Scene) -> None:
        """7 Dec 2026 is a Monday."""
        briefing = build_briefing(verbier_day.resort, DAY)
        assert briefing is not None
        assert briefing.day_label == "Mon 7 Dec"

    def test_issue_time_in_zurich(self, verbier_day: Scene) -> None:
        """16:00 UTC is shown as 17:00 Zurich wall-clock time."""
        briefing = build_briefing(verbier_day.resort, DAY)
        assert briefing is not None
        assert briefing.issued_at == verbier_day.bulletin.issued_at
        assert briefing.issued_label == "Sun 6 Dec 17:00"
        assert briefing.valid_to_label == "Mon 7 Dec 17:00"
        assert briefing.provider == "SLF"

    def test_region_named_beside_the_level(self, verbier_day: Scene) -> None:
        """The level is the region's, with its name and its streak."""
        briefing = build_briefing(verbier_day.resort, DAY)
        assert briefing is not None
        assert briefing.level.label == "Moderate"
        assert briefing.level.figure == "2"
        assert briefing.region_line == "Martigny-Verbier region"
        assert briefing.streak_days == 11
        assert briefing.streak_line == "unchanged for 11 days"

    def test_one_day_streak_is_not_said(self, verbier_day: Scene) -> None:
        """A level that changed today says nothing about holding."""
        RegionDayRating.objects.filter(
            region=verbier_day.resort.region, date=DAY - datetime.timedelta(days=1)
        ).update(max_rating=RegionDayRating.Rating.LOW)
        briefing = build_briefing(verbier_day.resort, DAY)
        assert briefing is not None
        assert briefing.streak_days == 1
        assert briefing.streak_line == ""

    def test_level_falls_back_to_the_render_model(self, db: None) -> None:
        """With no rating row yet the bulletin's headline key is the level."""
        region = MicroRegionFactory.create(name="Val d'Hérens")
        resort = ResortFactory.create(region=region)
        briefing_bulletin(region, verbier_render_model())
        briefing = build_briefing(resort, DAY)
        assert briefing is not None
        assert briefing.level.max_rating == "moderate"
        assert briefing.streak_days is None

    def test_problems_and_aspect_wording(self, verbier_day: Scene) -> None:
        """Each problem carries its name, aspect words and band, in trait order."""
        briefing = build_briefing(verbier_day.resort, DAY)
        assert briefing is not None
        glide, quiet = briefing.problems
        assert glide.name == "Gliding snow"
        assert glide.aspect_text == "All but N, NE, NW"
        assert glide.elevation.display == "below 2,600 m"
        assert glide.icon.endswith("Gliding-Snow.svg")
        assert quiet.name == "No distinct problem"
        assert quiet.aspect_text == "All but SE, S, SW"
        assert quiet.elevation.display == "above 2,200 m"
        assert briefing.headline == "Gliding snow on all but N, NE, NW, below 2,600 m."

    def test_cover_problem_skips_no_distinct_problem(self, db: None) -> None:
        """The cover's problem is the first that names one, past the quiet ones."""
        region = MicroRegionFactory.create()
        resort = ResortFactory.create(region=region)
        model = verbier_render_model()
        model["traits"].reverse()
        briefing_bulletin(region, model)
        briefing = build_briefing(resort, DAY)
        assert briefing is not None
        assert briefing.main_problem is not None
        assert briefing.main_problem.name == "No distinct problem"
        assert briefing.cover_problem is not None
        assert briefing.cover_problem.name == "Gliding snow"

    @pytest.mark.parametrize(
        "problem_type", ["no_distinct_avalanche_problem", "favourable_situation"]
    )
    def test_no_cover_problem_on_a_quiet_day(self, db: None, problem_type: str) -> None:
        """A day whose only problem names none has no cover problem."""
        region = MicroRegionFactory.create()
        resort = ResortFactory.create(region=region)
        model = verbier_render_model()
        model["traits"] = [
            {
                "problems": [
                    {"problem_type": problem_type, "aspects": [], "elevation": None}
                ]
            }
        ]
        briefing_bulletin(region, model)
        briefing = build_briefing(resort, DAY)
        assert briefing is not None
        assert briefing.cover_problem is None

    @pytest.mark.parametrize(
        ("rating", "wide"),
        [
            (RegionDayRating.Rating.LOW, False),
            (RegionDayRating.Rating.MODERATE, False),
            (RegionDayRating.Rating.CONSIDERABLE, True),
            (RegionDayRating.Rating.HIGH, True),
        ],
    )
    def test_problem_chip_is_wide_from_considerable(
        self, verbier_day: Scene, rating: str, wide: bool
    ) -> None:
        """The cover's problem chip spans two columns at level 3 and up."""
        RegionDayRating.objects.filter(date=DAY).update(max_rating=rating)
        briefing = build_briefing(verbier_day.resort, DAY)
        assert briefing is not None
        assert briefing.cover_problem_is_wide is wide

    def test_eyebrow_names_the_region(self, verbier_day: Scene) -> None:
        """The cover's eyebrow reads "Daily update • {region}"."""
        briefing = build_briefing(verbier_day.resort, DAY)
        assert briefing is not None
        assert briefing.eyebrow == "Daily update • Martigny-Verbier"

    def test_problem_sentence_without_aspects_or_band(self, db: None) -> None:
        """A problem with neither half is named alone."""
        region = MicroRegionFactory.create()
        resort = ResortFactory.create(region=region)
        model = verbier_render_model()
        model["traits"] = [
            {
                "problems": [
                    {"problem_type": "wind_slab", "aspects": [], "elevation": None}
                ]
            }
        ]
        briefing_bulletin(region, model)
        briefing = build_briefing(resort, DAY)
        assert briefing is not None
        assert briefing.headline == "Wind slab."

    def test_no_problems(self, db: None) -> None:
        """A bulletin with no problems says so in a fixed sentence."""
        region = MicroRegionFactory.create()
        resort = ResortFactory.create(region=region)
        model = verbier_render_model()
        model["traits"] = []
        briefing_bulletin(region, model)
        briefing = build_briefing(resort, DAY)
        assert briefing is not None
        assert briefing.problems == ()
        assert briefing.headline == "The bulletin names no avalanche problem."
        assert "Main problem" not in build_caption(briefing)

    def test_quotes_are_visible_text(self, verbier_day: Scene) -> None:
        """Tags are stripped, whitespace collapsed, the heading dropped."""
        briefing = build_briefing(verbier_day.resort, DAY)
        assert briefing is not None
        assert briefing.snowpack == (
            "At elevated altitudes, snow depths are well above average. "
            "The snow layering is mostly favourable."
        )
        assert briefing.problems[0].note == (
            "On steep grassy slopes individual gliding avalanches are possible. "
            "Caution is to be exercised in areas with glide cracks."
        )
        assert briefing.problems[1].note == ""

    def test_failed_render_model_is_not_briefed(self, db: None) -> None:
        """A failed build's error sentinel is no briefing, not "no problem"."""
        region = MicroRegionFactory.create()
        resort = ResortFactory.create(region=region)
        briefing_bulletin(
            region, {"version": 0, "error": "boom", "error_type": "ValueError"}
        )
        assert build_briefing(resort, DAY) is None

    def test_stale_render_model_is_not_briefed(self, db: None) -> None:
        """A render model older than the current version is not briefed."""
        region = MicroRegionFactory.create()
        resort = ResortFactory.create(region=region)
        bulletin = briefing_bulletin(region, verbier_render_model())
        bulletin.render_model_version = 0
        bulletin.save(update_fields=["render_model_version"])
        assert build_briefing(resort, DAY) is None

    def test_missing_snowpack_leaves_the_quote_out(self, db: None) -> None:
        """No snowpack_structure is an empty quote, not invented text."""
        region = MicroRegionFactory.create()
        resort = ResortFactory.create(region=region)
        model = verbier_render_model()
        model["prose"] = {"snowpack_structure": None}
        briefing_bulletin(region, model)
        briefing = build_briefing(resort, DAY)
        assert briefing is not None
        assert briefing.snowpack == ""

    @pytest.mark.parametrize(
        ("provider", "sentinel"),
        [
            (Bulletin.Source.SLF, "slf/C-split-day-multi-problem"),
            (Bulletin.Source.ALBINA, "albina/C-split-day-multi-problem"),
            (
                Bulletin.Source.METEOFRANCE,
                "meteofrance/C-elevation-split-multi-problem",
            ),
        ],
    )
    def test_quotes_for_every_provider(
        self, db: None, provider: str, sentinel: str
    ) -> None:
        """Each provider's prose arrives as text with no markup left in it."""
        properties = json.loads((SENTINELS / sentinel / "source.json").read_text())
        region = MicroRegionFactory.create()
        resort = ResortFactory.create(region=region)
        bulletin = BulletinFactory.create(
            built=True,
            raw_data={"properties": properties},
            source=provider,
            issued_at=datetime.datetime(2026, 12, 6, 16, 0, tzinfo=UTC),
            valid_from=datetime.datetime(2026, 12, 6, 16, 0, tzinfo=UTC),
            valid_to=datetime.datetime(2026, 12, 7, 16, 0, tzinfo=UTC),
        )
        RegionBulletinFactory.create(bulletin=bulletin, region=region)
        briefing = build_briefing(resort, DAY)
        assert briefing is not None
        assert briefing.snowpack
        texts = [briefing.snowpack, *(p.note for p in briefing.problems)]
        for text in texts:
            assert "<" not in text and ">" not in text
            assert "  " not in text and "\n" not in text
        assert briefing.problems
        if provider == Bulletin.Source.SLF:
            assert all(p.note for p in briefing.problems)

    def test_points_highest_first(self, verbier_day: Scene) -> None:
        """Top, Mid, Base, each named and with its height and wind."""
        briefing = build_briefing(verbier_day.resort, DAY)
        assert briefing is not None
        assert [p.name for p in briefing.points] == [
            "Mont Fort",
            "Ruinettes",
            "Verbier",
        ]
        top = briefing.points[0]
        assert top.elevation == "3,292 m"
        assert (top.high, top.low) == ("−5°", "−7°")
        assert top.wind == "Gusts to 26 km/h, from the E"
        assert briefing.sky is not None and briefing.sky.word == "Sunny"
        assert briefing.weather_sentence == "Sunny, 4° in Verbier and −5° on Mont Fort."
        assert briefing.sunshine == "8 h"
        assert briefing.freezing_level == "2,900 m"
        assert briefing.new_snow == "0 cm"

    def test_missing_weather_row_shows_dashes(self, db: None) -> None:
        """A point with no Weather row keeps its row with "–" in every value."""
        scene = verbier_scene(weather=False)
        briefing = build_briefing(scene.resort, DAY)
        assert briefing is not None
        assert len(briefing.points) == 3
        for point in briefing.points:
            assert not point.has_weather
            assert (point.high, point.low) == (MISSING, MISSING)
            assert point.wind == "Gusts to – km/h, from the –"
        assert briefing.sky is None
        assert briefing.sunshine == MISSING
        assert briefing.freezing_level == MISSING
        assert briefing.new_snow == MISSING
        assert briefing.weather_sentence == ""

    def test_missing_value_shows_a_dash(self, verbier_day: Scene) -> None:
        """A row lacking a value shows "–" for it alone; no sunshine drops the sky."""
        verbier_day.top.weather.update(
            temperature_2m_min=None, wind_direction_10m_dominant=None
        )
        verbier_day.base.weather.update(sunshine_duration=None)
        briefing = build_briefing(verbier_day.resort, DAY)
        assert briefing is not None
        top = briefing.points[0]
        assert (top.high, top.low) == ("−5°", MISSING)
        assert top.wind == "Gusts to 26 km/h, from the –"
        assert briefing.sky is None
        assert briefing.sunshine == MISSING
        assert briefing.weather_sentence == "4° in Verbier and −5° on Mont Fort."

    def test_unnamed_pin_takes_the_resort_name(self, db: None) -> None:
        """A Base that is the resort's anonymous pin is named after the resort."""
        region = MicroRegionFactory.create()
        resort = ResortFactory.create(
            name="Bruson", region=region, latitude=46.07, longitude=7.23
        )
        briefing_bulletin(region, verbier_render_model())
        resort = Resort.objects.select_related("region", "location").get(pk=resort.pk)
        briefing = build_briefing(resort, DAY)
        assert briefing is not None
        assert [p.name for p in briefing.points] == ["Bruson"]
        assert briefing.weather_sentence == ""

    def test_site_link(self, verbier_day: Scene, settings: Any) -> None:
        """The resort page's address, without its scheme."""
        settings.SITE_BASE_URL = "https://snowdesk.info"
        briefing = build_briefing(verbier_day.resort, DAY)
        assert briefing is not None
        assert briefing.site_link == "snowdesk.info/resorts/verbier"


# ---------------------------------------------------------------------------
# hero_path
# ---------------------------------------------------------------------------


class TestHeroPath:
    """The cover photograph is the resort's own, else the fallback."""

    def test_resort_with_a_photograph(self) -> None:
        """Verbier has its own photograph."""
        assert hero_path("verbier") == "social/briefing/verbier.jpg"

    def test_resort_without_one(self) -> None:
        """Any other resort takes the fallback."""
        assert hero_path("nowhere-at-all") == HERO_FALLBACK


# ---------------------------------------------------------------------------
# build_caption
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestBuildCaption:
    """The caption follows the approved caption's shape."""

    def test_caption_text(self, verbier_day: Scene) -> None:
        """Title, danger, problem, weather, swipe, sources, hashtags."""
        briefing = build_briefing(verbier_day.resort, DAY)
        assert briefing is not None
        assert build_caption(briefing) == "\n".join(
            [
                "Verbier · Mon 7 Dec",
                "",
                "Avalanche danger in the Martigny-Verbier region: Moderate (2), "
                "unchanged for 11 days.",
                "Main problem: gliding snow on all but N, NE, NW, below 2,600 m.",
                "Weather: sunny, 4° in Verbier and −5° on Mont Fort. "
                "Freezing level 2,900 m.",
                "",
                "Swipe for the avalanche problems, the weather by height and the "
                "snowpack. Plan your line on the live map: link in bio.",
                "",
                "Source: SLF avalanche bulletin, issued Sun 6 Dec 17:00. Weather: "
                "Open-Meteo. Not a substitute for the full bulletin or your own "
                "judgement.",
                "",
                "#verbier #skitouring #backcountryskiing #freeride #avalanche #snowdesk",
            ]
        )

    def test_caption_without_streak_or_weather(self, db: None) -> None:
        """No streak, no weather line; the slug's hyphens leave its hashtag."""
        region = MicroRegionFactory.create(name="Montana")
        resort = ResortFactory.create(name="Crans-Montana", region=region)
        briefing_bulletin(region, verbier_render_model())
        caption = build_caption(build_briefing(resort, DAY))  # type: ignore[arg-type]
        assert "Avalanche danger in the Montana region: Moderate (2).\n" in caption
        assert "Weather: sunny" not in caption
        assert caption.endswith(
            "#cransmontana #skitouring #backcountryskiing "
            "#freeride #avalanche #snowdesk"
        )

    def test_caption_without_sky(self, verbier_day: Scene) -> None:
        """No sky word leaves the temperatures, capitalised."""
        verbier_day.base.weather.update(
            sunshine_duration=None, freezing_level_height=None
        )
        caption = build_caption(build_briefing(verbier_day.resort, DAY))  # type: ignore[arg-type]
        assert "Weather: 4° in Verbier and −5° on Mont Fort.\n" in caption

    def test_caption_with_no_rating(self, db: None) -> None:
        """An unrated bulletin says so in the danger line."""
        region = MicroRegionFactory.create(name="Goms")
        resort = ResortFactory.create(region=region)
        model = verbier_render_model()
        model["danger"] = {"key": "no_rating"}
        briefing_bulletin(region, model)
        caption = build_caption(build_briefing(resort, DAY))  # type: ignore[arg-type]
        assert "Avalanche danger in the Goms region: no rating." in caption

    def test_caption_names_zurich_time(self, verbier_day: Scene) -> None:
        """The source line's issue time is Zurich wall-clock time."""
        briefing = build_briefing(verbier_day.resort, DAY)
        assert briefing is not None
        assert timezone.is_aware(briefing.issued_at)
        assert "issued Sun 6 Dec 17:00." in build_caption(briefing)
