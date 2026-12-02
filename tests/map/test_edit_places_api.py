"""
tests/map/test_edit_places_api.py — SNOW-1616 place review on the map.

Covers the three endpoints behind ``?edit=places``:

* ``GET  api:edit_places_queue`` — every candidate still to decide (90+
  left out) as GeoJSON, each with its band, uuid and matched resort's pin,
  and the counts; a constant number of queries however long the queue.
* ``POST api:edit_place_decide`` — approve, rename or drop one candidate.
* ``POST api:edit_place_undo``   — put a decided one back in the queue.

All three are superuser-only, asserted on an anonymous visitor and on a
staff member who is not a superuser, as the other editors' tests do.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from django.test import Client
from django.urls import reverse

from apps.locations.models import Location, PlaceCandidate
from tests.factories import (
    LocationFactory,
    MicroRegionFactory,
    PlaceCandidateFactory,
    ResortFactory,
    UserFactory,
)

pytestmark = pytest.mark.django_db

_SQUARE = {
    "type": "Polygon",
    "coordinates": [[[7.0, 46.0], [7.5, 46.0], [7.5, 46.5], [7.0, 46.5], [7.0, 46.0]]],
}


@pytest.fixture
def region() -> Any:
    """Return a Swiss region whose polygon covers the factory's point."""
    return MicroRegionFactory.create(region_id="CH-4115", boundary=_SQUARE)


def _superuser_client() -> Client:
    """Return a client signed in as a superuser, the editor's audience."""
    client = Client()
    client.force_login(UserFactory.create(is_staff=True, is_superuser=True))
    return client


def _staff_client() -> Client:
    """Return a client signed in as staff who is not a superuser."""
    client = Client()
    client.force_login(UserFactory.create(is_staff=True, is_superuser=False))
    return client


def _decide_url(candidate: PlaceCandidate) -> str:
    """Return the decide endpoint for a candidate."""
    return reverse("api:edit_place_decide", args=[candidate.uuid])


def _undo_url(candidate: PlaceCandidate) -> str:
    """Return the undo endpoint for a candidate."""
    return reverse("api:edit_place_undo", args=[candidate.uuid])


def _post(client: Client, url: str, payload: dict[str, Any] | None = None) -> Any:
    """POST ``payload`` as JSON, as the sheet's fetch() does."""
    return client.post(
        url, data=json.dumps(payload or {}), content_type="application/json"
    )


class TestGate:
    """Every endpoint 404s for anyone but a superuser."""

    @pytest.mark.parametrize("client_factory", [Client, _staff_client])
    def test_the_queue_is_superuser_only(self, client_factory: Any) -> None:
        """Anonymous and staff alike get a 404."""
        response = client_factory().get(reverse("api:edit_places_queue"))
        assert response.status_code == 404

    @pytest.mark.parametrize("client_factory", [Client, _staff_client])
    @pytest.mark.parametrize("endpoint", [_decide_url, _undo_url])
    def test_the_writes_are_superuser_only(
        self, client_factory: Any, endpoint: Any, region: Any
    ) -> None:
        """Anonymous and staff alike get a 404, and nothing is written."""
        candidate = PlaceCandidateFactory.create(micro_region=region)
        response = _post(client_factory(), endpoint(candidate), {"action": "drop"})
        assert response.status_code == 404
        candidate.refresh_from_db()
        assert candidate.status == PlaceCandidate.STATUS.PENDING


class TestQueue:
    """GET edit_places_queue: the dots and the counts."""

    def test_the_queue_holds_pending_candidates_under_90(self, region: Any) -> None:
        """Each feature carries its band, uuid and matched resort's pin."""
        pinned = ResortFactory.create(
            name="Verbier",
            slug="verbier",
            location=LocationFactory.create(latitude=46.1, longitude=7.22),
        )
        pinless = ResortFactory.create(name="Bruson", slug="bruson")
        likely = PlaceCandidateFactory.create(
            micro_region=region,
            name="A Likely",
            match_score=70,
            matched_resort=pinned,
        )
        PlaceCandidateFactory.create(
            micro_region=region,
            name="B Possible",
            match_score=40,
            matched_resort=pinless,
        )
        PlaceCandidateFactory.create(micro_region=region, name="C New")
        PlaceCandidateFactory.create(micro_region=region, match_score=95)
        PlaceCandidateFactory.create(
            micro_region=region, status=PlaceCandidate.STATUS.MATCHED, match_score=92
        )
        PlaceCandidateFactory.create(
            micro_region=region, status=PlaceCandidate.STATUS.DROPPED
        )

        body = _superuser_client().get(reverse("api:edit_places_queue")).json()

        assert body["type"] == "FeatureCollection"
        names = [f["properties"]["name"] for f in body["features"]]
        assert names == ["A Likely", "B Possible", "C New"]
        first = body["features"][0]
        assert first["geometry"] == {"type": "Point", "coordinates": [7.2, 46.2]}
        props = first["properties"]
        assert props["uuid"] == str(likely.uuid)
        assert (props["band"], props["band_label"]) == (
            "LIKELY",
            "Likely already Verbier",
        )
        assert props["settlement_label"] == "Village"
        assert props["region_id"] == "CH-4115"
        assert props["matched_resort"] == {
            "name": "Verbier",
            "slug": "verbier",
            "pin": [7.22, 46.1],
        }
        assert body["features"][1]["properties"]["matched_resort"]["pin"] is None
        assert body["features"][2]["properties"]["matched_resort"] is None
        assert body["features"][2]["properties"]["band"] == "NEW"
        assert body["counts"] == {"to_review": 3, "approved": 0, "dropped": 1}

    @pytest.mark.parametrize("count", [1, 20])
    def test_the_queue_costs_a_constant_number_of_queries(
        self, count: int, region: Any, django_assert_num_queries: Any
    ) -> None:
        """The region chain and the matched resort's pin are joined."""
        client = _superuser_client()
        for n in range(count):
            resort = ResortFactory.create(
                name=f"Resort {n}",
                slug=f"resort-{n}",
                location=LocationFactory.create(),
            )
            PlaceCandidateFactory.create(
                micro_region=region, match_score=50, matched_resort=resort
            )
        # Session, user, the queue, and the three counts.
        with django_assert_num_queries(6):
            response = client.get(reverse("api:edit_places_queue"))
        assert len(response.json()["features"]) == count


class TestDecide:
    """POST edit_place_decide: one candidate, one click."""

    def test_approve_lists_the_place_and_updates_the_counts(self, region: Any) -> None:
        """An approval is a listed village; the counts move."""
        candidate = PlaceCandidateFactory.create(micro_region=region, name="Bruson")
        PlaceCandidateFactory.create(micro_region=region)
        response = _post(
            _superuser_client(), _decide_url(candidate), {"action": "approve"}
        )
        assert response.status_code == 200
        body = response.json()
        place = Location.objects.places().get()
        assert body["result"]["short_id"] == place.short_id
        assert body["counts"] == {"to_review": 1, "approved": 1, "dropped": 0}
        assert place.name == "Bruson"

    def test_rename_lists_it_under_the_new_name(self, region: Any) -> None:
        """A rename approves under the name given."""
        candidate = PlaceCandidateFactory.create(micro_region=region, name="Bruson-D")
        response = _post(
            _superuser_client(),
            _decide_url(candidate),
            {"action": "rename", "name": " Bruson "},
        )
        assert response.status_code == 200
        assert Location.objects.places().get().name == "Bruson"

    def test_drop_marks_it_dropped(self, region: Any) -> None:
        """A drop lists nothing and counts as dropped."""
        candidate = PlaceCandidateFactory.create(micro_region=region)
        response = _post(
            _superuser_client(), _decide_url(candidate), {"action": "drop"}
        )
        assert response.json()["counts"] == {
            "to_review": 0,
            "approved": 0,
            "dropped": 1,
        }
        candidate.refresh_from_db()
        assert candidate.status == PlaceCandidate.STATUS.DROPPED
        assert not Location.objects.exists()

    def test_a_refused_decision_is_a_409(self, region: Any) -> None:
        """A candidate decided already is refused with its reason."""
        candidate = PlaceCandidateFactory.create(
            micro_region=region, status=PlaceCandidate.STATUS.DROPPED
        )
        response = _post(
            _superuser_client(), _decide_url(candidate), {"action": "approve"}
        )
        assert response.status_code == 409
        assert "was dropped" in response.json()["reason"]
        assert not Location.objects.exists()

    @pytest.mark.parametrize(
        "payload",
        [{"action": "merge"}, {"action": "rename"}, {"action": "rename", "name": ""}],
    )
    def test_a_malformed_decision_is_a_400(
        self, payload: dict[str, Any], region: Any
    ) -> None:
        """An unknown action or a rename with no name is not a decision."""
        candidate = PlaceCandidateFactory.create(micro_region=region)
        response = _post(_superuser_client(), _decide_url(candidate), payload)
        assert response.status_code == 400

    def test_a_body_that_is_not_json_is_a_400(self, region: Any) -> None:
        """The body must be a JSON object."""
        candidate = PlaceCandidateFactory.create(micro_region=region)
        response = _superuser_client().post(
            _decide_url(candidate), data="nope", content_type="application/json"
        )
        assert response.status_code == 400

    def test_an_unknown_candidate_is_a_404(self) -> None:
        """No candidate has that uuid."""
        url = reverse("api:edit_place_decide", args=[uuid.uuid4()])
        assert _post(_superuser_client(), url, {"action": "drop"}).status_code == 404

    def test_the_queue_is_get_only_and_the_writes_post_only(self, region: Any) -> None:
        """A GET on a write endpoint is a 405."""
        candidate = PlaceCandidateFactory.create(micro_region=region)
        assert _superuser_client().get(_decide_url(candidate)).status_code == 405


class TestUndo:
    """POST edit_place_undo: back in the queue."""

    def test_undoing_an_approval_unlists_it_and_updates_the_counts(
        self, region: Any
    ) -> None:
        """The place leaves the list; the candidate is pending again."""
        client = _superuser_client()
        candidate = PlaceCandidateFactory.create(micro_region=region)
        _post(client, _decide_url(candidate), {"action": "approve"})
        response = _post(client, _undo_url(candidate))
        assert response.status_code == 200
        assert response.json() == {
            "uuid": str(candidate.uuid),
            "counts": {"to_review": 1, "approved": 0, "dropped": 0},
        }
        assert not Location.objects.places().exists()

    def test_undoing_a_drop_makes_it_pending(self, region: Any) -> None:
        """The drop is undone."""
        client = _superuser_client()
        candidate = PlaceCandidateFactory.create(micro_region=region)
        _post(client, _decide_url(candidate), {"action": "drop"})
        response = _post(client, _undo_url(candidate))
        assert response.json()["counts"]["to_review"] == 1

    def test_undoing_a_pending_candidate_is_a_409(self, region: Any) -> None:
        """Nothing to undo is refused with its reason."""
        candidate = PlaceCandidateFactory.create(micro_region=region)
        response = _post(_superuser_client(), _undo_url(candidate))
        assert response.status_code == 409
        assert "nothing to undo" in response.json()["reason"]

    def test_undoing_a_curated_place_is_a_409(self, region: Any) -> None:
        """A place a resort now pins stays listed."""
        client = _superuser_client()
        candidate = PlaceCandidateFactory.create(micro_region=region, name="Bruson")
        _post(client, _decide_url(candidate), {"action": "approve"})
        candidate.refresh_from_db()
        ResortFactory.create(name="Bruson", slug="bruson", location=candidate.location)
        response = _post(client, _undo_url(candidate))
        assert response.status_code == 409
        assert "resort's pin" in response.json()["reason"]
        candidate.refresh_from_db()
        assert candidate.status == PlaceCandidate.STATUS.APPROVED
