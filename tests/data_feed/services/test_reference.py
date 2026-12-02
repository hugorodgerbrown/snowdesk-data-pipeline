"""
tests/data_feed/services/test_reference.py — Applying the v2 reference feeds (SNOW-1272).

The end-to-end path is in the command's tests; these pin the rules that
path does not reach in one run: a v1-pulled row adopted rather than
duplicated, a region centre moved, a resort naming something not here,
and every tombstone outcome — above all that a row this instance's users
point at is detached, never deleted.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from apps.data_feed.services.apply import ApplyError
from apps.data_feed.services.reference import (
    ABSENT,
    CREATED,
    DELETED,
    DETACHED,
    UNCHANGED,
    UPDATED,
    ReferenceIndex,
    SlugTaken,
    apply_reference_location,
    apply_reference_pass,
    apply_reference_resort,
    apply_tombstone,
    reference_weather_lookups,
)
from apps.locations.models import Location, ResortLocation
from apps.regions.models import MicroRegion, Pass, Resort
from tests.factories import (
    FavouriteFactory,
    LocationFactory,
    MicroRegionFactory,
    PassFactory,
    ResortFactory,
    ResortLocationFactory,
    TripFactory,
)


def _place(source: uuid.UUID, **document: Any) -> dict[str, Any]:
    """Return a v2 locations item for ``source``."""
    return {
        "uuid": str(source),
        "deleted_at": None,
        "fields": {
            "name": "Attelas",
            "latitude": 46.1,
            "longitude": 7.2,
            "elevation_m": 2730.0,
        },
        "document": {"kind": "PEAK", "centroid_of": [], **document},
    }


@pytest.mark.django_db
class TestLocations:
    """A place is matched on ``source_uuid``, and claims its region centres."""

    def test_created_with_the_service_uuid_then_unchanged(self) -> None:
        """A new place keeps the service's uuid as its own, and a re-apply is a no-op."""
        source = uuid.uuid4()
        index = ReferenceIndex.load()
        assert apply_reference_location(_place(source), commit=True, index=index) == (
            CREATED
        )
        location = Location.objects.get(source_uuid=source)
        assert (location.uuid, location.name, location.kind) == (
            source,
            "Attelas",
            "PEAK",
        )
        assert (
            apply_reference_location(
                _place(source), commit=True, index=ReferenceIndex.load()
            )
            == UNCHANGED
        )

    def test_a_dry_run_writes_nothing(self) -> None:
        """Without commit the outcome is decided and nothing is saved."""
        outcome = apply_reference_location(
            _place(uuid.uuid4()), commit=False, index=ReferenceIndex.load()
        )
        assert outcome == CREATED
        assert not Location.objects.exists()

    def test_a_v1_pulled_row_is_adopted(self) -> None:
        """A row with the service uuid as its uuid but no source_uuid is reused."""
        existing = LocationFactory.create(name="Old name")
        index = ReferenceIndex.load()
        apply_reference_location(_place(existing.uuid), commit=True, index=index)
        existing.refresh_from_db()
        assert existing.source_uuid == existing.uuid
        assert existing.name == "Attelas"
        assert Location.objects.count() == 1

    def test_a_region_centre_moves(self) -> None:
        """centroid_of claims a region and releases one no longer named."""
        old = MicroRegionFactory.create(region_id="CH-1111")
        new = MicroRegionFactory.create(region_id="CH-2222")
        source = uuid.uuid4()
        apply_reference_location(
            _place(source, centroid_of=["CH-1111"]),
            commit=True,
            index=ReferenceIndex.load(),
        )
        location = Location.objects.get(source_uuid=source)
        old.refresh_from_db()
        assert old.centroid_location_id == location.pk

        outcome = apply_reference_location(
            _place(source, centroid_of=["CH-2222"]),
            commit=True,
            index=ReferenceIndex.load(),
        )
        assert outcome == UPDATED
        assert MicroRegion.objects.get(pk=old.pk).centroid_location_id is None
        assert MicroRegion.objects.get(pk=new.pk).centroid_location_id == location.pk


@pytest.mark.django_db
class TestPassesAndResorts:
    """Passes and resorts by ``source_uuid``, with their relations."""

    def test_a_pass_is_created_adopted_and_updated(self) -> None:
        """A v1 pass with the slug is adopted; a changed name is an update."""
        PassFactory.create(slug="magic-pass", name="Old")
        source = uuid.uuid4()
        item: dict[str, Any] = {
            "uuid": str(source),
            "slug": "magic-pass",
            "document": {"name": "Magic Pass", "website": ""},
        }
        assert apply_reference_pass(item, commit=True, index=ReferenceIndex.load()) == (
            CREATED
        )
        assert Pass.objects.get().source_uuid == source
        item["document"]["name"] = "Magic Pass 2027"
        assert apply_reference_pass(item, commit=True, index=ReferenceIndex.load()) == (
            UPDATED
        )
        assert Pass.objects.get().name == "Magic Pass 2027"

    def test_a_linked_slug_is_never_adopted(self) -> None:
        """Codex on #1268: a row keyed to another uuid keeps its own key."""
        other = uuid.uuid4()
        PassFactory.create(slug="magic-pass", source_uuid=other)
        ResortFactory.create(slug="verbier", source_uuid=other)
        MicroRegionFactory.create(region_id="CH-4115")
        index = ReferenceIndex.load()
        pass_item: dict[str, Any] = {
            "uuid": str(uuid.uuid4()),
            "slug": "magic-pass",
            "document": {"name": "Magic Pass", "website": ""},
        }
        resort_item: dict[str, Any] = {
            "uuid": str(uuid.uuid4()),
            "slug": "verbier",
            "document": {"fields": {"name": "Verbier"}, "region": "CH-4115"},
        }
        # Not adopted, and not written: SlugTaken, which the command defers
        # until the old row's tombstone has been applied.
        with pytest.raises(SlugTaken):
            apply_reference_pass(pass_item, commit=True, index=index)
        with pytest.raises(SlugTaken):
            apply_reference_resort(resort_item, commit=True, index=index)
        assert Pass.objects.get().source_uuid == other
        assert Resort.objects.get().source_uuid == other

    def test_a_resort_with_its_links(self) -> None:
        """Region, pin, passes and roles are set from the document's uuids."""
        MicroRegionFactory.create(region_id="CH-4115")
        pin = LocationFactory.create(source_uuid=uuid.uuid4())
        pass_ = PassFactory.create(source_uuid=uuid.uuid4())
        source = uuid.uuid4()
        item = {
            "uuid": str(source),
            "slug": "verbier",
            "document": {
                "fields": {"name": "Verbier"},
                "region": "CH-4115",
                "location": str(pin.source_uuid),
                "passes": [str(pass_.source_uuid)],
                "locations": [
                    {
                        "location": str(pin.source_uuid),
                        "role": ResortLocation.ROLE.BASE,
                        "is_primary": True,
                    }
                ],
            },
        }
        assert (
            apply_reference_resort(item, commit=True, index=ReferenceIndex.load())
            == CREATED
        )
        resort = Resort.objects.get(source_uuid=source)
        assert (resort.name, resort.location, resort.region.region_id) == (
            "Verbier",
            pin,
            "CH-4115",
        )
        assert list(resort.passes.all()) == [pass_]
        assert resort.resort_locations.get().is_primary
        assert (
            apply_reference_resort(item, commit=True, index=ReferenceIndex.load())
            == UNCHANGED
        )

    def test_a_resort_naming_what_is_not_here_fails(self) -> None:
        """An unknown region or place is an ApplyError, not a half-written row."""
        MicroRegionFactory.create(region_id="CH-4115")
        item = {
            "uuid": str(uuid.uuid4()),
            "slug": "verbier",
            "document": {"fields": {}, "region": "CH-9999"},
        }
        with pytest.raises(ApplyError, match="unknown region"):
            apply_reference_resort(item, commit=True, index=ReferenceIndex.load())
        item["document"] = {
            "fields": {},
            "region": "CH-4115",
            "location": str(uuid.uuid4()),
        }
        with pytest.raises(ApplyError, match="unknown place"):
            apply_reference_resort(item, commit=True, index=ReferenceIndex.load())
        assert not Resort.objects.exists()

    def test_a_listed_place_round_trips(self) -> None:
        """SNOW-1608: ``listed`` rides in the document and rebuilds the place."""
        source = uuid.uuid4()
        apply_reference_location(
            _place(source, kind="VILLAGE", listed=True),
            commit=True,
            index=ReferenceIndex.load(),
        )
        location = Location.objects.get(source_uuid=source)
        assert location.listed is True
        assert list(Location.objects.places()) == [location]

        outcome = apply_reference_location(
            _place(source, kind="VILLAGE", listed=False),
            commit=True,
            index=ReferenceIndex.load(),
        )
        assert outcome == UPDATED
        assert not Location.objects.get(pk=location.pk).listed

    def test_an_imported_place_round_trips_its_osm_id_and_alternates(self) -> None:
        """SNOW-1609: ``osm_id`` and ``alt_names`` ride in the document."""
        source = uuid.uuid4()
        apply_reference_location(
            _place(
                source,
                kind="VILLAGE",
                listed=True,
                osm_id="node/123",
                alt_names=["Sankt Anton am Arlberg"],
            ),
            commit=True,
            index=ReferenceIndex.load(),
        )
        location = Location.objects.get(source_uuid=source)
        assert location.osm_id == "node/123"
        assert location.alt_names == ["Sankt Anton am Arlberg"]

    def test_a_document_without_osm_keys_leaves_them_alone(self) -> None:
        """A document from before SNOW-1609 carries neither key: no change."""
        source = uuid.uuid4()
        apply_reference_location(
            _place(source, osm_id="node/123", alt_names=["Sankt Anton"]),
            commit=True,
            index=ReferenceIndex.load(),
        )
        assert (
            apply_reference_location(
                _place(source), commit=True, index=ReferenceIndex.load()
            )
            == UNCHANGED
        )
        location = Location.objects.get(source_uuid=source)
        assert (location.osm_id, location.alt_names) == ("node/123", ["Sankt Anton"])

    def test_a_document_without_listed_leaves_it_alone(self) -> None:
        """A document from before SNOW-1608 carries no key, and is no change."""
        source = uuid.uuid4()
        apply_reference_location(
            _place(source, listed=True), commit=True, index=ReferenceIndex.load()
        )
        assert (
            apply_reference_location(
                _place(source), commit=True, index=ReferenceIndex.load()
            )
            == UNCHANGED
        )
        assert Location.objects.get(source_uuid=source).listed is True


@pytest.mark.django_db
class TestTombstones:
    """A removal deletes, unless this instance's user data needs the row."""

    def test_an_unused_place_is_deleted_with_its_links(self) -> None:
        """No user points at it: the row goes, and its resort roles and pin."""
        link = ResortLocationFactory.create(location__source_uuid=uuid.uuid4())
        location = link.location
        Resort.objects.filter(pk=link.resort_id).update(location=location)
        region = MicroRegionFactory.create(centroid_location=location)
        outcome = apply_tombstone(
            "locations",
            {"uuid": str(location.source_uuid)},
            commit=True,
            index=ReferenceIndex.load(),
        )
        assert outcome == DELETED
        assert not Location.objects.filter(pk=location.pk).exists()
        assert not ResortLocation.objects.exists()
        region.refresh_from_db()
        assert region.centroid_location_id is None

    @pytest.mark.parametrize("user_data", ["favourite", "trip"])
    def test_a_place_users_point_at_is_detached(self, user_data: str) -> None:
        """A favourite or trip keeps its target; the row leaves the estate."""
        location = LocationFactory.create(source_uuid=uuid.uuid4())
        if user_data == "favourite":
            FavouriteFactory.create(location=location)
        else:
            TripFactory.create(meeting_point=location)
        outcome = apply_tombstone(
            "locations",
            {"uuid": str(location.source_uuid)},
            commit=True,
            index=ReferenceIndex.load(),
        )
        assert outcome == DETACHED
        location.refresh_from_db()
        assert location.source_uuid is None
        assert not Location.objects.reference_data().exists()

    def test_a_saved_removed_place_is_detached_and_unlisted(self) -> None:
        """SNOW-1608: a reader's saved place stays theirs, as an ordinary pin."""
        location = LocationFactory.create(place=True, source_uuid=uuid.uuid4())
        FavouriteFactory.create(location=location)
        outcome = apply_tombstone(
            "locations",
            {"uuid": str(location.source_uuid)},
            commit=True,
            index=ReferenceIndex.load(),
        )
        assert outcome == DETACHED
        location.refresh_from_db()
        assert location.listed is False
        assert not Location.objects.public().filter(pk=location.pk).exists()

    def test_a_favourited_resort_is_detached_and_another_deleted(self) -> None:
        """A favourite keeps its resort; an unfavourited resort is deleted."""
        kept = ResortFactory.create(source_uuid=uuid.uuid4())
        FavouriteFactory.create(resort=kept)
        ResortLocationFactory.create(resort=kept)
        gone = ResortFactory.create(source_uuid=uuid.uuid4())
        index = ReferenceIndex.load()
        assert (
            apply_tombstone(
                "resorts", {"uuid": str(kept.source_uuid)}, commit=True, index=index
            )
            == DETACHED
        )
        assert (
            apply_tombstone(
                "resorts", {"uuid": str(gone.source_uuid)}, commit=True, index=index
            )
            == DELETED
        )
        kept.refresh_from_db()
        assert kept.source_uuid is None
        assert not kept.resort_locations.exists()
        assert not Resort.objects.filter(pk=gone.pk).exists()

    def test_a_pass_is_deleted_and_an_unknown_one_is_absent(self) -> None:
        """A pass carries no user data; a tombstone for nothing here is absent."""
        pass_ = PassFactory.create(source_uuid=uuid.uuid4())
        index = ReferenceIndex.load()
        assert (
            apply_tombstone(
                "passes", {"uuid": str(pass_.source_uuid)}, commit=True, index=index
            )
            == DELETED
        )
        assert (
            apply_tombstone(
                "passes", {"uuid": str(uuid.uuid4())}, commit=True, index=index
            )
            == ABSENT
        )
        assert not Pass.objects.exists()

    def test_a_dry_run_deletes_nothing(self) -> None:
        """Without commit the outcome is decided and the row stays."""
        location = LocationFactory.create(source_uuid=uuid.uuid4())
        outcome = apply_tombstone(
            "locations",
            {"uuid": str(location.source_uuid)},
            commit=False,
            index=ReferenceIndex.load(),
        )
        assert outcome == DELETED
        assert Location.objects.filter(pk=location.pk).exists()


@pytest.mark.django_db
def test_weather_lookups_resolve_the_service_uuid() -> None:
    """A v2 weather item names its place by source uuid; a bad one is skipped."""
    location = LocationFactory.create(source_uuid=uuid.uuid4())
    lookups = reference_weather_lookups(
        [
            {"location": str(location.source_uuid), "observed_on": "2026-10-01"},
            {"location": "not-a-uuid", "observed_on": "2026-10-01"},
        ],
        planned={"x"},
    )
    assert lookups.locations == {str(location.source_uuid): location}
    assert lookups.planned == {"x"}


@pytest.mark.django_db
class TestRetiredResorts:
    """SNOW-1404: v2 carries retirement as fields, both ways."""

    def _item(self, source: uuid.UUID, **fields: Any) -> dict[str, Any]:
        """Return a v2 resort item for Aigle in CH-4115."""
        return {
            "uuid": str(source),
            "slug": "aigle",
            "document": {"fields": {"name": "Aigle", **fields}, "region": "CH-4115"},
        }

    def test_retire_then_restore(self) -> None:
        """A retired document retires the row; a live one restores it."""
        MicroRegionFactory.create(region_id="CH-4115")
        source = uuid.uuid4()
        apply_reference_resort(
            self._item(source), commit=True, index=ReferenceIndex.load()
        )

        retired = self._item(
            source, retired_at="2026-11-03T00:00:00+00:00", retired_reason="CLOSED"
        )
        apply_reference_resort(retired, commit=True, index=ReferenceIndex.load())
        resort = Resort.all_objects.get(source_uuid=source)
        assert resort.retired_reason == "CLOSED"
        # The index reads all_objects, so the next pull finds it unchanged.
        assert (
            apply_reference_resort(retired, commit=True, index=ReferenceIndex.load())
            == UNCHANGED
        )

        apply_reference_resort(
            self._item(source), commit=True, index=ReferenceIndex.load()
        )
        assert Resort.objects.filter(source_uuid=source).exists()

    def test_a_retired_resort_still_holds_its_slug(self) -> None:
        """A recreated resort waits for the retired one's tombstone (SlugTaken)."""
        MicroRegionFactory.create(region_id="CH-4115")
        ResortFactory.create(slug="aigle", source_uuid=uuid.uuid4(), retired=True)
        with pytest.raises(SlugTaken):
            apply_reference_resort(
                self._item(uuid.uuid4()), commit=True, index=ReferenceIndex.load()
            )


@pytest.mark.django_db
class TestCuratedResorts:
    """SNOW-1510: v2 carries ``curated``; a document without it is curated."""

    def _item(self, source: uuid.UUID, **fields: Any) -> dict[str, Any]:
        """Return a v2 resort item for Valloire in CH-4115."""
        return {
            "uuid": str(source),
            "slug": "valloire",
            "document": {
                "fields": {"name": "Valloire", **fields},
                "region": "CH-4115",
            },
        }

    def test_an_uncurated_document_lists_the_resort(self) -> None:
        """``curated: false`` reaches the row, and a re-pull is unchanged."""
        MicroRegionFactory.create(region_id="CH-4115")
        source = uuid.uuid4()
        item = self._item(source, curated=False)

        apply_reference_resort(item, commit=True, index=ReferenceIndex.load())

        assert Resort.objects.get(source_uuid=source).curated is False
        assert (
            apply_reference_resort(item, commit=True, index=ReferenceIndex.load())
            == UNCHANGED
        )

    def test_a_document_without_the_field_is_curated(self) -> None:
        """A document from before SNOW-1510 curates a row listed here."""
        MicroRegionFactory.create(region_id="CH-4115")
        source = uuid.uuid4()
        apply_reference_resort(
            self._item(source, curated=False),
            commit=True,
            index=ReferenceIndex.load(),
        )

        apply_reference_resort(
            self._item(source), commit=True, index=ReferenceIndex.load()
        )

        assert Resort.objects.get(source_uuid=source).curated is True
