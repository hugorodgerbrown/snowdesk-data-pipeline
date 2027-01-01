"""
tests/trips/test_panel_views.py — the Saved tab's Trips list (SNOW-1479).

Covers ``trips:panel_list``, ``trips:rename`` and ``trips:delete``'s panel
mode:
  - panel_list: 400 without HTMX, 403 for a visitor; scoped by
    participation; upcoming soonest first (today included), then past, most
    recent first;
  - an organiser's row has the "…" menu of View on the map, Add
    observation, Add trip notes, Upload GPX, Share, Rename, Delete in that
    order, on any day; a participant's plan has a "…" of View on the map
    and Add observation (SNOW-1570); every row's name links to the trip's
    page (``trips:detail``, SNOW-1570), and View on the map to the map on
    the trip (``/map/?trip=<uuid>``);
  - rename: 400 without HTMX, 403 for a visitor, 404 for another user's
    trip, and the row re-rendered with the new name;
  - delete with ``?panel=1``: an empty 200 with no ``HX-Redirect``;
  - SNOW-1568: Coming up (today included) then Earlier, each under its
    heading, plans and tours together; a tour's organiser menu is Add
    observation, Edit trip notes, Upload GPX, Plan a trip, Share, Edit
    route, Rename, Delete, after View on the map (SNOW-1738 took Save to
    my routes out, in either state); a participant's is a "…" of View on the map, Add observation
    and Plan a trip, with no Share even with a live link.
  - SNOW-1652: an Earlier row leads with the day while its name is the
    generated one, else with its name, and carries the figures, "Suunto"
    and "near <place>"; a row re-rendered after a rename carries the same;
    "Add to <plan>" follows Upload GPX on the organiser's recorded trip,
    once per same-day plan with no recording, and never when the plan is
    recorded, on another day, or the tour holds more than its recording;
    the query count stays flat as rows are added.
"""

from __future__ import annotations

import datetime
import re
from typing import Any

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.trips.models import Trip
from apps.trips.services.participants import join_trip
from tests.factories import (
    FieldObservationFactory,
    ResortFactory,
    RouteFactory,
    TripFactory,
    UserFactory,
)
from tests.suunto.factories import SuuntoImportedWorkoutFactory

_HTMX: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}
LIST_URL = "/trips/partials/list/"


def _menu_words(content: str, uuid: object) -> list[str]:
    """Return the visible words of a trip row's "…" menu items, in order."""
    menu = re.search(
        r'<ul\s+id="trip-actions-menu-%s"\s+role="menu".*?</ul>' % uuid, content, re.S
    )
    assert menu
    return [
        " ".join(re.sub(r"<[^>]+>", " ", item).split())
        for item in re.findall(
            r'<button\b[^>]*role="menuitem"[^>]*>(.*?)</button>', menu.group(0), re.S
        )
    ]


@pytest.mark.django_db
class TestTripPanelList:
    """GET /trips/partials/list/."""

    def test_htmx_only(self, client: Client) -> None:
        client.force_login(UserFactory.create())
        assert client.get(LIST_URL).status_code == 400

    def test_a_visitor_is_refused(self, client: Client) -> None:
        assert client.get(LIST_URL, **_HTMX).status_code == 403

    def test_reverses_to_its_url(self) -> None:
        assert reverse("trips:panel_list") == LIST_URL

    def test_scoped_by_participation(self, client: Client) -> None:
        reader = UserFactory.create()
        TripFactory.create(created_by=reader, name="Mine")
        joined = TripFactory.create(name="Joined")
        join_trip(reader, joined)
        TripFactory.create(name="Someone else's")
        client.force_login(reader)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert "Mine" in content
        assert "Joined" in content
        assert "Someone else" not in content

    def test_an_earlier_day_says_recorded_or_planned(self, client: Client) -> None:
        """SNOW-1752: the two kinds of past day are told apart in words."""
        reader = UserFactory.create()
        day = timezone.localdate() - datetime.timedelta(days=3)
        TripFactory.create(created_by=reader, date=day)
        TripFactory.create(
            created_by=reader,
            date=day - datetime.timedelta(days=1),
            started_at=timezone.now() - datetime.timedelta(days=4),
        )
        client.force_login(reader)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        kinds = re.findall(
            r'data-testid="trip-panel-row-kind">\s*(\w+)\s*</span>', content
        )
        assert kinds == ["Planned", "Recorded"]

    def test_upcoming_soonest_first_then_past_most_recent_first(
        self, client: Client
    ) -> None:
        reader = UserFactory.create()
        today = timezone.localdate()
        for name, days in (
            ("Later", 5),
            ("Yesterday", -1),
            ("Today", 0),
            ("Long ago", -30),
            ("Tomorrow", 1),
        ):
            TripFactory.create(
                created_by=reader,
                name=name,
                date=today + datetime.timedelta(days=days),
            )
        client.force_login(reader)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        labels = [
            m.strip()
            for m in re.findall(
                r'data-testid="trip-panel-row-label"[^>]*>([^<]*)<', content
            )
        ]
        assert labels == ["Today", "Tomorrow", "Later", "Yesterday", "Long ago"]

    def test_an_organisers_row_has_every_action(self, client: Client) -> None:
        # A future plan: there is no date gate (Hugo, 2026-11-26).
        trip = TripFactory.create(
            name="Rosablanche", date=timezone.localdate() + datetime.timedelta(days=2)
        )
        client.force_login(trip.created_by)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert _menu_words(content, trip.uuid) == [
            "Add observation",
            "Add trip notes",
            "Upload GPX",
            "Share line",
            "Share trip",
            "Rename",
            "Delete",
        ]
        assert f'data-trip-panel-share="{trip.uuid}"' in content
        assert f'data-trip-rename="{trip.uuid}"' in content
        assert f'hx-post="/trips/partials/{trip.uuid}/delete/?panel=1"' in content
        assert "data-row-renameable" in content

    def test_a_participants_plan_is_a_menu_of_view_and_observe(
        self, client: Client
    ) -> None:
        """SNOW-1570: View on the map and Add observation, so a "…" (rule 5)."""
        trip = TripFactory.create(name="Mont Fort")
        joiner = UserFactory.create()
        join_trip(joiner, trip)
        client.force_login(joiner)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert "data-row-renameable" not in content
        assert _items(content, trip.uuid) == [
            "View on the map",
            "Add observation",
            "Share line",
        ]
        assert 'aria-label="Add an observation to Mont Fort"' in content

    @pytest.mark.parametrize(
        ("tour", "organiser"),
        [(False, True), (False, False), (True, True), (True, False)],
        ids=["organised-plan", "joined-plan", "organised-tour", "joined-tour"],
    )
    def test_every_rows_name_links_to_the_trip_page(
        self, client: Client, tour: bool, organiser: bool
    ) -> None:
        """SNOW-1570: a row opens its trip's page, plan or trip."""
        trip = TripFactory.create(tour=tour, name="Mont Fort")
        reader = trip.created_by
        if not organiser:
            reader = UserFactory.create()
            join_trip(reader, trip)
        client.force_login(reader)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        label = re.search(
            r'<a\s+href="([^"]*)"\s+data-row-label\s+data-testid="trip-panel-row-label"',
            content,
        )
        assert label
        assert label.group(1) == reverse("trips:detail", kwargs={"uuid": trip.uuid})

    @pytest.mark.parametrize("organiser", [True, False], ids=["organiser", "joiner"])
    def test_every_rows_menu_has_view_on_the_map(
        self, client: Client, organiser: bool
    ) -> None:
        """SNOW-1570: the way to the trip on the map, first in the menu."""
        trip = TripFactory.create(name="Mont Fort")
        reader = trip.created_by
        if not organiser:
            reader = UserFactory.create()
            join_trip(reader, trip)
        client.force_login(reader)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert _items(content, trip.uuid)[0] == "View on the map"
        assert re.search(
            r'href="%s"\s+data-trip-panel-view="%s"'
            % (re.escape(f"{reverse('public:map')}?trip={trip.uuid}"), trip.uuid),
            content,
        )

    def test_no_trips_says_how_to_plan_one(self, client: Client) -> None:
        client.force_login(UserFactory.create())
        content = client.get(LIST_URL, **_HTMX).content.decode()
        assert 'data-testid="trip-panel-empty"' in content


def _items(content: str, uuid: object) -> list[str]:
    """Return every menu item's words in a row's menu, links included."""
    menu = re.search(
        r'<ul\s+id="trip-actions-menu-%s"\s+role="menu".*?</ul>' % uuid, content, re.S
    )
    assert menu
    return [
        " ".join(re.sub(r"<[^>]+>", " ", item).split())
        for item in re.findall(
            r'<(?:a|button)\b[^>]*role="menuitem"[^>]*>(.*?)</(?:a|button)>',
            menu.group(0),
            re.S,
        )
    ]


@pytest.mark.django_db
class TestTripPanelPlansAndTours:
    """SNOW-1568: Coming up then Earlier, and a recorded trip's menu."""

    def test_coming_up_then_earlier_each_under_its_heading(
        self, client: Client
    ) -> None:
        reader = UserFactory.create()
        today = timezone.localdate()
        TripFactory.create(created_by=reader, name="Today", date=today)
        TripFactory.create(
            created_by=reader,
            name="Next week",
            date=today + datetime.timedelta(7),
        )
        TripFactory.create(
            created_by=reader, name="Last week", date=today - datetime.timedelta(7)
        )
        TripFactory.create(
            created_by=reader,
            tour=True,
            name="Old tour",
            date=today - datetime.timedelta(30),
        )
        TripFactory.create(
            created_by=reader,
            tour=True,
            name="New tour",
            date=today - datetime.timedelta(2),
        )
        client.force_login(reader)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        upcoming_at = content.index('data-testid="trip-panel-section-upcoming"')
        earlier_at = content.index('data-testid="trip-panel-section-earlier"')
        assert upcoming_at < earlier_at
        assert "Coming up" in content
        assert "Earlier" in content
        labels = re.findall(
            r'data-testid="trip-panel-row-label"[^>]*>([^<]*)<', content
        )
        assert [label.strip() for label in labels] == [
            "Today",
            "Next week",
            "New tour",
            "Last week",
            "Old tour",
        ]
        # SNOW-1568: the plan and tour colours went with the split.
        assert "text-status-info-text" not in content
        assert "text-status-success-text" not in content

    def test_nothing_earlier_no_earlier_heading(self, client: Client) -> None:
        trip = TripFactory.create(date=timezone.localdate())
        client.force_login(trip.created_by)
        content = client.get(LIST_URL, **_HTMX).content.decode()
        assert 'data-testid="trip-panel-section-earlier"' not in content

    def test_an_organisers_tour_menu(self, client: Client) -> None:
        tour = TripFactory.create(tour=True, name="Pigne")
        client.force_login(tour.created_by)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert _items(content, tour.uuid) == [
            # SNOW-1570: View on the map leads; the name opens the page.
            "View on the map",
            # Hugo, 2026-11-26: Add observation, then Trip notes.
            "Add observation",
            "Edit trip notes",
            "Upload GPX",
            # SNOW-1738: no Save to my routes; every line is in Routes.
            "Plan a trip",
            # SNOW-1743: a recorded day has no Share line.
            "Share trip",
            # SNOW-1741: a recording's line offers one edit.
            "Edit recording",
            "Rename",
            "Delete",
        ]
        assert f"/trips/new/?trip={tour.uuid}" in content
        assert f'href="{reverse("public:map")}?trip={tour.uuid}"' in content
        map_url = reverse("public:map")
        assert f'href="{map_url}?trip={tour.uuid}&amp;tool=edit"' in content
        assert f'data-open-trip="{tour.uuid}"' in content
        assert 'data-open-tool="runs"' not in content
        assert 'aria-label="Edit recording of Pigne"' in content
        assert "save-recorded-route" not in content

    def test_a_trip_with_an_older_copy_says_nothing_of_it(self, client: Client) -> None:
        """SNOW-1738: a route saved before reads no "Route saved" here."""
        route = RouteFactory.create(skied=True)
        tour = route.skied_on_trip
        assert tour is not None
        client.force_login(tour.created_by)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert "Route saved" not in content
        assert "Save to my routes" not in content

    def test_the_list_is_one_query_per_trip_kind(self, client: Client) -> None:
        """A row with an older saved route costs no query of its own."""
        reader = UserFactory.create()
        for _ in range(3):
            RouteFactory.create(skied=True, user=reader)
        client.force_login(reader)
        # Warm the per-process caches (the CSP rules are read once and
        # cached), so neither measured request pays for them.
        client.get(LIST_URL, **_HTMX)
        with CaptureQueriesContext(connection) as few:
            client.get(LIST_URL, **_HTMX)
        RouteFactory.create(skied=True, user=reader)
        with CaptureQueriesContext(connection) as more:
            client.get(LIST_URL, **_HTMX)
        assert len(more) == len(few)

    def test_a_participants_tour_row_is_a_menu_of_two(self, client: Client) -> None:
        """Add observation and Plan a trip, so a "…" menu (rule 5).

        SNOW-1743: no Share line, a recorded day is not shared.
        """
        tour = TripFactory.create(tour=True, name="Pigne")
        joiner = UserFactory.create()
        join_trip(joiner, tour)
        client.force_login(joiner)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert _items(content, tour.uuid) == [
            "View on the map",
            "Add observation",
            "Plan a trip",
        ]
        assert f'href="/trips/new/?trip={tour.uuid}"' in content
        assert "data-row-renameable" not in content

    def test_a_participant_has_no_share_even_with_a_live_link(
        self, client: Client
    ) -> None:
        """As a participant on a plan has none."""
        tour = TripFactory.create(
            tour=True,
            share_token="tok123",
            share_expires_at=timezone.now() + datetime.timedelta(days=1),
        )
        joiner = UserFactory.create()
        join_trip(joiner, tour)
        client.force_login(joiner)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert "/trips/s/tok123/" not in content
        assert f'data-trip-panel-share="{tour.uuid}"' not in content


@pytest.mark.django_db
class TestTripRename:
    """POST /trips/partials/<uuid>/rename/."""

    def test_htmx_only(self, client: Client) -> None:
        trip = TripFactory.create()
        client.force_login(trip.created_by)
        response = client.post(
            reverse("trips:rename", args=[trip.uuid]), {"name": "New"}
        )
        assert response.status_code == 400

    def test_a_visitor_is_refused(self, client: Client) -> None:
        trip = TripFactory.create()
        response = client.post(
            reverse("trips:rename", args=[trip.uuid]), {"name": "New"}, **_HTMX
        )
        assert response.status_code == 403

    def test_404_for_another_users_trip(self, client: Client) -> None:
        trip = TripFactory.create(name="Theirs")
        joiner = UserFactory.create()
        join_trip(joiner, trip)
        client.force_login(joiner)

        response = client.post(
            reverse("trips:rename", args=[trip.uuid]), {"name": "Mine now"}, **_HTMX
        )

        assert response.status_code == 404
        trip.refresh_from_db()
        assert trip.name == "Theirs"

    def test_renames_and_answers_the_row(self, client: Client) -> None:
        trip = TripFactory.create(name="Old")
        client.force_login(trip.created_by)

        response = client.post(
            reverse("trips:rename", args=[trip.uuid]),
            {"name": "  Rosablanche  "},
            **_HTMX,
        )

        assert response.status_code == 200
        trip.refresh_from_db()
        assert trip.name == "Rosablanche"
        assert f'id="trip-{trip.uuid}"' in response.content.decode()

    def test_a_blank_name_falls_back_to_the_route(self, client: Client) -> None:
        trip = TripFactory.create(name="Old")
        client.force_login(trip.created_by)
        client.post(reverse("trips:rename", args=[trip.uuid]), {"name": ""}, **_HTMX)
        trip.refresh_from_db()
        assert trip.name == ""
        assert trip.display_name == trip.route_name


@pytest.mark.django_db
class TestTripDeletePanelMode:
    """POST /trips/partials/<uuid>/delete/?panel=1."""

    def test_empty_200_with_no_redirect(self, client: Client) -> None:
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        response = client.post(
            reverse("trips:delete", args=[trip.uuid]) + "?panel=1", **_HTMX
        )

        assert response.status_code == 200
        assert response.content == b""
        assert "HX-Redirect" not in response
        assert not Trip.objects.filter(pk=trip.pk).exists()

    def test_without_it_still_redirects(self, client: Client) -> None:
        trip = TripFactory.create()
        client.force_login(trip.created_by)
        response = client.post(reverse("trips:delete", args=[trip.uuid]), **_HTMX)
        assert response["HX-Redirect"] == reverse("trips:list")


@pytest.mark.django_db
class TestTripPanelShareLine:
    """SNOW-1733: every row offers Share line; Share trip is the organiser's.

    SNOW-1743: but not a recorded day's.
    """

    def test_the_organiser_has_share_line_above_share_trip(
        self, client: Client
    ) -> None:
        """Share line, then Share trip, titled with the trip's name."""
        trip = TripFactory.create(name="Pigne")
        client.force_login(trip.created_by)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        words = _items(content, trip.uuid)
        assert words.index("Share trip") == words.index("Share line") + 1
        assert f'data-trip-panel-line-share="{trip.uuid}"' in content
        assert 'data-share-title="Pigne"' in content

    def test_a_plan_offers_share_line_too(self, client: Client) -> None:
        """A planned line has its link as well."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert "Share line" in _items(content, trip.uuid)

    def test_a_participant_has_share_line_alone(self, client: Client) -> None:
        """Anyone on the trip shares the line; the trip stays the organiser's."""
        trip = TripFactory.create()
        reader = UserFactory.create()
        join_trip(reader, trip)
        client.force_login(reader)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        words = _items(content, trip.uuid)
        assert "Share line" in words
        assert "Share trip" not in words

    def test_a_recorded_day_has_no_share_line(self, client: Client) -> None:
        """SNOW-1743: for the organiser and a participant alike."""
        trip = TripFactory.create(tour=True)
        reader = UserFactory.create()
        join_trip(reader, trip)
        for viewer in (trip.created_by, reader):
            client.force_login(viewer)
            content = client.get(LIST_URL, **_HTMX).content.decode()
            assert "Share line" not in _items(content, trip.uuid)
            assert f'data-trip-panel-line-share="{trip.uuid}"' not in content

    def test_an_untimed_upload_keeps_share_line(self, client: Client) -> None:
        """Hugo's answer: a plan holding an untimed file still shares."""
        trip = TripFactory.create(gpx_element="TRK")
        client.force_login(trip.created_by)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert "Share line" in _items(content, trip.uuid)


def _row(content: str, uuid: object) -> str:
    """Return the words of one panel row, its menu left out."""
    match = re.search(
        r'<li[^>]*id="trip-%s".*?</li>\s*(?=<li|</ul>|$)' % uuid, content, re.S
    )
    assert match, "no row for that trip"
    row = re.sub(
        r'<ul\s+id="trip-actions-menu-.*?</ul>', "", match.group(0), flags=re.S
    )
    return " ".join(re.sub(r"<[^>]+>", " ", row).split())


def _label(content: str, uuid: object) -> str:
    """Return one row's label text."""
    match = re.search(
        r'id="trip-%s".*?data-testid="trip-panel-row-label"[^>]*>([^<]*)<' % uuid,
        content,
        re.S,
    )
    assert match
    return match.group(1).strip()


@pytest.mark.django_db
class TestTripPanelPastRows:
    """SNOW-1652: an Earlier row reads by its day and figures."""

    def _suunto_tour(self, **fields: Any) -> Trip:
        ResortFactory.create(name="Verbier", geocoded=True)
        tour = TripFactory.create(
            tour=True,
            name="Verbier · Fri 13 Mar",
            distance_m=9800.0,
            ascent_m=1240.0,
            descent_m=1240.0,
            slope_samples=None,
            duration=datetime.timedelta(hours=4, minutes=40),
            **fields,
        )
        SuuntoImportedWorkoutFactory.create(user=tour.created_by, trip=tour)
        return tour

    def test_a_generated_name_gives_the_day_figures_watch_and_place(
        self, client: Client
    ) -> None:
        tour = self._suunto_tour()
        client.force_login(tour.created_by)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert _label(content, tour.uuid) == "Fri 13 Mar"
        figures = re.search(
            r'data-testid="trip-panel-row-figures"[^>]*>(.*?)</span>', content, re.S
        )
        assert figures and figures.group(1).strip() == "9.8km · 1240m ↑ · 4h40m"
        assert 'data-testid="trip-from-suunto"' in content
        assert "near Verbier" in content

    def test_a_day_titled_row_renames_from_its_name_not_its_day(
        self, client: Client
    ) -> None:
        tour = self._suunto_tour()
        client.force_login(tour.created_by)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert _label(content, tour.uuid) == "Fri 13 Mar"
        row = re.search(r'<li[^>]*id="trip-%s".*?</li>' % tour.uuid, content, re.S)
        assert row
        assert 'data-rename-value="Verbier · Fri 13 Mar"' in row.group(0)
        assert re.search(
            r'data-row-rename-input[^>]*value="Verbier · Fri 13 Mar"', row.group(0)
        )

    def test_a_name_titled_row_carries_no_rename_value(self, client: Client) -> None:
        typed = TripFactory.create(tour=True, name="Dawn patrol")
        client.force_login(typed.created_by)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert _label(content, typed.uuid) == "Dawn patrol"
        assert "data-rename-value" not in content

    def test_a_typed_name_and_a_routes_name_are_the_title(self, client: Client) -> None:
        reader = UserFactory.create()
        typed = TripFactory.create(created_by=reader, tour=True, name="Dawn patrol")
        planned = TripFactory.create(
            created_by=reader,
            date=datetime.date(2026, 3, 1),
            name="",
            route_name="Mont Fort",
        )
        client.force_login(reader)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert _label(content, typed.uuid) == "Dawn patrol"
        assert _label(content, planned.uuid) == "Mont Fort"
        assert "Fri 13 Mar" in _row(content, typed.uuid)

    def test_an_upcoming_row_keeps_its_day_and_time(self, client: Client) -> None:
        plan = TripFactory.create(
            date=timezone.localdate() + datetime.timedelta(days=2),
            start_time=datetime.time(8, 0),
            name="Pigne",
        )
        client.force_login(plan.created_by)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert _label(content, plan.uuid) == "Pigne"
        assert "08:00" in _row(content, plan.uuid)
        assert 'data-testid="trip-panel-row-figures"' not in content

    def test_a_renamed_row_carries_what_the_list_drew(self, client: Client) -> None:
        tour = self._suunto_tour()
        plan = TripFactory.create(
            created_by=tour.created_by, date=tour.date, name="Mont Fort"
        )
        client.force_login(tour.created_by)

        response = client.post(
            reverse("trips:rename", args=[tour.uuid]), {"name": "Big day"}, **_HTMX
        )

        body = response.content.decode()
        assert _label(body, tour.uuid) == "Big day"
        assert "9.8km · 1240m ↑ · 4h40m" in body
        assert 'data-testid="trip-from-suunto"' in body
        assert "near Verbier" in body
        assert "Fri 13 Mar" in body
        assert f"Add to {plan.name}" in _items(body, tour.uuid)


@pytest.mark.django_db
class TestTripPanelAddTo:
    """SNOW-1652: a recorded trip's menu offers its same-day plans."""

    def _pair(self, **plan_fields: Any) -> tuple[Trip, Trip]:
        tour = TripFactory.create(tour=True, name="Verbier · Fri 13 Mar")
        plan = TripFactory.create(
            created_by=tour.created_by,
            date=plan_fields.pop("date", tour.date),
            name="Mont Fort with Anna",
            **plan_fields,
        )
        return tour, plan

    def test_after_upload_gpx_once_per_plan(self, client: Client) -> None:
        tour, _plan = self._pair()
        TripFactory.create(
            created_by=tour.created_by, date=tour.date, name="Backup plan"
        )
        client.force_login(tour.created_by)

        items = _items(client.get(LIST_URL, **_HTMX).content.decode(), tour.uuid)

        upload = items.index("Upload GPX")
        assert items[upload + 1 : upload + 3] == [
            "Add to Mont Fort with Anna",
            "Add to Backup plan",
        ]

    def test_it_posts_to_the_plan_naming_the_tour(self, client: Client) -> None:
        tour, plan = self._pair()
        client.force_login(tour.created_by)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert reverse("trips:attach_recording", args=[plan.uuid]) in content
        assert f'name="source" value="{tour.uuid}"' in content

    def test_the_plan_offers_nothing_itself(self, client: Client) -> None:
        tour, plan = self._pair()
        client.force_login(tour.created_by)

        content = client.get(LIST_URL, **_HTMX).content.decode()

        assert not [w for w in _items(content, plan.uuid) if w.startswith("Add to")]

    @pytest.mark.parametrize(
        "case", ["recorded plan", "another day", "tour has notes", "observation"]
    )
    def test_not_offered_when_add_to_would_refuse(
        self, client: Client, case: str
    ) -> None:
        if case == "recorded plan":
            tour = TripFactory.create(tour=True)
            TripFactory.create(created_by=tour.created_by, tour=True, name="Other")
        elif case == "another day":
            tour, _plan = self._pair(date=datetime.date(2026, 3, 12))
        elif case == "tour has notes":
            tour, _plan = self._pair()
            Trip.objects.filter(pk=tour.pk).update(notes="Great snow.")
        else:
            tour, _plan = self._pair()
            FieldObservationFactory.create(trip=tour)
        client.force_login(tour.created_by)

        items = _items(client.get(LIST_URL, **_HTMX).content.decode(), tour.uuid)

        assert not [word for word in items if word.startswith("Add to")]

    def test_a_participant_is_not_offered_it(self, client: Client) -> None:
        tour, _plan = self._pair()
        reader = UserFactory.create()
        join_trip(reader, tour)
        client.force_login(reader)

        items = _items(client.get(LIST_URL, **_HTMX).content.decode(), tour.uuid)

        assert not [word for word in items if word.startswith("Add to")]

    def test_the_query_count_stays_flat(self, client: Client) -> None:
        ResortFactory.create(name="Verbier", geocoded=True)
        reader = UserFactory.create()

        def _day(day: int) -> None:
            date = datetime.date(2026, 3, day)
            tour = TripFactory.create(created_by=reader, tour=True, date=date)
            TripFactory.create(created_by=reader, date=date)
            SuuntoImportedWorkoutFactory.create(user=reader, trip=tour)

        _day(1)
        _day(2)
        client.force_login(reader)
        # Warm the per-process caches (the CSP rules) so both counts
        # measure the list alone, whichever tests ran before this one.
        client.get(LIST_URL, **_HTMX)
        with CaptureQueriesContext(connection) as few:
            client.get(LIST_URL, **_HTMX)
        _day(3)
        _day(4)

        with CaptureQueriesContext(connection) as more:
            client.get(LIST_URL, **_HTMX)

        assert len(more) == len(few)
