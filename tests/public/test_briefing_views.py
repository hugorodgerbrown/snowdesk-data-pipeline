"""
tests/public/test_briefing_views.py — The social briefing's two pages (SNOW-1630).

Covers ``apps/public/briefing_views.py``:
  - the staff preview redirects a signed-out visitor and a non-staff
    account to the admin login, as ``staff_member_required`` does;
  - the preview shows five slides, a link to each and the caption;
  - with no bulletin it says "No bulletin for this day", renders no slide
    artboard and no slide link, and never writes a caption;
  - the slide page is 1080 × 1350, public, noindex, with no og:image or
    twitter:image and none of the site's chrome;
  - the cover's eyebrow names the region, its problem chip spans two
    columns only from Considerable, and a day with only "No distinct
    problem" draws no problem chip and no problem sentence;
  - snow (SNOW-1637): 10 cm or more leads the cover with its sentence and
    a first chip in place of the problem sentence; otherwise the week's
    total is the last chip, and a dry week has neither; slide 2 draws the
    page card's figures with the Zurich update time, or says no forecast
    is available;
  - the slide page answers 404 for an unknown resort, a bad date, a slide
    outside 1–5 and a day with no bulletin.
"""

from __future__ import annotations

import datetime
from typing import Any
from unittest.mock import patch

import pytest
from django.test import Client
from django.urls import reverse
from freezegun import freeze_time

from apps.bulletins.models import Bulletin, RegionDayRating
from apps.weather.models import Weather
from tests.factories import AccountFactory, UserFactory
from tests.public.test_social_briefing import (
    DAY,
    NOON,
    Scene,
    snow_days,
    verbier_scene,
)


@pytest.fixture
def scene(db: None) -> Scene:
    """Return the Verbier briefing scene."""
    return verbier_scene()


def _preview(day: datetime.date = DAY) -> str:
    """Return the staff preview's URL for Verbier on ``day``."""
    return reverse("public:briefing_preview", args=["verbier", day.isoformat()])


def _slide(n: int, slug: str = "verbier", day: str = DAY.isoformat()) -> str:
    """Return one slide page's URL."""
    return reverse("public:briefing_slide", args=[slug, day, n])


@pytest.fixture
def staff_client(db: None) -> Client:
    """Return a client signed in as staff."""
    client = Client()
    client.force_login(UserFactory.create())
    return client


@pytest.mark.django_db
class TestBriefingPreview:
    """The staff preview at /_briefing/<slug>/<date>/."""

    def test_anonymous_is_sent_to_the_admin_login(self, scene: Scene) -> None:
        """A signed-out visitor is redirected to log in."""
        response = Client().get(_preview())
        assert response.status_code == 302
        assert "/admin/login/" in response["Location"]

    def test_non_staff_is_sent_to_the_admin_login(self, scene: Scene) -> None:
        """A signed-in reader without staff rights is redirected too."""
        client = Client()
        client.force_login(AccountFactory.create().user)
        response = client.get(_preview())
        assert response.status_code == 302
        assert "/admin/login/" in response["Location"]

    def test_shows_five_slides_and_the_caption(
        self, scene: Scene, staff_client: Client
    ) -> None:
        """Every slide is drawn, linked at full size, and the caption is there."""
        response = staff_client.get(_preview())
        assert response.status_code == 200
        html = response.content.decode()
        for n in range(1, 6):
            assert f'data-briefing-slide="{n}"' in html
            assert _slide(n) in html
        assert html.count("briefing-slide--thumb") == 5
        assert "<textarea" in html and "readonly" in html
        assert "Verbier · Mon 7 Dec" in html
        assert "#verbier #skitouring" in html
        assert 'name="robots" content="noindex' in html

    def test_no_bulletin(self, scene: Scene, staff_client: Client) -> None:
        """No bulletin: the message, no artboard, no slide link, no caption."""
        day = DAY + datetime.timedelta(days=5)
        with patch("apps.public.briefing_views.build_caption") as caption:
            response = staff_client.get(_preview(day))
        assert response.status_code == 200
        html = response.content.decode()
        assert "No bulletin for this day" in html
        assert "briefing-slide" not in html
        assert "/social/briefing/" not in html
        caption.assert_not_called()

    def test_bad_date_is_404(self, scene: Scene, staff_client: Client) -> None:
        """A date that does not parse is not found."""
        url = reverse("public:briefing_preview", args=["verbier", "2026-13-40"])
        assert staff_client.get(url).status_code == 404


@pytest.mark.django_db
class TestBriefingSlide:
    """One slide at /social/briefing/<slug>/<date>/<n>/."""

    @pytest.mark.parametrize("n", [1, 2, 3, 4, 5])
    def test_slide_is_public_and_bare(self, scene: Scene, n: int) -> None:
        """200 without a session, noindex, no share images, no site chrome."""
        response = Client().get(_slide(n))
        assert response.status_code == 200
        html = response.content.decode()
        assert f'data-briefing-slide="{n}"' in html
        assert html.count('class="briefing-slide') == 1
        assert 'name="robots" content="noindex, nofollow"' in html
        assert "og:image" not in html
        assert "twitter:image" not in html
        assert 'property="og:title"' not in html
        assert "<nav" not in html
        assert 'data-testid="site-footer"' not in html
        assert "<script" not in html.split("</head>")[1]

    def test_cover_names_the_region_once(self, scene: Scene) -> None:
        """The eyebrow names the region; the level carries no second region line."""
        html = Client().get(_slide(1)).content.decode()
        assert "Moderate" in html
        assert html.count("Martigny-Verbier") == 1
        assert "Martigny-Verbier region" not in html
        assert "Gliding snow on all but N, NE, NW, below 2,600 m." in html
        assert "Sunny, 4° in Verbier and −5° on Mont Fort." in html
        assert "social/briefing/verbier" in html

    def test_cover_eyebrow_and_problem_chip(self, scene: Scene) -> None:
        """The eyebrow names the region; at Moderate the problem chip is one column."""
        html = Client().get(_slide(1)).content.decode()
        assert "Daily update • Martigny-Verbier" in html
        assert "Daily briefing" not in html
        assert "data-briefing-problem-chip" in html
        assert "briefing-stat--wide" not in html

    def test_cover_problem_chip_is_wide_at_considerable(self, scene: Scene) -> None:
        """At Considerable the problem chip spans two columns."""
        RegionDayRating.objects.filter(date=DAY).update(
            max_rating=RegionDayRating.Rating.CONSIDERABLE
        )
        html = Client().get(_slide(1)).content.decode()
        assert "briefing-stat--wide" in html

    def test_cover_leaves_out_no_distinct_problem(self, scene: Scene) -> None:
        """A day with only "No distinct problem" has no problem chip or sentence."""
        model = scene.bulletin.render_model
        model["traits"] = model["traits"][1:]
        Bulletin.objects.filter(pk=scene.bulletin.pk).update(render_model=model)
        html = Client().get(_slide(1)).content.decode()
        assert "data-briefing-problem-chip" not in html
        assert "No distinct problem" not in html
        assert "Sunny, 4° in Verbier and −5° on Mont Fort." in html

    def test_problems_slide(self, scene: Scene) -> None:
        """Slide 3 has the streak, each problem and the quoted note."""
        html = Client().get(_slide(3)).content.decode()
        assert "Martigny-Verbier region" in html
        assert "unchanged for 11 days" in html
        assert html.count("data-briefing-problem") == 2
        assert "All but N, NE, NW" in html
        assert "Caution is to be exercised in areas with glide cracks." in html
        assert "issued Sun 6 Dec 17:00, valid until Mon 7 Dec 17:00" in html

    def test_weather_slide(self, scene: Scene) -> None:
        """Slide 4 has a row per point, highest first."""
        html = Client().get(_slide(4)).content.decode()
        assert html.index("Mont Fort") < html.index("Ruinettes")
        assert "Gusts to 26 km/h, from the E" in html
        assert "2,900 m" in html

    def test_snowpack_slide(self, scene: Scene) -> None:
        """Slide 5 quotes the snowpack and names the issue time."""
        html = Client().get(_slide(5)).content.decode()
        assert "“At elevated altitudes" in html
        assert "SLF, Sun 6 Dec 17:00" in html

    def test_problem_notes_are_quoted(self, scene: Scene) -> None:
        """Slide 3 puts the forecaster's problem note in quotation marks."""
        html = Client().get(_slide(3)).content.decode()
        assert "“On steep grassy slopes" in html
        assert "with glide cracks.”" in html

    def test_snowpack_slide_without_snowpack_keeps_the_issue_time(
        self, scene: Scene
    ) -> None:
        """With no snowpack text, slide 5 drops the quote but not the issue time."""
        model = dict(scene.bulletin.render_model)
        model["prose"] = {**model.get("prose", {}), "snowpack_structure": None}
        scene.bulletin.render_model = model
        scene.bulletin.save(update_fields=["render_model"])
        html = Client().get(_slide(5)).content.decode()
        assert "data-briefing-quote" not in html
        assert "SLF, Sun 6 Dec 17:00" in html

    @freeze_time(NOON)
    def test_cover_led_by_snow(self, scene: Scene) -> None:
        """Snow due: its sentence replaces the problem's, and its chip comes first."""
        snow_days(scene.top, {0: 8.0, 1: 8.0, 2: 0.0})
        html = Client().get(_slide(1)).content.decode()
        assert 'data-briefing-snow-lead="due"' in html
        assert "12 cm of snow due on Mont Fort today and tomorrow." in html
        assert "Gliding snow on all but N, NE, NW, below 2,600 m." not in html
        assert html.index("data-briefing-snow-chip") < html.index(
            "data-briefing-problem-chip"
        )
        assert "Next 48 h" in html
        assert "Sunshine" not in html
        # The level and the problem chip stay whatever leads.
        assert "Moderate" in html
        assert "data-briefing-problem-chip" in html
        assert "data-briefing-week-chip" not in html

    @freeze_time(NOON)
    def test_cover_without_a_lead_shows_the_week(self, scene: Scene) -> None:
        """Under 10 cm: the problem sentence stays, the week's total is last."""
        snow_days(scene.top, {1: 3.0, 3: 4.0})
        html = Client().get(_slide(1)).content.decode()
        assert "data-briefing-snow-lead" not in html
        assert "data-briefing-snow-chip" not in html
        assert "Gliding snow on all but N, NE, NW, below 2,600 m." in html
        assert "data-briefing-week-chip" in html
        assert "Snow by Sun" in html
        assert "Sunshine" not in html
        assert html.index("data-briefing-problem-chip") < html.index(
            "data-briefing-week-chip"
        )

    @freeze_time(NOON)
    def test_dry_cover_has_no_snow_chip(self, scene: Scene) -> None:
        """A dry week: neither snow chip."""
        html = Client().get(_slide(1)).content.decode()
        assert "data-briefing-snow-chip" not in html
        assert "data-briefing-week-chip" not in html
        assert "Sunshine" in html

    @freeze_time(NOON)
    def test_snow_slide(self, scene: Scene) -> None:
        """Slide 2 draws the card's rows, highest first, and the Zurich update time."""
        snow_days(scene.top, {1: 3.0, 3: 4.0})
        Weather.objects.update(
            fetched_at=datetime.datetime(2026, 12, 7, 5, 0, tzinfo=datetime.UTC)
        )
        html = Client().get(_slide(2)).content.decode()
        assert "Snow this week" in html
        assert "data-briefing-snow-week" in html
        assert html.count('data-testid="snow-week-row"') == 3
        assert html.index('data-role="top"') < html.index('data-role="base"')
        assert "Source: Open-Meteo forecast, updated 06:00" in html
        assert "Hourly forecast" not in html
        assert "data-briefing-snow-none" not in html

    def test_snow_slide_without_a_forecast(self, db: None) -> None:
        """No Weather rows: slide 2 says no forecast is available."""
        verbier_scene(weather=False)
        html = Client().get(_slide(2)).content.decode()
        assert "data-briefing-snow-none" in html
        assert "No snowfall forecast is available for this week." in html
        assert 'data-testid="snow-week-row"' not in html

    @pytest.mark.parametrize(
        ("args"),
        [
            {"slug": "nowhere"},
            {"day": "2026-02-30"},
            {"day": "7-12-2026"},
            {"day": (DAY + datetime.timedelta(days=5)).isoformat()},
        ],
    )
    def test_not_found(self, scene: Scene, args: dict[str, Any]) -> None:
        """Unknown resort, bad date or no bulletin: 404."""
        assert Client().get(_slide(1, **args)).status_code == 404

    @pytest.mark.parametrize("n", [0, 6])
    def test_slide_outside_one_to_five(self, scene: Scene, n: int) -> None:
        """Only slides 1–5 exist."""
        assert Client().get(_slide(n)).status_code == 404
