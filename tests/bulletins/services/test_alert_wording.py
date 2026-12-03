"""
tests/bulletins/services/test_alert_wording.py — The words of an alert.

Each test builds A1 states directly and checks the title, body and link a
reader would see: the push names the day and places (SNOW-1550), and the
email names them in its subject and gives each a row (SNOW-1552).
"""

from __future__ import annotations

import datetime
from dataclasses import replace

import pytest

from apps.bulletins.services.alert_wording import (
    PlaceAlert,
    RegionAlert,
    Release,
    SnowAlert,
    alert_message,
    aspect_summary,
    danger_phrase,
    elevation_phrase,
    email_preheader,
    email_rows,
    email_snow_rows,
    email_subject,
    headline,
    lead_problem_type,
    new_snow,
    place_order,
    place_phrase,
    provider_name,
    provider_phrase,
    release_instant,
    snow_line,
    snow_message,
    snow_place_phrase,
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
    """The push names the country, day and places (SNOW-1622, after SNOW-1550)."""

    def test_one_place(self) -> None:
        """Title by the country and day; body by the place and time."""
        msg = alert_message(
            [place(state("moderate"), state("considerable"), releases=(SLF_17,))],
            TODAY,
            country="CH",
        )
        assert msg.title == "Switzerland · Saturday's bulletin"
        assert msg.body == "Verbier. Released 17:00."
        assert msg.body_template == "Verbier. Released {time}."
        assert msg.body_lead == "Verbier"
        assert msg.issued_at == at(17).isoformat()
        assert msg.country == "CH"
        assert "SLF" not in msg.body

    def test_no_country_keeps_the_old_title(self) -> None:
        """Without a country the title is the day's alone."""
        msg = alert_message([place(None, state(), releases=(SLF_17,))], TODAY)
        assert msg.title == "Saturday's avalanche bulletin"

    def test_each_country_is_named(self) -> None:
        """France, Austria and Italy name themselves too."""
        names = {
            code: alert_message(
                [place(None, state(), releases=(SLF_17,))], TODAY, country=code
            ).title
            for code in ("FR", "AT", "IT")
        }
        assert names == {
            "FR": "France · Saturday's bulletin",
            "AT": "Austria · Saturday's bulletin",
            "IT": "Italy · Saturday's bulletin",
        }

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
            country="CH",
        )
        assert msg.title == "Switzerland · Friday's bulletin"
        assert msg.body == "Verbier. Released 08:12."

    def test_two_places_are_both_named(self) -> None:
        """Two places: both named, no count."""
        places = [
            place(None, state("moderate"), label=n, releases=(SLF_17,))
            for n in ("Verbier", "Andermatt")
        ]
        assert (
            alert_message(places, TODAY).body == "Andermatt, Verbier. Released 17:00."
        )

    def test_five_places_name_two_and_count_the_rest(self) -> None:
        """Past two, the rest are counted: "+3 more"."""
        places = [
            place(None, state("moderate"), label=n, releases=(SLF_17,))
            for n in ("Verbier", "Andermatt", "Zinal", "Engelberg", "Davos")
        ]
        msg = alert_message(places, TODAY)
        assert msg.body == "Andermatt, Davos +3 more. Released 17:00."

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
        assert msg.body == "A, B."
        assert msg.issued_at == ""
        assert msg.body_template == ""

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
        assert msg.body == "Chamonix, Verbier."
        assert msg.issued_at == ""
        assert release_instant([SLF_17, Release("ALBINA", at(17))]) is None

    def test_unknown_provider(self) -> None:
        """No provider known: the body still says a bulletin is out."""
        assert provider_phrase([Release("", at(17))]) == "New bulletin"
        msg = alert_message([place(None, state(), releases=())], TODAY)
        assert msg.body == "Verbier."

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
        """The payload adds the template, the instant and the level, not the lead."""
        msg = alert_message(
            [place(None, state(), releases=(SLF_17,))], TODAY, country="CH"
        )
        assert msg.as_push() == {
            "title": "Switzerland · Saturday's bulletin",
            "body": "Verbier. Released 17:00.",
            "url": "/today/",
            "body_template": "Verbier. Released {time}.",
            "issued_at": at(17).isoformat(),
            "level": 3,
        }

    def test_email_subject_names_the_country(self) -> None:
        """The subject is the push title and the places (SNOW-1622)."""
        msg = alert_message(
            [place(None, state(), releases=(SLF_17,))], TODAY, country="CH"
        )
        assert msg.email_subject == "Switzerland · Saturday's bulletin: Verbier"
        assert msg.email_title == msg.title

    def test_level_is_the_highest_across_places_and_regions(self) -> None:
        """A multi-region place's highest region outranks a single place.

        SNOW-1576: the level the icon is coloured by is the highest of every
        row the email gives, so a trip crossing a High region reports 4 even
        though the place's own change is Moderate.
        """
        trip = replace(
            place(None, state("moderate"), label="Haute Route"),
            regions=(
                RegionAlert("Verbier", summarise_change(None, state("moderate"))),
                RegionAlert("Arolla", summarise_change(None, state("high"))),
            ),
        )
        msg = alert_message(
            [trip, place(None, state("considerable"), label="Zinal")], TODAY
        )
        assert msg.level == 4
        assert msg.as_push()["level"] == 4
        single = alert_message(
            [place(None, state("low")), place(None, state("very_high"), label="B")],
            TODAY,
        )
        assert single.level == 5

    def test_unrated_alert_carries_no_level(self) -> None:
        """With no rated place the level is 0 and the payload omits it."""
        msg = alert_message([place(None, state(""), releases=(SLF_17,))], TODAY)
        assert msg.level == 0
        assert "level" not in msg.as_push()

    def test_as_push_without_a_time(self) -> None:
        """With no time named, the payload is the title, body, link and level."""
        msg = alert_message(
            [
                place(None, state(), label="A", releases=(SLF_17,)),
                place(None, state(), label="B", releases=(Release("ALBINA", at(17)),)),
            ],
            TODAY,
        )
        assert set(msg.as_push()) == {"title", "body", "url", "level"}

    def test_empty_raises(self) -> None:
        """No places is a programming error."""
        with pytest.raises(ValueError, match="at least one place"):
            alert_message([], TODAY)


class TestEmail:
    """The email names the day and every place (SNOW-1552)."""

    def test_subject_with_one_place(self) -> None:
        """One place: the push title and the place."""
        places = [place(None, state(), releases=(SLF_17,))]
        assert email_subject(places) == "Saturday's avalanche bulletin: Verbier"

    def test_subject_with_two_places(self) -> None:
        """Two places: both named, in place_order."""
        places = [
            place(None, state("moderate"), label="Val d'Hérens"),
            place(None, state("considerable"), label="Verbier"),
        ]
        assert email_subject(places) == (
            "Saturday's avalanche bulletin: Verbier, Val d'Hérens"
        )

    def test_subject_with_five_places(self) -> None:
        """Past two places, the rest are counted."""
        places = [
            place(None, state("moderate"), label=n)
            for n in ("Verbier", "Andermatt", "Zinal", "Engelberg", "Davos")
        ]
        assert email_subject(places) == (
            "Saturday's avalanche bulletin: Andermatt, Davos +3 more"
        )

    def test_row_for_a_rated_place(self) -> None:
        """A rated place: its level, lead problem with where, and its move."""
        (row,) = email_rows(
            [place(state("moderate"), state("considerable", problems=(WIND,)))]
        )
        assert row == {
            "label": "Verbier",
            "level": 3,
            "figure": "3",
            "word": "Considerable",
            "problem": "Wind slab on N, NE, E above 2,400 m",
            "trend": "up from Moderate",
            "level_class": "considerable",
        }

    def test_row_for_an_unrated_place(self) -> None:
        """No rating: no figure, no colour key, no problem."""
        (row,) = email_rows([place(None, state(""))])
        assert row["level"] == 0
        assert row["figure"] == ""
        assert row["word"] == "No rating"
        assert row["problem"] == ""
        assert row["trend"] == ""
        assert row["level_class"] == ""

    def test_row_for_a_sub_level(self) -> None:
        """A sub-level shows in the figure; the move within the level too."""
        (row,) = email_rows(
            [place(state("considerable", "-"), state("considerable", "+"))]
        )
        assert row["figure"] == "3+"
        assert row["word"] == "Considerable"
        assert row["trend"] == "up from 3−"

    def test_row_names_the_first_of_several_problems(self) -> None:
        """Several problems: the first in the bulletin's order leads."""
        (row,) = email_rows([place(None, state("considerable", problems=(WET, WIND)))])
        assert row["problem"] == "Wet snow on S"

    def test_row_names_the_bulletins_lead_problem(self) -> None:
        """The bulletin's lead type wins over the state's A–Z order."""
        weak = ProblemState("persistent_weak_layers", ("N",))
        lead = replace(
            place(None, state("considerable", problems=(weak, WIND))),
            lead_problem="wind_slab",
        )
        (row,) = email_rows([lead])
        assert row["problem"] == "Wind slab on N, NE, E above 2,400 m"

    def test_lead_problem_type_reads_the_render_model(self) -> None:
        """The first hazard the render model lists; neutral ones are skipped."""
        render_model = {
            "traits": [
                {"problems": [{"problem_type": "no_distinct_avalanche_problem"}]},
                {
                    "problems": [
                        {"problem_type": "wind_slab"},
                        {"problem_type": "persistent_weak_layers"},
                    ]
                },
            ]
        }
        assert lead_problem_type(render_model) == "wind_slab"
        assert lead_problem_type({"traits": []}) == ""
        assert lead_problem_type(None) == ""

    def test_a_trip_across_regions_has_a_row_per_region(self) -> None:
        """Each region its own row, chip and move; the subject names it once."""
        moderate = summarise_change(state("low"), state("moderate"))
        high = summarise_change(None, state("high", problems=(WIND,)))
        trip = replace(
            place(None, state("moderate"), label="Haute Route"),
            on_trip=True,
            regions=(
                RegionAlert("Verbier", moderate),
                RegionAlert("Arolla", high, lead_problem="wind_slab"),
            ),
        )
        rows = email_rows([trip, place(None, state("low"), label="Zinal")])
        assert [(r["label"], r["level_class"], r["trend"]) for r in rows] == [
            ("Haute Route · Verbier", "moderate", "up from Low"),
            ("Haute Route · Arolla", "high", ""),
            ("Zinal", "low", ""),
        ]
        assert rows[1]["problem"] == "Wind slab on N, NE, E above 2,400 m"
        assert email_subject([trip]) == "Saturday's avalanche bulletin: Haute Route"

    def test_a_place_across_regions_ranks_by_its_highest(self) -> None:
        """place_order ranks a multi-region place by its most dangerous region."""
        crossing = replace(
            place(None, state("low"), label="Zz route"),
            regions=(
                RegionAlert("A", summarise_change(None, state("low"))),
                RegionAlert("B", summarise_change(None, state("high"))),
            ),
        )
        considerable = place(None, state("considerable"), label="Aa")
        ordered = sorted([considerable, crossing], key=place_order)
        assert [p.label for p in ordered] == ["Zz route", "Aa"]
        assert place_phrase([considerable, crossing]) == "Zz route, Aa"

    def test_every_place_has_a_row_in_order(self) -> None:
        """Every place is listed, highest danger first."""
        rows = email_rows(
            [
                place(None, state("moderate"), label=n)
                for n in ("Verbier", "Andermatt", "Zinal")
            ]
            + [place(None, state("high"), label="Davos")]
        )
        assert [r["label"] for r in rows] == ["Davos", "Andermatt", "Verbier", "Zinal"]

    def test_preheader_leads_with_the_first_place(self) -> None:
        """The preview names the first place in order, its level and move."""
        rows = email_rows(
            [
                place(state("moderate"), state("moderate"), label="Val d'Hérens"),
                place(state("moderate"), state("considerable"), label="Verbier"),
            ]
        )
        assert email_preheader(rows, "SLF released it at 16:00.") == (
            "Considerable (3) in Verbier, up from Moderate. SLF released it at 16:00."
        )

    def test_preheader_leaves_out_no_change(self) -> None:
        """No change, or nothing to compare, names no move."""
        held = email_rows([place(state("moderate"), state("moderate"))])
        assert email_preheader(held, "") == "Moderate (2) in Verbier."
        unrated = email_rows([place(None, state(""))])
        assert email_preheader(unrated, "Released by SLF.") == (
            "No rating in Verbier. Released by SLF."
        )

    def test_message_carries_the_email_copy(self) -> None:
        """alert_message fills the email's heading, provider, subject and rows."""
        places = [place(state("moderate"), state("considerable"), releases=(SLF_17,))]
        msg = alert_message(places, TODAY)
        assert msg.email_title == "Saturday's avalanche bulletin"
        assert msg.email_body == "SLF"
        assert msg.email_subject == "Saturday's avalanche bulletin: Verbier"
        assert list(msg.email_rows) == email_rows(places)
        assert msg.email_day == "Saturday"

    def test_message_with_no_known_provider_names_none(self) -> None:
        """No provider known: the email names nobody."""
        msg = alert_message([place(None, state(), releases=())], TODAY)
        assert msg.email_body == ""

    def test_email_day_is_the_earliest(self) -> None:
        """The button's day is the earliest day any place is for."""
        msg = alert_message(
            [place(None, state(), day=TOMORROW), place(None, state(), day=TODAY)],
            TODAY,
        )
        assert msg.email_day == "Friday"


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


# ---------------------------------------------------------------------------
# New snow (SNOW-1575)
# ---------------------------------------------------------------------------


def snow(
    label: str = "Verbier",
    cm: float = 35.0,
    snow_day_level: int = 3,
    today_level: int = 2,
    in_region: bool = True,
    on_trip: bool = False,
    url: str = "/weather/abc/",
) -> SnowAlert:
    """Return a place with new snow due on Saturday (TOMORROW)."""
    return SnowAlert(
        label=label,
        total_cm=cm,
        snow_day=TOMORROW,
        onset_at=at(20),
        url=url,
        on_trip=on_trip,
        in_region=in_region,
        snow_day_level=snow_day_level,
        today_level=today_level,
    )


class TestDangerPhrase:
    """The danger in a few words, main level only (Hugo, 2026-11-27)."""

    @pytest.mark.parametrize(
        ("snow_day", "today", "phrase"),
        [
            (3, 2, "Danger rising to 3"),
            (2, 2, "Danger stays at 2"),
            (1, 2, "Danger easing to 1"),
            (0, 2, "Danger today: 2"),
            (3, 0, ""),
        ],
    )
    def test_phrases(self, snow_day: int, today: int, phrase: str) -> None:
        """Rising, stays, easing, and today's level as the fallback."""
        assert danger_phrase(snow(snow_day_level=snow_day, today_level=today)) == phrase

    def test_a_sub_level_move_stays(self) -> None:
        """2− to 2+ is one main level: it stays at 2."""
        minus = state("moderate", "-")
        plus = state("moderate", "+")
        assert danger_phrase(
            snow(snow_day_level=plus.level, today_level=minus.level)
        ) == ("Danger stays at 2")

    def test_outside_every_region_names_no_danger(self) -> None:
        """A dropped pin outside every region leaves the phrase out."""
        assert danger_phrase(snow(in_region=False)) == ""
        assert snow(in_region=False).level == 0


class TestSnowWording:
    """The powder push and its email lines."""

    def test_one_place(self) -> None:
        """'New snow at Verbier' / '35 cm by Saturday. Danger rising to 3.'"""
        msg = snow_message([snow()])
        assert msg.title == "New snow at Verbier"
        assert msg.body == "35 cm by Saturday. Danger rising to 3."
        assert msg.url == "/weather/abc/"
        assert msg.as_push()["level"] == 3
        assert "issued_at" not in msg.as_push()

    def test_the_fallback_level(self) -> None:
        """With no bulletin for the snow day yet: today's level, and its icon."""
        msg = snow_message([snow(snow_day_level=0)])
        assert msg.body == "35 cm by Saturday. Danger today: 2."
        assert msg.level == 2

    def test_outside_every_region(self) -> None:
        """No danger phrase and no level."""
        msg = snow_message([snow(label="Lac de Vaux", in_region=False)])
        assert msg.title == "New snow at Lac de Vaux"
        assert msg.body == "35 cm by Saturday."
        assert "level" not in msg.as_push()

    def test_several_places_bundle(self) -> None:
        """Named as bulletin places are; the body leads with the most snow."""
        msg = snow_message(
            [
                snow("Zermatt", 22.0, 2, 2),
                snow("Verbier", 41.0, 3, 2),
                snow("Arolla", 25.0, 4, 3),
            ]
        )
        assert msg.title == "New snow at Verbier, Arolla +1 more"
        assert msg.body == "Up to 41 cm by Saturday. Danger rising to 3."
        assert msg.url == "/today/"
        assert msg.level == 4

    def test_a_trip_is_named_first_and_once(self) -> None:
        """A trip's place leads; a name two points share is named once."""
        places = [
            snow("Verbier", 40.0),
            snow("Haute Route", 21.0, on_trip=True),
            snow("Haute Route", 23.0, on_trip=True),
        ]
        assert snow_place_phrase(places) == "Haute Route, Verbier"

    def test_merged_with_a_bulletin_alert(self) -> None:
        """The snow leads the bulletin push as one short clause, before the time."""
        msg = alert_message(
            [place(state("moderate"), state("considerable"), releases=(SLF_17,))],
            TODAY,
            snow=[snow("Zermatt", 35.0, 4, 3)],
        )
        assert msg.title == "Saturday's avalanche bulletin"
        assert msg.body == "35 cm at Zermatt by Saturday · Verbier. Released 17:00."
        assert msg.body_lead == "35 cm at Zermatt by Saturday · Verbier"
        assert msg.body_template == (
            "35 cm at Zermatt by Saturday · Verbier. Released {time}."
        )
        assert msg.level == 4
        assert msg.email_snow_rows == (
            {
                "label": "Zermatt",
                "line": "35 cm by Saturday. Danger rising to 4.",
                "level": 4,
            },
        )

    def test_merged_with_several_snow_places(self) -> None:
        """Several snow places: the most snow, unnamed."""
        msg = alert_message(
            [place(state("moderate"), state("considerable"), releases=(SLF_17,))],
            TODAY,
            snow=[snow("Zermatt", 35.0), snow("Arolla", 22.0)],
        )
        assert msg.body == "Up to 35 cm by Saturday · Verbier. Released 17:00."

    def test_email_lines_in_order(self) -> None:
        """One line per place, trip first, then the most snow."""
        rows = email_snow_rows([snow("A", 20.0), snow("B", 30.0)])
        assert [r["label"] for r in rows] == ["B", "A"]
        assert rows[1]["line"] == snow_line(snow("A", 20.0))

    def test_no_places_and_no_snow(self) -> None:
        """A message needs something to say."""
        with pytest.raises(ValueError, match="at least one place"):
            alert_message([], TODAY, snow=[])
