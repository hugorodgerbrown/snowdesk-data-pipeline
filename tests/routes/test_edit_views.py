"""
tests/routes/test_edit_views.py — the route panel's edit endpoints (SNOW-1536).

routes:edit and routes:restore:
  the owner's edit answers the route's Feature, as routes.geojson draws it,
    with ``previous_kept`` beside it, and ``edited`` true;
  Undo's ``kept`` back to the whole original restores it;
  Restore answers the original's Feature, ``edited`` false;
  an anonymous request is 403, another user's route 404, and a body that
    is not JSON, not an object or not an edit this route can take 400;
  GET is refused;
  the routes feed marks every route with ``edited``.

routes:runs (SNOW-1732): the owner's recording answers its runs, never
  cached; anonymous is 403; another user's route and a drawn one 404.

The terrain walk the edit enqueues runs inline (ImmediateBackend) against
the closed port tests/conftest.py points the tile origin at, and learns
nothing — which leaves the interim drawing in place, as production does
until its walk lands.
"""

from __future__ import annotations

import json
from typing import Any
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
        # One window, answered as the pair Undo has always sent back.
        (kept,) = route.original["kept"]  # type: ignore[index]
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


class TestRouteRuns:
    """routes:runs — the runs Choose runs lists (SNOW-1732)."""

    def _get(self, client: Client, route: Route) -> Any:
        """GET one route's runs."""
        return client.get(reverse("routes:runs", args=[route.uuid]))

    def test_the_owner_gets_the_runs(self, client: Client) -> None:
        """The answer is the chooser's, never cached."""
        route = _meridian_route()
        client.force_login(route.user)

        response = self._get(client, route)

        assert response.status_code == 200
        assert set(response.json()) == {"ready", "timed", "edited", "length_m", "runs"}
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
        """Only a recording has runs to choose."""
        route = _meridian_route(source=Route.Source.DRAWN)
        client.force_login(route.user)
        assert self._get(client, route).status_code == 404
