"""
tests/public/test_daily_read.py — Tests for apps/public/daily_read.py, the
homepage's daily read (SNOW-1357, SNOW-1526).

Covers:
  - The no-rating rule: a NO_RATING row takes no part; a country with only
    NO_RATING rows is left out; no rated row at all is no read.
  - The peak level and its count.
  - The problem named most, counted per region (a grouped bulletin over
    three regions names its problem three times), and its tie-break.
  - The 14-day history: rated regions per day and level, a day with no
    rows an empty column, NO_RATING as empty space, the region total.
  - New snow: centroid weather rows of at least 1 cm, one count per region,
    other locations and other countries ignored.
  - The providers' latest stored bulletin for the day.
  - Country order, a fixed query count and the cache.
  - Presentation: the heading, the chart geometry, the key, the ticks, the
    chips, the provider chip and the accessible name.
"""

from __future__ import annotations

import datetime
from typing import Any

import pytest
from django.core.cache import cache
from django.utils import timezone

from apps.bulletins.models import Bulletin, RegionDayRating
from apps.bulletins.services.alert_wording import ALERT_TZ
from apps.public.daily_read import (
    HISTORY_DAYS,
    PHONE_DAYS,
    CountryRead,
    DailyRead,
    DayColumn,
    build_daily_read,
    cached_daily_read,
    new_snow_chip,
    new_snow_notice,
    present_daily_read,
    problem_chip,
)
from tests.factories import (
    BulletinFactory,
    LocationFactory,
    MajorRegionFactory,
    MicroRegionFactory,
    RegionDayRatingFactory,
    SubRegionFactory,
    WeatherFactory,
)

pytestmark = pytest.mark.django_db

DAY = datetime.date(2026, 1, 14)
YESTERDAY = DAY - datetime.timedelta(days=1)
FIRST = DAY - datetime.timedelta(days=HISTORY_DAYS - 1)
R = RegionDayRating.Rating


@pytest.fixture(autouse=True)
def _clear_cache() -> None:
    """Start every test with an empty cache."""
    cache.clear()


def region(code: str, country: str = "CH", name: str | None = None) -> Any:
    """Return a MicroRegion in ``country``."""
    major = MajorRegionFactory.create(prefix=f"{country}-9", country=country)
    sub = SubRegionFactory.create(prefix=f"{country}-91", major=major)
    return MicroRegionFactory.create(
        region_id=code, name=name or f"Region {code}", subregion=sub
    )


def model(*problems: str) -> dict[str, Any]:
    """Return a render model naming ``problems``."""
    return {
        "danger": {"key": "considerable"},
        "traits": [{"problems": [{"problem_type": p} for p in problems]}],
    }


def rate(
    place: Any, day: datetime.date, level: str, bulletin: Any = None
) -> RegionDayRating:
    """Rate ``place`` at ``level`` on ``day``."""
    return RegionDayRatingFactory.create(
        region=place, date=day, max_rating=level, source_bulletin=bulletin
    )


def snow(place: Any, day: datetime.date, cm: float) -> None:
    """Record ``cm`` of snowfall at ``place``'s centroid on ``day``."""
    if place.centroid_location is None:
        place.centroid_location = LocationFactory.create()
        place.save(update_fields=["centroid_location"])
    WeatherFactory.create(
        location=place.centroid_location, observed_on=day, snowfall_sum=cm
    )


def only(read: DailyRead | None) -> CountryRead:
    """Return the read's one country."""
    assert read is not None
    assert len(read.countries) == 1
    return read.countries[0]


def on(c: CountryRead, day: datetime.date) -> DayColumn:
    """Return the column for ``day``."""
    return next(col for col in c.history if col.date == day)


class TestRatedToday:
    """Who is read, today's peak and the problem named most."""

    def test_no_rating_takes_part_in_nothing(self) -> None:
        """A NO_RATING row today is not rated and not a peak."""
        rate(region("CH-1101"), DAY, R.NO_RATING)
        rate(region("CH-1102"), DAY, R.LOW)

        c = only(build_daily_read(DAY))

        assert c.rated_count == 1
        assert c.peak_level == R.LOW

    def test_a_country_with_only_no_rating_is_left_out(self) -> None:
        """France unrated, Switzerland rated: only Switzerland is read."""
        rate(region("FR-01", "FR"), DAY, R.NO_RATING)
        rate(region("CH-1201"), DAY, R.LOW)

        read = build_daily_read(DAY)

        assert read is not None
        assert [c.country for c in read.countries] == ["CH"]

    def test_no_rated_region_is_no_read(self) -> None:
        """Off season: only NO_RATING rows, or none, gives None."""
        assert build_daily_read(DAY) is None
        rate(region("CH-1301"), DAY, R.NO_RATING)
        assert build_daily_read(DAY) is None

    def test_peak_level_and_its_count(self) -> None:
        """The highest max_rating and how many regions share it."""
        for i, level in enumerate((R.LOW, R.CONSIDERABLE, R.CONSIDERABLE)):
            rate(region(f"CH-14{i}"), DAY, level)

        c = only(build_daily_read(DAY))

        assert (c.peak_level, c.peak_count) == (R.CONSIDERABLE, 2)

    def test_a_grouped_bulletin_counts_once_per_region(self) -> None:
        """One bulletin over three regions names its problem three times."""
        grouped = BulletinFactory.create(render_model=model("wind_slab"))
        lone = BulletinFactory.create(render_model=model("new_snow", "wind_slab"))
        for i in range(3):
            rate(region(f"CH-15{i}"), DAY, R.MODERATE, grouped)
        rate(region("CH-1590"), DAY, R.MODERATE, lone)

        c = only(build_daily_read(DAY))

        assert (c.top_problem, c.top_problem_count) == ("wind_slab", 4)

    def test_a_tie_goes_to_the_problem_code(self) -> None:
        """Two problems each named in two regions: the lower code wins."""
        a = BulletinFactory.create(render_model=model("wind_slab"))
        b = BulletinFactory.create(render_model=model("new_snow"))
        for i, bulletin in enumerate((a, a, b, b)):
            rate(region(f"CH-16{i}"), DAY, R.MODERATE, bulletin)

        c = only(build_daily_read(DAY))

        assert (c.top_problem, c.top_problem_count) == ("new_snow", 2)

    def test_no_problem_without_a_source_bulletin(self) -> None:
        """Rows with no source bulletin name no problem."""
        rate(region("CH-1701"), DAY, R.LOW)

        assert only(build_daily_read(DAY)).top_problem is None


class TestHistory:
    """The 14 columns: rated regions by level, per day."""

    def test_fourteen_days_ending_today(self) -> None:
        """The columns run from 13 days ago to the read's day, in order."""
        rate(region("CH-2001"), DAY, R.LOW)

        c = only(build_daily_read(DAY))

        assert [col.date for col in c.history] == [
            FIRST + datetime.timedelta(days=i) for i in range(HISTORY_DAYS)
        ]

    def test_levels_counted_per_day(self) -> None:
        """Each day's rated regions, by level, lowest first."""
        a, b, c_ = region("CH-2101"), region("CH-2102"), region("CH-2103")
        rate(a, YESTERDAY, R.LOW)
        rate(b, YESTERDAY, R.LOW)
        rate(a, DAY, R.MODERATE)
        rate(b, DAY, R.CONSIDERABLE)
        rate(c_, DAY, R.MODERATE)

        c = only(build_daily_read(DAY))

        assert on(c, YESTERDAY).levels == (("low", 2),)
        assert on(c, DAY).levels == (("moderate", 2), ("considerable", 1))
        assert on(c, DAY).rated == 3

    def test_a_day_with_no_rows_and_no_rating_are_empty(self) -> None:
        """No bulletin, and a NO_RATING row, both leave the column empty."""
        place = region("CH-2201")
        rate(place, DAY, R.LOW)
        rate(place, YESTERDAY, R.NO_RATING)

        c = only(build_daily_read(DAY))

        assert on(c, YESTERDAY).levels == ()
        assert on(c, FIRST).levels == ()

    def test_a_rating_outside_the_window_is_ignored(self) -> None:
        """A row 14 days back is not drawn."""
        place = region("CH-2301")
        rate(place, DAY, R.LOW)
        rate(place, FIRST - datetime.timedelta(days=1), R.HIGH)

        c = only(build_daily_read(DAY))

        assert sum(col.rated for col in c.history) == 1

    def test_the_region_total_counts_every_region(self) -> None:
        """Every region in the country, rated or not, and no other country's."""
        rate(region("CH-2401"), DAY, R.LOW)
        region("CH-2402")
        region("CH-2403")
        region("FR-24", "FR")

        assert only(build_daily_read(DAY)).region_total == 3


class TestNewSnow:
    """Regions whose centroid weather recorded new snow."""

    def test_counts_rows_of_at_least_one_cm(self) -> None:
        """1 cm counts; 0.5 cm does not."""
        a, b = region("CH-3001"), region("CH-3002")
        rate(a, DAY, R.LOW)
        snow(a, DAY, 1.0)
        snow(b, DAY, 0.5)
        snow(a, YESTERDAY, 4.0)

        c = only(build_daily_read(DAY))

        assert on(c, DAY).new_snow == 1
        assert on(c, YESTERDAY).new_snow == 1
        assert c.new_snow_today == 1

    def test_regions_sharing_a_centroid_each_count(self) -> None:
        """Two regions at one location are two regions with new snow."""
        a, b = region("CH-3101"), region("CH-3102")
        rate(a, DAY, R.LOW)
        snow(a, DAY, 3.0)
        b.centroid_location = a.centroid_location
        b.save(update_fields=["centroid_location"])

        assert only(build_daily_read(DAY)).new_snow_today == 2

    def test_other_locations_and_countries_are_ignored(self) -> None:
        """A non-centroid location, or another country's region, does not count."""
        rate(region("CH-3201"), DAY, R.LOW)
        WeatherFactory.create(observed_on=DAY, snowfall_sum=20.0)
        snow(region("FR-32", "FR"), DAY, 5.0)

        assert only(build_daily_read(DAY)).new_snow_today == 0


class TestProviders:
    """When we last stored each provider's bulletin for the day."""

    def test_the_latest_per_provider(self) -> None:
        """The newest created_at per source, SLF first; other days ignored."""
        rate(region("CH-4001"), DAY, R.LOW)
        early = BulletinFactory.create(source=Bulletin.Source.SLF, target_date=DAY)
        late = BulletinFactory.create(source=Bulletin.Source.SLF, target_date=DAY)
        albina = BulletinFactory.create(source=Bulletin.Source.ALBINA, target_date=DAY)
        BulletinFactory.create(
            source=Bulletin.Source.METEOFRANCE, target_date=YESTERDAY
        )
        stamp = timezone.make_aware(datetime.datetime(2026, 1, 14, 6, 12))
        Bulletin.objects.filter(pk=early.pk).update(
            created_at=stamp - datetime.timedelta(hours=12)
        )
        Bulletin.objects.filter(pk=late.pk).update(created_at=stamp)
        Bulletin.objects.filter(pk=albina.pk).update(created_at=stamp)

        read = build_daily_read(DAY)

        assert read is not None
        assert read.providers == (
            (Bulletin.Source.SLF, stamp),
            (Bulletin.Source.ALBINA, stamp),
        )

    def test_a_blank_source_is_left_out(self) -> None:
        """A bulletin with no source names no provider."""
        rate(region("CH-4001"), DAY, R.LOW)
        BulletinFactory.create(source="", target_date=DAY)
        BulletinFactory.create(source=Bulletin.Source.SLF, target_date=DAY)

        read = build_daily_read(DAY)

        assert read is not None
        assert [source for source, _ in read.providers] == [Bulletin.Source.SLF]


class TestCountrySources:
    """Which providers rated each country today."""

    def test_sources_come_from_todays_bulletins(self) -> None:
        """Each country names the providers of its rows' bulletins, in order."""
        slf = BulletinFactory.create(source=Bulletin.Source.SLF, target_date=DAY)
        albina = BulletinFactory.create(source=Bulletin.Source.ALBINA, target_date=DAY)
        rate(region("CH-6101"), DAY, R.LOW, slf)
        rate(region("CH-6102"), DAY, R.LOW, slf)
        rate(region("AT-07-01", "AT"), DAY, R.LOW, albina)
        rate(region("IT-32-BZ-01", "IT"), DAY, R.LOW)

        read = build_daily_read(DAY)

        assert read is not None
        assert {c.country: c.sources for c in read.countries} == {
            "CH": (Bulletin.Source.SLF,),
            "AT": (Bulletin.Source.ALBINA,),
            "IT": (),
        }


class TestCountriesQueriesAndCache:
    """Order, query count and caching."""

    def test_countries_in_the_fixed_order(self) -> None:
        """CH, FR, AT, IT first, then any other by code."""
        for code, country in (
            ("IT-01", "IT"),
            ("DE-01", "DE"),
            ("AT-01", "AT"),
            ("FR-01", "FR"),
            ("CH-5101", "CH"),
        ):
            rate(region(code, country), DAY, R.LOW)

        read = build_daily_read(DAY)

        assert read is not None
        assert [c.country for c in read.countries] == ["CH", "FR", "AT", "IT", "DE"]

    def test_a_fixed_query_count(self, django_assert_num_queries: Any) -> None:
        """Six queries, however many regions, days and bulletins."""
        for i in range(6):
            place = region(f"CH-52{i}")
            bulletin = BulletinFactory.create(
                render_model=model("wind_slab"), target_date=DAY
            )
            rate(place, YESTERDAY, R.LOW)
            rate(place, DAY, R.MODERATE, bulletin)
            snow(place, DAY, 2.0)

        with django_assert_num_queries(6):
            build_daily_read(DAY)

    def test_the_cache_serves_a_second_read(
        self, django_assert_num_queries: Any
    ) -> None:
        """A read, or the lack of one, is built once per window."""
        rate(region("CH-5301"), DAY, R.LOW)
        first = cached_daily_read(DAY)
        with django_assert_num_queries(0):
            assert cached_daily_read(DAY) == first
        with django_assert_num_queries(1):
            assert cached_daily_read(YESTERDAY) is None
        with django_assert_num_queries(0):
            assert cached_daily_read(YESTERDAY) is None


def column(offset: int, levels: dict[str, int], new_snow: int = 0) -> DayColumn:
    """Return the column ``offset`` days before DAY."""
    return DayColumn(
        date=DAY - datetime.timedelta(days=offset),
        levels=tuple(levels.items()),
        new_snow=new_snow,
    )


def country(**kwargs: Any) -> CountryRead:
    """Return a CountryRead: 14 empty days, then 40 of 50 regions rated today."""
    history = tuple(column(offset, {}) for offset in range(HISTORY_DAYS - 1, 0, -1))
    history += (column(0, {"low": 10, "moderate": 22, "considerable": 8}, 30),)
    values: dict[str, Any] = {
        "country": "CH",
        "rated_count": 40,
        "peak_level": R.CONSIDERABLE,
        "peak_count": 8,
        "top_problem": "persistent_weak_layers",
        "top_problem_count": 24,
        "region_total": 50,
        "history": history,
    }
    values.update(kwargs)
    return CountryRead(**values)


def present(c: CountryRead, providers: tuple[Any, ...] = ()) -> dict[str, Any]:
    """Return ``c`` as present_daily_read() words it."""
    presented = present_daily_read(
        DailyRead(day=DAY, countries=(c,), providers=providers)
    )
    assert presented is not None
    return presented


class TestPresentation:
    """What the template renders, in English."""

    def test_no_read_presents_nothing(self) -> None:
        """None in, None out."""
        assert present_daily_read(None) is None

    def test_the_heading(self) -> None:
        """The country's name and today's peak as a word."""
        ch = present(country())["countries"][0]

        assert ch["label"] == "Switzerland"
        assert (ch["peak_level"], ch["peak_word"]) == ("considerable", "Considerable")

    def test_column_geometry(self) -> None:
        """Segments are shares of the region total; today is flagged."""
        columns = present(country())["countries"][0]["columns"]

        assert len(columns) == HISTORY_DAYS
        today = columns[-1]
        assert today["is_today"] is True
        assert not any(col["is_today"] for col in columns[:-1])
        assert [(s["level"], s["pct"]) for s in today["segments"]] == [
            ("low", 20.0),
            ("moderate", 44.0),
            ("considerable", 16.0),
        ]
        assert today["snow_pct"] == 60.0
        assert columns[0]["segments"] == []

    def test_day_and_month_labels(self) -> None:
        """Every day as dd; dd/mm on the first day, the phone's first day and a 1st."""
        c = country(
            history=tuple(
                DayColumn(
                    date=datetime.date(2026, 11, 25) + datetime.timedelta(days=i),
                    levels=(("low", 1),),
                    new_snow=0,
                )
                for i in range(HISTORY_DAYS)
            )
        )
        columns = present(c)["countries"][0]["columns"]

        # dd/mm on the first day and on the 1st, so the axis is one line.
        assert [col["day_label"] for col in columns[:3]] == ["25/11", "26", "27"]
        assert [col["day_label"] for col in columns if "/" in col["day_label"]] == [
            "25/11",
            "01/12",
        ]
        # A phone starts at the seventh-last day (2 Dec), so the month sits there.
        assert [col["phone_day_label"] for col in columns[-7:]] == [
            "02/12",
            "03",
            "04",
            "05",
            "06",
            "07",
            "08",
        ]

    def test_the_key_adds_a_higher_level_only_when_shown(self) -> None:
        """Low to Considerable always; High once a column shows it."""
        assert [k["level"] for k in present(country())["countries"][0]["key"]] == [
            "low",
            "moderate",
            "considerable",
        ]
        high = country(history=(column(0, {"high": 3}),))
        assert [k["word"] for k in present(high)["countries"][0]["key"]] == [
            "Low",
            "Moderate",
            "Considerable",
            "High",
        ]

    def test_ticks(self) -> None:
        """The total on top, then 100, 50 and 0, each placed as a share."""
        ticks = present(country(region_total=149))["countries"][0]["ticks"]
        assert [(t["value"], t["pct"]) for t in ticks] == [
            (149, 100.0),
            (100, 67.1),
            (50, 33.6),
            (0, 0.0),
        ]
        small = present(country(region_total=35))["countries"][0]["ticks"]
        assert [t["value"] for t in small] == [35, 0]

    @pytest.mark.parametrize(
        ("regions", "text"),
        [
            (0, "No new snow today"),
            (1, "New snow in 1 region"),
            (58, "New snow in 58 regions"),
        ],
    )
    def test_new_snow_chip(self, regions: int, text: str) -> None:
        """The chip counts today's regions, singular and plural."""
        assert new_snow_chip(regions) == text

    @pytest.mark.parametrize(
        ("regions", "text"),
        [
            (0, None),
            (1, "New snow in the Alps · 1 region"),
            (35, "New snow in the Alps · 35 regions"),
        ],
    )
    def test_new_snow_notice(self, regions: int, text: str | None) -> None:
        """The notice above the line shows only on a day with new snow."""
        assert new_snow_notice(regions) == text

    def test_snow_notice_sums_the_countries(self) -> None:
        """Today's new snow across every country, or None with none."""
        presented = present_daily_read(
            DailyRead(day=DAY, countries=(country(), country(country="FR")))
        )
        assert presented is not None
        assert presented["snow_notice"] == "New snow in the Alps · 60 regions"
        dry = (column(0, {"low": 40}),)
        assert present(country(history=dry))["snow_notice"] is None

    def test_pies(self) -> None:
        """A day's pie is its levels' shares clockwise; no bulletin, none."""
        columns = present(country())["countries"][0]["columns"]

        assert columns[0]["pie"] == ""
        assert columns[-1]["pie"] == (
            "conic-gradient(var(--color-eaws-low) 0.0deg 72.0deg, "
            "var(--color-eaws-moderate) 72.0deg 230.4deg, "
            "var(--color-eaws-considerable) 230.4deg 288.0deg, "
            "var(--color-border-strong) 288.0deg 360deg)"
        )
        very_high = present(country(history=(column(0, {"very_high": 5}),)))
        assert (
            "var(--color-eaws-very-high) 0.0deg 36.0deg"
            in (very_high["countries"][0]["columns"][0]["pie"])
        )

    def test_a_phone_shows_the_last_seven_days(self) -> None:
        """Only the last PHONE_DAYS columns are marked recent."""
        columns = present(country())["countries"][0]["columns"]

        assert [c["recent"] for c in columns] == [False] * (
            HISTORY_DAYS - PHONE_DAYS
        ) + [True] * PHONE_DAYS

    def test_problem_chip(self) -> None:
        """The problem named most, capitalised, out of every region the chart counts."""
        assert problem_chip(country()) == "Persistent weak layers · 24 of 50"
        assert problem_chip(country(top_problem=None)) is None

    def test_provider_chip(self) -> None:
        """Alpine time; read today says so, the evening before gives the date."""
        today = datetime.datetime(2026, 1, 14, 6, 12, tzinfo=ALERT_TZ)
        before = datetime.datetime(2026, 1, 13, 17, 5, tzinfo=ALERT_TZ)
        both = (Bulletin.Source.SLF, Bulletin.Source.ALBINA)
        providers = present(
            country(sources=both),
            providers=((Bulletin.Source.SLF, today), (Bulletin.Source.ALBINA, before)),
        )["countries"][0]["providers"]

        assert providers == [
            "SLF · updated 06:12 today",
            "ALBINA · updated 17:05, 13 Jan",
        ]
        utc = datetime.datetime(2026, 1, 13, 23, 30, tzinfo=datetime.UTC)
        late = present(
            country(sources=(Bulletin.Source.SLF,)),
            providers=((Bulletin.Source.SLF, utc),),
        )
        assert late["countries"][0]["providers"] == ["SLF · updated 00:30 today"]

    def test_a_country_shows_only_its_own_providers(self) -> None:
        """Switzerland's panel names SLF, not ALBINA; no source, no chip."""
        stamp = datetime.datetime(2026, 1, 14, 6, 12, tzinfo=ALERT_TZ)
        stored = ((Bulletin.Source.SLF, stamp), (Bulletin.Source.ALBINA, stamp))

        swiss = present(country(sources=(Bulletin.Source.SLF,)), providers=stored)
        assert swiss["countries"][0]["providers"] == ["SLF · updated 06:12 today"]
        assert "providers" not in swiss
        assert present(country(), providers=stored)["countries"][0]["providers"] == []

    def test_ticks_between_fifty_and_a_hundred(self) -> None:
        """A total of 80: 80, 50 and 0, nothing above the total."""
        ticks = present(country(region_total=80))["countries"][0]["ticks"]
        assert [(t["value"], t["pct"]) for t in ticks] == [
            (80, 100.0),
            (50, 62.5),
            (0, 0.0),
        ]

    def test_chart_label(self) -> None:
        """The accessible name gives the range and today's counts."""
        label = present(country())["countries"][0]["chart_label"]

        assert label == (
            "Avalanche danger in Switzerland over the last 14 days. Today: "
            "8 Considerable, 22 Moderate, 10 Low, of 50 regions; new snow in 30."
        )
