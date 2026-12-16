"""
tests/public/test_widget_api.py — The home screen widget's JSON endpoint.

Covers ``apps/public/widget_api.py``: the payload's danger block (the
region's level, label and summary), the Base / Mid / Top points, the
fallbacks with no bulletin or no weather, and the public caching headers.
"""

from __future__ import annotations

from typing import Any

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.bulletins.models import RegionDayRating
from apps.public.widget_api import danger_summary
from apps.regions.models import Resort
from tests.factories import (
    BulletinFactory,
    LocationFactory,
    RegionDayRatingFactory,
    ResortFactory,
    ResortLocationFactory,
    WeatherFactory,
)

pytestmark = pytest.mark.django_db


def _render_model(comment: str = "", snowpack: str = "") -> dict[str, Any]:
    """Return a minimal render model with one problem comment and prose."""
    problems = [{"problem_type": "wind_slab", "comment_html": comment}]
    return {
        "version": 1,
        "traits": [{"problems": problems if comment else []}],
        "prose": {"snowpack_structure": snowpack},
    }


def _resort_with_points() -> Resort:
    """Return a resort with Base, Mid and Top points and today's weather."""
    resort = ResortFactory.create(name="Verbier")
    for role, height, t_min, t_max in (
        ("BASE", 1500.0, 8.2, 10.4),
        ("MID", 2177.0, 3.0, 6.0),
        ("TOP", 3292.0, -4.4, -1.0),
    ):
        location = LocationFactory.create(elevation_m=height)
        ResortLocationFactory.create(
            resort=resort, location=location, role=role, is_primary=role == "BASE"
        )
        WeatherFactory.create(
            location=location,
            temperature_2m_min=t_min,
            temperature_2m_max=t_max,
            snowfall_sum=0.0,
            wind_speed_10m_max=6.4,
            freezing_level_height=3460.0,
        )
    return resort


def _get(slug: str) -> Any:
    """GET the widget endpoint for one resort slug."""
    return Client().get(reverse("api:widget_resort", kwargs={"slug": slug}))


class TestDangerSummary:
    """The one-line summary under the level."""

    def test_first_problem_comment_leads(self) -> None:
        """The first problem's comment is the summary, as plain text."""
        model = _render_model(comment="<p>Wind slabs  formed.</p>", snowpack="Deep.")
        assert danger_summary(model) == "Wind slabs formed."

    def test_snowpack_when_no_problem(self) -> None:
        """A bulletin naming no problem falls back to the snowpack prose."""
        assert danger_summary(_render_model(snowpack="<p>Deep layers.</p>")) == (
            "Deep layers."
        )

    def test_long_text_is_trimmed(self) -> None:
        """A long paragraph is trimmed with an ellipsis."""
        summary = danger_summary(_render_model(comment="word " * 200))
        assert len(summary) <= 280
        assert summary.endswith("…")

    def test_empty_model(self) -> None:
        """An empty render model gives an empty summary."""
        assert danger_summary({}) == ""


class TestWidgetResort:
    """``GET /api/widget/resorts/<slug>/``."""

    def test_points_in_role_order(self) -> None:
        """Base, Mid and Top come back rounded, in that order."""
        resort = _resort_with_points()

        response = _get(resort.slug)

        assert response.status_code == 200
        payload = response.json()
        assert payload["resort"]["name"] == "Verbier"
        assert payload["resort"]["url"].endswith(resort.get_absolute_url())
        assert payload["date"] == timezone.localdate().isoformat()
        assert [p["role"] for p in payload["points"]] == ["base", "mid", "top"]
        base = payload["points"][0]
        assert base == {
            "role": "base",
            "label": "Base",
            "elevation_m": 1500,
            "temp_min_c": 8,
            "temp_max_c": 10,
            "snow_cm": 0,
            "wind_kmh": 6,
            "freezing_level_m": 3460,
            "borrowed_from": None,
        }
        assert payload["points"][2]["temp_min_c"] == -4
        assert payload["generated_at"] is not None

    def test_danger_is_the_regions(self) -> None:
        """The level, its label and the summary come from the region's day."""
        resort = _resort_with_points()
        bulletin = BulletinFactory.create(
            render_model=_render_model(comment="With new snow, wind slabs.")
        )
        RegionDayRatingFactory.create(
            region=resort.region,
            date=timezone.localdate(),
            max_rating=RegionDayRating.Rating.MODERATE,
            min_rating=RegionDayRating.Rating.MODERATE,
            source_bulletin=bulletin,
            source="SLF",
        )

        danger = _get(resort.slug).json()["danger"]

        assert danger["level"] == 2
        assert danger["key"] == "moderate"
        assert danger["label"] == "Moderate"
        assert danger["region_id"] == resort.region.region_id
        assert danger["region_name"] == resort.region.name
        assert danger["summary"] == "With new snow, wind slabs."

    def test_no_bulletin_is_null_danger(self) -> None:
        """With no rated day the danger block is null."""
        resort = _resort_with_points()
        assert _get(resort.slug).json()["danger"] is None

    def test_point_without_weather_keeps_its_height(self) -> None:
        """A point with no row today has null figures, not a missing row."""
        resort = ResortFactory.create()
        location = LocationFactory.create(elevation_m=2000.0)
        ResortLocationFactory.create(resort=resort, location=location, role="MID")

        payload = _get(resort.slug).json()

        mid = next(p for p in payload["points"] if p["role"] == "mid")
        assert mid["elevation_m"] == 2000
        assert mid["temp_max_c"] is None
        assert payload["generated_at"] is None

    def test_borrowed_base_names_its_lender(self) -> None:
        """An uncurated resort's borrowed Base says whose forecast it is."""
        resort = ResortFactory.create(curated=False, latitude=46.1, longitude=7.4)
        lender = LocationFactory.create(
            name="Le Châble", latitude=46.11, longitude=7.41, elevation_m=820.0
        )
        ResortLocationFactory.create(
            resort=ResortFactory.create(), location=lender, role="BASE"
        )
        WeatherFactory.create(location=lender)

        base = _get(resort.slug).json()["points"][0]

        assert base["borrowed_from"]["name"] == "Le Châble"
        assert base["borrowed_from"]["distance_km"] >= 0

    def test_public_cache_headers(self) -> None:
        """The answer is publicly cacheable and does not vary on the cookie."""
        resort = _resort_with_points()

        response = _get(resort.slug)

        assert "public" in response["Cache-Control"]
        assert "max-age=300" in response["Cache-Control"]
        assert "Cookie" not in response.get("Vary", "")

    def test_unknown_resort_is_404(self) -> None:
        """An unknown slug is a 404."""
        assert _get("nowhere").status_code == 404

    def test_retired_resort_is_404(self) -> None:
        """A retired resort is off the widget too."""
        resort = ResortFactory.create(retired=True)
        assert _get(resort.slug).status_code == 404

    def test_post_is_refused(self) -> None:
        """Only GET is served."""
        resort = _resort_with_points()
        url = reverse("api:widget_resort", kwargs={"slug": resort.slug})
        assert Client().post(url).status_code == 405
