"""
tests/trips/test_views.py — Tests for apps.trips.views.

trip_new (GET /trips/new/):
  200 for the owner of the named route, with the meeting point prefilled;
  404 for a missing, malformed or someone else's route;
  redirects an anonymous visitor to sign-in.

trip_detail (GET /trips/<uuid>/):
  200 for the organiser; 404 for anyone else and for an anonymous
    visitor's uuid guess;
  the organiser's description is ESCAPED, never marked safe (invariant 1);
  the map payload is emitted inline;
  the edit form prefills the day and time in the ISO shapes an HTML date /
    time input accepts, not the active locale's (SNOW-834).
  SNOW-1596: the organiser's Shared trip band shows a row per live link,
    is hidden with none, and a participant gets no band markup at all.

The three fragments (trips:create / trips:edit / trips:delete):
  400 for a plain non-HTMX request (invariant 4);
  403 for an anonymous HTMX request;
  create writes a trip and answers HX-Redirect to the LIST, carrying the
    new trip's uuid (SNOW-834);
  create re-renders the form at 400 for an invalid submission;
  create has no cap: a user already organising 25 trips plans another,
    and plans again from one of them (SNOW-1737);
  edit and delete are organiser-scoped and 404 otherwise.

The meeting point (SNOW-840):
  the coordinate pair with the ``what3words`` flag off; the three word
  address with it on and a cached address on the location; the coordinate
  pair again with the flag on but the conversion failing; and the address
  as a LINK to the configured what3words map host, which the coordinate
  fallback never grows.
  ``tests/trips/test_share_views.py`` asserts the same three on the public
  page, because both surfaces are built by one context builder and the
  point is that they cannot diverge.
"""

from __future__ import annotations

import datetime
import json
import re
from decimal import Decimal
from typing import Any
from unittest.mock import patch

import pytest
import requests
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone
from freezegun import freeze_time
from pytest_django.fixtures import Settings
from waffle.testutils import override_flag

from apps.bulletins.models import RegionDayRating
from apps.locations.models import Location
from apps.trips.models import Trip
from apps.trips.services.line_links import stop_trip_line
from apps.trips.services.participants import join_trip
from apps.trips.services.shares import mint_trip_share
from tests.factories import (
    DRIFTING_TRACK,
    AccountFactory,
    FieldObservationFactory,
    LocationFactory,
    MicroRegionFactory,
    RegionDayRatingFactory,
    ResortLocationFactory,
    RouteFactory,
    TripFactory,
    TripParticipantFactory,
    UserFactory,
    WeatherFactory,
    drifting_track_record,
    following_days,
)
from tests.trips.recordings import verbier_trip

# The element the meeting point renders into, tag and contents. Matched
# rather than searched for whole-page so "the address replaced the
# coordinates" and "the coordinates are elsewhere on the page" cannot be
# confused: the map payload carries the same numbers.
#
# An ``<a>`` when there is an address and a ``<span>`` when there is only
# a coordinate — SNOW-848 moved the testid off the wrapping ``<dd>`` and
# onto the element itself, because the same partial now renders into the
# list card's footer, where there is no ``<dd>`` to hang it on.
_MEETING_POINT_ELEMENT = re.compile(
    r'<(?P<tag>a|span)[^>]*data-testid="trip-meeting-point".*?</(?P=tag)>',
    re.DOTALL,
)


def _meeting_point(cached: bool = False) -> Location:
    """Return an anonymous Location at a fixed coordinate (SNOW-840).

    Fixed rather than the factory's default so the rendered pair is
    known, and so a test asserting the fallback is asserting a string
    only this location could have produced.

    Args:
        cached: When True, the row carries a FRESH cached three word
            address, which ``fill_what3words`` returns without a call.

    Returns:
        The location, saved.

    """
    return LocationFactory.create(
        anonymous=True,
        latitude=46.080012,
        longitude=7.318197,
        what3words="filled.count.soap" if cached else None,
        what3words_fetched_at=timezone.now() if cached else None,
    )


def _meeting_point_element(html: str) -> str:
    """Return the meeting-point ``<dd>`` from a rendered trip page.

    Args:
        html: The rendered page.

    Returns:
        The element's source, tag and contents.

    """
    match = _MEETING_POINT_ELEMENT.search(html)
    assert match is not None, "the page rendered no meeting point"
    return match.group(0)


# Annotated ``dict[str, Any]`` so ``**_HTMX`` unpacks into ``Client.post``
# without mypy matching it against that method's typed keyword parameters.
# The same annotation tests/routes/test_views.py carries, for the same reason.
_HTMX: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}


def _trip_day() -> datetime.date:
    """Return the day the valid submission plans for.

    Relative to today rather than a fixed date since SNOW-1211, which made
    the create form refuse a day already gone: a literal date in this file
    would start failing the day the calendar passed it.

    Returns:
        A date thirty days from today.

    """
    return timezone.localdate() + datetime.timedelta(days=30)


def _valid_post(route_uuid: str = "") -> dict[str, str]:
    """Return a valid trip form submission.

    Args:
        route_uuid: The source route's uuid, for the create path. Omitted
            on the edit path, whose URL already names the trip.

    Returns:
        A POST payload dict.

    """
    payload = {
        "date": _trip_day().isoformat(),
        "start_time": "07:30",
        "name": "Rosablanche",
        "description": "Bring skins.",
        "latitude": "46.1",
        "longitude": "7.4",
    }
    if route_uuid:
        payload["route"] = route_uuid
    return payload


@pytest.mark.django_db
class TestTripNewPage:
    """The authoring page."""

    def test_renders_for_the_routes_owner(self, client: Client) -> None:
        """200, with the route named on the page."""
        route = RouteFactory.create(name="Rosablanche")
        client.force_login(route.user)
        response = client.get(f"{reverse('trips:new')}?route={route.uuid}")
        assert response.status_code == 200
        assert "Rosablanche" in response.content.decode()

    def test_prefills_the_meeting_point_from_the_first_coordinate(
        self, client: Client
    ) -> None:
        """The default the hidden fields carry when nobody moves the pin.

        Since SNOW-840 it is also the only meeting point a visitor with no
        JavaScript can submit, which is why it has to be the route's own
        start rather than nothing.
        """
        route = RouteFactory.create()
        client.force_login(route.user)
        response = client.get(f"{reverse('trips:new')}?route={route.uuid}")
        html = response.content.decode()
        assert 'value="46.1"' in html
        assert 'value="7.4"' in html

    @freeze_time("2026-10-24T09:00:00+00:00")
    def test_prefills_tomorrow_at_eight(self, client: Client) -> None:
        """SNOW-1211: no empty day or time box for Safari to draw blank.

        An iPad renders an empty native date or time input as a blank box
        with no placeholder, so the form opened looking broken.
        """
        route = RouteFactory.create()
        client.force_login(route.user)
        response = client.get(f"{reverse('trips:new')}?route={route.uuid}")
        html = response.content.decode()
        assert 'value="2026-10-25"' in html
        assert 'value="08:00"' in html

    def test_the_time_field_is_sized_to_fit(self, client: Client) -> None:
        """SNOW-1211 / SNOW-1215: the time field no longer spans the card.

        The native time input overflowed half an iPad card in SNOW-1211;
        since SNOW-1215 it sits alone under the day tiles, capped at the
        width a time needs.
        """
        route = RouteFactory.create()
        client.force_login(route.user)
        response = client.get(f"{reverse('trips:new')}?route={route.uuid}")
        assert "class='mt-4 max-w-44'" in response.content.decode()

    def test_the_meeting_point_is_a_map_with_the_route_on_it(
        self, client: Client
    ) -> None:
        """The pin picker renders, with the track to place the pin against.

        Asserted from the page rather than from the template, on SNOW-668's
        rule: a control that is merely rendered somewhere is not a control
        a user can reach. The payload carries the route so the organiser
        places the pin against the track rather than against blank tiles.
        """
        route = RouteFactory.create()
        client.force_login(route.user)

        html = client.get(f"{reverse('trips:new')}?route={route.uuid}").content.decode()

        assert "data-trip-meeting-picker" in html
        assert 'id="trip-meeting-payload"' in html
        # SNOW-1334: the picker and its pin are a light map surface.
        assert '<div class="map-surface-light relative">' in html
        assert "trip_meeting_picker.js" in html
        # The track itself, not just an empty payload envelope.
        assert "LineString" in html

    def test_the_coordinate_fields_are_posted_but_hidden(self, client: Client) -> None:
        """The pin's transport survives SNOW-840; the boxes do not.

        The marker WRITES to these fields and they are what the form
        posts, so if they stop rendering a trip submits nothing for its
        meeting point and 400s on a field nobody was shown. What changed is
        their widget: they are hidden inputs, found by the picker through
        the same ``data-meeting-*`` attributes.
        """
        route = RouteFactory.create()
        client.force_login(route.user)

        html = client.get(f"{reverse('trips:new')}?route={route.uuid}").content.decode()

        assert "data-meeting-latitude" in html
        assert "data-meeting-longitude" in html
        assert html.count('type="hidden" name="latitude"') == 1
        assert html.count('type="hidden" name="longitude"') == 1

    def test_the_manual_coordinate_panel_is_gone(self, client: Client) -> None:
        """SNOW-840 removed the "Enter coordinates manually" disclosure.

        Hugo: "no one is going to use that." Asserted on the rendered page
        because that is where the cost was — every organiser read the
        panel's title and dismissed it to serve the few who would have
        opened it.
        """
        route = RouteFactory.create()
        client.force_login(route.user)

        html = client.get(f"{reverse('trips:new')}?route={route.uuid}").content.decode()

        assert "Enter coordinates manually" not in html
        assert "trip-meeting-manual" not in html

    def test_the_address_line_is_absent_with_the_flag_off(self, client: Client) -> None:
        """With no conversion happening, there is no address to look up."""
        route = RouteFactory.create()
        client.force_login(route.user)

        html = client.get(f"{reverse('trips:new')}?route={route.uuid}").content.decode()

        assert "data-what3words-url" not in html
        assert "data-meeting-address" not in html

    @override_flag("what3words", active=True)
    def test_the_address_line_appears_with_the_flag_on(self, client: Client) -> None:
        """The picker is told where to look the pin's address up (SNOW-1214)."""
        route = RouteFactory.create()
        client.force_login(route.user)

        html = client.get(f"{reverse('trips:new')}?route={route.uuid}").content.decode()

        assert 'data-what3words-url="/trips/what3words/"' in html
        assert "data-meeting-address" in html

    def test_404_for_another_users_route(self, client: Client) -> None:
        """Never 403 — no existence oracle."""
        route = RouteFactory.create()
        client.force_login(UserFactory.create())
        response = client.get(f"{reverse('trips:new')}?route={route.uuid}")
        assert response.status_code == 404

    def test_404_for_a_malformed_uuid(self, client: Client) -> None:
        """A junk parameter is not a 500."""
        client.force_login(UserFactory.create())
        response = client.get(f"{reverse('trips:new')}?route=not-a-uuid")
        assert response.status_code == 404

    def test_anonymous_is_sent_to_sign_in(self, client: Client) -> None:
        """A page, so a redirect rather than a 403."""
        response = client.get(reverse("trips:new"))
        assert response.status_code == 302
        assert response["Location"] == reverse("accounts:sign_in")


@pytest.mark.django_db
class TestTripDetailPage:
    """The trip's own page — organiser-only in SNOW-820."""

    def test_renders_for_the_organiser(self, client: Client) -> None:
        """200, with the plan on the page."""
        trip = TripFactory.create(name="Rosablanche")
        client.force_login(trip.created_by)
        response = client.get(reverse("trips:detail", args=[trip.uuid]))
        assert response.status_code == 200
        assert "Rosablanche" in response.content.decode()

    def test_404_for_anybody_else(self, client: Client) -> None:
        """Organiser-only until SNOW-821/822 widen it."""
        trip = TripFactory.create()
        client.force_login(UserFactory.create())
        response = client.get(reverse("trips:detail", args=[trip.uuid]))
        assert response.status_code == 404

    def test_anonymous_is_sent_to_sign_in(self, client: Client) -> None:
        """Sign-in is the honest answer while there is no public trip surface."""
        trip = TripFactory.create()
        response = client.get(reverse("trips:detail", args=[trip.uuid]))
        assert response.status_code == 302
        assert response["Location"] == reverse("accounts:sign_in")

    def test_emits_the_map_payload_inline(self, client: Client) -> None:
        """No second request to draw the page's own map."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)
        response = client.get(reverse("trips:detail", args=[trip.uuid]))
        assert 'id="trip-map-payload"' in response.content.decode()

    def test_the_map_is_a_light_map_surface(self, client: Client) -> None:
        """The trip map stays light in dark mode; the card around it does not.

        SNOW-1334: every basemap is light, so what floats over a map is
        light in both themes. The class sits on the map element itself, so
        the rest of the trip page keeps the page's theme.
        """
        trip = TripFactory.create()
        client.force_login(trip.created_by)
        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()
        trip_map = re.search(r"<div[^>]*\bid=\"trip-map\"[^>]*>", html)
        assert trip_map is not None
        assert "map-surface-light" in trip_map.group(0)
        # Nothing else on the page is marked, bar the edit form's meeting
        # picker, which is a map surface of its own.
        marked = re.findall(r"<[^>]*\bmap-surface-light\b[^>]*>", html)
        assert marked
        assert all(
            'id="trip-map"' in tag or tag == '<div class="map-surface-light relative">'
            for tag in marked
        )

    def test_the_slope_seams_index_the_payloads_own_geometry(
        self, client: Client
    ) -> None:
        """SNOW-1053: one seam per boundary, into the coordinates sent."""
        trip = TripFactory.create(
            points=DRIFTING_TRACK, slope_samples=drifting_track_record()
        )
        client.force_login(trip.created_by)
        response = client.get(reverse("trips:detail", args=[trip.uuid]))
        route = response.context["map_payload"]["route"]
        slope = route["properties"]["slope"]
        coordinates = route["geometry"]["coordinates"]

        assert len(slope["seams"]) == len(slope["points"])
        assert slope["seams"][0] == 0
        assert slope["seams"][-1] == len(coordinates) - 1

    def test_the_organisers_note_is_escaped(self, client: Client) -> None:
        """Invariant 1 — no mark_safe on user-supplied content."""
        trip = TripFactory.create(description="<script>alert(1)</script>")
        client.force_login(trip.created_by)
        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()
        assert "<script>alert(1)</script>" not in html
        assert "&lt;script&gt;" in html

    def test_shows_the_organiser_controls(self, client: Client) -> None:
        """Edit and delete are the organiser's, and they are on the page."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)
        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()
        assert 'data-testid="trip-edit"' in html
        assert 'data-testid="trip-delete-form"' in html

    @override_settings(LANGUAGE_CODE="en-gb")
    def test_the_edit_form_prefills_the_day_a_browser_can_read(
        self, client: Client
    ) -> None:
        """The date input's value is ISO, not the active locale's spelling.

        This project runs ``en-gb``, whose localised date is "12/09/2026" —
        not a value ``<input type="date">`` accepts, so the browser rendered
        an EMPTY field and every edit silently blanked the trip's day. The
        locale is pinned on this test because that is the condition under
        which it fails.
        """
        trip = TripFactory.create(date=datetime.date(2026, 9, 12))
        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        # A day outside the week arrives on the "Other" tile (SNOW-1215).
        assert re.search(
            r'name="date"\s+value="2026-09-12"[^>]*data-day-other\s+checked', html
        )
        assert 'value="12/09/2026"' not in html
        # The picker's floor lets a past trip keep its day: a browser will
        # not submit a date input whose value sits under its ``min``.
        assert re.search(r'data-day-other-input[^>]*min="2026-09-12"', html)

    @override_settings(LANGUAGE_CODE="en-gb")
    def test_the_edit_form_prefills_the_meeting_time(self, client: Client) -> None:
        """``HH:MM``, the one shape every browser normalises to.

        The seconds en-gb renders are legal in the HTML value and survive,
        but a field that comes back spelled differently from how it went in
        is a field the next round-trip can lose.
        """
        trip = TripFactory.create(start_time=datetime.time(7, 30))
        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        assert 'name="start_time" value="07:30"' in html


@pytest.mark.django_db
class TestTripMeetingPointAddress:
    """The meeting point as ///filled.count.soap (SNOW-840).

    Three states, and the one that matters is the third: the route
    sentence and a maps link are the fallback for every failure, so there
    is never a blank where the meeting point was — and, since SNOW-1214,
    never its latitude and longitude either.
    """

    def test_the_route_sentence_renders_with_the_flag_off(self, client: Client) -> None:
        """Flag off: the route sentence, no coordinate, and no call."""
        trip = TripFactory.create(meeting_point=_meeting_point())
        client.force_login(trip.created_by)

        with patch("apps.ingest.sources.what3words.requests.get") as mock_get:
            html = client.get(
                reverse("trips:detail", args=[trip.uuid])
            ).content.decode()

        dd = _meeting_point_element(html)
        assert "6.7 km west of the route&#x27;s start" in dd
        # Only in the maps link's href, as %2C-encoded query, never shown.
        assert "46.080012, 7.318197" not in dd
        assert "///" not in dd
        mock_get.assert_not_called()

    @override_flag("what3words", active=True)
    def test_the_address_renders_with_the_flag_on(self, client: Client) -> None:
        """A cached address replaces the pair, prefixed with ///."""
        trip = TripFactory.create(meeting_point=_meeting_point(cached=True))
        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        assert "///filled.count.soap" in _meeting_point_element(html)

    @override_flag("what3words", active=True)
    def test_the_coordinate_is_not_even_a_title(self, client: Client) -> None:
        """A meeting point never shows its coordinate, hover included."""
        trip = TripFactory.create(meeting_point=_meeting_point(cached=True))
        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        assert "46.080012" not in _meeting_point_element(html)

    @override_flag("what3words", active=True)
    def test_the_edit_form_looks_the_address_up_too(self, client: Client) -> None:
        """The organiser's edit picker is the fourth render path.

        ``_trip_context`` builds it, so the flag has to reach it from
        there rather than from ``_what3words_context`` — a trip page whose
        edit form said nothing while the new-trip form did would be two
        answers to one question.
        """
        trip = TripFactory.create(meeting_point=_meeting_point())
        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        assert 'data-what3words-url="/trips/what3words/"' in html

    @override_flag("what3words", active=True)
    @override_settings(WHAT3WORDS_MAP_BASE_URL="https://w3w.example")
    def test_the_address_links_to_the_configured_map_host(self, client: Client) -> None:
        """The words link to the square on what3words' own map.

        The host comes from the setting rather than a literal in the
        template, so this asserts the CONFIGURED one — a hardcoded
        what3words.com would pass against the default and hide the fact
        that nothing reads the setting.
        """
        trip = TripFactory.create(meeting_point=_meeting_point(cached=True))
        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        assert 'href="https://w3w.example/filled.count.soap"' in _meeting_point_element(
            html
        )

    @override_flag("what3words", active=True)
    def test_the_address_link_opens_away_and_hands_over_no_handle(
        self, client: Client
    ) -> None:
        """An off-site link gets a new tab and rel="noopener noreferrer"."""
        trip = TripFactory.create(meeting_point=_meeting_point(cached=True))
        client.force_login(trip.created_by)

        dd = _meeting_point_element(
            client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()
        )

        assert 'target="_blank"' in dd
        assert 'rel="noopener noreferrer"' in dd

    def test_the_fallback_is_the_sentence_with_no_link(self, client: Client) -> None:
        """No address means the route sentence, and no link at all.

        ``meeting_point_w3w_url`` is None exactly when the address is, so
        no what3words href is built — a template that built it itself would
        emit ``.../None`` here. SNOW-1584 took "Open in maps" off the
        meeting card.
        """
        trip = TripFactory.create(meeting_point=_meeting_point())
        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()
        dd = _meeting_point_element(html)

        assert "what3words" not in dd
        assert "None" not in dd
        assert "href=" not in dd
        assert "Open in maps" not in html

    @override_flag("what3words", active=True)
    def test_a_failing_conversion_falls_back_to_the_route_sentence(
        self, client: Client, settings: Settings
    ) -> None:
        """A what3words outage must not take the trip page with it."""
        settings.WHAT3WORDS_API_KEY = "test-key"
        trip = TripFactory.create(meeting_point=_meeting_point())
        client.force_login(trip.created_by)

        with patch(
            "apps.ingest.sources.what3words.requests.get",
            side_effect=requests.Timeout("too slow"),
        ):
            response = client.get(reverse("trips:detail", args=[trip.uuid]))

        assert response.status_code == 200
        dd = _meeting_point_element(response.content.decode())
        assert "6.7 km west of the route&#x27;s start" in dd
        # Only in the maps link's href, as %2C-encoded query, never shown.
        assert "46.080012, 7.318197" not in dd


@pytest.mark.django_db
class TestFragmentsRejectPlainRequests:
    """Invariant 4 — every partials/ endpoint is @require_htmx."""

    def test_every_fragment_400s_without_the_htmx_header(self, client: Client) -> None:
        """A plain POST to any of the three is a 400."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)
        for url in (
            reverse("trips:create"),
            reverse("trips:edit", args=[trip.uuid]),
            reverse("trips:delete", args=[trip.uuid]),
        ):
            assert client.post(url).status_code == 400, url

    def test_every_fragment_403s_for_an_anonymous_htmx_request(
        self, client: Client
    ) -> None:
        """Authentication is checked after the HTMX gate, before the work."""
        trip = TripFactory.create()
        for url in (
            reverse("trips:create"),
            reverse("trips:edit", args=[trip.uuid]),
            reverse("trips:delete", args=[trip.uuid]),
        ):
            assert client.post(url, **_HTMX).status_code == 403, url


@pytest.mark.django_db
class TestTripCreate:
    """POST /trips/partials/create/."""

    def test_writes_a_trip_and_redirects_to_the_list(self, client: Client) -> None:
        """HX-Redirect to the LIST, carrying the new trip's uuid.

        Not to the trip's own page (SNOW-834): the list is what says what
        the organiser now has, and the uuid is how it confirms this write
        and marks the row it made.
        """
        route = RouteFactory.create()
        client.force_login(route.user)
        response = client.post(
            reverse("trips:create"), _valid_post(str(route.uuid)), **_HTMX
        )
        assert response.status_code == 200
        trip = Trip.objects.get()
        assert response["HX-Redirect"] == f"{reverse('trips:list')}?created={trip.uuid}"
        assert trip.name == "Rosablanche"
        assert trip.date == _trip_day()

    def test_an_invalid_submission_comes_back_as_the_form(self, client: Client) -> None:
        """400 with the errors, swapped in place — the reason it is a fragment."""
        route = RouteFactory.create()
        client.force_login(route.user)
        payload = _valid_post(str(route.uuid))
        payload["date"] = ""
        response = client.post(reverse("trips:create"), payload, **_HTMX)
        assert response.status_code == 400
        assert 'id="trip-form"' in response.content.decode()
        assert Trip.objects.count() == 0

    def test_a_hand_crafted_coordinate_off_the_planet_is_still_rejected(
        self, client: Client
    ) -> None:
        """SNOW-840 hid the fields; the bounds that guard them are unmoved.

        ``min_value``/``max_value`` are FIELD-level, so they never relied
        on a browser validating a number box — and a hand-crafted POST is
        now the only way a value the marker did not write can arrive at
        all.
        """
        route = RouteFactory.create()
        client.force_login(route.user)
        payload = _valid_post(str(route.uuid))
        payload["latitude"] = "91.0"

        response = client.post(reverse("trips:create"), payload, **_HTMX)

        assert response.status_code == 400
        assert Trip.objects.count() == 0

    @pytest.mark.parametrize(
        ("latitude", "longitude"),
        [("nan", "7.4"), ("91.0", "7.4"), ("46.1", "inf"), ("46.1", "200")],
    )
    def test_a_bad_coordinate_re_renders_the_pin_on_the_routes_start(
        self, client: Client, latitude: str, longitude: str
    ) -> None:
        """SNOW-452: the picker never receives NaN or a point off the globe.

        A non-finite or out-of-range coordinate falls back to the route's
        first point, like any other value the re-render cannot use.
        """
        route = RouteFactory.create()
        client.force_login(route.user)
        payload = _valid_post(str(route.uuid))
        payload["latitude"] = latitude
        payload["longitude"] = longitude

        response = client.post(reverse("trips:create"), payload, **_HTMX)

        assert response.status_code == 400
        match = re.search(
            r'<script id="trip-meeting-payload" type="application/json">(.*?)</script>',
            response.content.decode(),
            re.DOTALL,
        )
        assert match is not None
        first = route.points[0]
        assert json.loads(match.group(1))["meeting"] == [first[0], first[1]]

    @override_flag("what3words", active=True)
    def test_the_re_rendered_form_still_looks_the_address_up(
        self, client: Client
    ) -> None:
        """The flag reaches the error re-render, not just the first paint.

        This is the render path a missing ``_what3words_context`` would
        silently lose: the form comes back whole after a validation error,
        so an organiser who mistyped the date would watch the address
        line under their pin disappear.
        """
        route = RouteFactory.create()
        client.force_login(route.user)
        payload = _valid_post(str(route.uuid))
        payload["date"] = ""

        response = client.post(reverse("trips:create"), payload, **_HTMX)

        assert response.status_code == 400
        assert 'data-what3words-url="/trips/what3words/"' in response.content.decode()

    @freeze_time("2026-10-24T09:00:00+00:00")
    def test_a_day_already_gone_is_refused(self, client: Client) -> None:
        """SNOW-1211: a trip is planned for a day out, not for yesterday."""
        route = RouteFactory.create()
        client.force_login(route.user)
        payload = _valid_post(str(route.uuid))
        payload["date"] = "2026-10-23"
        response = client.post(reverse("trips:create"), payload, **_HTMX)
        assert response.status_code == 400
        assert "Pick today or a day after it." in response.content.decode()
        assert not Trip.objects.exists()

    @freeze_time("2026-10-24T09:00:00+00:00")
    def test_today_is_accepted(self, client: Client) -> None:
        """The floor is today itself — a same-day plan is a real plan."""
        route = RouteFactory.create()
        client.force_login(route.user)
        payload = _valid_post(str(route.uuid))
        payload["date"] = "2026-10-24"
        response = client.post(reverse("trips:create"), payload, **_HTMX)
        assert response.status_code == 200
        assert Trip.objects.get().date == datetime.date(2026, 10, 24)

    def test_a_missing_route_is_a_400(self, client: Client) -> None:
        """No route means nothing to plan from."""
        client.force_login(UserFactory.create())
        response = client.post(reverse("trips:create"), _valid_post(), **_HTMX)
        assert response.status_code == 400

    def test_another_users_route_is_a_404(self, client: Client) -> None:
        """Owner-scoped through the service's own lookup."""
        route = RouteFactory.create()
        client.force_login(UserFactory.create())
        response = client.post(
            reverse("trips:create"), _valid_post(str(route.uuid)), **_HTMX
        )
        assert response.status_code == 404

    def test_a_user_with_25_trips_plans_another(self, client: Client) -> None:
        """SNOW-1737: there is no cap; the 26th trip is made."""
        route = RouteFactory.create()
        TripFactory.create_batch(25, created_by=route.user)
        client.force_login(route.user)
        response = client.post(
            reverse("trips:create"), _valid_post(str(route.uuid)), **_HTMX
        )
        assert response.status_code == 200
        assert "HX-Redirect" in response
        assert Trip.objects.filter(created_by=route.user).count() == 26

    def test_a_user_with_25_trips_plans_one_again(self, client: Client) -> None:
        """SNOW-1737: Plan again from one of 25 trips makes a 26th."""
        user = UserFactory.create()
        TripFactory.create_batch(24, created_by=user)
        source = TripFactory.create(created_by=user, tour=True)
        client.force_login(user)
        payload = {**_valid_post(), "tour": str(source.uuid)}
        response = client.post(reverse("trips:create"), payload, **_HTMX)
        assert response.status_code == 200
        assert "HX-Redirect" in response
        assert Trip.objects.filter(created_by=user).count() == 26


@pytest.mark.django_db
class TestTripEdit:
    """POST /trips/partials/<uuid>/edit/."""

    @override_flag("what3words", active=True)
    def test_the_re_rendered_form_still_looks_the_address_up(
        self, client: Client
    ) -> None:
        """The edit path's error re-render is the fourth picker render."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)
        payload = _valid_post()
        payload["start_time"] = ""

        response = client.post(
            reverse("trips:edit", args=[trip.uuid]), payload, **_HTMX
        )

        assert response.status_code == 400
        assert 'data-what3words-url="/trips/what3words/"' in response.content.decode()

    def test_updates_and_redirects_back_to_the_trip(self, client: Client) -> None:
        """A whole-page repaint, because the page draws one context."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)
        payload = _valid_post()
        payload["name"] = "Moved"
        response = client.post(
            reverse("trips:edit", args=[trip.uuid]), payload, **_HTMX
        )
        assert response.status_code == 200
        assert response["HX-Redirect"] == reverse("trips:detail", args=[trip.uuid])
        trip.refresh_from_db()
        assert trip.name == "Moved"

    @freeze_time("2026-10-24T09:00:00+00:00")
    def test_a_past_trip_keeps_its_own_day(self, client: Client) -> None:
        """SNOW-1211: correcting the note on a trip already done is allowed.

        The floor on an edit is the earlier of today and the trip's own
        day, so a past trip is not forced into the future to save a change.
        """
        trip = TripFactory.create(date=datetime.date(2026, 10, 1))
        client.force_login(trip.created_by)
        payload = _valid_post()
        payload["date"] = "2026-10-01"
        payload["description"] = "It was great."
        response = client.post(
            reverse("trips:edit", args=[trip.uuid]), payload, **_HTMX
        )
        assert response.status_code == 200
        trip.refresh_from_db()
        assert trip.description == "It was great."

    @freeze_time("2026-10-24T09:00:00+00:00")
    def test_a_past_trip_cannot_move_earlier(self, client: Client) -> None:
        """The floor is the trip's own day, not no floor at all."""
        trip = TripFactory.create(date=datetime.date(2026, 10, 1))
        client.force_login(trip.created_by)
        payload = _valid_post()
        payload["date"] = "2026-09-30"
        response = client.post(
            reverse("trips:edit", args=[trip.uuid]), payload, **_HTMX
        )
        assert response.status_code == 400
        assert "Pick today or a day after it." in response.content.decode()

    @freeze_time("2026-10-24T09:00:00+00:00")
    def test_a_future_trip_cannot_move_into_the_past(self, client: Client) -> None:
        """For a trip still ahead, the floor on an edit is today."""
        trip = TripFactory.create(date=datetime.date(2026, 11, 1))
        client.force_login(trip.created_by)
        payload = _valid_post()
        payload["date"] = "2026-10-23"
        response = client.post(
            reverse("trips:edit", args=[trip.uuid]), payload, **_HTMX
        )
        assert response.status_code == 400

    def test_404_for_a_non_organiser(self, client: Client) -> None:
        """Organiser-scoped through update_trip's own lookup."""
        trip = TripFactory.create()
        client.force_login(UserFactory.create())
        response = client.post(
            reverse("trips:edit", args=[trip.uuid]), _valid_post(), **_HTMX
        )
        assert response.status_code == 404

    def test_an_invalid_submission_comes_back_as_the_form(self, client: Client) -> None:
        """Same contract as create's."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)
        payload = _valid_post()
        payload["start_time"] = "not a time"
        response = client.post(
            reverse("trips:edit", args=[trip.uuid]), payload, **_HTMX
        )
        assert response.status_code == 400
        assert 'id="trip-form"' in response.content.decode()


@pytest.mark.django_db
class TestTripDelete:
    """POST /trips/partials/<uuid>/delete/."""

    def test_deletes_and_redirects(self, client: Client) -> None:
        """The trip goes, and the organiser is sent somewhere real."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)
        response = client.post(reverse("trips:delete", args=[trip.uuid]), **_HTMX)
        assert response.status_code == 200
        assert response["HX-Redirect"]
        assert not Trip.objects.filter(pk=trip.pk).exists()

    def test_404_for_a_non_organiser(self, client: Client) -> None:
        """A participant cannot delete the trip out from under everyone."""
        trip = TripFactory.create()
        client.force_login(UserFactory.create())
        response = client.post(reverse("trips:delete", args=[trip.uuid]), **_HTMX)
        assert response.status_code == 404
        assert Trip.objects.filter(pk=trip.pk).exists()


@pytest.mark.django_db
class TestTripSummaryFigures:
    """The figures line on a trip page (trips/partials/_trip_map.html).

    It lived in ``_trip_summary.html`` until SNOW-840 moved it into the
    route-profile card, which is why the class is still named for the
    summary. The assertions below are about the WORDING and are indifferent
    to which partial renders it; the one that is not says so.

    A trip's figures ARE its route's figures — the geometry is a snapshot
    of one — so they are spelled the way the routes panel and the map
    popup spell them (SNOW-830): the unit closed up to its value, and
    ascent and descent as ↑ and ↓. A user meeting the same numbers on
    three surfaces should not meet three spellings.

    Untested until SNOW-830 changed the wording, which is how the page
    came to be the last surface still saying "850 m ascent" — nothing
    failed when the other two moved.
    """

    def test_all_three_figures_are_rendered(self, client: Client) -> None:
        """Distance, ascent and descent, in the shared spelling."""
        trip = TripFactory.create(distance_m=12400.0, ascent_m=850.0, descent_m=1100.0)
        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        assert "12.4km · 850m ↑ · 1100m ↓" in html

    def test_a_null_ascent_and_descent_leave_the_distance_alone(
        self, client: Client
    ) -> None:
        """No elevation data shows the distance and nothing else.

        Null is "the source route carried no <ele>", which Trip's own
        docstring separates from flat. Rendering "0m ↑" for it would be a
        safety-relevant lie about terrain somebody is planning to ski, so
        the figures are dropped rather than zeroed.
        """
        trip = TripFactory.create(
            distance_m=12400.0, ascent_m=None, descent_m=None, duration=None
        )
        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()
        figures = re.search(r'data-testid="trip-figures"[^>]*>(.*?)</p>', html, re.S)

        assert figures is not None
        assert figures.group(1).strip() == "12.4km"

    def test_the_model_figures_are_shown_when_heights_exist(
        self, client: Client
    ) -> None:
        """SNOW-1043: the figures line quotes the model.

        The drifting track records 200 m of climb and the terrain model
        40 m; the page's map payload sends 40, so the figures line must
        say 40 as well. (The stats row that said it a second time went in
        SNOW-1216.)
        """
        trip = TripFactory.create(
            points=DRIFTING_TRACK,
            distance_m=111.2,
            ascent_m=200.0,
            descent_m=0.0,
            slope_samples=drifting_track_record(),
        )
        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        assert "0.1km · 40m ↑ · 0m ↓" in html
        assert "200m" not in html

    def test_a_zero_ascent_is_still_stated(self, client: Client) -> None:
        """A measured zero is a fact, and is not the same as unknown."""
        trip = TripFactory.create(distance_m=5000.0, ascent_m=0.0, descent_m=0.0)
        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        assert "5.0km · 0m ↑ · 0m ↓" in html

    def test_the_figures_sit_with_the_profile_they_scale(self, client: Client) -> None:
        """SNOW-840 moved the line into the route-profile card.

        The drawing is a picture of these numbers, so the two are one
        object — the map page's route popup has always framed them
        together. Asserted by ORDER against the profile's own container:
        the figures used to sit in the summary, above the map, which is
        several hundred pixels and a card away from the curve they scale.
        """
        trip = TripFactory.create(distance_m=12400.0, ascent_m=850.0, descent_m=1100.0)
        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        summary = html.index('data-testid="trip-summary"')
        figures = html.index('data-testid="trip-figures"')
        profile = html.index('data-testid="trip-profile"')
        assert summary < figures < profile


@pytest.mark.django_db
class TestTripPageRouteCard:
    """SNOW-1216: the trip page's route card — name, figures, the map's profile."""

    def _html(self, client: Client, **fields: object) -> str:
        """Render a trip's page for its organiser."""
        trip = TripFactory.create(**fields)
        client.force_login(trip.created_by)
        return client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

    def test_the_route_is_named_over_its_figures(self, client: Client) -> None:
        """The heading is the trip's; the card names the route."""
        html = self._html(client, name="Dawn patrol", route_name="Mont Fort")

        name = re.search(r'data-testid="trip-route-name"[^>]*>(.*?)</h2>', html, re.S)
        assert name is not None
        assert name.group(1).strip() == "Mont Fort"
        assert html.index('data-testid="trip-route-name"') < html.index(
            'data-testid="trip-figures"'
        )

    def test_the_duration_joins_the_figures_line(self, client: Client) -> None:
        """With the stats row gone, a trip's recorded time is on the meta line."""
        # SNOW-1571: untimed, so the route card shows rather than the review.
        html = self._html(
            client,
            tour=True,
            timing=None,
            distance_m=12400.0,
            ascent_m=850.0,
            descent_m=1100.0,
            duration=datetime.timedelta(hours=4, minutes=5),
        )

        assert "12.4km · 850m ↑ · 1100m ↓ · 4h05m" in html

    def test_the_profile_is_the_maps_and_scrubs(self, client: Client) -> None:
        """The shared lane, marked to scrub, read from the map's payload."""
        html = self._html(client)

        profile = re.search(r"<div[^>]*data-trip-route-profile[^>]*>", html, re.S)
        assert profile is not None
        assert "data-trip-route-scrub" in profile.group(0)
        assert 'data-payload="trip-map-payload"' in profile.group(0)
        assert "data-route-rail-lane" in html
        assert 'id="route-profile-strings-template"' in html
        assert "data-trip-profile-range" not in html

    def test_the_profile_scripts_load_before_the_map(self, client: Client) -> None:
        """trip_map.js reads the cursor core at its top level."""
        html = self._html(client)

        order = [
            html.index(f"js/{name}.js")
            for name in (
                "route_rail_core",
                "route_profile",
                "trip_route_profile",
                "route_cursor_map_core",
                "trip_map",
            )
        ]
        assert order == sorted(order)

    def test_the_details_card_has_no_figures_row(self, client: Client) -> None:
        """The figures belong to the route card now."""
        html = self._html(client, duration=datetime.timedelta(hours=1))

        assert 'data-testid="trip-stat-distance"' not in html
        assert 'data-testid="trip-stat-duration"' not in html


# A square region (7.0–7.5 E, 46.0–46.5 N), and a track starting inside it.
_DANGER_SQUARE = {
    "type": "Polygon",
    "coordinates": [[[7.0, 46.0], [7.5, 46.0], [7.5, 46.5], [7.0, 46.5], [7.0, 46.0]]],
}
_DANGER_TRACK = [[7.2, 46.1, 1500.0], [7.3, 46.2, 2400.0]]


@pytest.mark.django_db
class TestTripPageWeather:
    """The plan card's forecast line, borrowed from the nearest curated point.

    SNOW-1217 put it on the card; since 2026-10-28 the meeting point buys no
    fetch, so the line reads the nearest curated point and names it.
    """

    @freeze_time("2026-10-24 10:00:00")
    def test_the_days_forecast_is_shown_above_the_danger(self, client: Client) -> None:
        """Icon and words, then which point they are borrowed from."""
        today = datetime.date(2026, 10, 24)
        trip = TripFactory.create(date=datetime.date(2026, 10, 25))
        point = LocationFactory.create(
            name="Verbier", latitude=46.11, longitude=7.4, elevation_m=1500.0
        )
        ResortLocationFactory.create(location=point)
        WeatherFactory.create(location=point, observed_on=today)
        following_days(point, today, [71], snow=[2.0])
        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        line = re.search(r'data-testid="trip-weather".*?</div>\s*</div>', html, re.S)
        assert line is not None
        text = " ".join(re.sub(r"<[^>]+>", " ", line.group(0)).split())
        assert "Light snow · 3° / -6° · 2 cm new snow" in text
        assert "Forecast for Verbier (1500 m), 1.1 km from the meeting point." in text

    @freeze_time("2026-10-24 10:00:00")
    def test_no_forecast_yet_means_no_line(self, client: Client) -> None:
        """No curated point has a row today: the card has no strip at all."""
        trip = TripFactory.create(date=datetime.date(2026, 10, 25))
        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        assert 'data-testid="trip-weather"' not in html


@pytest.mark.django_db
# Frozen: a share link expires the day after the trip (SNOW-1584), so a live
# clock past the fixture's date returns the expired-link page.
@freeze_time("2026-10-24 10:00:00")
class TestTripPageDanger:
    """SNOW-1216: the plan card's danger line, only on a rated day."""

    def _trip(self, rating: str | None) -> Trip:
        """A trip on Sunday 25 Oct starting in a region, rated or not."""
        region = MicroRegionFactory.create(
            name="Martigny-Verbier",
            boundary=_DANGER_SQUARE,
            centre={"lon": 7.25, "lat": 46.25},
        )
        day = datetime.date(2026, 10, 25)
        if rating:
            RegionDayRatingFactory.create(region=region, date=day, max_rating=rating)
        trip = TripFactory.create(date=day, points=_DANGER_TRACK)
        mint_trip_share(trip.created_by, trip.uuid)
        trip.refresh_from_db()
        return trip

    def test_a_rated_day_names_the_level_region_and_day(self, client: Client) -> None:
        """'Considerable (3) in Martigny-Verbier for Sunday', linked."""
        trip = self._trip(RegionDayRating.Rating.CONSIDERABLE)

        html = client.get(
            reverse("trips:share_page", args=[trip.share_token])
        ).content.decode()

        line = re.search(r'data-testid="trip-danger".*?</div>', html, re.S)
        assert line is not None
        text = " ".join(re.sub(r"<[^>]+>", " ", line.group(0)).split())
        assert "Considerable (3) in Martigny-Verbier for Sunday" in text
        assert 'data-level="considerable"' in line.group(0)
        assert "/2026-10-25/" in line.group(0)

    def test_an_unrated_day_has_no_line(self, client: Client) -> None:
        """Most days: no strip at all, never a placeholder."""
        trip = self._trip(None)

        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        assert 'data-testid="trip-danger"' not in html


@pytest.mark.django_db
@freeze_time("2026-10-24 10:00:00")
class TestTripsAcrossRegions:
    """SNOW-945: a track crossing several regions shows every rated level."""

    DAY = datetime.date(2026, 10, 25)

    def _regions(self, *ratings: str | None) -> list[str]:
        """Make one region per rating, rated on DAY when given; return ids."""
        ids = []
        for n, rating in enumerate(ratings):
            region = MicroRegionFactory.create(
                region_id=f"CH-90{n}0", name=f"Region {n + 1}"
            )
            if rating:
                RegionDayRatingFactory.create(
                    region=region, date=self.DAY, max_rating=rating
                )
            ids.append(region.region_id)
        return ids

    def _plan(self, client: Client, crossed: list[str]) -> str:
        """Render the Plan page for a route carrying ``crossed``."""
        route = RouteFactory.create(crossed_regions=crossed)
        client.force_login(route.user)
        return client.get(f"{reverse('trips:new')}?route={route.uuid}").content.decode()

    def test_trip_page_has_a_line_per_rated_region(self, client: Client) -> None:
        """Two rated regions, two lines in route order; an unrated one none."""
        crossed = self._regions("considerable", None, "moderate")
        trip = TripFactory.create(date=self.DAY, crossed_regions=crossed)
        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        assert html.count('data-testid="trip-danger"') == 2
        assert html.index("Considerable (3) in Region 1") < html.index(
            "Moderate (2) in Region 3"
        )
        assert "Region 2" not in html

    def test_two_region_tile_shows_both_levels(self, client: Client) -> None:
        """Both digits on the tile; the caption and readback name both."""
        html = self._plan(client, self._regions("considerable", "moderate"))

        tile = html[html.index('id="trip-day-1"') :]
        tile = tile[: tile.index('id="trip-day-2"')]
        assert tile.count('data-testid="trip-day-rating"') == 2
        assert "trip-day-more-levels" not in tile
        assert 'title="Considerable (3) in Region 1"' in tile
        assert (
            'data-rating="Considerable (3) in Region 1 · Moderate (2) in Region 2"'
            in html
        )

    def test_four_regions_show_three_and_a_count(self, client: Client) -> None:
        """A busy tile shows the first three levels and +1."""
        html = self._plan(
            client, self._regions("low", "moderate", "considerable", "high")
        )

        assert html.count('data-testid="trip-day-rating"') == 3
        more = re.search(r'data-testid="trip-day-more-levels"[^>]*>([^<]*)<', html)
        assert more is not None
        assert more.group(1).strip() == "+1"
        assert "High (4) in Region 4" in html

    def test_one_region_tile_is_unchanged(self, client: Client) -> None:
        """One region: one digit and the plain level as the readback."""
        html = self._plan(client, self._regions("considerable"))

        assert html.count('data-testid="trip-day-rating"') == 1
        assert 'data-rating="Considerable (3)"' in html
        assert "trip-day-more-levels" not in html


@pytest.mark.django_db
class TestMeetingPointAddressLookup:
    """The live address under the Plan page's pin (SNOW-1214)."""

    url = "/trips/what3words/"

    def test_the_url_is_where_the_picker_is_told_to_look(self) -> None:
        """The picker reads this path from the page, so it must not drift."""
        assert reverse("trips:what3words") == self.url

    @override_flag("what3words", active=True)
    @override_settings(WHAT3WORDS_MAP_BASE_URL="https://w3w.example")
    def test_it_answers_the_words_and_their_link(self, client: Client) -> None:
        """A settled pin gets its address, and nothing is stored."""
        client.force_login(UserFactory.create())

        with patch(
            "apps.trips.views.convert_to_3wa", return_value="filled.count.soap"
        ) as convert:
            response = client.get(self.url, {"lat": "46.08", "lon": "7.31"})

        assert response.status_code == 200
        assert response.json() == {
            "words": "filled.count.soap",
            "url": "https://w3w.example/filled.count.soap",
        }
        convert.assert_called_once_with(46.08, 7.31)
        assert not Location.objects.filter(what3words="filled.count.soap").exists()

    @override_flag("what3words", active=True)
    def test_a_failed_conversion_answers_nulls(self, client: Client) -> None:
        """The page says the address comes on save; it never shows numbers."""
        client.force_login(UserFactory.create())

        with patch("apps.trips.views.convert_to_3wa", return_value=None):
            response = client.get(self.url, {"lat": "46.08", "lon": "7.31"})

        assert response.status_code == 200
        assert response.json() == {"words": None, "url": None}

    @override_flag("what3words", active=True)
    def test_anonymous_is_refused(self, client: Client) -> None:
        """Only an organiser places a pin, and an organiser is signed in."""
        response = client.get(self.url, {"lat": "46.08", "lon": "7.31"})

        assert response.status_code == 403

    def test_the_flag_off_is_a_404(self, client: Client) -> None:
        """With the flag off the page asks nothing, so nothing answers."""
        client.force_login(UserFactory.create())

        with patch("apps.trips.views.convert_to_3wa") as convert:
            response = client.get(self.url, {"lat": "46.08", "lon": "7.31"})

        assert response.status_code == 404
        convert.assert_not_called()

    @override_flag("what3words", active=True)
    @pytest.mark.parametrize(
        "query",
        [
            {},
            {"lat": "46.08"},
            {"lat": "north", "lon": "7.31"},
            {"lat": "nan", "lon": "7.31"},
            {"lat": "inf", "lon": "7.31"},
            {"lat": "91", "lon": "7.31"},
            {"lat": "46.08", "lon": "-181"},
        ],
    )
    def test_a_bad_coordinate_is_a_400(
        self, client: Client, query: dict[str, str]
    ) -> None:
        """Junk never reaches the upstream."""
        client.force_login(UserFactory.create())

        with patch("apps.trips.views.convert_to_3wa") as convert:
            response = client.get(self.url, query)

        assert response.status_code == 400
        convert.assert_not_called()

    @override_flag("what3words", active=True)
    def test_it_is_rate_limited(self, client: Client) -> None:
        """A script cannot walk the endpoint as a free geocoder."""
        client.force_login(UserFactory.create())

        with (
            patch("apps.trips.views.convert_to_3wa", return_value="a.b.c"),
            patch("django_ratelimit.decorators.is_ratelimited", return_value=True),
        ):
            response = client.get(self.url, {"lat": "46.08", "lon": "7.31"})

        assert response.status_code == 429


@pytest.mark.django_db
class TestMeetingPointPicker:
    """The picker's markup: a fixed pin, two quick picks, no coordinate."""

    def _html(self, client: Client) -> str:
        """Render the Plan page for a fresh route's owner."""
        route = RouteFactory.create()
        client.force_login(route.user)
        return client.get(f"{reverse('trips:new')}?route={route.uuid}").content.decode()

    def test_the_pin_is_fixed_over_the_map(self, client: Client) -> None:
        """The pin is an element over the frame's centre, not a marker."""
        html = self._html(client)

        assert "data-meeting-pin" in html
        assert 'id="trip-meeting-start"' in html
        assert 'id="trip-meeting-end"' in html

    def test_no_coordinate_readout_and_no_reset(self, client: Client) -> None:
        """The readout and the reset link went with the draggable marker."""
        html = self._html(client)

        assert "data-meeting-readout" not in html
        assert "data-meeting-reset" not in html
        assert "Reset to the route" not in html

    def test_the_place_sentences_reach_the_browser_translated(
        self, client: Client
    ) -> None:
        """The browser words the sentence from {% trans %}, not literals."""
        html = self._html(client)

        assert 'data-string="on_route"' in html
        assert ">On the route, {distance} in<" in html
        assert 'data-string="octant-NE">north-east<' in html
        assert "meeting_place_core.js" in html


_REGION_SQUARE = {
    "type": "Polygon",
    "coordinates": [
        [[7.0, 46.0], [7.5, 46.0], [7.5, 46.5], [7.0, 46.5], [7.0, 46.0]],
    ],
}


@pytest.mark.django_db
@freeze_time("2026-10-24 10:00:00")
class TestPlanPage:
    """SNOW-1215: the Plan page — route card, When, Where, Details, footer."""

    def _page(self, client: Client, **route_kwargs: Any) -> str:
        route = RouteFactory.create(**route_kwargs)
        client.force_login(route.user)
        return client.get(f"{reverse('trips:new')}?route={route.uuid}").content.decode()

    def test_the_route_card_comes_first_with_its_figures(self, client: Client) -> None:
        """Name, meta line, the shared profile and Change, before the form."""
        html = self._page(client, name="Mont Fort", ascent_m=305.0, descent_m=1873.0)

        assert html.index('data-testid="trip-new-route"') < html.index('id="trip-form"')
        meta = re.search(
            r'data-testid="trip-new-route-meta">(.*?)</p>', html, re.DOTALL
        )
        assert meta is not None
        assert " ".join(meta.group(1).split()) == "2.5km · 305m ↑ · 1873m ↓ · 2h00m"
        assert "data-trip-route-profile" in html
        assert "data-route-rail-lane" in html
        assert f"{reverse('public:map')}?panel=routes" in html
        assert "Using your route" not in html

    def test_three_numbered_sections_in_order(self, client: Client) -> None:
        """When, Where you meet, Details — then the footer."""
        html = self._page(client)

        order = [
            html.index(f'data-testid="{testid}"')
            for testid in (
                "trip-form-when",
                "trip-form-where",
                "trip-form-details",
                "trip-form-footer",
            )
        ]
        assert order == sorted(order)
        assert "data-trip-readback-when" in html

    def test_five_day_tiles_and_other_with_tomorrow_checked(
        self, client: Client
    ) -> None:
        """Each tile is a date radio; tomorrow is the default."""
        html = self._page(client)

        assert html.count('data-testid="trip-day"') == 5
        assert 'data-testid="trip-day-other"' in html
        assert re.search(r'name="date"\s+value="2026-10-25"\s+id="trip-day-1"', html)
        checked = re.findall(r'<input[^>]*name="date"[^>]*checked', html, re.DOTALL)
        assert len(checked) == 1
        assert 'value="2026-10-25"' in checked[0]
        # The native date field is the Other tile's picker, unnamed.
        assert 'type="date"' in html
        assert 'name="date" type="date"' not in html

    def test_a_rated_day_shows_its_level_and_an_unrated_one_nothing(
        self, client: Client
    ) -> None:
        """Only the days a bulletin rated carry a level; the caption names it."""
        region = MicroRegionFactory.create(
            name="Martigny-Verbier", boundary=_REGION_SQUARE
        )
        RegionDayRatingFactory.create(
            region=region,
            date=datetime.date(2026, 10, 25),
            max_rating="considerable",
        )

        html = self._page(client)

        assert html.count('data-testid="trip-day-rating"') == 1
        assert 'data-level="considerable"' in html
        assert 'data-rating="Considerable (3)"' in html
        assert "Martigny-Verbier" in html

    def test_tiles_carry_the_nearest_forecast_and_name_its_point(
        self, client: Client
    ) -> None:
        """SNOW-1217: icon and high per tile, the point named under them."""
        route = RouteFactory.create()
        lon, lat = route.points[0][0], route.points[0][1]
        location = LocationFactory.create(
            name="Verbier", latitude=lat + 0.03, longitude=lon, elevation_m=1520.0
        )
        ResortLocationFactory.create(location=location)
        today = datetime.date(2026, 10, 24)
        WeatherFactory.create(location=location, observed_on=today)
        following_days(location, today, [73], snow=[6.0])
        client.force_login(route.user)

        html = client.get(f"{reverse('trips:new')}?route={route.uuid}").content.decode()

        # Five weather slots; today and tomorrow have a forecast.
        assert html.count('data-testid="trip-day-weather"') == 5
        assert html.count("<img") >= 2
        source = re.search(
            r'data-testid="trip-weather-source">(.*?)</p>', html, re.DOTALL
        )
        assert source is not None
        assert " ".join(source.group(1).split()) == (
            "Forecast for Verbier (1520 m), 3.3 km from the route's start."
        )
        caption = re.search(r'data-day-caption="2026-10-25"[^>]*>(.*?)</p>', html, re.S)
        assert caption is not None
        assert "Snow · 3° / -6° · 6 cm new snow" in " ".join(caption.group(1).split())

    def test_no_forecast_point_means_no_weather_slot(self, client: Client) -> None:
        """Rather than five empty slots."""
        html = self._page(client)

        assert 'data-testid="trip-day-weather"' not in html
        assert 'data-testid="trip-weather-source"' not in html

    def test_the_trip_name_is_a_placeholder_not_a_value(self, client: Client) -> None:
        """A trip left unnamed takes its route's name; the field says so."""
        html = self._page(client, name="Mont Fort")

        field = re.search(r'<input[^>]*name="name"[^>]*>', html, re.DOTALL)
        assert field is not None
        assert 'placeholder="Mont Fort"' in field.group(0)
        assert "value=" not in field.group(0)
        assert "e.g. Bring skins and a transceiver." in html

    def test_an_invalid_submission_keeps_the_week_and_the_placeholder(
        self, client: Client
    ) -> None:
        """The swapped-in form is the same form, tiles and all."""
        route = RouteFactory.create(name="Mont Fort")
        client.force_login(route.user)

        response = client.post(
            reverse("trips:create"),
            {
                "route": str(route.uuid),
                "date": "2026-11-12",
                "start_time": "",
                "latitude": "46.1",
                "longitude": "7.4",
            },
            HTTP_HX_REQUEST="true",
        )
        html = response.content.decode()

        assert response.status_code == 400
        assert html.count('data-testid="trip-day"') == 5
        assert re.search(r'value="2026-11-12"[^>]*data-day-other\s+checked', html)
        assert "12 Nov" in html
        assert 'placeholder="Mont Fort"' in html


def _page_html(client: Client, trip: Trip, viewer: Any = None) -> str:
    """Render a trip's own page for ``viewer``, its organiser by default.

    Args:
        client: The test client.
        trip: The trip.
        viewer: Who reads it; the organiser when None.

    Returns:
        The rendered page.

    """
    client.force_login(viewer or trip.created_by)
    response = client.get(reverse("trips:detail", args=[trip.uuid]))
    assert response.status_code == 200
    return response.content.decode()


def _page_menu_items(html: str) -> list[str]:
    """Return the words of the trip page's "…" menu items, in order."""
    menu = re.search(
        r'<ul\s+id="trip-page-actions-menu"\s+role="menu".*?</ul>', html, re.S
    )
    assert menu, "the page rendered no action menu"
    return [
        " ".join(re.sub(r"<[^>]+>", " ", item).split())
        for _tag, item in re.findall(
            r'<(a|button|label)\b[^>]*role="menuitem"[^>]*>(.*?)</\1>',
            menu.group(0),
            re.S,
        )
    ]


def _menu_on(settings: Settings) -> None:
    """Serve the GPX Explorer on its own host, as production does."""
    settings.EXPLORER_HOST = "gpx.example.test"
    settings.EXPLORER_AT_PATH = False
    settings.ALLOWED_HOSTS = ["gpx.example.test", "testserver"]


@pytest.mark.django_db
class TestTripPageActions:
    """SNOW-1584: every action in the title row's "…" or on its card."""

    @pytest.mark.parametrize("days", [-30, 0, 30])
    def test_the_organisers_menu_on_any_day(self, client: Client, days: int) -> None:
        """A plan's menu, in the signed-off order; nothing gated on the day."""
        plan = TripFactory.create(
            date=timezone.localdate() + datetime.timedelta(days=days)
        )
        html = _page_html(client, plan)

        assert _page_menu_items(html) == [
            "Plan again",
            "Share line",
            "Share trip",
            "Upload GPX",
            "Rename",
            "Delete",
        ]

    def test_a_recorded_trips_menu_holds_every_item_in_order(
        self, client: Client, settings: Settings
    ) -> None:
        """No Share line (SNOW-1743); no Save to my routes (SNOW-1738). Delete last."""
        _menu_on(settings)
        html = _page_html(client, TripFactory.create(tour=True))

        assert _page_menu_items(html) == [
            "Plan again",
            "Share trip",
            "Upload GPX",
            # SNOW-1741: a recording's one edit, opening its panel on the map.
            "Edit recording",
            "Rename",
            "Delete",
        ]

    def test_an_untimed_upload_offers_edit_recording_on_the_map(
        self, client: Client
    ) -> None:
        """SNOW-1741: a plan holding a file links to its recording's panel."""
        plan = TripFactory.create(gpx_element="TRK")
        html = _page_html(client, plan)

        assert _page_menu_items(html) == [
            "Plan again",
            "Share line",
            "Share trip",
            "Upload GPX",
            "Edit recording",
            "Rename",
            "Delete",
        ]
        map_url = reverse("public:map")
        assert f"{map_url}?trip={plan.uuid}&amp;tool=edit" in html
        assert "tool=runs" not in html
        assert 'data-testid="trip-edit-recording"' in html

    def test_a_trip_with_no_file_keeps_edit_route(
        self, client: Client, settings: Settings
    ) -> None:
        """SNOW-1741: a line that came from no file still offers Edit route."""
        _menu_on(settings)
        trip = TripFactory.create(tour=True, gpx_element="")
        html = _page_html(client, trip)

        items = _page_menu_items(html)
        assert "Edit route" in items
        assert "Edit recording" not in items
        assert 'data-testid="trip-edit-route"' in html

    def test_a_tour_with_a_same_day_plan_offers_add_to(
        self, client: Client, settings: Settings
    ) -> None:
        """SNOW-1652: "Add to <plan>" follows Upload GPX on the page's menu."""
        _menu_on(settings)
        tour = TripFactory.create(tour=True)
        TripFactory.create(created_by=tour.created_by, date=tour.date, name="Mont Fort")
        html = _page_html(client, tour)

        assert _page_menu_items(html) == [
            "Plan again",
            "Share trip",
            "Upload GPX",
            "Add to Mont Fort",
            "Edit recording",
            "Rename",
            "Delete",
        ]

    def test_no_button_row(self, client: Client) -> None:
        """The title row holds the name and the "…"; no row under it."""
        html = _page_html(client, TripFactory.create())

        row = html[html.index('data-testid="trip-title-row"') :]
        row = row[: row.index('id="trip-page-actions-menu"')]
        assert 'data-testid="trip-heading"' in row
        assert 'id="trip-page-actions"' in row
        for gone in (
            'data-testid="trip-share-action"',
            'id="trip-share-choices"',
            "Add trip notes",
            "Edit trip notes",
        ):
            assert gone not in html, gone
        # Upload GPX is a menu item, not a button in a row.
        menu = html[html.index('id="trip-page-actions-menu"') :]
        assert 'data-testid="trip-upload-action"' in menu

    def test_the_actions_reach_their_endpoints(self, client: Client) -> None:
        """Every action reuses an endpoint that already exists."""
        plan = TripFactory.create()
        html = _page_html(client, plan)
        uuid = plan.uuid

        assert f'hx-get="{reverse("trips:notes", args=[uuid])}?page=1"' in html
        assert f'href="{reverse("public:map")}?trip={uuid}&amp;observe=1"' in html
        assert f'hx-post="{reverse("trips:upload", args=[uuid])}?page=1"' in html
        assert f'data-trip-share="{uuid}"' in html
        assert f'href="{reverse("trips:new")}?trip={uuid}"' in html
        # No ?panel=1: the page's Delete answers HX-Redirect to the list.
        assert f'hx-post="{reverse("trips:delete", args=[uuid])}"' in html
        assert "hx-confirm=" in html

    def test_no_your_trip_no_time_line(self, client: Client) -> None:
        """Under the title: no attribution for the organiser, no timings."""
        html = _page_html(client, TripFactory.create(tour=True))

        assert 'data-testid="trip-attribution"' not in html
        assert "Your trip<" not in html
        assert 'data-testid="trip-time-line"' not in html

    def test_the_status_line_is_hidden_until_it_says_something(
        self, client: Client
    ) -> None:
        """An empty line leaves no gap under the title (SNOW-1570)."""
        html = _page_html(client, TripFactory.create())

        line = re.search(r'<p\s+id="trip-page-status"[^>]*>', html)
        assert line
        # The bare attribute, not a class: whoever writes into it unhides it.
        assert re.search(r"\shidden[\s>]", line.group(0))
        assert html.index('data-testid="trip-title-row"') < line.start()

    def test_no_edit_or_delete_boxes(self, client: Client) -> None:
        """The two disclosures at the foot of the page are gone."""
        html = _page_html(client, TripFactory.create())

        assert "Edit this trip" not in html
        assert "Delete this trip" not in html
        assert 'data-testid="trip-organiser-controls"' not in html

    def test_one_details_card_has_edit_in_place(self, client: Client) -> None:
        """The edit form opens in place, in the details card's <details>."""
        html = _page_html(client, TripFactory.create())

        assert html.count('data-testid="trip-edit"') == 1
        assert html.count("data-trip-edit") == 1
        edit = html[html.index('data-testid="trip-edit"') :]
        assert edit.index("Edit") < edit.index('id="trip-form"')
        assert html.index('data-testid="trip-edit"') < html.index(
            'data-testid="trip-summary"'
        )
        assert "peer-open:hidden" in html

    @pytest.mark.parametrize(
        ("notes", "label"), [("", "Add notes"), ("Good corn", "Edit")]
    )
    def test_trip_notes_offers_add_or_edit(
        self, client: Client, notes: str, label: str
    ) -> None:
        """+ Add notes until there are some, then the card's Edit link."""
        html = _page_html(client, TripFactory.create(notes=notes))

        card = html[html.index('data-testid="trip-page-notes-cards"') :]
        action = re.search(
            r'data-testid="trip-notes-action"[^>]*>(.*?)</button>', card, re.S
        )
        assert action
        words = " ".join(re.sub(r"<[^>]+>", " ", action.group(1)).split())
        assert words == label
        assert ("<svg" in action.group(1)) == (not notes)

    def test_observations_always_show_with_add_observation(
        self, client: Client
    ) -> None:
        """The Observations card, empty, ends with + Add observation."""
        html = _page_html(client, TripFactory.create())

        cards = html[html.index('data-testid="trip-page-notes-cards"') :]
        assert "Observations" in cards
        observe = re.search(
            r'<a[^>]*data-testid="trip-observe-action"[^>]*>(.*?)</a>', cards, re.S
        )
        assert observe
        assert "<svg" in observe.group(1)
        assert "Add observation" in observe.group(1)

    def test_a_participant_sees_no_organisers_action(self, client: Client) -> None:
        """Whose trip it is, + Add observation, Plan again, Share line, Remove."""
        plan = TripFactory.create()
        joiner = UserFactory.create()
        join_trip(joiner, plan)

        html = _page_html(client, plan, joiner)

        assert 'data-testid="trip-observe-action"' in html
        assert _page_menu_items(html) == ["Plan again", "Share line"]
        attribution = re.search(
            r'data-testid="trip-attribution"[^>]*>(.*?)</p>', html, re.S
        )
        assert attribution
        assert attribution.group(1).strip().endswith("'s trip")
        for absent in (
            'data-testid="trip-notes-action"',
            'data-testid="trip-upload-action"',
            'data-testid="trip-share-trip"',
            'data-testid="trip-edit"',
            'data-testid="trip-delete-form"',
            "data-trip-page-rename",
        ):
            assert absent not in html, absent
        assert 'data-testid="trip-remove-form"' in html


def _band_tag(html: str, testid: str) -> str:
    """Return the opening tag of one part of the Shared trip band."""
    match = re.search(rf'<div[^>]*data-testid="{testid}"[^>]*>', html)
    assert match is not None, testid
    return match.group(0)


def _is_hidden(tag: str) -> bool:
    """Whether an opening tag carries the ``hidden`` attribute."""
    return re.search(r"\shidden(\s|>|=)", tag) is not None


def _line_sent_before(trip: Trip) -> None:
    """Give a recorded trip's line a live link, as one sent before SNOW-1743.

    A recording is no longer shared (``RecordingNotShared``), so a live
    link on one is a token minted before: seeded directly.
    """
    Trip.objects.filter(pk=trip.pk).update(
        line_token=f"sent-before-{trip.pk:010d}", line_off_at=None
    )


@pytest.mark.django_db
class TestTripShareBand:
    """SNOW-1596: the organiser's Shared trip band, a row per live link."""

    def test_hidden_with_no_live_link(self, client: Client, settings: Settings) -> None:
        """Both rows render, hidden, and so does the band."""
        _menu_on(settings)
        html = _page_html(client, TripFactory.create(tour=True))

        assert _is_hidden(_band_tag(html, "trip-share-band"))
        assert _is_hidden(_band_tag(html, "trip-share-band-trip"))
        assert _is_hidden(_band_tag(html, "trip-share-band-line"))

    def test_the_trip_row_shows_while_its_link_is_live(
        self, client: Client, settings: Settings
    ) -> None:
        """Shared trip, with its Stop sharing; the line row stays hidden."""
        _menu_on(settings)
        trip = TripFactory.create(tour=True)
        mint_trip_share(trip.created_by, trip.uuid)

        html = _page_html(client, trip)

        assert not _is_hidden(_band_tag(html, "trip-share-band"))
        assert not _is_hidden(_band_tag(html, "trip-share-band-trip"))
        assert _is_hidden(_band_tag(html, "trip-share-band-line"))
        assert f'data-trip-share-revoke="{trip.uuid}"' in html
        assert "Shared trip" in html

    def test_the_line_row_shows_while_its_link_is_live(
        self, client: Client, settings: Settings
    ) -> None:
        """Shared line, with its own Stop sharing; the trip row hidden."""
        _menu_on(settings)
        trip = TripFactory.create(tour=True)
        _line_sent_before(trip)

        html = _page_html(client, trip)

        assert not _is_hidden(_band_tag(html, "trip-share-band"))
        assert _is_hidden(_band_tag(html, "trip-share-band-trip"))
        assert not _is_hidden(_band_tag(html, "trip-share-band-line"))
        assert f'data-trip-line-share-revoke="{trip.uuid}"' in html
        assert "Shared line" in html

    def test_a_stopped_line_hides_its_row(
        self, client: Client, settings: Settings
    ) -> None:
        """Stop sharing keeps the token but the row goes."""
        _menu_on(settings)
        trip = TripFactory.create(tour=True)
        _line_sent_before(trip)
        stop_trip_line(trip.created_by, trip.uuid)

        html = _page_html(client, trip)

        assert _is_hidden(_band_tag(html, "trip-share-band"))
        assert _is_hidden(_band_tag(html, "trip-share-band-line"))

    def test_both_rows_show_while_both_links_are_live(
        self, client: Client, settings: Settings
    ) -> None:
        """Two rows, two Stop sharings."""
        _menu_on(settings)
        trip = TripFactory.create(tour=True)
        mint_trip_share(trip.created_by, trip.uuid)
        _line_sent_before(trip)

        html = _page_html(client, trip)

        assert not _is_hidden(_band_tag(html, "trip-share-band"))
        assert not _is_hidden(_band_tag(html, "trip-share-band-trip"))
        assert not _is_hidden(_band_tag(html, "trip-share-band-line"))
        assert f'data-trip-share-revoke="{trip.uuid}"' in html
        assert f'data-trip-line-share-revoke="{trip.uuid}"' in html

    def test_the_band_sits_above_the_page_shell(
        self, client: Client, settings: Settings
    ) -> None:
        """Full width under the site bar, before <main>."""
        _menu_on(settings)
        trip = TripFactory.create(tour=True)
        mint_trip_share(trip.created_by, trip.uuid)

        html = _page_html(client, trip)

        assert html.index('data-testid="trip-share-band"') < html.index("<main")

    def test_a_participant_sees_the_line_row_alone(
        self, client: Client, settings: Settings
    ) -> None:
        """SNOW-1733: anyone on the trip can stop the line; the trip's link
        stays the organiser's.
        """
        _menu_on(settings)
        trip = TripFactory.create(tour=True)
        mint_trip_share(trip.created_by, trip.uuid)
        _line_sent_before(trip)
        reader = UserFactory.create()
        join_trip(reader, trip)

        html = _page_html(client, trip, viewer=reader)

        assert not _is_hidden(_band_tag(html, "trip-share-band-line"))
        assert _is_hidden(_band_tag(html, "trip-share-band-trip"))
        assert f'data-trip-line-share-revoke="{trip.uuid}"' in html
        assert "Shared line" in html


@pytest.mark.django_db
class TestTripPageShareChoices:
    """SNOW-1733: the trip page's "…" menu, by who is reading it."""

    def _menu(self, html: str) -> str:
        """Return the page from the "…" menu on."""
        return html[html.index('id="trip-page-actions-menu"') :]

    def test_the_organiser_has_share_line_above_share_trip(
        self, client: Client
    ) -> None:
        """Both, Share line first."""
        trip = TripFactory.create()

        menu = self._menu(_page_html(client, trip))

        assert f'data-trip-line-share="{trip.uuid}"' in menu
        assert f'data-trip-share="{trip.uuid}"' in menu
        assert menu.index("data-trip-line-share=") < menu.index("data-trip-share=")
        assert 'data-trip-line-share-url="/l/trip/__UUID__/share/"' in _page_html(
            client, trip
        )

    def test_a_plan_offers_share_line_too(self, client: Client) -> None:
        """Every line has a link, planned ones included."""
        trip = TripFactory.create()

        menu = self._menu(_page_html(client, trip))

        assert f'data-trip-line-share="{trip.uuid}"' in menu
        assert 'data-testid="trip-share-trip"' in menu

    def test_a_participant_has_share_line_alone(self, client: Client) -> None:
        """Anyone on the trip can share its line, not the trip."""
        trip = TripFactory.create()
        reader = UserFactory.create()
        join_trip(reader, trip)

        html = _page_html(client, trip, viewer=reader)

        assert f'data-trip-line-share="{trip.uuid}"' in html
        assert "data-trip-share=" not in html
        assert "Share trip" not in html

    def test_a_recorded_day_offers_no_share_line(self, client: Client) -> None:
        """SNOW-1743: the organiser keeps Share trip; a participant has none."""
        trip = TripFactory.create(tour=True)
        reader = UserFactory.create()
        join_trip(reader, trip)

        organiser = self._menu(_page_html(client, trip))
        participant = _page_html(client, trip, viewer=reader)

        assert "data-trip-line-share=" not in organiser
        assert f'data-trip-share="{trip.uuid}"' in organiser
        assert f'data-trip-line-share="{trip.uuid}"' not in participant
        assert "data-trip-share=" not in participant

    def test_the_share_page_offers_neither(self, client: Client) -> None:
        """Someone holding the trip's link is not on it: no Share at all."""
        trip = TripFactory.create(tour=True)
        share = mint_trip_share(trip.created_by, trip.uuid)
        client.logout()

        html = client.get(
            reverse("trips:share_page", args=[share.share_token])
        ).content.decode()

        assert "data-trip-line-share" not in html
        assert "data-trip-share=" not in html


#: Up 600 m over 2.2 km and back down: 8.2 units each way (SNOW-1651).
_UP = [[7.0, 46.0 + index * 0.002, 1500.0 + index * 60] for index in range(11)]
_THERE_AND_BACK = [*_UP, *reversed(_UP[:-1])]


def _paced(up: str, down: str = "10") -> Any:
    """Return a user whose Account has set its own pace."""
    return AccountFactory.create(
        pace_up_munter=Decimal(up), pace_down_munter=Decimal(down)
    ).user


@pytest.mark.django_db
class TestTripPageEstimateAtYourPace:
    """SNOW-1651: a plan with no recording is timed at the reader's pace."""

    def _plan(self, organiser: Any, **fields: Any) -> Trip:
        """Return an untimed there-and-back plan the user organises."""
        return TripFactory.create(
            created_by=organiser,
            points=_THERE_AND_BACK,
            point_count=len(_THERE_AND_BACK),
            **{"planned_duration": None, **fields},
        )

    def _estimate(self, html: str) -> str:
        """Return the figures line's estimate, or ""."""
        found = re.search(r'data-testid="trip-estimate"[^>]*>(.*?)</span>', html, re.S)
        return " ".join(found.group(1).split()) if found else ""

    def test_the_plan_is_timed_at_your_pace(self, client: Client) -> None:
        """M4 up, M10 down: 2.056 h + 0.822 h, to the ten minutes."""
        plan = self._plan(_paced("4"))
        assert self._estimate(_page_html(client, plan)) == "· ~2h50m at your pace"

    def test_each_participant_sees_their_own(self, client: Client) -> None:
        """A slower friend on the same plan sees a longer time."""
        plan = self._plan(_paced("4"))
        friend = _paced("2")
        TripParticipantFactory.create(trip=plan, user=friend)
        # 8.224 / 2 + 8.224 / 10 = 4.934 h, so 5h00m.
        assert self._estimate(_page_html(client, plan, friend)) == (
            "· ~5h00m at your pace"
        )

    def test_the_recordings_time_wins(self, client: Client) -> None:
        """A plan planned from a recording keeps that time."""
        plan = self._plan(
            _paced("4"), planned_duration=datetime.timedelta(hours=4, minutes=30)
        )
        assert self._estimate(_page_html(client, plan)) == "· ~4h30m"

    def test_no_time_on_the_default_pace(self, client: Client) -> None:
        """No pace of your own: no time at all."""
        plan = self._plan(AccountFactory.create().user)
        assert 'data-testid="trip-estimate"' not in _page_html(client, plan)

    def test_a_happened_trip_with_no_recording_shows_it_as_planned(
        self, client: Client
    ) -> None:
        """The recap's Planned cell reads the same value as the figures line."""
        trip = self._plan(_paced("4"), notes="Lovely day.")
        Trip.objects.filter(pk=trip.pk).update(has_happened=True)
        html = _page_html(client, trip)
        planned = re.search(
            r'data-testid="trip-recap-planned"[^>]*>(.*?)</dd>', html, re.S
        )
        assert planned
        assert planned.group(1).strip() == "~2h50m at your pace"

    def test_a_recorded_trip_is_not_estimated(self, client: Client) -> None:
        """A trip with a recording has its own time."""
        trip = verbier_trip(created_by=_paced("4"))
        assert "at your pace" not in _page_html(client, trip)

    def test_the_share_page_times_it_at_the_readers_pace(self, client: Client) -> None:
        """A signed-in reader of a shared plan sees their own time; signed out, none."""
        plan = self._plan(_paced("4"))
        token = mint_trip_share(plan.created_by, plan.uuid).share_token
        url = reverse("trips:share_page", args=[token])
        assert "at your pace" not in client.get(url).content.decode()
        client.force_login(_paced("2"))
        assert "~5h00m at your pace" in client.get(url).content.decode()


@pytest.mark.django_db
class TestTripPageEstimate:
    """SNOW-1570: a plan's line has no times; its estimate is plain text."""

    def _figures(self, html: str) -> str:
        """Return the figures line's words."""
        figures = re.search(r'data-testid="trip-figures"[^>]*>(.*?)</p>', html, re.S)
        assert figures
        return " ".join(re.sub(r"<[^>]+>", " ", figures.group(1)).split())

    def test_the_estimate_with_moving_time(self, client: Client) -> None:
        plan = TripFactory.create(
            distance_m=3400.0,
            ascent_m=840.0,
            descent_m=103.0,
            duration=datetime.timedelta(hours=9),
            planned_duration=datetime.timedelta(hours=4, minutes=30),
            planned_moving=datetime.timedelta(hours=3),
        )

        figures = self._figures(_page_html(client, plan))

        assert figures == "3.4km · 840m ↑ · 103m ↓ · ~4h30m, 3h00m moving"

    def test_the_estimate_without_moving_time(self, client: Client) -> None:
        plan = TripFactory.create(
            planned_duration=datetime.timedelta(hours=4, minutes=30),
            planned_moving=None,
        )

        assert self._figures(_page_html(client, plan)).endswith("· ~4h30m")

    def test_no_estimate_no_times(self, client: Client) -> None:
        """A plan's line never shows its duration as a time."""
        plan = TripFactory.create(
            duration=datetime.timedelta(hours=4, minutes=5), planned_duration=None
        )

        html = _page_html(client, plan)

        assert "4h05m" not in self._figures(html)
        assert 'data-testid="trip-estimate"' not in html

    def test_a_trips_line_keeps_its_recorded_time(self, client: Client) -> None:
        # SNOW-1571: untimed, so the route card shows rather than the review.
        trip = TripFactory.create(
            tour=True, timing=None, duration=datetime.timedelta(hours=2)
        )

        figures = self._figures(_page_html(client, trip))

        assert figures.endswith("· 2h00m")
        assert "~" not in figures


@pytest.mark.django_db
class TestTripPageLayout:
    """SNOW-1570: a plan and a trip read differently on the same page."""

    def test_a_plan_reads_meeting_card_notes_observations_then_route(
        self, client: Client
    ) -> None:
        """SNOW-1584: one order, the meeting note inside the meeting card."""
        plan = TripFactory.create(description="Bring skins.")

        html = _page_html(client, plan)

        order = [
            html.index(marker)
            for marker in (
                'data-testid="trip-title-row"',
                'data-testid="trip-summary"',
                'data-testid="trip-description"',
                'data-testid="trip-page-notes-cards"',
                "data-trip-map",
            )
        ]
        assert order == sorted(order)
        summary = html[html.index('data-testid="trip-summary"') :]
        summary = summary[: summary.index("</dl>")]
        assert "Meeting place" in summary
        assert "Meeting note" in summary
        assert "Bring skins." in summary
        assert "Meeting point" not in summary
        assert "Your notes" not in html
        assert 'data-testid="trip-recap"' not in html

    def test_no_meeting_note_cell_without_a_description(self, client: Client) -> None:
        html = _page_html(client, TripFactory.create(description=""))

        assert "Meeting note" not in html
        assert 'data-testid="trip-description"' not in html

    def test_a_trip_reads_in_the_same_order(self, client: Client) -> None:
        # SNOW-1571: untimed, so the route card's figures line shows.
        trip = TripFactory.create(
            tour=True,
            timing=None,
            notes="Great snow off the Col de la Chaux.",
            description="Meet at Médran.",
            planned_duration=datetime.timedelta(hours=5),
            planned_moving=datetime.timedelta(hours=3, minutes=20),
        )
        FieldObservationFactory.create(trip=trip)

        html = _page_html(client, trip)

        order = [
            html.index(marker)
            for marker in (
                'data-testid="trip-title-row"',
                'data-testid="trip-recap"',
                'data-testid="trip-description"',
                'data-testid="trip-notes"',
                'data-testid="trip-page-observations"',
                'data-testid="trip-figures"',
            )
        ]
        assert order == sorted(order)
        assert "Observations · 1" in html
        assert "Great snow off the Col de la Chaux." in html
        assert 'data-testid="trip-summary"' not in html
        assert "Met at" not in html
        planned = re.search(
            r'data-testid="trip-recap-planned"[^>]*>(.*?)</dd>', html, re.S
        )
        assert planned
        assert planned.group(1).strip() == "~5h00m, 3h20m moving"
        met = re.search(r'data-testid="trip-recap-met"[^>]*>(.*?)</dd>', html, re.S)
        assert met
        assert "10:00" in met.group(1)
        recap = html[html.index('data-testid="trip-recap"') :]
        assert "Meeting place" in recap[: recap.index("</dl>")]

    def test_a_recorded_trip_has_no_day_header(self, client: Client) -> None:
        """The review starts straight after Observations (SNOW-1584)."""
        html = _page_html(client, verbier_trip())

        assert 'data-testid="explorer-day"' not in html
        assert html.index('data-testid="trip-page-notes-cards"') < html.index(
            'data-testid="explorer-review"'
        )

    def test_a_recorded_trip_reads_munter_on_its_legs(
        self, client: Client, settings: Any
    ) -> None:
        """SNOW-1649: each leg card's rate is a hint linking to Help."""
        settings.SITE_BASE_URL = "https://snowdesk.info"
        html = _page_html(client, verbier_trip())

        hints = re.findall(r'popovertarget="(munter-leg-\d+)"', html)
        assert hints
        assert len(hints) == len(set(hints))
        for hint in hints:
            assert html.count(f'id="{hint}"') == 1
        assert 'href="https://snowdesk.info/help/#help-topic-munter"' in html

    def test_a_recorded_trip_reviews_full_width(self, client: Client) -> None:
        """The review runs wider than the cards on a desktop (Hugo, 29 Nov)."""
        html = _page_html(client, verbier_trip())

        main = re.search(r'<main\s+class="([^"]*)"', html)
        assert main
        assert "md:max-w-5xl" in main.group(1).split()
        wide = html.index('data-testid="trip-review-wide"')
        assert wide < html.index('data-testid="explorer-review"')
        # The cards above stay in the 640px column, outside the wide block.
        assert html.rindex("max-w-narrow", 0, wide) < wide

    def test_a_plan_keeps_the_column(self, client: Client) -> None:
        html = _page_html(client, TripFactory.create())

        main = re.search(r'<main\s+class="([^"]*)"', html)
        assert main
        assert "md:max-w-5xl" not in main.group(1)
        assert 'data-testid="trip-review-wide"' not in html

    def test_less_room_above_the_title(self, client: Client) -> None:
        html = _page_html(client, TripFactory.create())

        main = re.search(r'<main\s+class="([^"]*)"', html)
        assert main
        assert "pt-3" in main.group(1).split()
        back = re.search(r'<a[^>]*data-testid="trip-back-link"[^>]*>', html, re.S)
        assert back
        assert "mb-2.5" in back.group(0)

    def test_planned_is_hidden_when_empty(self, client: Client) -> None:
        html = _page_html(client, TripFactory.create(tour=True))

        assert 'data-testid="trip-recap"' in html
        assert "Planned" not in html
        assert 'data-testid="trip-recap-planned"' not in html

    def test_the_recap_says_the_conditions(self, client: Client) -> None:
        region = MicroRegionFactory.create(
            name="Martigny-Verbier",
            boundary=_DANGER_SQUARE,
            centre={"lon": 7.25, "lat": 46.25},
        )
        trip = TripFactory.create(
            tour=True, date=datetime.date(2026, 10, 25), points=_DANGER_TRACK
        )
        RegionDayRatingFactory.create(
            region=region,
            date=trip.date,
            max_rating=RegionDayRating.Rating.CONSIDERABLE,
        )

        html = _page_html(client, trip)

        conditions = re.search(
            r'data-testid="trip-recap-conditions"[^>]*>(.*?)</dd>', html, re.S
        )
        assert conditions
        assert "Considerable (3)" in " ".join(conditions.group(1).split())
