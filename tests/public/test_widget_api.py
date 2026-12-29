"""
tests/public/test_widget_api.py — The home screen widget's JSON endpoint.

Covers ``apps/public/widget_api.py``: the payload's danger block (the
region's level, label and summary), the Base / Mid / Top points, the
fallbacks with no bulletin or no weather, each point's week (SNOW-1681),
the day-to-day danger (SNOW-1683), the 0° level hour by hour (SNOW-1684)
and the public caching headers.
"""

from __future__ import annotations

import datetime
from collections.abc import Sequence
from typing import Any

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.bulletins.models import RegionDayRating
from apps.public.widget_api import (
    build_freezing_day,
    build_week,
    danger_summary,
    resort_freezing_level,
)
from apps.regions.models import Resort
from tests.factories import (
    BulletinFactory,
    LocationFactory,
    RegionDayRatingFactory,
    ResortFactory,
    ResortLocationFactory,
    WeatherFactory,
    following_days,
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
            wind_direction_10m_dominant=271.6,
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

    def test_no_limit_keeps_the_text_whole(self) -> None:
        """With max_chars=None the text comes back untrimmed."""
        summary = danger_summary(_render_model(comment="word " * 200), max_chars=None)
        assert summary == ("word " * 200).strip()

    def test_empty_model(self) -> None:
        """An empty render model gives an empty summary."""
        assert danger_summary({}) == ""


class TestResortFreezingLevel:
    """The resort's one 0° level (SNOW-1682)."""

    def test_mean_rounded_to_ten_metres(self) -> None:
        """The points' grid-cell noise averages out to one figure."""
        assert resort_freezing_level([3460.0, 3460.0, 3480.0]) == 3470

    def test_no_figures(self) -> None:
        """No point with a figure is no level."""
        assert resort_freezing_level([]) is None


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
            "wind_direction_deg": 272,
            "freezing_level_m": 3460,
            "borrowed_from": None,
            "week": [
                {
                    "date": timezone.localdate().isoformat(),
                    "icon": "cloudy.svg",
                    "temp_max_c": 10,
                    "temp_min_c": 8,
                    "snow_cm": 0,
                }
            ],
        }
        assert payload["points"][2]["temp_min_c"] == -4
        assert payload["freezing_level_m"] == 3460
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

    def test_danger_days_wait_for_tomorrows_bulletin(self) -> None:
        """Yesterday and today carry levels; tomorrow is null until it is out."""
        resort = _resort_with_points()
        today = timezone.localdate()
        bulletin = BulletinFactory.create(render_model=_render_model())
        for offset, rating in (
            (-1, RegionDayRating.Rating.LOW),
            (0, RegionDayRating.Rating.MODERATE),
        ):
            RegionDayRatingFactory.create(
                region=resort.region,
                date=today + datetime.timedelta(days=offset),
                max_rating=rating,
                min_rating=rating,
                source_bulletin=bulletin,
            )

        days = _get(resort.slug).json()["danger_days"][-3:]

        assert days == [
            {
                "date": (today - datetime.timedelta(days=1)).isoformat(),
                "level": 1,
                "key": "low",
            },
            {"date": today.isoformat(), "level": 2, "key": "moderate"},
            {
                "date": (today + datetime.timedelta(days=1)).isoformat(),
                "level": None,
                "key": None,
            },
        ]

    def test_danger_days_reach_four_days_back(self) -> None:
        """Six days, oldest first: four days ago through tomorrow (SNOW-1687)."""
        resort = _resort_with_points()
        today = timezone.localdate()
        RegionDayRatingFactory.create(
            region=resort.region,
            date=today - datetime.timedelta(days=4),
            max_rating=RegionDayRating.Rating.CONSIDERABLE,
            min_rating=RegionDayRating.Rating.CONSIDERABLE,
            source_bulletin=BulletinFactory.create(render_model=_render_model()),
        )

        days = _get(resort.slug).json()["danger_days"]

        assert [d["date"] for d in days] == [
            (today + datetime.timedelta(days=offset)).isoformat()
            for offset in range(-4, 2)
        ]
        assert days[0]["level"] == 3

    def test_tomorrow_fills_in_once_published(self) -> None:
        """An evening bulletin for tomorrow gives it a level."""
        resort = _resort_with_points()
        tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        RegionDayRatingFactory.create(
            region=resort.region,
            date=tomorrow,
            max_rating=RegionDayRating.Rating.CONSIDERABLE,
            min_rating=RegionDayRating.Rating.CONSIDERABLE,
            source_bulletin=BulletinFactory.create(render_model=_render_model()),
        )

        days = _get(resort.slug).json()["danger_days"]

        assert days[-1]["level"] == 3
        assert days[-3]["level"] is None

    def test_unrated_day_is_null(self) -> None:
        """A bulletin with no rating for the day leaves that day null."""
        resort = _resort_with_points()
        RegionDayRatingFactory.create(
            region=resort.region,
            date=timezone.localdate(),
            max_rating=RegionDayRating.Rating.NO_RATING,
            min_rating=RegionDayRating.Rating.NO_RATING,
            source_bulletin=BulletinFactory.create(render_model=_render_model()),
        )

        assert _get(resort.slug).json()["danger_days"][-2]["level"] is None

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
        assert mid["week"] == []
        assert mid["wind_direction_deg"] is None
        assert payload["freezing_level_m"] is None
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


class TestBuildWeek:
    """One point's week, as the weather point page's strip shows it."""

    def test_today_then_the_days_after(self) -> None:
        """The lead day comes first, then each following day in order."""
        location = LocationFactory.create()
        today = timezone.localdate()
        lead = WeatherFactory.create(
            location=location,
            weather_code=0,
            temperature_2m_max=-0.6,
            temperature_2m_min=-4.4,
            snowfall_sum=0.0,
        )
        following_days(location, today, [71, 75, 2], snow=[5.6, 14.2, 0.0])

        week = build_week(lead)

        assert [d["date"] for d in week] == [
            (today + datetime.timedelta(days=n)).isoformat() for n in range(4)
        ]
        assert [d["icon"] for d in week] == [
            "clear-day.svg",
            "light_snow.svg",
            "heavy_snow.svg",
            "partly_cloudy-day.svg",
        ]
        assert week[0] == {
            "date": today.isoformat(),
            "icon": "clear-day.svg",
            "temp_max_c": -1,
            "temp_min_c": -4,
            "snow_cm": 0,
        }
        assert [d["snow_cm"] for d in week[1:]] == [6, 14, 0]

    def test_missing_figures_stay_null(self) -> None:
        """A day with no temperature or snow keeps the gap."""
        lead = WeatherFactory.create(
            temperature_2m_max=None, temperature_2m_min=None, snowfall_sum=None
        )

        day = build_week(lead)[0]

        assert day["temp_max_c"] is None
        assert day["temp_min_c"] is None
        assert day["snow_cm"] is None

    def test_no_row_is_an_empty_week(self) -> None:
        """A point with no row today has no week."""
        assert build_week(None) == []

    def test_other_places_rows_are_left_out(self) -> None:
        """Only the point's own rows make its week."""
        lead = WeatherFactory.create()
        following_days(LocationFactory.create(), timezone.localdate(), [71, 71])

        assert len(build_week(lead)) == 1

    def test_query_count_is_bounded(self, django_assert_max_num_queries: Any) -> None:
        """Three points with full weeks cost a fixed number of queries."""
        resort = _resort_with_points()
        for link in resort.resort_locations.all():
            following_days(link.location, timezone.localdate(), [71] * 6)

        with django_assert_max_num_queries(20):
            payload = _get(resort.slug).json()

        assert all(len(p["week"]) == 7 for p in payload["points"])


def _hourly(
    levels: Sequence[float | None], temps: Sequence[float | None]
) -> list[dict[str, Any]]:
    """Return a day of hourly rows with the given freezing levels and temperatures."""
    return [
        {
            "time": f"2026-12-16T{hour:02d}:00",
            "freezing_level_height": level,
            "temperature_2m": temp,
        }
        for hour, (level, temp) in enumerate(zip(levels, temps, strict=True))
    ]


def _point(
    elevation: float | None, hourly: list[dict[str, Any]] | None
) -> dict[str, Any]:
    """Return a forecast point dict as ``_resort_forecast_points`` gives it."""
    weather = WeatherFactory.build(hourly=hourly) if hourly is not None else None
    return {"elevation_m": elevation, "weather": weather}


class TestFreezingDay:
    """The resort's 0° level hour by hour (SNOW-1684)."""

    def test_mean_of_points_per_hour_rounded(self) -> None:
        """Each hour is the points' mean, rounded to 10 m."""
        top = _point(3292.0, _hourly([3480.0] * 24, [-1.0] * 24))
        base = _point(1500.0, _hourly([3501.0] * 24, [8.0] * 24))

        day = build_freezing_day([base, top])

        assert day is not None
        assert day["hours"] == [3490] * 24
        assert day["top_m"] == 3292

    def test_warm_aloft_when_above_a_freezing_summit(self) -> None:
        """0° above the top while the top is below zero: warm aloft (16 Dec)."""
        levels = [3480.0, 3380.0] + [3100.0] * 22
        top = _point(3292.0, _hourly(levels, [-1.0] * 24))

        day = build_freezing_day([top])

        assert day is not None
        assert day["warm_aloft"] is True
        assert day["hours"][:2] == [3480, 3380]

    def test_not_warm_aloft_when_summit_thaws(self) -> None:
        """0° above the top and the top above zero agree: no note."""
        top = _point(3292.0, _hourly([3480.0] * 24, [2.0] * 24))

        day = build_freezing_day([top])

        assert day is not None
        assert day["warm_aloft"] is False

    def test_not_warm_aloft_when_level_below_summit(self) -> None:
        """A freezing summit under a lower 0° level is ordinary: no note."""
        top = _point(3292.0, _hourly([2900.0] * 24, [-5.0] * 24))

        day = build_freezing_day([top])

        assert day is not None
        assert day["warm_aloft"] is False

    def test_missing_hours_stay_null(self) -> None:
        """An hour no point carries is null, not bridged."""
        levels: list[float | None] = [3000.0] * 24
        levels[5] = None
        top = _point(3292.0, _hourly(levels, [-1.0] * 24))

        day = build_freezing_day([top])

        assert day is not None
        assert day["hours"][5] is None
        assert day["hours"][6] == 3000

    def test_no_hourly_data_is_null(self) -> None:
        """No point with an hourly freezing level: no curve to draw."""
        assert build_freezing_day([_point(3292.0, None), _point(1500.0, [])]) is None

    def test_unreadable_time_is_skipped(self) -> None:
        """A row whose time cannot be read is left out, not misplaced."""
        rows = _hourly([3000.0] * 24, [-1.0] * 24)
        rows[0]["time"] = "garbled"

        day = build_freezing_day([_point(3292.0, rows)])

        assert day is not None
        assert day["hours"][0] is None

    def test_payload_carries_freezing_day(self) -> None:
        """The endpoint sends ``freezing_day``; null with no hourly data."""
        resort = _resort_with_points()

        assert _get(resort.slug).json()["freezing_day"] is None
