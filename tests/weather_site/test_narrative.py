"""
tests/weather_site/test_narrative.py — the fixed sentence rules (SNOW-1655).

Amount labels, day sentences, the lead paragraph and each day's heading.
SNOW-1664: the warm-up after a storm, in its day's line and the lead.
"""

from __future__ import annotations

import datetime as dt

import pytest

from apps.weather.models import StormCandidate
from apps.weather_site.services import narrative
from apps.weather_site.services.story import CountryStory, DaySummary, Snowiest, Story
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
    )


def _week(**overrides: DaySummary) -> list[DaySummary]:
    """Return seven quiet days, with some replaced by ``d0``…``d6``."""
    return [overrides.get(f"d{n}", _day(n)) for n in range(7)]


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
    """day_lines: one or two short sentences per day."""

    def _lines(self, days: list[DaySummary]) -> list[str]:
        """Return each day's text for a country with these days."""
        story = CountryStory(country="CH", name="Switzerland", days=days)
        return [line.text for line in narrative.day_lines(story)]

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


@pytest.mark.django_db
class TestLead:
    """lead: the card's opening paragraph."""

    def _story(self, *candidates: StormCandidate) -> CountryStory:
        """Return a Swiss story snowing Fri-Sat, peaking Sat."""
        return CountryStory(
            country="CH",
            name="Switzerland",
            days=_week(d1=_day(1, 10.0, 25.0), d2=_day(2, 15.0, 30.0)),
            candidates=list(candidates),
            total_mid=23.0,
            total_top=52.0,
            snowiest=Snowiest(78.0, 46.87, 9.01, "Glarus Süd"),
        )

    def _storm(self, **kwargs: object) -> StormCandidate:
        """Return a storm in the run, Fri-Sat."""
        values: dict[str, object] = {
            "forecast_on": RUN,
            "first_day": RUN + dt.timedelta(days=1),
            "last_day": RUN + dt.timedelta(days=2),
        }
        values.update(kwargs)
        return StormCandidateFactory.create(**values)

    def test_nordstau(self) -> None:
        """Opener, start and peak, total and the snowiest place."""
        text = narrative.lead(self._story(self._storm()), RUN)
        assert text == (
            "A northwest wind is driving snow into the northern Alps. "
            "It starts tomorrow and peaks on Saturday. "
            "25–50 cm by Saturday night at 2,000 m, up to 80 cm around Glarus Süd."
        )

    @pytest.mark.parametrize(
        ("pattern", "opener"),
        [
            (StormCandidate.Pattern.SUEDSTAU, "A south wind"),
            (StormCandidate.Pattern.WESTLAGE, "A westerly flow"),
            (StormCandidate.Pattern.COLD_FRONT, "A cold front"),
            (StormCandidate.Pattern.OTHER, "Snow is falling widely."),
        ],
    )
    def test_each_pattern_opens_its_own_way(self, pattern: str, opener: str) -> None:
        """The opener follows the storm's pattern."""
        text = narrative.lead(self._story(self._storm(pattern=pattern)), RUN)
        assert text.startswith(opener)

    def test_a_storm_starting_today_on_its_peak(self) -> None:
        """Starts today; a one-day storm has no separate peak."""
        story = self._story(
            self._storm(first_day=RUN, last_day=RUN),
        )
        story.days = _week(d0=_day(0, 10.0, 25.0))
        assert "It starts today." in narrative.lead(story, RUN)

    def test_later_storms_add_a_round(self) -> None:
        """A second window in the same run is one more sentence."""
        first = self._storm()
        later = self._storm(
            first_day=RUN + dt.timedelta(days=4), last_day=RUN + dt.timedelta(days=4)
        )
        assert narrative.lead(self._story(first, later), RUN).endswith(
            "Another round on Monday."
        )

    def test_no_snowiest_place_beyond_the_top_tenth(self) -> None:
        """The 'up to' clause needs a point above the top tenth."""
        story = self._story(self._storm())
        story.snowiest = Snowiest(50.0, 46.0, 8.0, None)
        assert "up to" not in narrative.lead(story, RUN)

    def test_a_storm_later_in_the_week(self) -> None:
        """A storm three days out starts on its weekday."""
        story = self._story(
            self._storm(
                first_day=RUN + dt.timedelta(days=3),
                last_day=RUN + dt.timedelta(days=3),
            )
        )
        story.total_mid = story.total_top = None
        assert narrative.lead(story, RUN).endswith("It starts on Sunday.")

    def test_no_storm(self) -> None:
        """Without a storm the lead names the snowiest day, or says dry."""
        story = self._story()
        assert narrative.lead(story, RUN) == (
            "No storm in the next four days. The most snow falls on Saturday: 15–30 cm."
        )
        story.days = _week()
        assert narrative.lead(story, RUN) == (
            "No storm in the next four days, and no snow worth the name."
        )
        # A day of unknown snowfall: no claim that it stays dry.
        story.days = _week(d3=_day(3, None, None))
        assert narrative.lead(story, RUN) == "No storm in the next four days."

    def test_unknown_snowfall_after_snow_is_not_clearing(self) -> None:
        """A day with no snowfall readings is not announced as clearing."""
        lines = [
            line.text
            for line in narrative.day_lines(
                CountryStory(
                    country="CH",
                    name="Switzerland",
                    days=_week(d1=_day(1, 10.0, 25.0), d2=_day(2, None, None)),
                    candidates=[],
                )
            )
        ]
        assert "Clearing." not in lines[2]

    def _run(self, *storms: StormCandidate) -> Story:
        """Return a run holding ``storms``, one card per country."""
        countries = sorted({each.country for each in storms}) or ["CH"]
        return Story(
            run=RUN,
            runs=[RUN],
            days=[RUN + dt.timedelta(days=n) for n in range(7)],
            points={},
            snow={},
            countries=[
                CountryStory(
                    country=code,
                    name=code,
                    days=[],
                    candidates=[each for each in storms if each.country == code],
                )
                for code in countries
            ],
        )

    def test_storm_labels_and_dates(self) -> None:
        """Pattern and dates; one day; 'Storm' for other."""
        storm = self._storm()
        assert narrative.storm_label(storm) == "Nordstau"
        assert narrative.storm_dates(storm) == "Fri 11 – Sat 12 Dec"
        one = self._storm(country="AT", last_day=RUN + dt.timedelta(days=1))
        assert narrative.storm_dates(one) == "Fri 11 Dec"
        other = self._storm(country="FR", pattern=StormCandidate.Pattern.OTHER)
        assert narrative.storm_label(other) == "Storm"

    def test_a_storm_day_names_its_storms(self) -> None:
        """Each storm on the day, by country and days; two patterns joined."""
        swiss = self._storm()
        italian = self._storm(country="IT", pattern=StormCandidate.Pattern.SUEDSTAU)
        title = narrative.day_title(self._run(swiss, italian), FRIDAY)
        assert title.heading == "Nordstau and Südstau"
        assert title.storms == [
            narrative.StormPlace("Switzerland", "Fri 11 – Sat 12 Dec"),
            narrative.StormPlace("Italy", "Fri 11 – Sat 12 Dec"),
        ]
        assert title.note == ""

    def test_a_day_before_a_storm_says_none_and_names_it(self) -> None:
        """The run's own day is not read; it names the next storm."""
        story = self._run(
            self._storm(
                first_day=RUN + dt.timedelta(days=3),
                last_day=RUN + dt.timedelta(days=4),
            )
        )
        today = narrative.day_title(story, RUN)
        assert today.heading == "Thu 10 Dec"
        assert today.note == (
            "Storms are looked for one to four days ahead."
            " Next: Nordstau in Switzerland, Sun 13 – Mon 14 Dec."
        )
        friday = narrative.day_title(story, FRIDAY)
        assert friday.heading == "No storm"
        assert friday.storms == []
        assert friday.note.startswith("No storm this day. Next: Nordstau")

    def test_after_the_last_storm_names_none(self) -> None:
        """Beyond four days with no storm to come, only the reach is said."""
        story = self._run(self._storm())
        late = narrative.day_title(story, RUN + dt.timedelta(days=6))
        assert late.heading == "Wed 16 Dec"
        assert late.note == "Storms are looked for one to four days ahead."
        assert narrative.day_title(self._run(), FRIDAY).note == "No storm this day."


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

    def _story(self, *candidates: StormCandidate, **days: DaySummary) -> CountryStory:
        """Return a Swiss story snowing Fri-Sat, with days replaced by ``days``."""
        week = {"d1": _day(1, 10.0, 25.0), "d2": _day(2, 15.0, 30.0), **days}
        return CountryStory(
            country="CH",
            name="Switzerland",
            days=_week(**week),
            candidates=list(candidates),
        )

    def _texts(self, story: CountryStory) -> list[str]:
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
        assert narrative.lead(story, RUN).endswith(
            "It starts tomorrow and peaks on Saturday. "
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

    def test_comes_before_a_later_round(self) -> None:
        """The warm-up sentence precedes the next storm's."""
        story = self._story(
            self._storm(),
            self._storm(5, 5),
            d3=_day(3, high=0.0, freezing_max=2500.0),
        )
        assert narrative.lead(story, RUN).endswith(
            "Turns mild on Sunday: freezing level rises to about 2,500 m. "
            "Another round on Tuesday."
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
        assert "Turns mild" not in narrative.lead(story, RUN)

    def test_not_beyond_three_days(self) -> None:
        """Four days after the storm is too late."""
        story = self._story(self._storm(), d6=_day(6, high=3.0, freezing_max=2800.0))
        assert narrative.warm_up(story) is None

    def test_not_without_a_storm(self) -> None:
        """A country with no storm has no warm-up."""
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
            narrative.day_text(story.days, n, narrative.heaviest(story.days), None)
            for n in range(7)
        ]
        assert self._texts(story)[3] == "Clearing."
