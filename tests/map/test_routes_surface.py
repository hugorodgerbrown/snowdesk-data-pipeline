"""
tests/map/test_routes_surface.py — the map's routes surface (SNOW-686).

The routes panel sat behind the ``routes`` waffle flag until SNOW-724
retired it. Two things stayed worth asserting after the gate went:

  1. The roundel in ``public/partials/_map_embed.html`` and the surface
     include in ``public/home.html`` arrive together — a half-removed gate
     would leave either a roundel that opens nothing or a sheet nothing
     opens. A guest's list is on their device (SNOW-1761), so the page
     ships its row template and the store's addresses instead of a list.

  2. ``routes.js`` stays OUTSIDE the map bundle's contiguous run.
     ``tests/map/test_map_script_order.py`` exercises the homepage as an
     anonymous visitor; this module renders it signed in, which is the state
     where the panel is at its fullest.

  3. SNOW-1542: a session holding a route carried over from the GPX
     Explorer is eligible on its own, signed out included, and ``#map``
     carries the pending upload's Save and sign-in URLs. ``?route_upload=1``
     with nothing in the session makes no one eligible.

Everything the panel does once open is asserted elsewhere: the endpoint in
tests/routes/test_views.py, the client behaviour in
tests/js/test_routes_panel*.js, the exclusivity registration in
tests/js/test_map_overlay_exclusivity_surfaces.js. This module is only about
what the page ships.

Scoped to the Django test client — rendering a template needs no browser.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from django.test import Client
from django.urls import reverse
from waffle.testutils import override_flag

from apps.routes.services.gpx import parse_gpx
from apps.routes.services.pending_uploads import stash_pending_upload
from tests.factories import TripFactory, UserFactory
from tests.map.test_map_script_order import _map_bundle

# `<script defer src="/static/js/map.js">` — captures the bare filename.
# Deliberately the same shape as test_map_script_order.py's own regex; the
# two modules assert different things about the same sequence.
_SCRIPT_SRC_RE = re.compile(r'<script[^>]+src="[^"]*?/static/js/([^"]+)"')

# Bundle membership comes from ``_map_bundle`` — the same parse of
# tests/js/_load_map_bundle.js that test_map_script_order.py uses — rather
# than a ``map*.js`` prefix test. NINE map-named modules legitimately sit
# outside the bundle (map_sheet, map_help, map_overlay_bounds, … — that
# module's own docstring lists them), so a prefix heuristic spans from
# map_sheet.js in the content block to the last bundle member in extra_js
# and swallows every surface script in between, including this one. That is
# a false positive this test hit on its first run.


_GPX = Path(__file__).resolve().parents[1] / "routes" / "fixtures" / "single_track.gpx"


def _home(client: Client) -> str:
    """Render the homepage and return its decoded body."""
    response = client.get(reverse("public:map"))
    assert response.status_code == 200
    return response.content.decode()


@pytest.mark.django_db
class TestRoutesSurfaceRenders:
    """The roundel and the sheet ship together, for every visitor."""

    def test_everything_renders_for_an_anonymous_visitor(self, client: Client) -> None:
        """SNOW-724: the roundel, the sheet and the script are all present.

        The inverse of the assertion this test replaced, which pinned the
        flag-off state. An anonymous visitor now gets the whole surface;
        what they do NOT get is eligibility, covered below.
        """
        body = _home(client)

        assert 'id="route-add-btn"' in body
        assert 'id="route-sheet"' in body
        assert "js/routes.js" in body

    def test_the_roundel_carries_its_attributes(self, client: Client) -> None:
        """The roundel carries every attribute routes.js reads off it.

        These five are the module's whole input — it reads nothing else from
        the page — so a renamed or dropped attribute silently disables the
        panel rather than failing loudly.
        """
        client.force_login(UserFactory.create())

        body = _home(client)

        assert 'id="route-add-btn"' in body
        assert 'data-routes-eligible="true"' in body
        assert 'data-route-create-url="/routes/partials/create/"' in body
        assert 'data-route-list-url="/routes/partials/list/"' in body
        assert "data-route-rename-url-template=" in body
        assert "data-signin-url=" in body

    def test_the_surface_renders_for_a_signed_in_user(self, client: Client) -> None:
        """The sheet, the panel template, the file picker and the strings."""
        client.force_login(UserFactory.create())

        body = _home(client)

        assert 'id="route-sheet"' in body
        assert 'id="route-list-template"' in body
        assert 'id="route-upload-form"' in body
        assert 'id="route-upload-input"' in body
        assert 'id="routes-strings-template"' in body
        assert "js/routes.js" in body

    def test_an_anonymous_visitor_is_not_eligible(self, client: Client) -> None:
        """Rendered does not imply eligible.

        The roundel still renders — the affordance is discoverable rather
        than appearing on sign-in — but routes.js reads ``false`` here and
        shows its sign-in CTA instead of a list.
        """
        body = _home(client)

        assert 'id="route-add-btn"' in body
        assert 'data-routes-eligible="false"' in body

    def test_the_routes_layer_is_switched_from_the_layers_menu(
        self, client: Client
    ) -> None:
        """The Routes row is in the layers menu, and the panel has its switch.

        This test has flipped three times. SNOW-686 shipped the panel before
        its map layer existed and asserted no switch; SNOW-687 added
        ``window.pwaRoutesOverlay`` and asserted one; SNOW-904 made the
        layers menu the sole control and asserted none. The two-capsule
        control column keeps the menu row AND puts the panel's "Show on the
        map" switch back, bound to that row — so both are asserted.
        """
        client.force_login(UserFactory.create())

        body = _home(client)

        assert 'data-overlay-key="routes"' in body
        assert 'id="map-routes-overlay-toggle"' in body


def _template_body(body: str, template_id: str) -> str:
    """Return one ``<template>``'s inner HTML out of a rendered page."""
    match = re.search(
        rf'<template id="{template_id}">(.*?)</template>', body, re.DOTALL
    )
    assert match, template_id
    return match.group(1)


@pytest.mark.django_db
class TestUploadCards:
    """SNOW-1734: both upload cards name what was made; the trip's closes."""

    def test_both_cards_render_the_name_field(self, client: Client) -> None:
        """The route card and the trip card each carry the editable name."""
        client.force_login(UserFactory.create())

        body = _home(client)

        for template_id in (
            "route-confirmation-template",
            "route-tour-confirmation-template",
        ):
            card = _template_body(body, template_id)
            assert "data-card-name-input" in card, template_id

    def test_the_route_card_offers_edit_recording(self, client: Client) -> None:
        """SNOW-1741: one edit, hidden until routes.js writes the uuid."""
        client.force_login(UserFactory.create())

        card = _template_body(_home(client), "route-confirmation-template")

        assert "data-route-confirmation-tools" in card
        assert card.count('data-open-tool="edit"') == 1
        assert 'data-open-tool="runs"' not in card
        assert "Edit recording" in card
        assert "Choose runs" not in card

    def test_the_trip_card_renders_a_dismiss_control(self, client: Client) -> None:
        """The trip's card has a Close, as the route's has."""
        client.force_login(UserFactory.create())

        card = _template_body(_home(client), "route-tour-confirmation-template")

        assert 'data-action="dismiss"' in card

    def test_the_trip_rename_url_is_on_the_page(self, client: Client) -> None:
        """routes.js reads trips:rename off the roundel, by the zero uuid."""
        client.force_login(UserFactory.create())

        body = _home(client)

        url = reverse("trips:rename", args=["00000000-0000-0000-0000-000000000000"])
        assert f'data-trip-rename-url-template="{url}"' in body


@pytest.mark.django_db
class TestEveryLineOnTheMap:
    """SNOW-1731: the trips feed and the key that names the three kinds."""

    def _map_tag(self, body: str) -> str:
        """Return the ``#map`` element's opening tag."""
        tag = re.search(r'<div[^>]*\bid="map"[^>]*>', body, re.S)
        assert tag is not None
        return tag.group(0)

    def test_a_signed_in_reader_gets_the_trip_lines_url(self, client: Client) -> None:
        """map.js reads every trip's line from it, beside the routes feed."""
        client.force_login(UserFactory.create())

        tag = self._map_tag(_home(client))

        assert 'data-trip-lines-url="/trips/lines.geojson"' in tag

    def test_a_signed_out_visitor_gets_none(self, client: Client) -> None:
        """A visitor has no trips, and the feed would answer 403."""
        assert "data-trip-lines-url=" not in self._map_tag(_home(client))

    def test_the_key_names_the_three_kinds_hidden_until_drawn(
        self, client: Client
    ) -> None:
        """Your season, Planned and Other, each beside its line's sample.

        SNOW-1742: the Recorded item became Your season, sampled in the
        recorded line's look, whose words map.js writes from the key's
        strings template; it renders hidden, with no day's figures.
        """
        client.force_login(UserFactory.create())

        body = _home(client)

        key = re.search(r'<div[^>]*id="map-line-key".*?</div>', body, re.S)
        assert key is not None
        markup = key.group(0)
        assert re.search(r'id="map-line-key"[^>]*\bhidden\b', markup, re.S)
        for kind, sample, word in (
            ("season", "recorded", None),
            ("planned", "planned", "Planned"),
            ("other", "other", "Other"),
        ):
            assert f'data-line-key-item="{kind}"' in markup
            assert f'data-line-sample="{sample}"' in markup
            if word:
                assert word in markup
        assert 'data-line-key-item="recorded"' not in markup
        assert re.search(r'data-line-key-item="season"\s+hidden', markup)
        assert "data-line-key-season" in markup
        strings = re.search(
            r'<template id="map-line-key-strings-template">(.*?)</template>',
            body,
            re.S,
        )
        assert strings is not None
        # One message with the descent, one without: the preview's own.
        for name, text in (
            ("season", "Your season · %(day)s · %(km)s km · %(m)s m ↓"),
            ("season-no-descent", "Your season · %(day)s · %(km)s km"),
        ):
            assert f'data-string="{name}">{text}</span>' in strings.group(1)
        # The Your season item may wrap between its figures; Planned and
        # Other never break.
        for kind, nowrap in (("season", False), ("planned", True), ("other", True)):
            tag = re.search(rf'<span[^>]*data-line-key-item="{kind}"[^>]*>', markup)
            assert tag is not None
            assert ("whitespace-nowrap" in tag.group(0)) is nowrap

    def test_a_saved_routes_row_carries_its_lines_kind(self, client: Client) -> None:
        """SNOW-1742: a recorded day's row opens on its day, so it says so."""
        user = UserFactory.create()
        client.force_login(user)
        plan = TripFactory.create(created_by=user)
        tour = TripFactory.create(created_by=user, tour=True)

        response = client.get("/routes/partials/list/", HTTP_HX_REQUEST="true")

        assert response.status_code == 200
        body = response.content.decode()
        for trip, kind in ((plan, "planned"), (tour, "recorded")):
            row = body[body.index(f'id="route-trip-{trip.uuid}"') :]
            row = row[: row.index("</li>")]
            assert f'data-trip-open="{trip.uuid}"' in row
            assert f'data-trip-kind="{kind}"' in row

    def test_a_guest_gets_the_key_too(self, client: Client) -> None:
        """SNOW-1761: a guest's own lines are drawn, from their device."""
        assert 'id="map-line-key"' in _home(client)


@pytest.mark.django_db
class TestAGuestsRoutes:
    """SNOW-1761: the page a guest's own routes are saved and listed from."""

    def test_a_guest_is_given_the_device_list(self, client: Client) -> None:
        """The rows' template, the note and the store's addresses."""
        body = _home(client)

        assert 'id="device-routes-template"' in body
        assert 'data-on-device="true"' in body
        assert 'id="route-device-row-template"' in body
        assert "data-routes-device-note" in body
        assert f'data-import="{reverse("routes:device_import")}"' in body

    def test_an_account_is_given_the_move_and_no_device_list(
        self, client: Client
    ) -> None:
        """The addresses are still there: signing in is when rows move."""
        client.force_login(UserFactory.create())

        body = _home(client)

        assert 'id="device-routes-template"' in body
        assert 'id="route-device-row-template"' not in body
        assert "data-routes-device-note" not in body

    @override_flag("route_drawing", active=True)
    def test_saving_asks_nobody_to_sign_in(self, client: Client) -> None:
        """A tour's Save and the draw panel's are the account's own buttons."""
        body = _home(client)

        assert "data-ski-tour-save" in body
        assert "data-route-draw-submit" in body
        assert 'id="map-layer-signin-sheet"' not in body

    def test_a_row_offers_sign_in_for_what_needs_an_account(
        self, client: Client
    ) -> None:
        """Plan a trip and Share line are links to sign-in; no GPX download."""
        body = _home(client)
        row = body[body.index('id="route-device-row-template"') :]
        row = row[: row.index("</template>")]

        assert row.count("data-device-route-signin") == 2
        assert "Plan a trip" in row
        assert "Share line" in row
        assert "data-device-route-remove" in row
        assert "Download GPX" not in row


@pytest.mark.django_db
class TestPendingUploadEligibility:
    """SNOW-1542: a route carried over from the explorer makes the map eligible."""

    def test_a_pending_upload_alone_makes_an_anonymous_visitor_eligible(
        self, client: Client
    ) -> None:
        """The layer URL is emitted and the panel loads, signed out."""
        session = client.session
        stash_pending_upload(session, parse_gpx(_GPX.read_bytes()), "ride.gpx")
        session.save()

        body = _home(client)

        assert 'data-routes-eligible="true"' in body
        assert 'data-routes-url="/routes/routes.geojson"' in body
        assert 'data-routes-upload-eligible="false"' in body

    def test_map_carries_the_upload_urls(self, client: Client) -> None:
        """Where the rail's Save posts, and where its sign-in comes back to."""
        body = _home(client)

        assert 'data-route-upload-claim-url="/routes/partials/upload/claim/"' in body
        assert (
            'data-route-upload-signin-url="/account/sign-in/'
            '?next=%2Fmap%2F%3Froute_upload%3D1"'
        ) in body

    def test_the_deep_link_with_nothing_pending_shows_nothing(
        self, client: Client
    ) -> None:
        """?route_upload=1 alone grants nothing: the server has no list."""
        response = client.get(reverse("public:map") + "?route_upload=1")

        body = response.content.decode()
        assert response.status_code == 200
        # The #map element alone: other surfaces say it too.
        map_tag = re.search(r'<div[^>]*\bid="map"[^>]*>', body, re.S)
        assert map_tag is not None
        assert 'data-routes-eligible="false"' in map_tag.group(0)
        assert client.get("/routes/routes.geojson").status_code == 403


@pytest.mark.django_db
class TestRoutesScriptStaysOutsideTheMapBundle:
    """``routes.js`` is a surface module, not a bundle member."""

    def test_it_is_not_interleaved_into_the_bundles_run(self, client: Client) -> None:
        """The bundle's contiguous run must not contain routes.js.

        A ``routes.js`` tag that drifted into the ``extra_js`` block — where
        the bundle lives — would break the bundle's run. Asserted signed in
        because that is the state carrying the whole surface.
        """
        client.force_login(UserFactory.create())
        rendered = _SCRIPT_SRC_RE.findall(_home(client))

        assert "routes.js" in rendered, "the tag should be on every page"

        bundle = set(_map_bundle())
        positions = [i for i, name in enumerate(rendered) if name in bundle]
        span = rendered[positions[0] : positions[-1] + 1]

        assert "routes.js" not in span, (
            "routes.js is interleaved into the map bundle's contiguous run. "
            "It is not a MAP_BUNDLE member (it is loaded from "
            "public/partials/_routes_surface.html and reads no map state), so "
            "its tag must sit above or below the bundle — see "
            "tests/map/test_map_script_order.py for why the run matters."
        )

    def test_it_loads_after_the_modules_it_depends_on(self, client: Client) -> None:
        """map_sheet.js and inline_rename.js must run before routes.js.

        routes.js calls ``window.MapSheet.attach`` at parse time, and reads
        ``window.pwaInlineRename``, ``window.pwaRowRenameCommit`` and
        ``window.pwaRowFocus`` on a click. These are deferred classic
        scripts, so document order is execution order — the first of those
        would throw if its module had not run.
        """
        client.force_login(UserFactory.create())
        rendered = _SCRIPT_SRC_RE.findall(_home(client))
        routes_at = rendered.index("routes.js")

        for name in (
            "map_sheet.js",
            "inline_rename.js",
            "row_rename_commit.js",
            "row_focus.js",
            "i18n_strings.js",
        ):
            assert rendered.index(name) < routes_at, (
                f"{name} loads after routes.js, but routes.js depends on it."
            )
