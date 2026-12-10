"""
tests/routes/test_drawn_views.py — the drawn-route endpoints (SNOW-1255/
1257/1260), behind the ``route_drawing`` flag.

* ``routes:draw_preview`` — POST, no account needed, describes a draft;
* ``routes:create_drawn`` — POST, saves a draft for a signed-in user;
* ``routes:gpx`` — GET, the owner's download of any route.

The flag goes on the minting surfaces only (docs/feature-flags.md), so each
endpoint answers 404 with it off, and a saved drawn route reads on every
reading surface whatever the flag says.
"""

from __future__ import annotations

import datetime
import json
import re
from collections.abc import Iterator
from typing import Any
from unittest.mock import patch

import pytest
from django.test import Client, override_settings
from django.urls import reverse
from waffle.testutils import override_flag

from apps.routes.models import Route
from apps.routes.services.gpx import parse_gpx
from tests.factories import (
    DRIFTING_TRACK,
    RouteFactory,
    RouteShareFactory,
    UserFactory,
    drifting_track_record,
)

PREVIEW_URL = reverse("routes:draw_preview")
CREATE_URL = reverse("routes:create_drawn")
GEOJSON_URL = reverse("routes:geojson")
WAYPOINTS = [[7.0, 46.0], [7.0, 46.001]]


@pytest.fixture
def drawing_on() -> Iterator[None]:
    """Turn the ``route_drawing`` flag on for every request in the test."""
    with override_flag("route_drawing", active=True):
        yield


def _post(client: Client, url: str, body: Any) -> Any:
    """POST a JSON body the way route_draw.js does.

    Args:
        client: The test client.
        url: The endpoint.
        body: The value to encode, or raw ``bytes`` sent as they are.

    Returns:
        The response.

    """
    data = body if isinstance(body, bytes) else json.dumps(body)
    return client.post(url, data=data, content_type="application/json")


@pytest.mark.django_db
class TestFlagGate:
    """Every drawing endpoint is invisible with the flag off."""

    @override_flag("route_drawing", active=False)
    def test_preview_404s(self, client: Client) -> None:
        """No preview."""
        assert _post(client, PREVIEW_URL, {"points": WAYPOINTS}).status_code == 404

    @override_flag("route_drawing", active=False)
    def test_create_404s(self, client: Client) -> None:
        """No save."""
        client.force_login(UserFactory.create())
        assert _post(client, CREATE_URL, {"points": WAYPOINTS}).status_code == 404
        assert not Route.objects.exists()

    @override_flag("route_drawing", active=False)
    def test_gpx_404s(self, client: Client) -> None:
        """No download."""
        user = UserFactory.create()
        client.force_login(user)
        route = RouteFactory.create(user=user)
        assert client.get(reverse("routes:gpx", args=[route.uuid])).status_code == 404


@pytest.mark.django_db
@pytest.mark.usefixtures("drawing_on")
class TestDrawPreview:
    """A draft described exactly as the routes layer will describe it."""

    def test_needs_no_account(self, client: Client) -> None:
        """Drawing is free."""
        response = _post(client, PREVIEW_URL, {"points": WAYPOINTS})

        assert response.status_code == 200
        feature = response.json()["feature"]
        assert feature["type"] == "Feature"
        assert feature["properties"]["draft"] is True
        assert feature["properties"]["source"] == "DRAWN"
        assert "uuid" not in feature["properties"]

    def test_writes_nothing(self, client: Client) -> None:
        """A preview is not a save."""
        _post(client, PREVIEW_URL, {"points": WAYPOINTS})

        assert not Route.objects.exists()

    def test_outside_the_terrain_model_claims_nothing_about_the_ground(
        self, client: Client
    ) -> None:
        """No slope, no climb — the line alone."""
        with patch("apps.routes.views.build_slope_samples", return_value=None):
            props = _post(client, PREVIEW_URL, {"points": WAYPOINTS}).json()["feature"][
                "properties"
            ]

        assert "slope" not in props
        assert props["ascent_m"] is None
        # SNOW-1568: a route carries no time, so no estimate either.
        assert "estimate_s" not in props

    def test_on_modelled_ground_carries_the_climb_and_no_time(
        self, client: Client
    ) -> None:
        """The model's heights and the climb they give; never a time (SNOW-1568)."""
        points = [point[:2] for point in DRIFTING_TRACK]
        with patch(
            "apps.routes.views.build_slope_samples",
            return_value=drifting_track_record(),
        ):
            feature = _post(client, PREVIEW_URL, {"points": points}).json()["feature"]

        props = feature["properties"]
        assert "slope" in props
        assert props["ascent_m"] == pytest.approx(40.0)
        assert "estimate_s" not in props
        assert "duration_s" not in props
        # The profile is drawn from the model's heights on the geometry.
        assert feature["geometry"]["coordinates"][0][2] == pytest.approx(2000.0)

    @pytest.mark.parametrize(
        "body",
        [b"not json", b"[1, 2]", {"points": [[7.0, 46.0]]}, {"points": "x"}],
    )
    def test_refuses_a_body_that_is_not_a_route(
        self, client: Client, body: Any
    ) -> None:
        """400 with a fixed message, never the parser's own words."""
        response = _post(client, PREVIEW_URL, body)

        assert response.status_code == 400
        assert "error" in response.json()

    def test_is_post_only(self, client: Client) -> None:
        """A GET is refused."""
        assert client.get(PREVIEW_URL).status_code == 405

    def test_is_rate_limited(self, client: Client) -> None:
        """429 once the IP has spent its minute."""
        with patch("django_ratelimit.decorators.is_ratelimited", return_value=True):
            response = _post(client, PREVIEW_URL, {"points": WAYPOINTS})

        assert response.status_code == 429


@pytest.mark.django_db
@pytest.mark.usefixtures("drawing_on")
class TestCreateDrawn:
    """Saving a draft needs an account, and lands an ordinary Route."""

    def test_anonymous_is_refused(self, client: Client) -> None:
        """403, nothing stored."""
        response = _post(client, CREATE_URL, {"points": WAYPOINTS})

        assert response.status_code == 403
        assert not Route.objects.exists()

    def test_saves_and_answers_with_the_route(self, client: Client) -> None:
        """The uuid and the bounds the map frames."""
        user = UserFactory.create()
        client.force_login(user)

        response = _post(client, CREATE_URL, {"points": WAYPOINTS, "name": "Test"})

        assert response.status_code == 200
        body = response.json()
        route = Route.objects.get(user=user)
        assert body["uuid"] == str(route.uuid)
        assert body["bounds"] == route.bounds
        assert route.source == Route.Source.DRAWN
        assert route.name == "Test"

    def test_a_saved_drawn_route_is_on_the_routes_layer(self, client: Client) -> None:
        """The reading surface needs no flag — only minting does."""
        user = UserFactory.create()
        client.force_login(user)
        _post(client, CREATE_URL, {"points": WAYPOINTS})

        with override_flag("route_drawing", active=False):
            features = client.get(GEOJSON_URL).json()["features"]

        assert [feature["properties"]["source"] for feature in features] == ["DRAWN"]
        assert features[0]["properties"]["provenance"] == {"kind": "drawn"}

    def test_refuses_bad_waypoints(self, client: Client) -> None:
        """400, nothing stored."""
        client.force_login(UserFactory.create())

        response = _post(client, CREATE_URL, {"points": [[7.0, 46.0]]})

        assert response.status_code == 400
        assert not Route.objects.exists()

    @override_settings(ROUTES_MAX_PER_USER=1)
    def test_refuses_past_the_cap(self, client: Client) -> None:
        """409, the same answer an upload gets."""
        user = UserFactory.create()
        RouteFactory.create(user=user)
        client.force_login(user)

        response = _post(client, CREATE_URL, {"points": WAYPOINTS})

        assert response.status_code == 409
        assert Route.objects.filter(user=user).count() == 1


def _replay(client: Client, body: Any, key: str) -> Any:
    """POST a JSON body under an Idempotency-Key, as the mutation queue does.

    Args:
        client: The test client.
        body: The value to encode.
        key: The Idempotency-Key header.

    Returns:
        The response.

    """
    return client.post(
        CREATE_URL,
        data=json.dumps(body),
        content_type="application/json",
        HTTP_IDEMPOTENCY_KEY=key,
    )


@pytest.mark.django_db
@pytest.mark.usefixtures("drawing_on")
class TestCreateDrawnReplay:
    """A route saved offline replays without ever making a second route (SNOW-1262).

    route_draw.js sends one Idempotency-Key for a draft — on the direct post
    and on every queued replay of it — and relies on
    apps.core.idempotency.IdempotencyMiddleware, with no change to the view,
    to turn a second delivery into the first answer.
    """

    def test_the_same_key_twice_makes_one_route_and_one_answer(
        self, client: Client
    ) -> None:
        """The replay is the cached 200: same uuid, same bounds, one row."""
        user = UserFactory.create()
        client.force_login(user)
        body = {"points": WAYPOINTS, "name": "Offline"}

        first = _replay(client, body, "draft-key-1")
        second = _replay(client, body, "draft-key-1")

        assert first.status_code == second.status_code == 200
        assert second.json() == first.json()
        assert Route.objects.filter(user=user).count() == 1

    @override_settings(ROUTES_MAX_PER_USER=1)
    def test_a_refusal_at_the_cap_replays_as_the_same_refusal(
        self, client: Client
    ) -> None:
        """A 409 is cached too, so a replay neither saves nor answers differently."""
        user = UserFactory.create()
        RouteFactory.create(user=user)
        client.force_login(user)
        body = {"points": WAYPOINTS}

        first = _replay(client, body, "draft-key-2")
        second = _replay(client, body, "draft-key-2")

        assert first.status_code == second.status_code == 409
        assert second.json() == first.json() == {"error": "route_limit_reached"}
        assert Route.objects.filter(user=user).count() == 1

    def test_the_same_key_with_a_different_body_is_refused_for_good(
        self, client: Client
    ) -> None:
        """An edited draft re-sent under its old key: the reused-key 409."""
        user = UserFactory.create()
        client.force_login(user)

        _replay(client, {"points": WAYPOINTS, "name": "First"}, "draft-key-5")
        second = _replay(client, {"points": WAYPOINTS, "name": "Edited"}, "draft-key-5")

        assert second.status_code == 409
        assert second.json() == {"error": "idempotency_key_reused"}
        assert Route.objects.filter(user=user).count() == 1

    def test_a_new_key_is_a_new_route(self, client: Client) -> None:
        """The key, not the body, is what makes a save a replay."""
        user = UserFactory.create()
        client.force_login(user)
        body = {"points": WAYPOINTS}

        _replay(client, body, "draft-key-3")
        _replay(client, body, "draft-key-4")

        assert Route.objects.filter(user=user).count() == 2


@pytest.mark.django_db
@pytest.mark.usefixtures("drawing_on")
class TestRouteGpx:
    """The owner's download of a route as GPX."""

    def test_downloads_the_owners_route(self, client: Client) -> None:
        """An attachment the project's own parser reads back."""
        user = UserFactory.create()
        client.force_login(user)
        route = RouteFactory.create(user=user, name="Col de Balme")

        response = client.get(reverse("routes:gpx", args=[route.uuid]))

        assert response.status_code == 200
        assert response["Content-Type"] == "application/gpx+xml"
        assert "attachment" in response["Content-Disposition"]
        assert len(parse_gpx(response.content).points) == route.point_count

    def test_anonymous_is_refused(self, client: Client) -> None:
        """403."""
        route = RouteFactory.create()

        assert client.get(reverse("routes:gpx", args=[route.uuid])).status_code == 403

    def test_another_users_route_is_not_found(self, client: Client) -> None:
        """404, never 403 — a uuid is not confirmed to exist."""
        client.force_login(UserFactory.create())
        route = RouteFactory.create()

        assert client.get(reverse("routes:gpx", args=[route.uuid])).status_code == 404


@pytest.mark.django_db
class TestRowMeta:
    """SNOW-1479: a recorded route says when; a shared one says "Shared"."""

    def _rows(self, client: Client) -> str:
        """Render the map panel's rows for the logged-in user."""
        return client.get(
            reverse("routes:list") + "?variant=map", HTTP_HX_REQUEST="true"
        ).content.decode()

    def test_a_timed_route_has_no_day_either(self, client: Client) -> None:
        """SNOW-1568: a route carries no time; the day is a trip's."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user,
            started_at=datetime.datetime(2026, 2, 3, 8, 0, tzinfo=datetime.UTC),
            finished_at=datetime.datetime(2026, 2, 3, 12, 15, tzinfo=datetime.UTC),
        )

        body = self._rows(client)

        assert "3 Feb 2026" not in body

    def test_a_drawn_route_has_no_day(self, client: Client) -> None:
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user, started_at=None, finished_at=None)

        meta = re.search(r"data-row-meta[^>]*>(.*?)</span>", self._rows(client), re.S)

        assert meta
        assert re.match(r"\s*[\d.]+km", meta.group(1))

    def test_a_shared_route_says_shared(self, client: Client) -> None:
        client.force_login(UserFactory.create())
        share = RouteShareFactory.create()
        assert client.get(f"/routes/s/{share.token}/").status_code == 302

        body = self._rows(client)

        assert re.search(r"Shared ·\s", body)
        assert "Shared with you" not in body


@pytest.mark.django_db
class TestRowMenuDownload:
    """The row's Download GPX item follows the flag."""

    def _rows(self, client: Client) -> str:
        """Render the map panel's rows for the logged-in user."""
        return client.get(
            reverse("routes:list") + "?variant=map", HTTP_HX_REQUEST="true"
        ).content.decode()

    def test_shown_with_the_flag_on(self, client: Client) -> None:
        """The item links to the download."""
        user = UserFactory.create()
        client.force_login(user)
        route = RouteFactory.create(user=user)

        with override_flag("route_drawing", active=True):
            body = self._rows(client)

        assert reverse("routes:gpx", args=[route.uuid]) in body

    def test_the_item_wears_the_downloads_frame(self, client: Client) -> None:
        """SNOW-1521: Download GPX carries Downloads' one mark, the frame."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user)

        with override_flag("route_drawing", active=True):
            body = self._rows(client)

        item = body[body.index("data-route-gpx") :]
        item = item[: item.index("</a>")]
        # includes/_icon_downloads.html
        assert 'd="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"' in item
        assert 'd="M5 21h14"' not in item  # the retired download arrow

    def test_plan_a_trip_wears_the_trips_glyph(self, client: Client) -> None:
        """SNOW-1521: the row's Plan a trip is the two people, not a pin."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user)

        body = self._rows(client)

        assert 'd="M2.5 20a6.5 6.5 0 0 1 13 0"' in body  # includes/_icon_trip.html

    def test_absent_with_the_flag_off(self, client: Client) -> None:
        """No item, no link."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user)

        with override_flag("route_drawing", active=False):
            body = self._rows(client)

        assert "data-route-gpx" not in body


@pytest.mark.django_db
class TestMapPageDrawSurface:
    """The map page carries the draw surface only with the flag on."""

    def test_present_with_the_flag_on(self, client: Client) -> None:
        """The CTA, the panel and its script, for a signed-in user."""
        client.force_login(UserFactory.create())
        with override_flag("route_drawing", active=True):
            body = client.get(reverse("public:map")).content.decode()

        assert "data-route-draw-start" in body
        assert 'id="route-draw-sheet"' in body
        assert "js/route_draw.js" in body
        assert "Upload a GPX" in body
        # Draw mode follows the ski-touring network (SNOW-1277).
        assert "js/ski_snap_core.js" in body
        assert f'data-network-url="{reverse("api:ski_network_geojson")}"' in body
        assert "data-route-draw-follow" in body
        # SNOW-1324: the label the switch takes below z12, where it is off.
        assert "data-route-draw-follow-label" in body
        assert 'data-string="follow-zoom">Zoom in to enable snap-to-route<' in body
        # SNOW-1285: the ski-touring layer's two parts ride on the same flag.
        assert 'data-layer-master="ski_touring"' in body
        assert 'data-overlay-key="ski_tours"' in body
        assert 'data-overlay-key="ski_summits"' in body
        assert "sac-route-portal" in body
        # SNOW-1286: the layer is named for SAC. The tour panel no longer
        # says the guide is for members, nor which half SAC's line is: its
        # header is the title, one row of figures and the buttons.
        assert "SAC ski touring" in body
        assert "The SAC guide is for SAC members or subscribers." not in body
        assert "Route shows the ascent only." not in body
        assert "SAC ski tours © swisstopo" in body
        assert 'data-ski-routes-eligible="true"' in body
        # SNOW-1278: three ways to add a route, replacing the add button,
        # and "Find a route"'s surface.
        assert "data-ski-tour-find" in body
        assert "Find a route" in body
        assert "Create a route" in body
        # The three ways sit in a menu behind a + roundel beside the ×,
        # with their line of description, and the empty foot is hidden so
        # the list keeps the room.
        assert 'id="route-add-menu-trigger"' in body
        assert 'aria-label="Add a route"' in body
        assert 'id="route-add-menu"' in body
        assert "Start from a swisstopo / SAC ski tour" in body
        assert "A track from a watch or another app" in body
        assert re.search(r"data-panel-foot\s+hidden", body)
        assert 'id="ski-tours-config"' in body
        # SNOW-1306: a tap opens a tour; there is no list sheet.
        assert 'id="ski-tours-sheet"' not in body
        assert "data-list-url" not in body
        assert "js/ski_tours.js" in body
        assert f'data-geojson-url="{reverse("api:ski_tours_geojson")}"' in body
        # SNOW-1282: the route panel reads a tour's terrain rows too.
        nil = "00000000-0000-0000-0000-000000000000"
        tour_terrain = reverse("routes:ski_tour_terrain", args=[nil])
        assert f'data-route-tour-terrain-url-template="{tour_terrain}"' in body
        # SNOW-1417: and #map names the tours a download saves.
        tour_feature = reverse("routes:ski_tour_feature", args=[nil])
        assert f'data-ski-tours-url="{reverse("api:ski_tours_geojson")}"' in body
        assert f'data-ski-tour-feature-url="{tour_feature}"' in body
        assert f'data-ski-tour-terrain-url="{tour_terrain}"' in body
        # SNOW-1651: a signed-in reader's own time, from its own endpoint.
        your_time = reverse("routes:ski_tour_your_time", args=[nil])
        assert f'data-your-time-url="{your_time}"' in body
        # The panel's own add button is gone: "Add a route" names only the
        # + roundel now. (The Trips picker's "Add a route first", for a
        # reader with no routes, is another label.)
        assert len(re.findall(r"Add a route(?! first)", body)) == 1

    def test_present_for_an_anonymous_visitor(self, client: Client) -> None:
        """Since the launch a visitor with no session can draw too; Save
        sends them to sign in.
        """
        with override_flag("route_drawing", active=True):
            body = client.get(reverse("public:map")).content.decode()

        assert 'data-overlay-key="ski_tours"' in body
        assert 'data-ski-routes-eligible="true"' in body
        # SNOW-1651: no pace to read, so no own-time fetch.
        assert "data-your-time-url" not in body

    def test_absent_with_the_flag_off(self, client: Client) -> None:
        """The panel reads as it did before."""
        client.force_login(UserFactory.create())
        with override_flag("route_drawing", active=False):
            body = client.get(reverse("public:map")).content.decode()

        assert "data-route-draw-start" not in body
        assert 'id="route-draw-sheet"' not in body
        assert "data-ski-tour-find" not in body
        assert 'id="ski-tours-config"' not in body
        assert "Add a route" in body
        assert 'id="route-add-menu-trigger"' not in body
        # The routes panel's own foot: hidden, as every Saved tab's foot
        # holding only the add button is (SNOW-1481) — the header's + is
        # the one that uploads, and it carries the hook.
        panel = body[body.index('<template id="route-list-template">') :]
        panel = panel[: panel.index("</template>")]
        assert re.search(r"data-panel-foot\s+hidden", panel)
        assert 'data-testid="saved-add-roundel"' in panel
        assert 'data-overlay-key="ski_tours"' not in body
        assert "data-ski-tours-url" not in body
