"""
tests/weather_site/test_narrative.py — the fixed sentence rules (SNOW-1655, SNOW-1690).

Amount labels, day sentences, the lead paragraph and each day's heading.
SNOW-1664: the warm-up after a storm, in its day's line and the lead.
SNOW-1690: a band's lead tells its week, weather first; a storm is named
on the day lines it falls on, once however many storms share the pattern;
the share of points at the storm threshold; and the heading of a day with
no storm says where it snows, by band, or that it is dry. SNOW-1692: each
day's kind (Nordstau, Westlage, Südstau, mild high pressure, dry, rain,
mixed), its Föhn note, and the storm badge on storm days whatever the kind.
"""

from __future__ import annotations

import datetime as dt

import pytest

from apps.weather.models import StormCandidate
from apps.weather.services.climate_bands import BAND_NAMES, BANDS, INNER, NORTH, SOUTH
from apps.weather_site.services import narrative
from apps.weather_site.services.story import BandStory, DaySummary, Story, Wind
from tests.factories import StormCandidateFactory

RUN = dt.date(2026, 12, 10)
FRIDAY = RUN + dt.timedelta(days=1)


def _day(
    offset: int,
    mid: float | None = 0.0,
    top: float | None = 0.0,
    *,
    points: int = 10,
    freezing: float | None = 1800.0,
    temp: float | None = -6.0,
    gust: float | None = 40.0,
    rain: float = 0.0,
    high: float | None = -1.0,
    freezing_max: float | None = 2000.0,
    share: float | None = None,
) -> DaySummary:
    """Return a day summary ``offset`` days after the run."""
    return DaySummary(
        day=RUN + dt.timedelta(days=offset),
        points=points,
        snow_mid=mid,
        snow_top=top,
        freezing_m=freezing,
        temperature_c=temp,
        gust_kmh=gust,
        rain_share=rain,
        temperature_max_c=high,
        freezing_max_m=freezing_max,
        snowing_share=share,
    )


def _week(**overrides: DaySummary) -> list[DaySummary]:
    """Return seven quiet days, with some replaced by ``d0``…``d6``."""
    return [overrides.get(f"d{n}", _day(n)) for n in range(7)]


def _band(
    days: list[DaySummary], *storms: StormCandidate, band: str = NORTH
) -> BandStory:
    """Return a band's story with these days and storms."""
    return BandStory(band=band, name=BAND_NAMES[band], days=days, storms=list(storms))


def _storm(**kwargs: object) -> StormCandidate:
    """Return a storm in the run, Fri-Sat by default."""
    values: dict[str, object] = {
        "forecast_on": RUN,
        "first_day": RUN + dt.timedelta(days=1),
        "last_day": RUN + dt.timedelta(days=2),
    }
    values.update(kwargs)
    return StormCandidateFactory.create(**values)


@pytest.mark.parametrize(
    ("summary", "expected"),
    [
        (_day(1, points=0), "no data"),
        (_day(1, 2.0, 6.0, rain=0.6), "rain"),
        (_day(1, 0.0, 0.4), "dry"),
        (_day(1, 0.0, 1.9), "dry"),
        (_day(1, 0.2, 4.0), "up to 4 cm"),
        (_day(1, None, None), "no data"),  # unknown snowfall is not dry
        (_day(1, 3.0, 7.0), "3–7 cm"),
        (_day(1, 12.0, 27.0), "10–25 cm"),
        (_day(1, 8.0, 8.0), "8 cm"),
    ],
)
def test_amount(summary: DaySummary, expected: str) -> None:
    """The amount label for each kind of day."""
    assert narrative.amount(summary) == expected


def test_number_formats() -> None:
    """Levels to 50 m with a comma; a true minus sign; cm rounding."""
    assert narrative.metres(1962.0) == "1,950 m"
    assert narrative.celsius(-12.4) == "−12 °C"
    assert narrative.celsius(1.2) == "1 °C"
    assert narrative.hundreds(2763.0) == "2,800 m"
    assert narrative.signed_celsius(2.6) == "+3 °C"
    assert narrative.signed_celsius(-0.2) == "0 °C"
    assert narrative.signed_celsius(-2.4) == "−2 °C"
    assert (narrative.round_cm(7.4), narrative.round_cm(23.0)) == (7, 25)


class TestDayText:
    """day_lines: a few short sentences per day."""

    def _lines(self, days: list[DaySummary], *storms: StormCandidate) -> list[str]:
        """Return each day's text for a band with these days and storms."""
        return [line.text for line in narrative.day_lines(_band(days, *storms))]

    def test_first_day_gives_the_freezing_level(self) -> None:
        """Day one always says where the freezing level is."""
        assert self._lines(_week())[0] == "Freezing level 1,800 m."

    def test_snow_starts_peaks_and_clears(self) -> None:
        """The first snowy day starts, the biggest peaks, the next dry clears."""
        lines = self._lines(
            _week(d1=_day(1, 10.0, 25.0), d2=_day(2, 20.0, 40.0), d3=_day(3))
        )
        assert lines[1].startswith("Snow starts.")
        assert lines[2].startswith("Heaviest day.")
        assert lines[3].startswith("Clearing.")

    def test_colder_and_milder(self) -> None:
        """A 200 m move in the freezing level is named."""
        lines = self._lines(
            _week(d1=_day(1, freezing=1550.0), d2=_day(2, freezing=1900.0))
        )
        assert "Colder: freezing level 1,550 m." in lines[1]
        assert "Milder: freezing level 1,900 m." in lines[2]

    def test_a_cold_night_and_the_coldest(self) -> None:
        """−10 °C or below is said; so is the week's lowest."""
        lines = self._lines(_week(d2=_day(2, temp=-14.0), d4=_day(4, temp=-8.0)))
        assert "−14 °C overnight." in lines[2]
        assert "overnight" not in lines[4]

    def test_gusts_and_wind_easing(self) -> None:
        """Gusts from 60 km/h are said; a fall by a third eases."""
        lines = self._lines(_week(d1=_day(1, gust=85.0), d2=_day(2, gust=45.0)))
        assert "Gusts 85 km/h." in lines[1]
        assert "Wind easing." in lines[2]

    def test_rain_day(self) -> None:
        """A rain day says rain at 2,000 m."""
        lines = self._lines(_week(d5=_day(5, 1.0, 3.0, rain=0.7)))
        assert lines[5].startswith("Rain at 2,000 m; snow only higher.")

    def test_missing_metrics_drop_their_sentences(self) -> None:
        """No level, low or gust: nothing to say but no change."""
        days = [_day(n, freezing=None, temp=None, gust=None) for n in range(7)]
        assert self._lines(days)[3] == "No big change."

    def test_a_day_with_no_records(self) -> None:
        """A day with no data says so."""
        assert (
            self._lines(_week(d6=_day(6, points=0)))[6] == "No forecast for this day."
        )

    def test_the_share_of_points_at_the_threshold(self) -> None:
        """A snowy day says how many points reach 10 cm; none, nothing."""
        lines = self._lines(
            _week(
                d1=_day(1, 10.0, 25.0, share=0.4),
                d2=_day(2, 1.0, 4.0, share=0.0),
                d3=_day(3, 1.0, 4.0, share=0.001),
            )
        )
        assert lines[1] == "Heaviest day. 40% of points ≥10 cm."
        assert "points" not in lines[2]
        assert "1% of points ≥10 cm." in lines[3]

    def test_the_share_alone_is_said(self) -> None:
        """A line with only the share says it, not 'No big change'."""
        days = [_day(n, freezing=None, temp=None, gust=None) for n in range(7)]
        days[3] = _day(3, 0.0, 1.0, freezing=None, temp=None, gust=None, share=0.1)
        assert self._lines(days)[3] == "10% of points ≥10 cm."

    @pytest.mark.django_db
    def test_a_storm_is_named_on_its_days(self) -> None:
        """Its pattern opens each of its day lines, and no other."""
        lines = self._lines(
            _week(d1=_day(1, 10.0, 25.0), d2=_day(2, 20.0, 40.0)),
            _storm(pattern=StormCandidate.Pattern.SUEDSTAU),
        )
        assert lines[1].startswith("Südstau. Snow starts.")
        assert lines[2].startswith("Südstau. Heaviest day.")
        assert not any("Südstau" in line for line in (lines[0], *lines[3:]))

    @pytest.mark.django_db
    def test_overlapping_storms_of_one_pattern_are_named_once(self) -> None:
        """Two Nordstau storms covering one day read as one Nordstau."""
        lines = self._lines(
            _week(d1=_day(1, 10.0, 25.0)),
            _storm(),
            _storm(first_day=RUN, last_day=RUN + dt.timedelta(days=1)),
        )
        assert lines[1].startswith("Nordstau. Heaviest day.")
        assert lines[1].count("Nordstau") == 1

    @pytest.mark.django_db
    def test_overlapping_storms_of_two_patterns_are_joined(self) -> None:
        """Two patterns on one day are both named, once each."""
        lines = self._lines(
            _week(d1=_day(1, 10.0, 25.0)),
            _storm(),
            _storm(first_day=RUN, pattern=StormCandidate.Pattern.OTHER),
        )
        assert lines[1].startswith("Nordstau and Snow alert. ")


@pytest.mark.django_db
class TestLead:
    """lead: the card's opening paragraph, the band's week (SNOW-1690)."""

    def _snowy(self) -> list[DaySummary]:
        """Return a week snowing Friday and Saturday, peaking Saturday."""
        return _week(d1=_day(1, 10.0, 25.0), d2=_day(2, 15.0, 30.0))

    def test_tells_the_week(self) -> None:
        """Snowiest day, the week's total, the dry spell and the freezing level."""
        story = _band(self._snowy())
        story.total_mid, story.total_top = 23.0, 52.0
        assert narrative.lead(story) == (
            "Snowiest on Saturday: 15–30 cm. 25–50 cm over the week. "
            "Dry from Sunday on. Freezing level near 1,800 m all week."
        )

    @pytest.mark.django_db
    def test_a_storm_does_not_frame_it(self) -> None:
        """With storms on the band the lead still tells the weather."""
        later = _storm(
            first_day=RUN + dt.timedelta(days=4), last_day=RUN + dt.timedelta(days=4)
        )
        story = _band(self._snowy(), _storm(), later)
        text = narrative.lead(story)
        assert text.startswith("Snowiest on Saturday: 15–30 cm.")
        assert "Nordstau" not in text and "storm" not in text.lower()
        assert "Another round" not in text

    def test_one_snowy_day_has_no_week_total(self) -> None:
        """The total is said only when it snows on more than one day."""
        story = _band(_week(d2=_day(2, 15.0, 30.0)))
        story.total_mid, story.total_top = 15.0, 30.0
        assert "over the week" not in narrative.lead(story)
        story.days = _week(d1=_day(1, 0.0, 3.0), d2=_day(2, 15.0, 30.0))
        story.total_mid, story.total_top = 0.2, 4.0
        assert "Up to 4 cm over the week." in narrative.lead(story)

    def test_a_dry_spell_mid_week(self) -> None:
        """The longest dry run, with its first and last day."""
        days = _week(
            d0=_day(0, 5.0, 10.0),
            d4=_day(4, 5.0, 10.0),
            d5=_day(5, 2.0, 6.0),
            d6=_day(6, 2.0, 6.0),
        )
        assert "Dry from Friday to Sunday." in narrative.lead(_band(days))

    def test_localised_snow_is_still_snow(self) -> None:
        """A zero middle with a snowy top tenth is the snowiest day, not a dry week."""
        days = _week(d2=_day(2, 0.0, 30.0))
        text = narrative.lead(_band(days))
        assert text.startswith("Snowiest on Saturday: up to 30 cm.")
        assert "No snow worth the name" not in text

    def test_no_snow(self) -> None:
        """A dry week says so; an unknown day narrows the claim; no data at all."""
        assert narrative.lead(_band(_week())) == (
            "No snow worth the name this week. Freezing level near 1,800 m all week."
        )
        unknown = _week(d3=_day(3, None, None))
        assert narrative.lead(_band(unknown)).startswith(
            "No snow worth the name on the days forecast."
        )
        empty = [_day(n, points=0) for n in range(7)]
        assert narrative.lead(_band(empty)) == "No forecast for these days."

    @pytest.mark.parametrize(
        ("levels", "sentence"),
        [
            (
                [2000.0, 1900.0, 1700.0, 1600.0, 1500.0, 1400.0, 1200.0],
                "Freezing level falls from 2,000 m to 1,200 m.",
            ),
            (
                [1200.0, 1300.0, 1500.0, 1600.0, 1700.0, 1900.0, 2000.0],
                "Freezing level rises from 1,200 m to 2,000 m.",
            ),
            (
                [1800.0, 1600.0, 1200.0, 1500.0, 1800.0, 1800.0, 1800.0],
                "Freezing level down to 1,200 m on Saturday.",
            ),
            ([None] * 7, None),
        ],
    )
    def test_the_freezing_level_over_the_week(
        self, levels: list[float | None], sentence: str | None
    ) -> None:
        """Falls, rises, dips, or is left out when unknown."""
        days = [_day(n, freezing=level) for n, level in enumerate(levels)]
        text = narrative.lead(_band(days))
        if sentence is None:
            assert "Freezing level" not in text
        else:
            assert text.endswith(sentence)

    def test_unknown_snowfall_after_snow_is_not_clearing(self) -> None:
        """A day with no snowfall readings is not announced as clearing."""
        story = _band(_week(d1=_day(1, 10.0, 25.0), d2=_day(2, None, None)))
        lines = [line.text for line in narrative.day_lines(story)]
        assert "Clearing." not in lines[2]


SUNDAY = RUN + dt.timedelta(days=3)
SNOW = _day(3, 10.0, 25.0)
LIGHT = _day(3, 1.0, 4.0)
DRY_DAY = _day(3)
MILD = _day(3, freezing_max=2500.0)
GUSTY_DRY = _day(3, gust=60.0)
RAINY = _day(3, 1.0, 3.0, rain=0.8)
MISSING = _day(3, points=0)


def _one_day(
    north: DaySummary = DRY_DAY,
    inner: DaySummary = DRY_DAY,
    south: DaySummary = DRY_DAY,
    *,
    wind: float | None = None,
    storms: tuple[StormCandidate, ...] = (),
) -> Story:
    """Return a run whose Sunday has these bands' summaries and 700 hPa wind.

    Every other day is quiet. ``wind`` is where the wind blows from, or
    None for no wind reading.
    """
    by_band = {NORTH: north, INNER: inner, SOUTH: south}
    bands = [_band(_week(d3=by_band[band]), band=band) for band in BANDS]
    return Story(
        run=RUN,
        runs=[RUN],
        days=[RUN + dt.timedelta(days=n) for n in range(7)],
        points={},
        snow={},
        bands=bands,
        storms=list(storms),
        wind={} if wind is None else {SUNDAY: Wind(wind, 50.0)},
    )


class TestDayKind:
    """day_kind: each day's kind of weather, by fixed rules (SNOW-1692)."""

    @pytest.mark.parametrize(
        ("story", "kind", "headline", "name"),
        [
            pytest.param(
                _one_day(SNOW, LIGHT, wind=315.0),
                narrative.Kind.NORDSTAU,
                "Snow on the north side of the Alps: 10–25 cm in the Northern Alps",
                "Nordstau",
                id="nordstau",
            ),
            pytest.param(
                _one_day(LIGHT, SNOW, wind=270.0),
                narrative.Kind.WESTLAGE,
                "Snow from the west: 10–25 cm in the Inner Alps",
                "Westlage",
                id="westlage",
            ),
            pytest.param(
                _one_day(south=SNOW, wind=200.0),
                narrative.Kind.SUEDSTAU,
                "Snow on the south side of the Alps: 10–25 cm in the Southern Alps",
                "Südstau",
                id="suedstau",
            ),
            pytest.param(
                _one_day(MILD, MILD, MILD),
                narrative.Kind.HIGH_PRESSURE,
                "Dry and mild across the Alps",
                "High pressure",
                id="high-pressure",
            ),
            pytest.param(
                _one_day(),
                narrative.Kind.DRY,
                "Dry across the Alps",
                None,
                id="dry",
            ),
            pytest.param(
                _one_day(inner=RAINY, south=RAINY),
                narrative.Kind.RAIN,
                "Rain in the Inner and Southern Alps",
                None,
                id="rain",
            ),
            pytest.param(
                _one_day(inner=SNOW, wind=90.0),
                narrative.Kind.MIXED,
                "Snow in the Inner Alps: 10–25 cm",
                None,
                id="mixed",
            ),
            pytest.param(
                _one_day(MISSING, MISSING, MISSING),
                None,
                "Sun 13 Dec",
                None,
                id="no-data",
            ),
        ],
    )
    def test_each_kind(
        self,
        story: Story,
        kind: narrative.Kind | None,
        headline: str,
        name: str | None,
    ) -> None:
        """One case per kind: its headline in plain words and its name."""
        found = narrative.day_kind(story, SUNDAY)
        assert (found.kind, found.headline, found.name) == (kind, headline, name)

    @pytest.mark.parametrize(
        ("direction", "kind"),
        [
            (292.5, narrative.Kind.NORDSTAU),
            (22.4, narrative.Kind.NORDSTAU),
            (22.5, narrative.Kind.MIXED),
            (292.4, narrative.Kind.WESTLAGE),
            (247.5, narrative.Kind.WESTLAGE),
            (247.4, narrative.Kind.MIXED),  # Südstau, but the north is snowiest
        ],
    )
    def test_sector_edges(self, direction: float, kind: narrative.Kind) -> None:
        """The sectors are the storm detector's, edges included."""
        story = _one_day(SNOW, wind=direction)
        assert narrative.day_kind(story, SUNDAY).kind == kind

    def test_suedstau_sector_edges(self) -> None:
        """South to south-west is a Südstau, from 157.5° up to 247.5°."""
        kinds = [
            narrative.day_kind(_one_day(south=SNOW, wind=wind), SUNDAY).kind
            for wind in (157.4, 157.5, 247.4)
        ]
        assert kinds == [
            narrative.Kind.MIXED,
            narrative.Kind.SUEDSTAU,
            narrative.Kind.SUEDSTAU,
        ]

    def test_the_warm_level_boundary(self) -> None:
        """Every band at 2,500 m is mild; one band below it is plain dry."""
        assert narrative.day_kind(_one_day(MILD, MILD, MILD), SUNDAY).kind == (
            narrative.Kind.HIGH_PRESSURE
        )
        below = _day(3, freezing_max=2499.0)
        found = narrative.day_kind(_one_day(MILD, below, MILD), SUNDAY)
        assert (found.kind, found.name) == (narrative.Kind.DRY, None)
        unknown = _day(3, freezing_max=None)
        assert narrative.day_kind(_one_day(MILD, unknown, MILD), SUNDAY).kind == (
            narrative.Kind.DRY
        )

    def test_partial_bands(self) -> None:
        """With a band missing, dry and mild name only the bands with readings."""
        dry = narrative.day_kind(_one_day(south=MISSING), SUNDAY)
        assert dry.headline == "Dry in the Northern and Inner Alps"
        mild = narrative.day_kind(_one_day(MILD, MISSING, MILD), SUNDAY)
        assert mild.headline == "Dry and mild in the Northern and Southern Alps"
        assert mild.kind == narrative.Kind.HIGH_PRESSURE

    def test_a_snowy_band_with_no_middle_ranks_by_its_top(self) -> None:
        """With no middle snowfall anywhere, the top tenth picks the snowiest."""
        story = _one_day(_day(3, 0.0, 4.0), _day(3, 0.0, 12.0), wind=270.0)
        assert narrative.day_kind(story, SUNDAY).headline == (
            "Snow from the west: up to 10 cm in the Inner Alps"
        )

    def test_a_tie_goes_to_the_first_band(self) -> None:
        """Equal snow: the band first in north, inner, south order."""
        story = _one_day(inner=SNOW, south=SNOW)
        assert narrative.day_kind(story, SUNDAY).headline == (
            "Snow in the Inner Alps: 10–25 cm"
        )
        story = _one_day(SNOW, SNOW, SNOW, wind=0.0)
        assert narrative.day_kind(story, SUNDAY).kind == narrative.Kind.NORDSTAU

    def test_snow_on_the_wrong_band_is_mixed(self) -> None:
        """A north-west flow snowing hardest in the south is mixed."""
        story = _one_day(LIGHT, south=SNOW, wind=330.0)
        found = narrative.day_kind(story, SUNDAY)
        assert (found.kind, found.name) == (narrative.Kind.MIXED, None)
        assert found.headline == "Snow in the Southern Alps: 10–25 cm"

    def test_no_wind_reading_is_mixed(self) -> None:
        """A snowy day with no wind has no flow to name."""
        found = narrative.day_kind(_one_day(SNOW), SUNDAY)
        assert found.kind == narrative.Kind.MIXED
        assert found.headline == "Snow in the Northern Alps: 10–25 cm"

    def test_rain_and_snow_is_snow(self) -> None:
        """Snow in one band outranks rain in another."""
        found = narrative.day_kind(_one_day(RAINY, south=SNOW, wind=200.0), SUNDAY)
        assert found.kind == narrative.Kind.SUEDSTAU

    @pytest.mark.parametrize(
        ("north", "foehn"),
        [
            pytest.param(GUSTY_DRY, True, id="dry-and-gusty"),
            pytest.param(_day(3, gust=59.9), False, id="below-gusty"),
            pytest.param(_day(3, gust=None), False, id="no-gusts"),
            pytest.param(_day(3, 1.0, 3.0, rain=0.8, gust=80.0), False, id="rain"),
            pytest.param(_day(3, points=0, gust=80.0), False, id="no-data"),
            pytest.param(_day(3, None, None, gust=80.0), False, id="no-snowfall"),
        ],
    )
    def test_foehn(self, north: DaySummary, foehn: bool) -> None:
        """Föhn only with a dry north side gusting ``GUSTY_KMH`` or more."""
        found = narrative.day_kind(_one_day(north, south=SNOW, wind=200.0), SUNDAY)
        assert found.kind == narrative.Kind.SUEDSTAU
        assert found.foehn is foehn

    def test_foehn_only_on_a_suedstau(self) -> None:
        """A dry, gusty north under another kind says nothing of Föhn."""
        found = narrative.day_kind(_one_day(GUSTY_DRY, south=SNOW), SUNDAY)
        assert (found.kind, found.foehn) == (narrative.Kind.MIXED, False)


@pytest.mark.django_db
class TestDayTitle:
    """day_title: the heading for each day of the run."""

    def _run(self, *storms: StormCandidate, **snowy: list[int]) -> Story:
        """Return a run holding ``storms``, its bands snowing on ``snowy`` days.

        ``snowy`` maps a band to the day offsets it snows on; every other
        band-day is dry.
        """
        bands = [
            _band(
                _week(**{f"d{n}": _day(n, 10.0, 25.0) for n in snowy.get(band, [])}),
                band=band,
            )
            for band in BANDS
        ]
        return Story(
            run=RUN,
            runs=[RUN],
            days=[RUN + dt.timedelta(days=n) for n in range(7)],
            points={},
            snow={},
            bands=bands,
            storms=list(storms),
        )

    def test_storm_labels_and_dates(self) -> None:
        """Pattern and dates; one day; 'Snow alert' for other (Hugo, 18 Dec 2026)."""
        storm = _storm()
        assert narrative.storm_label(storm) == "Nordstau"
        assert narrative.storm_dates(storm) == "Fri 11 – Sat 12 Dec"
        one = _storm(first_day=RUN, last_day=RUN)
        assert narrative.storm_dates(one) == "Thu 10 Dec"
        other = _storm(
            first_day=RUN + dt.timedelta(days=3), pattern=StormCandidate.Pattern.OTHER
        )
        assert narrative.storm_label(other) == "Snow alert"
        assert narrative.STORM_BADGE == "Snow alert"

    def test_a_storm_day_keeps_its_kind_and_lists_its_storms(self) -> None:
        """The kind heads a storm day; the storm, its countries and days, below."""
        border = _storm(countries=["CH", "IT"])
        title = narrative.day_title(self._run(border, north=[1]), FRIDAY)
        assert title.heading == "Snow in the Northern Alps: 10–25 cm"
        assert title.name == ""
        assert title.storms == [
            narrative.StormPlace("Switzerland and Italy", "Fri 11 – Sat 12 Dec"),
        ]
        assert (title.badge, title.note) == ("Snow alert", "")

    @pytest.mark.parametrize(
        ("countries", "named"),
        [
            (["CH"], "Switzerland"),
            (["AT", "CH"], "Austria and Switzerland"),
            (["AT", "CH", "IT"], "Austria, Switzerland and Italy"),
            (["XX"], "XX"),
            ([], "the Alps"),
        ],
    )
    def test_storm_countries(self, countries: list[str], named: str) -> None:
        """Each country by name, joined; the badge and the note share it."""
        storm = _storm(countries=countries)
        assert narrative.storm_countries(storm) == named
        story = self._run(storm, north=[1])
        [place] = narrative.day_title(story, FRIDAY).storms
        assert place.country == named
        note = narrative.day_title(story, RUN).note
        assert f"Next: Nordstau in {named}, Fri 11 – Sat 12 Dec." in note

    def test_the_badge_whatever_the_kind(self) -> None:
        """A Südstau storm on a Nordstau day: the kind heads, the storm is listed."""
        story = _one_day(
            SNOW,
            wind=330.0,
            storms=(
                _storm(
                    pattern=StormCandidate.Pattern.SUEDSTAU,
                    first_day=SUNDAY,
                    last_day=SUNDAY,
                ),
            ),
        )
        title = narrative.day_title(story, SUNDAY)
        assert (title.heading, title.name) == (
            "Snow on the north side of the Alps: 10–25 cm in the Northern Alps",
            "Nordstau",
        )
        assert title.storms == [narrative.StormPlace("Switzerland", "Sun 13 Dec")]
        assert title.badge == "Snow alert"

    def test_no_badge_without_a_covering_storm(self) -> None:
        """A day outside every storm lists none, and says when the next is."""
        story = _one_day(SNOW, wind=330.0, storms=(_storm(),))
        title = narrative.day_title(story, SUNDAY)
        assert (title.badge, title.storms) == ("", [])
        assert title.note == "No snow alert this day."

    def test_the_name_and_foehn_lines(self) -> None:
        """A Südstau with a dry, gusty north carries the Föhn note."""
        story = _one_day(GUSTY_DRY, south=SNOW, wind=200.0)
        title = narrative.day_title(story, SUNDAY)
        assert (title.name, title.foehn) == ("Südstau", "Föhn likely to the north")
        mild = narrative.day_title(_one_day(MILD, MILD, MILD), SUNDAY)
        assert (mild.name, mild.foehn) == ("High pressure", "")

    def test_the_band_cards_still_name_the_pattern(self) -> None:
        """The day lines keep the storm's pattern name, not the badge."""
        band = _band(_week(d1=_day(1, 10.0, 25.0)), _storm())
        lines = narrative.day_lines(band)
        assert lines[1].text.startswith("Nordstau. ")

    def test_rain_and_no_data(self) -> None:
        """Rain is not dry; a day with no readings anywhere is its date."""
        story = self._run()
        story.bands[1].days[3] = _day(3, 1.0, 3.0, rain=0.8)
        assert narrative.day_title(story, RUN + dt.timedelta(days=3)).heading == (
            "Rain in the Inner Alps"
        )
        story.bands[2].days[5] = _day(5, points=0)
        assert narrative.day_title(story, RUN + dt.timedelta(days=5)).heading == (
            "Dry in the Northern and Inner Alps"
        )  # Southern Alps unknown: not dry across the Alps
        for band in story.bands:
            band.days[4] = _day(4, points=0)
        title = narrative.day_title(story, RUN + dt.timedelta(days=4))
        assert (title.heading, title.name) == ("Mon 14 Dec", "")

    def test_a_day_before_a_storm_names_it(self) -> None:
        """Out of the detector's reach, and in it, the next storm is named."""
        story = self._run(
            _storm(
                first_day=RUN + dt.timedelta(days=3),
                last_day=RUN + dt.timedelta(days=4),
            ),
            north=[0],
        )
        today = narrative.day_title(story, RUN)
        assert today.heading == "Snow in the Northern Alps: 10–25 cm"
        assert today.note == (
            "Snow alerts are looked for one to four days ahead."
            " Next: Nordstau in Switzerland, Sun 13 – Mon 14 Dec."
        )
        friday = narrative.day_title(story, FRIDAY)
        assert friday.heading == "Dry across the Alps"
        assert friday.storms == []
        assert friday.note.startswith("No snow alert this day. Next: Nordstau")

    def test_after_the_last_storm_names_none(self) -> None:
        """Beyond four days with no storm to come, only the reach is said."""
        story = self._run(_storm())
        late = narrative.day_title(story, RUN + dt.timedelta(days=6))
        assert late.heading == "Dry across the Alps"
        assert late.note == "Snow alerts are looked for one to four days ahead."

    def test_a_run_with_no_storm_says_nothing_of_storms(self) -> None:
        """No storm in the run: no note on any day."""
        story = self._run(south=[2])
        notes = {narrative.day_title(story, day).note for day in story.days}
        assert notes == {""}

    def test_the_band_names(self) -> None:
        """Bands join in their order, the last with 'and'."""
        names = [BAND_NAMES[INNER], BAND_NAMES[SOUTH]]
        assert narrative._band_list(names) == "Inner and Southern Alps"
        assert narrative._band_list([BAND_NAMES[NORTH]]) == "Northern Alps"


@pytest.mark.django_db
class TestWarmUp:
    """A storm followed by a sharp warm-up (SNOW-1664)."""

    MILD = "Mild: freezing level rises to about 2,800 m, high +3 °C."

    def _storm(self, first: int = 1, last: int = 2) -> StormCandidate:
        """Return a storm in the run, Fri-Sat by default."""
        return StormCandidateFactory.create(
            forecast_on=RUN,
            first_day=RUN + dt.timedelta(days=first),
            last_day=RUN + dt.timedelta(days=last),
        )

    def _story(self, *candidates: StormCandidate, **days: DaySummary) -> BandStory:
        """Return a band snowing Fri-Sat, with days replaced by ``days``."""
        week = {"d1": _day(1, 10.0, 25.0), "d2": _day(2, 15.0, 30.0), **days}
        return _band(_week(**week), *candidates)

    def _texts(self, story: BandStory) -> list[str]:
        """Return each day's text."""
        return [line.text for line in narrative.day_lines(story)]

    def test_the_first_mild_day_after_the_storm(self) -> None:
        """Its line and the lead say it turns mild; a later mild day does not."""
        story = self._story(
            self._storm(),
            d4=_day(4, high=2.6, freezing_max=2763.0),
            d5=_day(5, high=5.0, freezing_max=3100.0),
        )
        assert narrative.warm_up(story) is story.days[4]
        texts = self._texts(story)
        assert texts[4] == self.MILD
        assert "Mild" not in texts[5]
        assert narrative.lead(story).endswith(
            "Freezing level near 1,800 m all week. "
            "Turns mild on Monday: freezing level rises to about 2,800 m."
        )

    def test_replaces_the_milder_sentence(self) -> None:
        """On the warm-up day the line names one freezing level, not two."""
        story = self._story(
            self._storm(),
            d4=_day(4, freezing=2200.0, high=2.6, freezing_max=2763.0),
        )
        text = self._texts(story)[4]
        assert text == self.MILD
        assert "Milder" not in text

    def test_follows_the_bands_first_storm(self) -> None:
        """A later storm on the band neither moves nor follows the warm-up."""
        story = self._story(
            self._storm(),
            self._storm(5, 5),
            d3=_day(3, high=0.0, freezing_max=2500.0),
        )
        assert narrative.lead(story).endswith(
            "Turns mild on Sunday: freezing level rises to about 2,500 m."
        )

    @pytest.mark.parametrize(
        "mild",
        [
            _day(3, high=3.0, freezing_max=2450.0),  # below 2,500 m
            _day(3, high=-0.6, freezing_max=2800.0),  # below 0 °C
            _day(3, high=None, freezing_max=2800.0),
            _day(3, high=3.0, freezing_max=None),
        ],
    )
    def test_no_warm_up_short_of_the_bar(self, mild: DaySummary) -> None:
        """A day below either bar, or missing either figure, never qualifies."""
        story = self._story(self._storm(), d3=mild)
        assert narrative.warm_up(story) is None
        assert "Mild:" not in self._texts(story)[3]
        assert "Turns mild" not in narrative.lead(story)

    def test_not_beyond_three_days(self) -> None:
        """Four days after the storm is too late."""
        story = self._story(self._storm(), d6=_day(6, high=3.0, freezing_max=2800.0))
        assert narrative.warm_up(story) is None

    def test_not_without_a_storm(self) -> None:
        """A band no storm fell on has no warm-up."""
        story = self._story(d3=_day(3, high=3.0, freezing_max=2800.0))
        assert narrative.warm_up(story) is None
        assert "Mild:" not in self._texts(story)[3]

    def test_not_on_a_storm_day(self) -> None:
        """Neither the storm's own days nor a later storm's qualify."""
        story = self._story(
            self._storm(),
            self._storm(3, 3),
            d2=_day(2, 15.0, 30.0, high=3.0, freezing_max=2800.0),
            d3=_day(3, high=3.0, freezing_max=2800.0),
        )
        assert narrative.warm_up(story) is None

    def test_day_text_unchanged_without_a_warm_up(self) -> None:
        """With no warm-up every line reads as it did before."""
        story = self._story(self._storm())
        assert self._texts(story) == [
            narrative.day_text(
                story.days, n, narrative.heaviest(story.days), None, None, story.storms
            )
            for n in range(7)
        ]
        assert self._texts(story)[3] == "Clearing."
