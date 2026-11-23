"""
tests/bulletins/services/test_alert_wording.py — The words of an alert.

Each test builds A1 states directly and checks the title, body and link a
reader would see: the push names the day and places (SNOW-1550), the email
keeps the cold copy.
"""

from __future__ import annotations

import datetime
from dataclasses import replace

import pytest

from apps.bulletins.services.alert_wording import (
    PlaceAlert,
    Release,
    alert_message,
    aspect_summary,
    cold_copy,
    elevation_phrase,
    headline,
    new_snow,
    place_order,
    place_phrase,
    provider_name,
    provider_phrase,
    release_instant,
    release_line,
    trend,
)
from apps.bulletins.services.bulletin_change import (
    BulletinState,
    ProblemState,
    summarise_change,
)

TODAY = datetime.date(2026, 1, 16)  # a Friday
TOMORROW = TODAY + datetime.timedelta(days=1)

WIND = ProblemState("wind_slab", ("N", "NE", "E"), lower=2400, rating="moderate")
WET = ProblemState("wet_snow", ("S",))


def state(
    rating: str = "considerable",
    subdivision: str | None = None,
    problems: tuple[ProblemState, ...] = (),
) -> BulletinState:
    """Return a bulletin state."""
    return BulletinState(rating=rating, subdivision=subdivision, problems=problems)


def place(
    previous: BulletinState | None,
    current: BulletinState,
    label: str = "Verbier",
    kind: str = "new",
    day: datetime.date = TOMORROW,
    region_id: str = "CH-4115",
    releases: tuple[Release, ...] = (),
) -> PlaceAlert:
    """Return one place that fired."""
    return PlaceAlert(
        region_id=region_id,
        label=label,
        target_date=day,
        kind=kind,  # type: ignore[arg-type]
        change=summarise_change(previous, current),
        releases=releases,
    )


class TestPhrases:
    """The small phrases."""

    @pytest.mark.parametrize(
        ("aspects", "expected"),
        [
            (("N", "NE", "E"), "N, NE, E"),
            # Listed clockwise from N, whatever order the bulletin gave.
            (("NW", "N", "NE"), "N, NE, NW"),
            (("N", "S"), "N, S"),
            (("E", "SE", "S", "SW"), "E, SE, S, SW"),
            # Five to seven name the gap: the case "W–NE–SE" misread.
            (("N", "NE", "E", "SE", "W", "NW"), "all but S, SW"),
            (("W", "NW", "N", "NE", "E"), "all but SE, S, SW"),
            (("N", "NE", "E", "SE", "S", "SW", "W"), "all but NW"),
            (("N", "NE", "E", "SE", "S", "SW", "W", "NW"), "all aspects"),
            ((), ""),
            (("S",), "S"),
            (("S", "UP"), "S"),
        ],
    )
    def test_aspect_summary(self, aspects: tuple[str, ...], expected: str) -> None:
        """Up to four aspects are listed, five to seven name the gap."""
        assert aspect_summary(aspects) == expected

    def test_aspect_summary_capital(self) -> None:
        """A line's start is capitalised; a bare list is unchanged."""
        assert aspect_summary(("N", "NE", "E", "SE", "W", "NW"), capital=True) == (
            "All but S, SW"
        )
        assert aspect_summary(("N",), capital=True) == "N"

    def test_elevation_phrases(self) -> None:
        """Each band shape has its words."""
        assert elevation_phrase(WIND) == "above 2,400 m"
        assert elevation_phrase(ProblemState("x", upper=1800)) == "below 1,800 m"
        assert (
            elevation_phrase(ProblemState("x", lower=1800, upper=2400))
            == "between 1,800 and 2,400 m"
        )
        assert elevation_phrase(ProblemState("x", treeline="upper")) == (
            "below the treeline"
        )
        assert elevation_phrase(ProblemState("x", treeline="lower")) == (
            "above the treeline"
        )
        assert elevation_phrase(ProblemState("x")) == ""

    def test_headline(self) -> None:
        """The sub-rating shows as a figure, neutral as the bare digit."""
        assert headline(state("considerable", "+")) == "Considerable (3+)"
        assert headline(state("considerable", "-")) == "Considerable (3−)"
        assert headline(state("considerable", "=")) == "Considerable (3)"
        assert headline(state("")) == "No rating"


def at(hour: int, minute: int = 0, day: datetime.date = TODAY) -> datetime.datetime:
    """Return a UTC moment that is ``hour:minute`` in Zurich in January."""
    return datetime.datetime(
        day.year, day.month, day.day, hour - 1, minute, tzinfo=datetime.UTC
    )


SLF_17 = Release("SLF", at(17))


class TestPushMessage:
    """The push names the day and places (Hugo, 2026-11-22, SNOW-1550)."""

    def test_one_place(self) -> None:
        """Title by the day; body by the place, provider and time."""
        msg = alert_message(
            [place(state("moderate"), state("considerable"), releases=(SLF_17,))],
            TODAY,
        )
        assert msg.title == "Saturday's avalanche bulletin"
        assert msg.body == "Verbier · SLF, 17:00"
        assert msg.body_lead == "Verbier · SLF"
        assert msg.issued_at == at(17).isoformat()

    def test_says_nothing_about_the_level(self) -> None:
        """No level or problem reaches the push."""
        msg = alert_message(
            [place(state("low"), state("high", problems=(WIND,)), releases=(SLF_17,))],
            TODAY,
        )
        assert "High" not in msg.body and "wind" not in msg.body.lower()

    def test_title_is_the_earliest_day(self) -> None:
        """Today's update and tomorrow's issue: titled by today (first day)."""
        msg = alert_message(
            [
                place(None, state(), label="A", day=TOMORROW, releases=(SLF_17,)),
                place(None, state(), label="B", day=TODAY, releases=(SLF_17,)),
            ],
            TODAY,
        )
        assert msg.title == "Friday's avalanche bulletin"

    def test_reissue_reads_the_same_with_its_own_time(self) -> None:
        """An update is told apart only by its release time."""
        msg = alert_message(
            [
                place(
                    state("moderate"),
                    state("considerable"),
                    kind="update",
                    day=TODAY,
                    releases=(Release("SLF", at(8, 12)),),
                )
            ],
            TODAY,
        )
        assert msg.title == "Friday's avalanche bulletin"
        assert msg.body == "Verbier · SLF, 08:12"

    def test_two_places_are_both_named(self) -> None:
        """Two places: both named, no count."""
        places = [
            place(None, state("moderate"), label=n, releases=(SLF_17,))
            for n in ("Verbier", "Andermatt")
        ]
        assert alert_message(places, TODAY).body == "Andermatt, Verbier · SLF, 17:00"

    def test_five_places_name_two_and_count_the_rest(self) -> None:
        """Past two, the rest are counted: "+3 more"."""
        places = [
            place(None, state("moderate"), label=n, releases=(SLF_17,))
            for n in ("Verbier", "Andermatt", "Zinal", "Engelberg", "Davos")
        ]
        msg = alert_message(places, TODAY)
        assert msg.body == "Andermatt, Davos +3 more · SLF, 17:00"

    def test_trip_first_then_danger_then_alphabet(self) -> None:
        """place_order: a trip day first, then the higher level, then A–Z."""
        trip = replace(place(None, state("low"), label="Zz trip"), on_trip=True)
        high = place(None, state("high"), label="Yy")
        plus = place(None, state("considerable", "+"), label="Bb")
        minus = place(None, state("considerable", "-"), label="Aa")
        flat = place(None, state("considerable"), label="Cc")
        ordered = sorted([flat, minus, plus, high, trip], key=place_order)
        assert [p.label for p in ordered] == ["Zz trip", "Yy", "Bb", "Cc", "Aa"]
        assert place_phrase([flat, high, trip]) == "Zz trip, Yy +1 more"

    def test_one_provider_several_times_drops_the_time(self) -> None:
        """Different release times are not named, and no instant is sent."""
        msg = alert_message(
            [
                place(None, state(), label="A", releases=(SLF_17,)),
                place(None, state(), label="B", releases=(Release("SLF", at(8)),)),
            ],
            TODAY,
        )
        assert msg.body == "A, B · SLF"
        assert msg.issued_at == ""

    def test_several_providers_at_one_time_drop_the_time(self) -> None:
        """Several providers never name a time, even a shared one."""
        msg = alert_message(
            [
                place(
                    None,
                    state(),
                    label="Chamonix",
                    releases=(Release("METEOFRANCE", at(17)),),
                ),
                place(None, state(), label="Verbier", releases=(SLF_17,)),
            ],
            TODAY,
        )
        assert msg.body == "Chamonix, Verbier · SLF and Météo-France"
        assert msg.issued_at == ""
        assert release_instant([SLF_17, Release("ALBINA", at(17))]) is None

    def test_unknown_provider(self) -> None:
        """No provider known: the body still says a bulletin is out."""
        assert provider_phrase([Release("", at(17))]) == "New bulletin"
        msg = alert_message([place(None, state(), releases=())], TODAY)
        assert msg.body == "Verbier · New bulletin"

    def test_every_alert_opens_the_landing_page(self) -> None:
        """Every alert, one place or several days, opens /today/ (SNOW-1497)."""
        one = alert_message([place(None, state(), releases=(SLF_17,))], TODAY)
        assert one.url == "/today/"
        mixed = alert_message(
            [place(None, state(), day=TODAY), place(None, state(), day=TOMORROW)],
            TODAY,
        )
        assert mixed.url == "/today/"

    def test_as_push(self) -> None:
        """The payload adds the lead and the instant, all strings."""
        msg = alert_message([place(None, state(), releases=(SLF_17,))], TODAY)
        assert msg.as_push() == {
            "title": "Saturday's avalanche bulletin",
            "body": "Verbier · SLF, 17:00",
            "url": "/today/",
            "body_lead": "Verbier · SLF",
            "issued_at": at(17).isoformat(),
        }

    def test_as_push_without_a_time(self) -> None:
        """With no time named, the payload is the title, body and link."""
        msg = alert_message(
            [
                place(None, state(), label="A", releases=(SLF_17,)),
                place(None, state(), label="B", releases=(Release("ALBINA", at(17)),)),
            ],
            TODAY,
        )
        assert set(msg.as_push()) == {"title", "body", "url"}

    def test_empty_raises(self) -> None:
        """No places is a programming error."""
        with pytest.raises(ValueError, match="at least one place"):
            alert_message([], TODAY)


class TestEmailStaysCold:
    """The email keeps the 12 Nov cold copy until SNOW-1552."""

    def test_email_copy_is_cold(self) -> None:
        """The message's email copy is cold_copy's, whatever the push says."""
        msg = alert_message(
            [place(state("moderate"), state("considerable"), releases=(SLF_17,))],
            TODAY,
        )
        assert (msg.email_title, msg.email_body) == cold_copy([SLF_17])
        assert "Verbier" not in msg.email_title + msg.email_body

    def test_cold_copy_is_the_title_and_release_line(self) -> None:
        """cold_copy gives the fixed title and who released it (SNOW-1496)."""
        assert cold_copy([SLF_17]) == (
            "New avalanche bulletin",
            "Bulletin released at 17:00 by SLF.",
        )
        assert cold_copy([SLF_17, Release("ALBINA", at(17, 5))]) == (
            "New avalanche bulletin",
            "Bulletins released by SLF and ALBINA.",
        )

    def test_release_line_rules(self) -> None:
        """The email's release line keeps its own time rules."""
        assert (
            release_line([SLF_17, Release("ALBINA", at(17))])
            == "Bulletins released at 17:00 by SLF and ALBINA."
        )
        assert release_line([SLF_17, Release("SLF", at(8))]) == (
            "Bulletins released by SLF."
        )
        assert (
            release_line(
                [Release("METEOFRANCE", at(16)), SLF_17, Release("ALBINA", at(17, 5))]
            )
            == "Bulletins released by SLF, ALBINA and Météo-France."
        )
        assert release_line([Release("", at(17))]) == "New bulletin."
        assert release_line([]) == "New bulletin."


class TestPagePhrases:
    """The phrases the landing page uses beside each place."""

    @pytest.mark.parametrize(
        ("before", "after", "expected"),
        [
            (state("moderate"), state("considerable"), "up from Moderate"),
            (state("considerable"), state("moderate"), "down from Considerable"),
            (state("moderate", "-"), state("moderate"), "up from 2−"),
            (state("moderate", "+"), state("moderate", "-"), "down from 2+"),
            (state("moderate"), state("moderate"), "no change"),
        ],
    )
    def test_trend(
        self, before: BulletinState, after: BulletinState, expected: str
    ) -> None:
        """The level's move reads in a few words."""
        assert trend(summarise_change(before, after)) == expected

    def test_trend_with_nothing_to_compare(self) -> None:
        """No day before: nothing is said."""
        assert trend(summarise_change(None, state())) == ""

    @pytest.mark.parametrize("cm", [None, 0.0, 4.9])
    def test_dusting_is_not_news(self, cm: float | None) -> None:
        """Below five centimetres, no new snow line."""
        assert new_snow(cm) == ""

    def test_new_snow(self) -> None:
        """Five centimetres and more are named, rounded."""
        assert new_snow(19.6) == "20 cm new snow forecast."

    def test_provider_name(self) -> None:
        """Météo-France is written as it writes itself; unknowns pass through."""
        assert provider_name("METEOFRANCE") == "Météo-France"
        assert provider_name("XYZ") == "XYZ"
