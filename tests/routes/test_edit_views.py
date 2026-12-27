"""
tests/routes/test_edit_views.py — the route panel's edit endpoints (SNOW-1536).

routes:edit and routes:restore:
  the owner's edit answers the route's Feature, as routes.geojson draws it,
    with ``previous_kept`` and ``previous_marks`` beside it, and
    ``edited`` true; ``marks`` (SNOW-1741) are taken and checked, and Undo
    posts them back;
  Undo's ``kept`` back to the whole original restores it;
  Restore answers the original's Feature, ``edited`` false;
  an anonymous request is 403, another user's route 404, and a body that
    is not JSON, not an object or not an edit this route can take 400;
  GET is refused;
  the routes feed marks every route with ``edited``.

routes:legs (SNOW-1741): the owner's recording answers its legs, never
  cached; anonymous is 403; another user's route and a drawn one 404.

routes:save_line (SNOW-1743): the owner's recording answers 201 with the
  new line's uuid, name and bounds, the recording unchanged; anonymous is
  403, another user's route and a line that is not a recording 404, a bad
  body 400, the routes limit 409, and the rate limit 429.

The terrain walk the edit enqueues runs inline (ImmediateBackend) against
the closed port tests/conftest.py points the tile origin at, and learns
nothing — which leaves the interim drawing in place, as production does
until its walk lands.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch
from uuid import UUID

import pytest
from django.test import Client
from django.urls import reverse

from apps.routes.models import Route
from tests.factories import RouteFactory, UserFactory
from track.trim import line_length_m

pytestmark = pytest.mark.django_db


def _meridian_route(**fields: Any) -> Route:
    """Return a stored route of eleven points about 111 m apart."""
    points = [[7.0, 46.0 + index * 0.001, 1000.0 + index * 10] for index in range(11)]
    return RouteFactory.create(points=points, point_count=len(points), **fields)


def _post(client: Client, name: str, uuid: UUID, body: Any = None) -> Any:
    """POST a JSON body to routes:<name> for one route."""
    return client.post(
        reverse(f"routes:{name}", args=[uuid]),
        data=json.dumps(body) if body is not None else "",
        content_type="application/json",
    )


class TestRouteEdit:
    """routes:edit — remove the start or the end."""

    def test_the_owner_gets_the_edited_feature(self, client: Client) -> None:
        """The Feature the map will draw, and the window to undo to."""
        route = _meridian_route()
        length = line_length_m(route.points)
        client.force_login(route.user)

        response = _post(client, "edit", route.uuid, {"side": "start", "cut_m": 300})

        assert response.status_code == 200
        body = response.json()
        assert body["type"] == "Feature"
        assert body["properties"]["uuid"] == str(route.uuid)
        assert body["properties"]["edited"] is True
        assert body["properties"]["distance_m"] < route.distance_m
        assert body["previous_kept"] == [0.0, pytest.approx(length)]
        route.refresh_from_db()
        assert route.original is not None

    def test_undo_to_the_whole_original_restores(self, client: Client) -> None:
        """The toast's Undo posts previous_kept back."""
        route = _meridian_route()
        client.force_login(route.user)
        first = _post(client, "edit", route.uuid, {"side": "end", "cut_m": 500}).json()

        response = _post(client, "edit", route.uuid, {"kept": first["previous_kept"]})

        assert response.status_code == 200
        # Never cleared: Restore original stays in the menu.
        assert response.json()["properties"]["edited"] is True
        route.refresh_from_db()
        assert route.original is not None
        assert route.points == [
            [7.0, 46.0 + index * 0.001, 1000.0 + index * 10] for index in range(11)
        ]

    def test_a_timed_route_answers_three_ordinates(self, client: Client) -> None:
        """SNOW-751: t stays on the row; the wire, edit and Restore, never has it."""
        route = _meridian_route()
        timed = [[*point, index * 60] for index, point in enumerate(route.points)]
        Route.objects.filter(pk=route.pk).update(points=timed)
        client.force_login(route.user)

        edited = _post(client, "edit", route.uuid, {"side": "start", "cut_m": 300})
        restored = _post(client, "restore", route.uuid)

        for response in (edited, restored):
            assert response.status_code == 200
            coordinates = response.json()["geometry"]["coordinates"]
            assert coordinates
            assert all(len(point) == 3 for point in coordinates)
        route.refresh_from_db()
        assert route.points == timed

    def test_anonymous_is_forbidden(self, client: Client) -> None:
        """No account, no edit."""
        route = _meridian_route()

        response = _post(client, "edit", route.uuid, {"side": "start", "cut_m": 300})

        assert response.status_code == 403

    def test_another_users_route_is_not_found(self, client: Client) -> None:
        """404, never 403: no existence oracle."""
        route = _meridian_route()
        client.force_login(UserFactory.create())

        response = _post(client, "edit", route.uuid, {"side": "start", "cut_m": 300})

        assert response.status_code == 404
        route.refresh_from_db()
        assert route.original is None

    @pytest.mark.parametrize(
        "body",
        [None, [], "start", {"side": "middle", "cut_m": 300}, {"kept": "all"}],
    )
    def test_a_bad_body_is_refused(self, client: Client, body: Any) -> None:
        """400 with the fixed message, the route untouched."""
        route = _meridian_route()
        client.force_login(route.user)

        response = _post(client, "edit", route.uuid, body)

        assert response.status_code == 400
        assert "could not be made" in response.json()["error"]
        route.refresh_from_db()
        assert route.original is None

    def test_a_body_that_is_not_json_is_refused(self, client: Client) -> None:
        """Malformed JSON is a 400, not a 500."""
        route = _meridian_route()
        client.force_login(route.user)

        response = client.post(
            reverse("routes:edit", args=[route.uuid]),
            data="{side:",
            content_type="application/json",
        )

        assert response.status_code == 400

    def test_get_is_refused(self, client: Client) -> None:
        """A write is a POST."""
        route = _meridian_route()
        client.force_login(route.user)

        assert client.get(reverse("routes:edit", args=[route.uuid])).status_code == 405


class TestRouteRestore:
    """routes:restore — the original back."""

    def test_the_owner_gets_the_original_feature(self, client: Client) -> None:
        """The original's Feature, still edited, and the window it was."""
        route = RouteFactory.create(edited=True)
        assert route.original is not None
        # One window, answered as the pair Undo has always sent back.
        (kept,) = route.original["kept"]
        client.force_login(route.user)

        response = _post(client, "restore", route.uuid)

        assert response.status_code == 200
        body = response.json()
        assert body["properties"]["edited"] is True
        assert body["previous_kept"] == kept
        route.refresh_from_db()
        assert route.point_count == 4

    def test_a_second_restore_is_not_refused(self, client: Client) -> None:
        """It rewrites the same fields: 200, never 400."""
        route = RouteFactory.create(edited=True)
        client.force_login(route.user)
        _post(client, "restore", route.uuid)

        response = _post(client, "restore", route.uuid)

        assert response.status_code == 200
        assert response.json()["properties"]["edited"] is True

    def test_a_route_never_edited_is_refused(self, client: Client) -> None:
        """Nothing to restore: 400."""
        route = RouteFactory.create()
        client.force_login(route.user)

        assert _post(client, "restore", route.uuid).status_code == 400

    def test_anonymous_is_forbidden(self, client: Client) -> None:
        """No account, no restore."""
        route = RouteFactory.create(edited=True)

        assert _post(client, "restore", route.uuid).status_code == 403

    def test_another_users_route_is_not_found(self, client: Client) -> None:
        """404, never 403."""
        route = RouteFactory.create(edited=True)
        client.force_login(UserFactory.create())

        assert _post(client, "restore", route.uuid).status_code == 404


class TestFeedMarksEditedRoutes:
    """routes.geojson carries ``edited`` on every route."""

    def test_edited_and_unedited(self, client: Client) -> None:
        """True only where the owner has cut the route."""
        user = UserFactory.create()
        edited = RouteFactory.create(user=user, edited=True)
        RouteFactory.create(user=user)
        client.force_login(user)

        features = client.get(reverse("routes:geojson")).json()["features"]

        marks = {f["properties"]["uuid"]: f["properties"]["edited"] for f in features}
        assert marks.pop(str(edited.uuid)) is True
        assert list(marks.values()) == [False]


class TestRouteLegs:
    """routes:legs — the legs Edit recording lists (SNOW-1741)."""

    def _get(self, client: Client, route: Route) -> Any:
        """GET one route's legs."""
        return client.get(reverse("routes:legs", args=[route.uuid]))

    def test_the_owner_gets_the_legs(self, client: Client) -> None:
        """The answer is the panel's, never cached."""
        route = _meridian_route()
        client.force_login(route.user)

        response = self._get(client, route)

        assert response.status_code == 200
        assert set(response.json()) == {
            "ready",
            "timed",
            "edited",
            "length_m",
            "kept",
            "marks",
            "pieces",
        }
        assert "no-store" in response["Cache-Control"]

    def test_anonymous_is_forbidden(self, client: Client) -> None:
        """Signed out: 403."""
        assert self._get(client, _meridian_route()).status_code == 403

    def test_another_users_route_is_not_found(self, client: Client) -> None:
        """Someone else's route: 404."""
        route = _meridian_route()
        client.force_login(UserFactory.create())
        assert self._get(client, route).status_code == 404

    def test_a_drawn_route_is_not_found(self, client: Client) -> None:
        """Only a recording has legs to edit."""
        route = _meridian_route(source=Route.Source.DRAWN)
        client.force_login(route.user)
        assert self._get(client, route).status_code == 404


class TestRecordingSave:
    """routes:edit with marks (SNOW-1741): Edit recording's Save and Undo."""

    def test_a_save_with_marks_answers_the_previous_marks(self, client: Client) -> None:
        """Kept and marks in; the Feature with what Undo posts back out."""
        route = _meridian_route()
        length = line_length_m(route.points)
        client.force_login(route.user)
        marks = {"lifts_added": [[200.0, 500.0, None]], "joins": [700.0]}

        response = _post(
            client, "edit", route.uuid, {"kept": [[0.0, length]], "marks": marks}
        )

        assert response.status_code == 200
        body = response.json()
        assert body["previous_marks"] == {
            "lifts_added": [],
            "lifts_removed": [],
            "joins": [],
        }
        route.refresh_from_db()
        assert route.original is not None
        assert route.original["marks"]["joins"] == [700.0]

        undo = _post(
            client,
            "edit",
            route.uuid,
            {"kept": body["previous_kept"], "marks": body["previous_marks"]},
        )
        assert undo.status_code == 200
        assert undo.json()["previous_marks"]["joins"] == [700.0]
        route.refresh_from_db()
        assert route.original["marks"]["joins"] == []

    def test_marks_off_the_contract_are_refused(self, client: Client) -> None:
        """An unknown key is a 400, and nothing is written."""
        route = _meridian_route()
        client.force_login(route.user)
        length = line_length_m(route.points)

        response = _post(
            client, "edit", route.uuid, {"kept": [[0.0, length]], "marks": {"x": []}}
        )

        assert response.status_code == 400
        route.refresh_from_db()
        assert route.original is None

    def test_restore_answers_the_marks_it_cleared(self, client: Client) -> None:
        """Restore's Undo carries the marks back."""
        route = _meridian_route()
        client.force_login(route.user)
        length = line_length_m(route.points)
        _post(
            client,
            "edit",
            route.uuid,
            {"kept": [[0.0, length]], "marks": {"joins": [300.0]}},
        )

        response = _post(client, "restore", route.uuid, None)

        assert response.status_code == 200
        assert response.json()["previous_marks"]["joins"] == [300.0]

    def test_a_save_is_rate_limited(self, client: Client) -> None:
        """429 once the user has spent the edit budget."""
        route = _meridian_route()
        client.force_login(route.user)
        with patch("django_ratelimit.decorators.is_ratelimited", return_value=True):
            response = _post(
                client, "edit", route.uuid, {"kept": [[0.0, 100.0]], "marks": None}
            )
        assert response.status_code == 429


class TestRouteSaveLine:
    """routes:save_line — Save as line, from Edit recording (SNOW-1743)."""

    _BODY = {"stretches": [[200.0, 600.0]], "label": "Climb 1"}

    def test_the_owner_saves_a_line(self, client: Client) -> None:
        """201 with the new line; the recording itself is unchanged."""
        route = _meridian_route(started_at=None, finished_at=None)
        before = route.points
        client.force_login(route.user)

        response = _post(client, "save_line", route.uuid, self._BODY)

        assert response.status_code == 201
        body = response.json()
        part = Route.objects.get(uuid=body["uuid"])
        assert part.user == route.user
        assert part.source == Route.Source.RECORDING_PART
        assert body["name"] == part.name
        assert part.name.startswith("Climb 1 · ")
        assert body["bounds"] == part.bounds
        route.refresh_from_db()
        assert route.points == before
        assert route.original is None

    def test_anonymous_is_forbidden(self, client: Client) -> None:
        """No account, no line."""
        route = _meridian_route()
        response = _post(client, "save_line", route.uuid, self._BODY)
        assert response.status_code == 403

    def test_another_users_route_is_not_found(self, client: Client) -> None:
        """Owner-scoped."""
        route = _meridian_route()
        client.force_login(UserFactory.create())
        response = _post(client, "save_line", route.uuid, self._BODY)
        assert response.status_code == 404
        assert Route.objects.count() == 1

    def test_a_line_that_is_not_a_recording_is_not_found(self, client: Client) -> None:
        """A drawn route has no legs to save."""
        route = _meridian_route(source=Route.Source.DRAWN)
        client.force_login(route.user)
        response = _post(client, "save_line", route.uuid, self._BODY)
        assert response.status_code == 404

    @pytest.mark.parametrize(
        "body",
        [
            [1, 2],
            {"label": "Climb 1"},
            {"stretches": [[600.0, 200.0]], "label": "Climb 1"},
            {"stretches": [[200.0, 600.0]], "label": 5},
        ],
    )
    def test_a_bad_body_is_refused(self, client: Client, body: Any) -> None:
        """Not an object, no stretches, a backwards one, a label not text."""
        route = _meridian_route()
        client.force_login(route.user)
        response = _post(client, "save_line", route.uuid, body)
        assert response.status_code == 400

    def test_a_body_that_is_not_json_is_refused(self, client: Client) -> None:
        """400, not 500."""
        route = _meridian_route()
        client.force_login(route.user)
        response = client.post(
            reverse("routes:save_line", args=[route.uuid]),
            data="{",
            content_type="application/json",
        )
        assert response.status_code == 400

    def test_the_routes_limit_is_409(self, client: Client, settings: Any) -> None:
        """At the cap the line is not saved, and the panel says so."""
        settings.ROUTES_MAX_PER_USER = 1
        route = _meridian_route()
        client.force_login(route.user)

        response = _post(client, "save_line", route.uuid, self._BODY)

        assert response.status_code == 409
        assert response.json() == {"error": "route_limit_reached"}
        assert Route.objects.count() == 1

    def test_a_save_is_rate_limited(self, client: Client) -> None:
        """429 once the user has spent the edit budget."""
        route = _meridian_route()
        client.force_login(route.user)
        with patch("django_ratelimit.decorators.is_ratelimited", return_value=True):
            response = _post(client, "save_line", route.uuid, self._BODY)
        assert response.status_code == 429

    def test_get_is_refused(self, client: Client) -> None:
        """POST only."""
        route = _meridian_route()
        client.force_login(route.user)
        response = client.get(reverse("routes:save_line", args=[route.uuid]))
        assert response.status_code == 405
