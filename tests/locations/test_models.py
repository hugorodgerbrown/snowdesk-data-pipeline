"""
tests/locations/test_models.py — Tests for the Location and ResortLocation models.

Covers:
  - Factories produce valid instances via .create().
  - to_string() / __str__() for a named, an anonymous and an unresolved row.
  - Meta.ordering.
  - LocationQuerySet.named() / .anonymous() / .unresolved() / .active().
  - SNOW-1608: a listed place — public, not fetched, in places() until a
    resort pins it; place_region / place_country.
  - The sharing the M2M exists for: one location referenced by four
    resorts, holding a different role in each.
  - PROTECT on ResortLocation.location and CASCADE on .resort.
  - unique_together (resort, location).
  - three_word_address: the 30-day licence cap on the what3words cache.
  - WGS-84 range guards (SNOW-714), which reach every pin and report.
  - SNOW-1609: Location.osm_id / alt_names, and the PlaceCandidate model kit
    (factory, to_string, ordering, queryset).
  - SNOW-1610: the PlaceSuggestion model kit and its three partial unique
    constraints.
  - SNOW-1726: an SLF snow station's point — public, fetched, never a
    place or an orphan — and Location.forecast_point.
"""

import datetime
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.utils import timezone
from freezegun import freeze_time

from apps.locations.models import (
    Location,
    PlaceCandidate,
    PlaceSuggestion,
    ResortLocation,
)
from tests.factories import (
    FavouriteFactory,
    FieldObservationFactory,
    LocationFactory,
    MajorRegionFactory,
    MicroRegionFactory,
    PlaceCandidateFactory,
    PlaceSuggestionFactory,
    ResortFactory,
    ResortLocationFactory,
    SnowStationFactory,
    SubRegionFactory,
    TripFactory,
    UserFactory,
)


@pytest.mark.django_db
class TestLocationCoordinateConstraints:
    """DB check constraints reject an out-of-range coordinate (SNOW-714).

    Belt-and-braces for a write path that bypasses the view-layer
    validators. They moved here from ``Favourite`` and ``FieldObservation``,
    so a pin or a report with a bad coordinate is refused through its
    Location.
    """

    @pytest.mark.parametrize(
        ("latitude", "longitude"),
        [(90.5, 7.0), (-90.5, 7.0), (46.0, 180.5), (46.0, -180.5)],
    )
    def test_out_of_range_is_refused(self, latitude: float, longitude: float) -> None:
        """Beyond WGS-84 bounds on either axis raises IntegrityError."""
        with pytest.raises(IntegrityError), transaction.atomic():
            LocationFactory.create(latitude=latitude, longitude=longitude)

    def test_the_bounds_themselves_are_accepted(self) -> None:
        """The inclusive edges are valid places."""
        LocationFactory.create(latitude=90.0, longitude=-180.0)
        LocationFactory.create(latitude=-90.0, longitude=180.0)

    def test_a_pin_and_a_report_are_guarded_through_their_location(self) -> None:
        """The guard reaches a Favourite and a FieldObservation too."""
        with pytest.raises(IntegrityError), transaction.atomic():
            FavouriteFactory.create(latitude=999.0)
        with pytest.raises(IntegrityError), transaction.atomic():
            FieldObservationFactory.create(longitude=999.0)


@pytest.mark.django_db
class TestLocationModel:
    """Location — the domain primitive every place reaches."""

    def test_factory_creates_valid_instance(self) -> None:
        """The factory produces a persisted, curated location."""
        location = LocationFactory.create()
        assert location.pk is not None
        assert location.name
        assert location.kind == Location.KIND.PEAK

    def test_short_id_is_minted_by_default(self) -> None:
        """Every creation path gets an eleven-character opaque id (SNOW-797).

        The default lives on the field, following ``BaseModel.uuid``, so
        a bare ``Location.objects.create()`` cannot produce a row without
        one — that is the guarantee the field default exists to give.
        """
        location = Location.objects.create(latitude=46.1, longitude=7.4)
        assert location.short_id is not None
        assert len(location.short_id) == 11
        assert location.short_id != str(location.pk)

    def test_short_ids_are_distinct_per_row(self) -> None:
        """Two rows never share a short id."""
        ids = {LocationFactory.create().short_id for _ in range(5)}
        assert len(ids) == 5

    def test_short_id_is_unique_at_the_database(self) -> None:
        """The unique constraint is the backstop behind the default."""
        location = LocationFactory.create()
        with pytest.raises(IntegrityError):
            LocationFactory.create(short_id=location.short_id)

    def test_get_absolute_url_is_the_weather_page_keyed_on_short_id(self) -> None:
        """The weather page is the location's document — no pk in its URL.

        The "no pk" half asserts on the URL's own SEGMENT rather than
        searching the whole string for the pk. A substring test flaked
        roughly one run in three: the pk of the first row in a fresh test
        database is ``1``, and a token drawn from a 64-character alphabet
        contains a given digit often — so ``"1" not in
        "/weather/fSYFEn1-8IA/"`` failed on a URL that is entirely correct.
        """
        location = LocationFactory.create()
        assert location.get_absolute_url() == f"/weather/{location.short_id}/"
        segment = location.get_absolute_url().rstrip("/").rsplit("/", 1)[1]
        assert segment == location.short_id
        assert segment != str(location.pk)

    def test_get_absolute_url_is_empty_without_a_short_id(self) -> None:
        """An unsaved row's blank id has no page (SNOW-810).

        The column is NOT NULL since SNOW-1400, but a caller can still hold
        an instance whose id is blank. Reversing on it raises
        ``NoReverseMatch``, which is a 500 on every surface that links to a
        location; the empty string is the answer a caller can act on.
        """
        location = LocationFactory.create()
        location.short_id = ""
        assert location.get_absolute_url() == ""

    def test_unresolved_by_default(self) -> None:
        """A fresh location has no elevation.

        Resolving one needs an Open-Meteo call, which cannot ride on a
        save, so it is filled out-of-band.
        """
        location = LocationFactory.create()
        assert location.elevation_m is None

    def test_anonymous_trait_carries_no_name_or_kind(self) -> None:
        """A location minted from user data carries neither name nor kind.

        Naming is a curation act — SNOW-704 and SNOW-709 mint rows like
        this, and they must not become curated places by accident.
        """
        location = LocationFactory.create(anonymous=True)
        assert location.name == ""
        assert location.kind == ""

    def test_to_string_named_and_resolved(self) -> None:
        """A fully curated location renders name, kind, coordinate, elevation."""
        location = LocationFactory.create(
            name="Mont Fort",
            kind=Location.KIND.PEAK,
            latitude=46.10361,
            longitude=7.29889,
            elevation_m=3328.0,
        )
        assert location.to_string() == "Mont Fort (Peak) 46.10361,7.29889 @3328m"
        assert str(location) == location.to_string()

    def test_to_string_anonymous_is_the_coordinate(self) -> None:
        """An anonymous, unresolved location renders as its coordinate alone.

        The coordinate is the only thing every location has.
        """
        location = LocationFactory.create(
            anonymous=True, latitude=46.0961, longitude=7.2286
        )
        assert location.to_string() == "46.09610,7.22860"

    def test_to_string_omits_elevation_when_unresolved(self) -> None:
        """An unresolved location renders no elevation rather than a zero."""
        location = LocationFactory.create(name="Attelas", kind=Location.KIND.MID)
        assert "@" not in location.to_string()
        assert location.to_string().startswith("Attelas (Mid-mountain)")

    def test_ordering_is_newest_first(self) -> None:
        """Meta.ordering puts the most recently created row first."""
        first = LocationFactory.create()
        second = LocationFactory.create()
        assert list(Location.objects.all())[:2] == [second, first]


@pytest.mark.django_db
class TestLocationThreeWordAddress:
    """A stored address never expires (SNOW-861, reversing SNOW-840).

    ``three_word_address`` is the only reader of the ``what3words``
    column. It enforced a 30-day licence ceiling until that ceiling turned
    out to govern ``convert-to-coordinates`` rather than an address derived
    from our own pin, so what is left to test is that age is irrelevant and
    that the unresolved states both normalise to None.
    """

    def test_returns_none_when_never_resolved(self) -> None:
        """No address is the state every row starts in."""
        location = LocationFactory.create()
        assert location.three_word_address is None

    def test_returns_none_when_the_column_is_empty(self) -> None:
        """``""`` and None both mean "not resolved yet".

        The column is nullable AND blankable, so a fixture, a data repair
        or a form can produce the empty string where the service writes
        None. One reader normalising both is the whole remaining job.
        """
        location = LocationFactory.create(what3words="")
        assert location.three_word_address is None

    def test_returns_the_address_with_no_stamp(self) -> None:
        """The stamp is provenance, not a precondition.

        ``fill_what3words`` writes both columns together, but a row that
        somehow carries words and no stamp is still showable — there is no
        longer anything the stamp gates.
        """
        location = LocationFactory.create(what3words="filled.count.soap")
        assert location.three_word_address == "filled.count.soap"

    @freeze_time("2026-03-01T12:00:00+00:00")
    def test_returns_the_address_long_past_the_old_thirty_days(self) -> None:
        """THE REGRESSION THIS TICKET EXISTS FOR.

        Fourteen months old. Under SNOW-840 this returned None and the
        trip dropped back to a coordinate pair on the list and offline.
        The square has not moved in the meantime, so neither has the
        address.
        """
        location = LocationFactory.create(
            what3words="filled.count.soap",
            what3words_fetched_at=datetime.datetime(
                2025, 1, 1, 12, 0, tzinfo=datetime.UTC
            ),
        )
        assert location.three_word_address == "filled.count.soap"

    def test_the_stored_value_carries_no_prefix(self) -> None:
        """The ``///`` is presentation and belongs to the template."""
        location = LocationFactory.create(
            what3words="filled.count.soap",
            what3words_fetched_at=timezone.now(),
        )
        address = location.three_word_address
        assert address is not None
        assert not address.startswith("/")


@pytest.mark.django_db
class TestLocationQuerySet:
    """LocationQuerySet — named / anonymous / unresolved."""

    def test_named_excludes_anonymous_rows(self) -> None:
        """named() is the curated estate; anonymous() is its complement."""
        curated = LocationFactory.create(name="Mont Fort")
        minted = LocationFactory.create(anonymous=True)

        assert curated in Location.objects.named()
        assert minted not in Location.objects.named()
        assert minted in Location.objects.anonymous()
        assert curated not in Location.objects.anonymous()

    def test_named_and_anonymous_partition_the_table(self) -> None:
        """Every row is in exactly one of named() and anonymous()."""
        LocationFactory.create(name="Mont Fort")
        LocationFactory.create(anonymous=True)

        named = set(Location.objects.named())
        anonymous = set(Location.objects.anonymous())

        assert named | anonymous == set(Location.objects.all())
        assert named & anonymous == set()

    def test_reference_data_is_the_rows_carrying_a_source_uuid(self) -> None:
        """SNOW-1253: the line is the service's uuid, not a name.

        A user can name a favourite, so a named row is not necessarily
        reference data, and an unnamed region centre can be.
        """
        import uuid

        station = LocationFactory.create(anonymous=True, source_uuid=uuid.uuid4())
        named_pin = LocationFactory.create(name="My spot")

        assert list(Location.objects.reference_data()) == [station]
        assert named_pin in Location.objects.named()

    def test_unresolved_selects_rows_with_no_elevation(self) -> None:
        """unresolved() is exactly the rows still missing an elevation."""
        missing = LocationFactory.create()
        done = LocationFactory.create(resolved=True)

        unresolved = set(Location.objects.unresolved())
        assert unresolved == {missing}
        assert done not in unresolved


@pytest.mark.django_db
class TestResortLocationSharing:
    """The sharing the many-to-many exists for."""

    def test_one_location_is_shared_by_four_resorts(self) -> None:
        """Mont Fort is one row that four resorts reference.

        The case the model exists for: the resort sheet currently records
        3330 as a scalar copied into four unrelated rows, which is real
        data stored as a coincidence.
        """
        mont_fort = LocationFactory.create(name="Mont Fort", kind=Location.KIND.PEAK)
        for name in ("Verbier", "Nendaz", "Veysonnaz", "Thyon"):
            ResortLocationFactory.create(
                resort=ResortFactory.create(name=name),
                location=mont_fort,
                role=ResortLocation.ROLE.TOP,
            )

        assert mont_fort.resort_locations.count() == 4
        assert Location.objects.filter(name="Mont Fort").count() == 1

    def test_one_location_holds_different_roles_for_different_resorts(self) -> None:
        """The same point is the top of one resort and the mid of another.

        This is why role lives on the through model rather than on the
        location, and why kind and role are not duplicates: Attelas is a
        mid-mountain place, and that is fixed, but what it is *to a resort*
        depends on the resort.
        """
        attelas = LocationFactory.create(name="Attelas", kind=Location.KIND.MID)
        small = ResortLocationFactory.create(
            location=attelas, role=ResortLocation.ROLE.TOP
        )
        verbier = ResortLocationFactory.create(
            location=attelas, role=ResortLocation.ROLE.MID
        )

        assert small.role == ResortLocation.ROLE.TOP
        assert verbier.role == ResortLocation.ROLE.MID
        assert small.location == verbier.location

    def test_same_resort_and_location_cannot_be_linked_twice(self) -> None:
        """unique_together rejects a duplicate link."""
        link = ResortLocationFactory.create()
        with pytest.raises(IntegrityError):
            ResortLocationFactory.create(
                resort=link.resort,
                location=link.location,
                role=ResortLocation.ROLE.BASE,
            )

    def test_to_string_names_both_ends_and_the_role(self) -> None:
        """to_string() reads resort -> location [ROLE]."""
        link = ResortLocationFactory.create(
            resort=ResortFactory.create(name="Verbier"),
            location=LocationFactory.create(
                name="Mont Fort",
                kind=Location.KIND.PEAK,
                latitude=46.10361,
                longitude=7.29889,
                elevation_m=3328.0,
            ),
            role=ResortLocation.ROLE.TOP,
        )
        # Resort.to_string() carries its region id, so build the expectation
        # from the resort rather than hard-coding a second model's format.
        assert link.to_string() == (
            f"{link.resort} -> Mont Fort (Peak) 46.10361,7.29889 @3328m [TOP]"
        )
        assert str(link) == link.to_string()

    def test_primary_selects_the_link_the_resort_leads_with(self) -> None:
        """primary() returns only the flagged link."""
        resort = ResortFactory.create()
        village = ResortLocationFactory.create(
            resort=resort, role=ResortLocation.ROLE.BASE, is_primary=True
        )
        ResortLocationFactory.create(resort=resort, role=ResortLocation.ROLE.TOP)

        assert list(resort.resort_locations.primary()) == [village]


@pytest.mark.django_db
class TestResortLocationDeletion:
    """PROTECT on location, CASCADE on resort."""

    def test_location_referenced_by_a_resort_cannot_be_deleted(self) -> None:
        """Deleting a shared location is refused while any link remains.

        Mont Fort must survive Verbier being deleted while Nendaz,
        Veysonnaz and Thyon still reference it.
        """
        link = ResortLocationFactory.create()
        with pytest.raises(ProtectedError):
            link.location.delete()

    def test_location_is_deletable_once_every_link_is_gone(self) -> None:
        """PROTECT is a live-reference guard, not a permanent one."""
        link = ResortLocationFactory.create()
        location = link.location
        link.delete()
        location.delete()
        assert not Location.objects.filter(pk=location.pk).exists()

    def test_deleting_a_resort_removes_its_links_and_keeps_the_location(self) -> None:
        """CASCADE clears the resort's own links; the shared place survives."""
        mont_fort = LocationFactory.create(name="Mont Fort")
        verbier = ResortFactory.create(name="Verbier")
        ResortLocationFactory.create(resort=verbier, location=mont_fort)
        ResortLocationFactory.create(
            resort=ResortFactory.create(name="Nendaz"), location=mont_fort
        )

        verbier.delete()

        assert Location.objects.filter(pk=mont_fort.pk).exists()
        assert mont_fort.resort_locations.count() == 1


@pytest.mark.django_db
class TestLocationQuerySetActive:
    """Tests for ``LocationQuerySet.active()`` — what costs money to fetch.

    The set this returns is the set that costs money: one Open-Meteo call
    per row, four times a day.

    Since 2026-10-28 it is the curated estate and nothing else: Snowdesk
    decides where a forecast is fetched, because Snowdesk pays for it. It
    holds the same rows as ``public()`` by policy, so the tests below pin
    down what may NOT buy a fetch: a favourite, a trip's meeting point and
    a field report.
    """

    def test_a_resort_location_is_active(self) -> None:
        """A place a resort points at is public and gets a forecast."""
        link = ResortLocationFactory.create()

        assert list(Location.objects.active()) == [link.location]

    def test_a_region_centroid_is_active(self) -> None:
        """A micro-region's centroid is how a region gets weather at all."""
        location = LocationFactory.create(anonymous=True)
        MicroRegionFactory.create(centroid_location=location)

        assert list(Location.objects.active()) == [location]

    def test_a_favourited_location_is_excluded(self) -> None:
        """A saved pin borrows the nearest curated forecast; it buys none.

        Until 2026-10-28 every favourite was fetched, so the bill grew with
        every user who dropped a pin.
        """
        FavouriteFactory.create()

        assert list(Location.objects.active()) == []

    def test_an_upcoming_trips_meeting_point_is_excluded(self) -> None:
        """A trip borrows the forecast nearest its meeting point, too.

        SNOW-1217 fetched an upcoming trip's meeting point; the trip page
        now reads the nearest curated point instead.
        """
        today = timezone.localdate()
        ahead = TripFactory.create(date=today + datetime.timedelta(days=3))
        on_the_day = TripFactory.create(date=today)

        active = set(Location.objects.active())

        assert ahead.meeting_point not in active
        assert on_the_day.meeting_point not in active

    def test_active_is_fetched(self) -> None:
        """What we pay to fetch is exactly the curated estate (SNOW-1608)."""
        ResortLocationFactory.create()
        FavouriteFactory.create()
        TripFactory.create(date=timezone.localdate())
        LocationFactory.create(place=True)

        assert set(Location.objects.active()) == set(Location.objects.fetched())
        assert set(Location.objects.fetched()) < set(Location.objects.public())

    def test_an_observation_only_location_is_excluded(self) -> None:
        """A field report must never mint a billable forecast.

        This is the assertion the ticket asks for in place of a comment. A
        report is a user saying "this happened here", not a request to
        watch the spot — and including it would also let a private report
        raise a forecast panel on a public surface.
        """
        observation = FieldObservationFactory.create()

        assert observation.location is not None
        assert list(Location.objects.active()) == []

    def test_an_unreferenced_location_is_excluded(self) -> None:
        """A location nothing points at is not worth an upstream call."""
        LocationFactory.create()

        assert list(Location.objects.active()) == []

    def test_a_location_reachable_two_ways_appears_once(self) -> None:
        """A resort's village that someone has also saved is fetched once.

        Without ``.distinct()`` the joins multiply and the location is
        billed twice per run.
        """
        location = LocationFactory.create()
        ResortLocationFactory.create(location=location)
        FavouriteFactory.create(location=location)

        assert list(Location.objects.active()) == [location]

    def test_an_observation_at_an_otherwise_active_location_is_still_active(
        self,
    ) -> None:
        """The exclusion is of observation-ONLY locations, not of observations.

        A field report dropped on a resort's village must not remove that
        village from the fetch — the report is simply not what makes it
        active.
        """
        link = ResortLocationFactory.create()
        FieldObservationFactory.create(location=link.location)

        assert list(Location.objects.active()) == [link.location]


@pytest.mark.django_db
class TestLocationQuerySetPublic:
    """Tests for ``LocationQuerySet.public()`` — what anyone may see.

    SNOW-761's map weather feed renders this set. The boundary that matters
    is a favourite: it is one person's private pin and must never reach
    here.
    """

    def test_a_resort_location_is_public(self) -> None:
        """A place a resort points at is already on a public page."""
        link = ResortLocationFactory.create()

        assert list(Location.objects.public()) == [link.location]

    def test_a_region_centroid_is_public(self) -> None:
        """A region's centroid represents the region, not a person."""
        location = LocationFactory.create(anonymous=True)
        MicroRegionFactory.create(centroid_location=location)

        assert list(Location.objects.public()) == [location]

    def test_a_favourite_only_location_is_NOT_public(self) -> None:
        """The privacy boundary — a saved pin must not reach a public feed.

        A favourite is one person's private place. Publishing it would put
        that person's saved location, and its coordinates, on a map every
        visitor can read. The pre-SNOW-762 forecast feed excluded
        favourite-only points for this reason; this assertion is what keeps
        the rebuilt feed honest.
        """
        FavouriteFactory.create()

        assert list(Location.objects.public()) == []

    def test_an_observation_only_location_is_not_public(self) -> None:
        """A field report is not a curation act either."""
        observation = FieldObservationFactory.create()

        assert observation.location is not None
        assert list(Location.objects.public()) == []

    def test_a_location_reachable_two_ways_appears_once(self) -> None:
        """A resort's village that is also a region centroid joins twice."""
        location = LocationFactory.create()
        ResortLocationFactory.create(location=location)
        MicroRegionFactory.create(centroid_location=location)

        assert list(Location.objects.public()) == [location]


@pytest.mark.django_db
class TestLocationQuerySetVisibleTo:
    """Tests for ``LocationQuerySet.visible_to()`` — what one reader may open.

    ``public()`` widened by the reader's OWN favourites, and nobody
    else's (SNOW-783). The favourite card links to the forecast page for
    the pin it describes, and that pin is private by construction — so
    the owner must get through while a stranger must not.
    """

    def test_a_public_location_is_visible_to_anyone(self) -> None:
        """The curated estate needs no account."""
        link = ResortLocationFactory.create()

        assert list(Location.objects.visible_to(AnonymousUser())) == [link.location]

    def test_my_own_favourite_pin_is_visible_to_me(self) -> None:
        """The owner following their card's forecast link gets through."""
        owner = UserFactory.create()
        favourite = FavouriteFactory.create(user=owner)

        assert favourite.location in Location.objects.visible_to(owner)

    def test_someone_elses_favourite_pin_is_not_visible_to_me(self) -> None:
        """The privacy contract is about strangers, and it holds."""
        favourite = FavouriteFactory.create(user=UserFactory.create())
        stranger = UserFactory.create()

        assert favourite.location not in Location.objects.visible_to(stranger)
        assert favourite.location not in Location.objects.visible_to(AnonymousUser())

    def test_it_never_widens_beyond_public_and_my_own_pins(self) -> None:
        """A reader sees the curated estate and their own pins, nothing else.

        Until 2026-10-28 this was "never beyond ``active()``", which held
        because every favourite was fetched. A pin is no longer fetched, so
        its own page keeps only the rows recorded before then; the live
        forecast a pin shows is borrowed from a ``public()`` point.
        """
        owner = UserFactory.create()
        mine = FavouriteFactory.create(user=owner)
        FavouriteFactory.create()
        ResortLocationFactory.create()
        FieldObservationFactory.create()

        visible = set(Location.objects.visible_to(owner))
        assert visible == set(Location.objects.public()) | {mine.location}

    def test_a_location_reachable_two_ways_appears_once(self) -> None:
        """A curated place the reader has also favourited joins twice."""
        owner = UserFactory.create()
        location = LocationFactory.create()
        ResortLocationFactory.create(location=location)
        FavouriteFactory.create(user=owner, location=location)

        assert list(Location.objects.visible_to(owner)) == [location]


@pytest.mark.django_db
class TestMoveTo:
    """Location.move_to — the one copy of the pin-move rule (SNOW-845)."""

    def _resolved(self) -> Location:
        """Return a location holding a height and a three word address."""
        return LocationFactory.create(
            latitude=46.1,
            longitude=7.3,
            elevation_m=1500.0,
            what3words="filled.count.soap",
            what3words_fetched_at=timezone.now(),
        )

    def test_a_move_clears_every_derived_value(self) -> None:
        """Height, address and its timestamp all go; the fields are returned."""
        location = self._resolved()

        fields = location.move_to(46.2, 7.4)

        assert (location.latitude, location.longitude) == (46.2, 7.4)
        assert location.elevation_m is None
        assert location.what3words is None
        assert location.what3words_fetched_at is None
        assert sorted(fields) == sorted(
            [
                "latitude",
                "longitude",
                "elevation_m",
                "what3words",
                "what3words_fetched_at",
            ]
        )

    def test_the_same_coordinate_touches_nothing(self) -> None:
        """An unmoved pin returns [] and keeps every value."""
        location = self._resolved()

        assert location.move_to(46.1, 7.3) == []
        assert location.elevation_m == 1500.0
        assert location.what3words == "filled.count.soap"
        assert location.what3words_fetched_at is not None

    def test_moved_overrides_the_self_comparison(self) -> None:
        """A caller's own decision wins, in both directions."""
        moved = self._resolved()
        assert moved.move_to(46.1, 7.3, moved=True) != []
        assert moved.what3words is None

        unmoved = self._resolved()
        assert unmoved.move_to(46.9, 7.9, moved=False) == []
        assert (unmoved.latitude, unmoved.longitude) == (46.1, 7.3)
        assert unmoved.what3words == "filled.count.soap"

    def test_keep_elevation_keeps_only_the_height(self) -> None:
        """A height set by hand in the same save survives; the address does not."""
        location = self._resolved()

        fields = location.move_to(46.2, 7.4, keep_elevation=True)

        assert location.elevation_m == 1500.0
        assert location.what3words is None
        assert "elevation_m" not in fields

    def test_nothing_is_saved(self) -> None:
        """The caller saves; the database still holds the old pin."""
        location = self._resolved()

        location.move_to(46.2, 7.4)

        stored = Location.objects.values("latitude", "what3words").get(pk=location.pk)
        assert stored == {"latitude": 46.1, "what3words": "filled.count.soap"}


_SQUARE = {
    "type": "Polygon",
    "coordinates": [[[7.0, 46.0], [7.5, 46.0], [7.5, 46.5], [7.0, 46.5], [7.0, 46.0]]],
}


@pytest.mark.django_db
class TestListedPlace:
    """A listed place (SNOW-1608): public, searchable, never fetched."""

    def test_a_listed_place_is_public_but_not_fetched(self) -> None:
        """Anyone may see it; nobody pays to fetch it."""
        place = LocationFactory.create(place=True)

        assert place in Location.objects.public()
        assert place not in Location.objects.fetched()
        assert place not in Location.objects.active()
        assert list(Location.objects.places()) == [place]
        assert place.is_place

    def test_a_place_a_resort_pins_is_fetched_and_leaves_places(self) -> None:
        """Curated into a resort, the row buys a fetch and is no longer a place."""
        place = LocationFactory.create(place=True)
        ResortFactory.create(location=place)

        assert place in Location.objects.fetched()
        assert place not in Location.objects.places()
        assert list(Location.objects.public()) == [place]
        place.refresh_from_db()
        assert place.listed is True
        assert not place.is_place

    def test_a_place_linked_to_a_resort_leaves_places(self) -> None:
        """A resort link curates it as a pin does."""
        place = LocationFactory.create(place=True)
        ResortLocationFactory.create(location=place)

        assert place not in Location.objects.places()

    def test_an_unlisted_named_orphan_is_not_public(self) -> None:
        """A name alone lists nothing: ``listed`` is explicit."""
        named = LocationFactory.create(kind=Location.KIND.VILLAGE)

        assert named not in Location.objects.public()
        assert named not in Location.objects.places()

    def test_a_place_is_visible_to_anyone(self) -> None:
        """A visitor and a signed-in reader may both open a place's page."""
        place = LocationFactory.create(place=True)

        assert place in Location.objects.visible_to(AnonymousUser())
        assert place in Location.objects.visible_to(UserFactory.create())

    def test_a_listed_row_is_never_an_orphan(self) -> None:
        """``prune_orphan_locations`` never collects a listed row."""
        place = LocationFactory.create(place=True, name="")

        assert place not in Location.objects.orphaned()

    def test_place_country_is_the_regions(self) -> None:
        """The country is read from the region the point lies in."""
        major = MajorRegionFactory.create(prefix="CH-4", country="ch")
        subregion = SubRegionFactory.create(prefix="CH-41", major=major)
        region = MicroRegionFactory.create(
            region_id="CH-4115", subregion=subregion, boundary=_SQUARE
        )
        place = LocationFactory.create(place=True, latitude=46.2, longitude=7.2)

        assert place.place_region() == region
        assert place.place_country == "CH"

    def test_place_country_is_empty_outside_coverage(self) -> None:
        """A point in no region has no country to read."""
        place = LocationFactory.create(place=True, latitude=60.0, longitude=20.0)

        assert place.place_region() is None
        assert place.place_country == ""


@pytest.mark.django_db
class TestLocationOsmColumns:
    """``osm_id`` and ``alt_names`` on a place (SNOW-1609)."""

    def test_defaults_are_null_and_an_empty_list(self) -> None:
        """A row from anywhere but the candidate list carries neither."""
        location = LocationFactory.create()

        location.refresh_from_db()
        assert location.osm_id is None
        assert location.alt_names == []

    def test_many_rows_may_carry_no_osm_id(self) -> None:
        """Unique only when set: nulls do not collide."""
        LocationFactory.create()
        LocationFactory.create()

        assert Location.objects.filter(osm_id__isnull=True).count() == 2

    def test_an_osm_id_is_unique_when_set(self) -> None:
        """One OSM element lists one place."""
        LocationFactory.create(osm_id="node/1")

        with pytest.raises(IntegrityError), transaction.atomic():
            LocationFactory.create(osm_id="node/1")


@pytest.mark.django_db
class TestPlaceCandidate:
    """The PlaceCandidate model kit (SNOW-1609)."""

    def test_factory_creates_a_pending_village(self) -> None:
        """The factory's default is a village waiting for review."""
        candidate = PlaceCandidateFactory.create()

        assert candidate.pk is not None
        assert candidate.status == PlaceCandidate.STATUS.PENDING
        assert candidate.settlement == PlaceCandidate.SETTLEMENT.VILLAGE
        assert candidate.location is None

    def test_to_string(self) -> None:
        """Name, OSM id, settlement, status and score."""
        candidate = PlaceCandidateFactory.create(
            name="Bruson", osm_id="node/123", match_score=12
        )

        assert candidate.to_string() == "Bruson node/123 (Village) [PENDING 12]"
        assert str(candidate) == candidate.to_string()

    def test_osm_id_is_unique(self) -> None:
        """The upsert key is unique."""
        PlaceCandidateFactory.create(osm_id="node/9")

        with pytest.raises(IntegrityError), transaction.atomic():
            PlaceCandidateFactory.create(osm_id="node/9")

    def test_ordering_is_newest_first(self) -> None:
        """Meta.ordering is ``-created_at``."""
        older = PlaceCandidateFactory.create()
        newer = PlaceCandidateFactory.create()
        PlaceCandidate.objects.filter(pk=older.pk).update(
            created_at=timezone.now() - datetime.timedelta(days=1)
        )

        assert list(PlaceCandidate.objects.all()) == [newer, older]

    def test_pending_and_excluded(self) -> None:
        """``pending()`` is the queue; ``excluded()`` the 90+ matches."""
        pending = PlaceCandidateFactory.create()
        matched = PlaceCandidateFactory.create(status=PlaceCandidate.STATUS.MATCHED)
        PlaceCandidateFactory.create(status=PlaceCandidate.STATUS.DROPPED)

        assert list(PlaceCandidate.objects.pending()) == [pending]
        assert list(PlaceCandidate.objects.excluded()) == [matched]

    def test_in_region_reads_micro_sub_and_major_ids(self) -> None:
        """A micro-, sub- or major-region id selects the candidates under it."""
        inside = PlaceCandidateFactory.create(
            micro_region=MicroRegionFactory.create(region_id="CH-4115")
        )
        PlaceCandidateFactory.create(
            micro_region=MicroRegionFactory.create(region_id="CH-1111")
        )

        for region_id in ("CH-4115", "ch-41", "CH-4"):
            assert list(PlaceCandidate.objects.in_region(region_id)) == [inside]


@pytest.mark.django_db
class TestPlaceSuggestion:
    """The PlaceSuggestion model kit and its constraints (SNOW-1610)."""

    def test_factory_creates_an_open_suggestion_for_a_place(self) -> None:
        """The factory's default is an open lifts suggestion for a listed place."""
        suggestion = PlaceSuggestionFactory.create()

        assert suggestion.status == PlaceSuggestion.STATUS.OPEN
        assert suggestion.field == PlaceSuggestion.FIELD.LIFTS
        assert suggestion.location.listed is True
        assert suggestion.user is not None

    def test_to_string(self) -> None:
        """Place, fact and value, then the status; a removal has no value."""
        place = LocationFactory.create(place=True, name="Bruson")
        lifts = PlaceSuggestionFactory.create(location=place, value="12")
        removal = PlaceSuggestionFactory.create(
            location=place, field=PlaceSuggestion.FIELD.REMOVAL, value=""
        )

        assert lifts.to_string() == "Bruson: Lifts = 12 [OPEN]"
        assert removal.to_string() == "Bruson: Not a ski village [OPEN]"
        assert str(lifts) == lifts.to_string()

    def test_ordering_is_newest_first(self) -> None:
        """Meta.ordering is ``-created_at``."""
        older = PlaceSuggestionFactory.create()
        newer = PlaceSuggestionFactory.create()
        PlaceSuggestion.objects.filter(pk=older.pk).update(
            created_at=timezone.now() - datetime.timedelta(days=1)
        )

        assert list(PlaceSuggestion.objects.all()) == [newer, older]

    def test_open_checked_since_and_for_place(self) -> None:
        """The queryset's four filters."""
        place = LocationFactory.create(place=True)
        opened = PlaceSuggestionFactory.create(location=place)
        checked = PlaceSuggestionFactory.create(
            location=place,
            field=PlaceSuggestion.FIELD.TOP_HEIGHT,
            status=PlaceSuggestion.STATUS.CHECKED,
        )
        elsewhere = PlaceSuggestionFactory.create(
            status=PlaceSuggestion.STATUS.REJECTED
        )
        PlaceSuggestion.objects.filter(pk=elsewhere.pk).update(
            created_at=timezone.now() - datetime.timedelta(days=2)
        )

        assert list(PlaceSuggestion.objects.open()) == [opened]
        assert list(PlaceSuggestion.objects.checked()) == [checked]
        assert set(PlaceSuggestion.objects.for_place(place)) == {opened, checked}
        since = PlaceSuggestion.objects.since(
            timezone.now() - datetime.timedelta(days=1)
        )
        assert set(since) == {opened, checked}

    def test_one_open_suggestion_per_reader_place_and_field(self) -> None:
        """A second open one for the same fact is refused; a rejected one is not."""
        first = PlaceSuggestionFactory.create()
        PlaceSuggestionFactory.create(
            location=first.location,
            user=first.user,
            status=PlaceSuggestion.STATUS.REJECTED,
        )

        with pytest.raises(IntegrityError), transaction.atomic():
            PlaceSuggestionFactory.create(location=first.location, user=first.user)

    def test_one_checked_value_per_place_and_field(self) -> None:
        """Two readers' values for one fact cannot both be checked."""
        first = PlaceSuggestionFactory.create(status=PlaceSuggestion.STATUS.CHECKED)

        with pytest.raises(IntegrityError), transaction.atomic():
            PlaceSuggestionFactory.create(
                location=first.location, status=PlaceSuggestion.STATUS.CHECKED
            )

    def test_one_removal_per_reader_and_place_whatever_its_status(self) -> None:
        """A rejected "Not a ski village?" still uses the reader's one."""
        first = PlaceSuggestionFactory.create(
            field=PlaceSuggestion.FIELD.REMOVAL,
            value="",
            status=PlaceSuggestion.STATUS.REJECTED,
        )

        with pytest.raises(IntegrityError), transaction.atomic():
            PlaceSuggestionFactory.create(
                location=first.location,
                user=first.user,
                field=PlaceSuggestion.FIELD.REMOVAL,
                value="",
            )

    def test_deleting_a_place_deletes_its_suggestions(self) -> None:
        """CASCADE on ``location``."""
        suggestion = PlaceSuggestionFactory.create()

        suggestion.location.delete()

        assert not PlaceSuggestion.objects.exists()

    def test_deleting_the_sender_keeps_a_checked_fact(self) -> None:
        """SET_NULL on ``user``: the value stays, the sender goes."""
        suggestion = PlaceSuggestionFactory.create(
            status=PlaceSuggestion.STATUS.CHECKED
        )
        assert suggestion.user is not None

        suggestion.user.delete()

        suggestion.refresh_from_db()
        assert suggestion.user is None


@pytest.mark.django_db
class TestUncuratedResortPoints:
    """SNOW-1510: an uncurated resort's points are public but never fetched."""

    def test_an_uncurated_resort_pin_is_public_but_not_fetched(self) -> None:
        """Anyone may see the pin; nobody pays to fetch it."""
        pin = LocationFactory.create(anonymous=True)
        ResortFactory.create(location=pin, curated=False)

        assert pin in Location.objects.public()
        assert pin not in Location.objects.fetched()
        assert pin not in Location.objects.active()

    def test_an_uncurated_resort_link_is_public_but_not_fetched(self) -> None:
        """A ResortLocation of an uncurated resort is not fetched either."""
        link = ResortLocationFactory.create(resort__curated=False)

        assert link.location in Location.objects.public()
        assert link.location in Location.objects.named()
        assert link.location not in Location.objects.fetched()

    def test_a_curated_resort_sharing_the_point_fetches_it(self) -> None:
        """A point a curated resort also reaches is fetched, once."""
        link = ResortLocationFactory.create(resort__curated=False)
        ResortLocationFactory.create(location=link.location)

        assert list(Location.objects.fetched()) == [link.location]

    def test_curating_the_resort_starts_the_fetch(self) -> None:
        """Flipping ``curated`` is the only change needed."""
        pin = LocationFactory.create(anonymous=True)
        resort = ResortFactory.create(location=pin, curated=False)

        resort.curated = True
        resort.save(update_fields=["curated"])

        assert pin in Location.objects.fetched()


@pytest.mark.django_db
class TestRequestedResortPoints:
    """SNOW-1628: a listed resort's point is fetched once a reader asks for it."""

    def test_a_requested_listed_resort_pin_is_fetched(self) -> None:
        """Stamping the pin puts it in fetched() and active()."""
        pin = LocationFactory.create(anonymous=True)
        ResortFactory.create(location=pin, curated=False)
        assert pin not in Location.objects.fetched()

        pin.weather_requested_at = timezone.now()
        pin.save()

        assert pin in Location.objects.fetched()
        assert pin in Location.objects.active()

    def test_a_requested_listed_resort_link_is_fetched(self) -> None:
        """A Base link the page shows is fetched once stamped."""
        link = ResortLocationFactory.create(resort__curated=False)
        link.location.weather_requested_at = timezone.now()
        link.location.save()

        assert link.location in Location.objects.fetched()

    def test_a_requested_point_no_resort_reaches_is_not_fetched(self) -> None:
        """A stamped listed place stays unfetched: only a resort's point counts."""
        place = LocationFactory.create(place=True, name="Bruson")
        place.weather_requested_at = timezone.now()
        place.save()

        assert place not in Location.objects.fetched()


@pytest.mark.django_db
class TestSnowStationPoints:
    """SNOW-1726: an SLF snow station's point is public, fetched and no place."""

    def test_a_station_point_is_public_and_fetched(self) -> None:
        """A station links a named point into both sets."""
        point = LocationFactory.create(name="Les Ruinettes", kind=Location.KIND.MID)
        assert point not in Location.objects.public()
        SnowStationFactory.create(location=point)

        assert point in Location.objects.public()
        assert point in Location.objects.fetched()
        assert point in Location.objects.active()
        assert point in Location.objects.visible_to(AnonymousUser())

    def test_a_listed_place_a_station_reaches_leaves_places(self) -> None:
        """A station curates a listed place as a resort pin does."""
        place = LocationFactory.create(place=True)
        SnowStationFactory.create(location=place)

        assert place not in Location.objects.places()
        assert not place.is_place

    def test_an_anonymous_station_point_is_never_an_orphan(self) -> None:
        """``prune_orphan_locations`` never collects a station's point."""
        point = LocationFactory.create(anonymous=True)
        SnowStationFactory.create(location=point)

        assert point not in Location.objects.orphaned()

    def test_an_inactive_station_point_is_neither_public_nor_fetched(self) -> None:
        """A silent station's kept point is no weather point."""
        point = LocationFactory.create(name="Lac des Vaux")
        SnowStationFactory.create(
            location=point, owns_location=True, location_active=False
        )

        assert point not in Location.objects.public()
        assert point not in Location.objects.fetched()

    def test_an_inactive_station_point_is_no_place_and_no_orphan(self) -> None:
        """Still the station's: neither a listed place nor swept as an orphan."""
        place = LocationFactory.create(place=True)
        SnowStationFactory.create(location=place, location_active=False)
        orphan = LocationFactory.create(anonymous=True)
        SnowStationFactory.create(location=orphan, location_active=False)

        assert place not in Location.objects.places()
        assert orphan not in Location.objects.orphaned()

    def test_forecast_point_ignores_an_inactive_station(self) -> None:
        """An inactive link moves no forecast."""
        point = LocationFactory.create(latitude=46.1, longitude=7.2, elevation_m=2000)
        SnowStationFactory.create(location=point, location_active=False, latitude=46.0)

        assert point.forecast_point() == (46.1, 7.2, 2000)

    def test_forecast_point_is_the_stations(self) -> None:
        """A linked location is forecast at its station, the first by id."""
        point = LocationFactory.create(latitude=46.1, longitude=7.2, elevation_m=2000)
        first = SnowStationFactory.create(
            location=point, latitude=46.105, longitude=7.205, elevation_m=2050
        )
        SnowStationFactory.create(
            location=point, latitude=46.0, longitude=7.0, elevation_m=1000
        )

        assert point.forecast_point() == (
            first.latitude,
            first.longitude,
            first.elevation_m,
        )

    def test_forecast_point_is_its_own_without_a_station(self) -> None:
        """An unlinked location is forecast where it stands."""
        point = LocationFactory.create(latitude=46.1, longitude=7.2, elevation_m=2000)

        assert point.forecast_point() == (46.1, 7.2, 2000)

    def test_forecast_point_reads_a_prefetch(
        self, django_assert_num_queries: Any
    ) -> None:
        """A caller that prefetches the stations pays no query per row."""
        point = LocationFactory.create()
        SnowStationFactory.create(location=point, elevation_m=2100)
        loaded = Location.objects.prefetch_related("snow_stations").get(pk=point.pk)

        with django_assert_num_queries(0):
            assert loaded.forecast_point()[2] == 2100
