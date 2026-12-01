"""
tests/favourites/test_services.py — Tests for apps.favourites.services.

Covers:
  create_favourite — happy path (resolves elevation, resolves region);
    region_for_point called with
    latitude first (SNOW-415 regression guard for the SNOW-426 coord-order
    change); region-null when the point falls outside every known
    boundary; per-user cap enforcement at exactly
    ``settings.FAVOURITES_MAX_PER_USER``.
  create_resort_favourite (SNOW-499) — a geocoded resort snapshots
    coords/region/name and sets the resort FK; an ungeocoded resort raises
    ResortNotGeocoded; a second call for the same (user, resort) is
    idempotent; the cap is shared with plain-pin favourites.
  delete_favourite — owner-checked.
  delete_favourites_for_user — the whole roster, with the same orphan
    sweep, for account erasure.
  set_region_alerts / region_alert_switch (SNOW-1498) — on flips the
    region's places on, or pins the region; off flips them off and deletes
    nothing; a dropped pin or a retired resort is never one of them; the
    cap propagates; the switch's state reads the same places and leaves
    the account's own setting alone.

All Open-Meteo network calls are avoided by patching
``apps.favourites.services.fetch_elevation``.
"""

from __future__ import annotations

import threading
from unittest.mock import Mock, patch

import pytest
from django.contrib.auth.models import User
from django.db import connection
from pytest_django.fixtures import Settings

from apps.accounts.models import Account
from apps.favourites.models import Favourite
from apps.favourites.services import (
    FavouriteLimitReached,
    NotAPlace,
    ResortNotGeocoded,
    create_favourite,
    create_resort_favourite,
    delete_favourite,
    delete_favourite_instance,
    delete_favourites_for_user,
    region_alert_switch,
    save_place,
    set_region_alerts,
)
from apps.locations.models import Location
from tests.factories import (
    AccountFactory,
    FavouriteFactory,
    LocationFactory,
    MicroRegionFactory,
    ResortFactory,
    ResortLocationFactory,
    UserFactory,
)


@pytest.mark.django_db
class TestCreateFavouriteHappyPath:
    """create_favourite resolves an elevation and region, then saves."""

    def test_creates_favourite_with_resolved_elevation(self) -> None:
        """elevation is taken from the fetch_elevation call, not re-fetched."""
        user = UserFactory.create()
        elevation = 1834.0

        with (
            patch("apps.favourites.services.fetch_elevation", return_value=elevation),
            patch("apps.favourites.services.region_for_point", return_value=None),
        ):
            favourite = create_favourite(user, 46.1, 7.4, name="My pin")

        assert favourite.pk is not None
        assert favourite.location is not None
        assert favourite.location.elevation_m == 1834.0
        assert favourite.name == "My pin"
        assert favourite.user == user

    def test_resolves_region_when_point_is_inside_a_boundary(self) -> None:
        """favourite.region is set when region_for_point finds a match."""
        user = UserFactory.create()
        elevation = 1500.0
        region = MicroRegionFactory.create()

        with (
            patch("apps.favourites.services.fetch_elevation", return_value=elevation),
            patch("apps.favourites.services.region_for_point", return_value=region),
        ):
            favourite = create_favourite(user, 46.1, 7.4)

        assert favourite.region == region

    def test_region_for_point_called_with_latitude_first(self) -> None:
        """region_for_point is called (latitude, longitude) — a SNOW-426 regression guard.

        ``region_for_point``'s signature became ``(lat, lon)`` in SNOW-426;
        ``create_favourite`` previously called it with the arguments
        transposed, silently resolving every new favourite's region from
        swapped coordinates.
        """
        user = UserFactory.create()
        elevation = 1500.0

        with (
            patch("apps.favourites.services.fetch_elevation", return_value=elevation),
            patch(
                "apps.favourites.services.region_for_point", return_value=None
            ) as mock_rfp,
        ):
            create_favourite(user, 46.1, 7.4)

        mock_rfp.assert_called_once_with(46.1, 7.4)

    def test_name_defaults_to_blank(self) -> None:
        """name defaults to an empty string when not supplied."""
        user = UserFactory.create()
        elevation = 1500.0

        with (
            patch("apps.favourites.services.fetch_elevation", return_value=elevation),
            patch("apps.favourites.services.region_for_point", return_value=None),
        ):
            favourite = create_favourite(user, 46.1, 7.4)

        assert favourite.name == ""


@pytest.mark.django_db
class TestCreateFavouriteRegionNull:
    """region is None when the point falls outside every known boundary."""

    def test_region_is_none_when_no_match(self) -> None:
        """A pin outside all boundaries is accepted with region=None."""
        user = UserFactory.create()
        elevation = 1500.0

        with (
            patch("apps.favourites.services.fetch_elevation", return_value=elevation),
            patch("apps.favourites.services.region_for_point", return_value=None),
        ):
            favourite = create_favourite(user, 89.9, 179.9)

        assert favourite.region is None


@pytest.mark.django_db
class TestCreateResortFavourite:
    """create_resort_favourite (SNOW-499) — snapshot + idempotent + cap-shared."""

    def test_geocoded_resort_snapshots_coords_region_and_name(self) -> None:
        """A geocoded resort's coords/region/name are snapshotted onto the row."""
        user = UserFactory.create()
        region = MicroRegionFactory.create()
        resort = ResortFactory.create(
            name="Verbier", region=region, latitude=46.1, longitude=7.4
        )
        elevation = 1500.0

        with patch(
            "apps.favourites.services.fetch_elevation", return_value=elevation
        ) as mock_resolve:
            favourite = create_resort_favourite(user, resort)

        mock_resolve.assert_called_once_with(46.1, 7.4)
        assert favourite.resort == resort
        assert favourite.region == region
        assert favourite.name == "Verbier"
        assert favourite.location is not None
        assert favourite.location.latitude == 46.1
        assert favourite.location.longitude == 7.4
        assert favourite.location.elevation_m == 1500.0
        assert favourite.user == user

    def test_ungeocoded_resort_raises(self) -> None:
        """A resort with no latitude/longitude cannot be favourited."""
        user = UserFactory.create()
        resort = ResortFactory.create(latitude=None, longitude=None)

        with pytest.raises(ResortNotGeocoded):
            create_resort_favourite(user, resort)

        assert not Favourite.objects.filter(user=user).exists()

    def test_coordinate_comes_from_the_pin_location(self) -> None:
        """SNOW-1144: the favourite is placed at the resort's pin Location.

        It still mints its own row there — the user's copy — rather than
        sharing the resort's.
        """
        user = UserFactory.create()
        pin = LocationFactory.create(anonymous=True, latitude=46.5, longitude=7.5)
        resort = ResortFactory.create(latitude=46.0, longitude=7.0, location=pin)

        with (
            patch("apps.favourites.services.fetch_elevation", return_value=1500.0),
            patch("apps.favourites.services.convert_to_3wa", return_value=None),
        ):
            favourite = create_resort_favourite(user, resort)

        assert favourite.location is not None
        assert (favourite.location.latitude, favourite.location.longitude) == (
            46.5,
            7.5,
        )
        assert favourite.location is not None
        assert favourite.location.pk != pin.pk

    def test_a_resort_not_yet_backfilled_can_still_be_favourited(self) -> None:
        """SNOW-1144 transition: lat/lon and no Location yet still favourites."""
        user = UserFactory.create()
        resort = ResortFactory.create(latitude=46.0, longitude=7.0, location=None)

        with (
            patch("apps.favourites.services.fetch_elevation", return_value=1500.0),
            patch("apps.favourites.services.convert_to_3wa", return_value=None),
        ):
            favourite = create_resort_favourite(user, resort)

        assert favourite.location is not None
        assert (favourite.location.latitude, favourite.location.longitude) == (
            46.0,
            7.0,
        )

    def test_second_call_is_idempotent(self) -> None:
        """A second create_resort_favourite call for the same pair returns the same row."""
        user = UserFactory.create()
        resort = ResortFactory.create(latitude=46.1, longitude=7.4)
        elevation = 1500.0

        with patch("apps.favourites.services.fetch_elevation", return_value=elevation):
            first = create_resort_favourite(user, resort)
            second = create_resort_favourite(user, resort)

        assert first.pk == second.pk
        assert Favourite.objects.filter(user=user, resort=resort).count() == 1

    def test_cap_is_shared_with_plain_pin_favourites(self, settings: Settings) -> None:
        """A user already at the cap cannot favourite a resort either."""
        settings.FAVOURITES_MAX_PER_USER = 1
        user = UserFactory.create()
        elevation = 1500.0
        with (
            patch("apps.favourites.services.fetch_elevation", return_value=elevation),
            patch("apps.favourites.services.region_for_point", return_value=None),
        ):
            create_favourite(user, 46.1, 7.4)

        resort = ResortFactory.create(latitude=47.0, longitude=8.0)
        resort_point = 1500.0
        with patch(
            "apps.favourites.services.fetch_elevation", return_value=resort_point
        ):
            with pytest.raises(FavouriteLimitReached):
                create_resort_favourite(user, resort)

        assert Favourite.objects.for_user(user).count() == 1

    def test_in_transaction_recheck_raises(self, settings: Settings) -> None:
        """The in-transaction re-check also raises, even if the first check passed.

        Mirrors ``TestCreateFavouriteCap.test_race_narrows_via_in_transaction_recheck``
        for the resort path — simulates another request creating a favourite
        between the first (pre-HTTP-call) cap check and the write.
        """
        settings.FAVOURITES_MAX_PER_USER = 1
        user = UserFactory.create()
        resort = ResortFactory.create(latitude=46.1, longitude=7.4)
        elevation = 1500.0

        with (
            patch("apps.favourites.services.fetch_elevation", return_value=elevation),
            patch(
                "apps.favourites.services.Favourite.objects.for_user"
            ) as mock_for_user,
        ):
            mock_for_user.return_value.count.side_effect = [0, 1]
            with pytest.raises(FavouriteLimitReached):
                create_resort_favourite(user, resort)

    def test_integrity_error_race_backstop_returns_existing_row(self) -> None:
        """A race where a concurrent request wins is caught and its row returned.

        Simulates the window between this function's own pre-check (patched
        to report "not found") and its write: another request's favourite for
        the same (user, resort) already exists, so the real insert raises
        IntegrityError (the constraint is already violated) and the except
        block's own re-check finds and returns that row.
        """
        user = UserFactory.create()
        resort = ResortFactory.create(latitude=46.1, longitude=7.4)
        elevation = 1500.0

        winning_favourite = Favourite.objects.create(
            user=user,
            name=resort.name,
            location=LocationFactory.create(
                anonymous=True, latitude=46.1, longitude=7.4, elevation_m=elevation
            ),
            region=resort.region,
            resort=resort,
        )

        empty_queryset = Mock()
        empty_queryset.first.return_value = None
        hit_queryset = Mock()
        hit_queryset.first.return_value = winning_favourite

        with (
            patch("apps.favourites.services.fetch_elevation", return_value=elevation),
            patch(
                "apps.favourites.services.Favourite.objects.filter",
                side_effect=[empty_queryset, hit_queryset],
            ),
        ):
            result = create_resort_favourite(user, resort)

        assert result.pk == winning_favourite.pk
        # No second row was created — the real DB insert failed and the
        # backstop returned the pre-existing one.
        assert Favourite.objects.filter(user=user, resort=resort).count() == 1


@pytest.mark.django_db
class TestCreateFavouriteCap:
    """Per-user cap is enforced at exactly settings.FAVOURITES_MAX_PER_USER."""

    def _create(self, user: User, n: int) -> Favourite:
        """Create one favourite for ``user`` via the service, mocks intact.

        ``n`` varies the coordinates fed to each call so successive calls
        don't trip
        the ``unique_together`` constraint on (lat_cell, lon_cell,
        elevation_band).
        """
        latitude = 46.1 + n * 0.05
        longitude = 7.4 + n * 0.05
        elevation = 1500.0
        with (
            patch("apps.favourites.services.fetch_elevation", return_value=elevation),
            patch("apps.favourites.services.region_for_point", return_value=None),
        ):
            return create_favourite(user, latitude, longitude)

    def test_25th_favourite_is_allowed(self, settings: Settings) -> None:
        """A user with 24 existing favourites can create a 25th."""
        settings.FAVOURITES_MAX_PER_USER = 25
        user = UserFactory.create()
        for n in range(24):
            self._create(user, n)
        favourite = self._create(user, 24)
        assert favourite.pk is not None
        assert Favourite.objects.for_user(user).count() == 25

    def test_26th_favourite_raises(self, settings: Settings) -> None:
        """A user with 25 existing favourites cannot create a 26th."""
        settings.FAVOURITES_MAX_PER_USER = 25
        user = UserFactory.create()
        for n in range(25):
            self._create(user, n)
        with pytest.raises(FavouriteLimitReached):
            self._create(user, 25)
        assert Favourite.objects.for_user(user).count() == 25

    def test_race_narrows_via_in_transaction_recheck(self, settings: Settings) -> None:
        """The in-transaction re-check also raises, even if the first check passed.

        Simulates another request creating a favourite between the first
        (pre-HTTP-call) cap check and the write — the count() call inside
        ``transaction.atomic()`` sees the now-reached cap and raises.
        """
        settings.FAVOURITES_MAX_PER_USER = 1
        user = UserFactory.create()
        elevation = 1500.0

        with (
            patch("apps.favourites.services.fetch_elevation", return_value=elevation),
            patch("apps.favourites.services.region_for_point", return_value=None),
            patch(
                "apps.favourites.services.Favourite.objects.for_user"
            ) as mock_for_user,
        ):
            mock_for_user.return_value.count.side_effect = [0, 1]
            with pytest.raises(FavouriteLimitReached):
                create_favourite(user, 46.1, 7.4)

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.skipif(
        connection.vendor != "postgresql",
        reason=(
            "select_for_update row-locking is a no-op on SQLite; this race is "
            "only reproducible on PostgreSQL — enabled once SNOW-470 adds a "
            "Postgres test database."
        ),
    )
    def test_concurrent_creates_cannot_exceed_the_cap(self, settings: Settings) -> None:
        """Two concurrent creates at cap-1 → exactly one success, one rejected.

        Without the user-row lock, both transactions could count below the cap
        under READ COMMITTED and both insert. select_for_update() serialises
        them, so the second sees the first's insert and raises.
        """
        settings.FAVOURITES_MAX_PER_USER = 2
        user = UserFactory.create()
        # Seed one existing favourite — one slot left under the cap of 2.
        existing_point = 1500.0
        with (
            patch(
                "apps.favourites.services.fetch_elevation",
                return_value=existing_point,
            ),
            patch("apps.favourites.services.region_for_point", return_value=None),
        ):
            create_favourite(user, 46.1, 7.4)

        elevation = 1500.0
        barrier = threading.Barrier(2)
        outcomes: list[str] = []
        outcomes_lock = threading.Lock()

        def worker(offset: float) -> None:
            """Attempt one concurrent create, recording the outcome."""
            try:
                barrier.wait(timeout=5)
                create_favourite(user, 48.0 + offset, 9.0 + offset)
                with outcomes_lock:
                    outcomes.append("created")
            except FavouriteLimitReached:
                with outcomes_lock:
                    outcomes.append("rejected")
            finally:
                connection.close()

        threads = [
            threading.Thread(target=worker, args=(offset,)) for offset in (0.1, 0.2)
        ]
        with (
            patch("apps.favourites.services.fetch_elevation", return_value=elevation),
            patch("apps.favourites.services.region_for_point", return_value=None),
        ):
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)

        assert sorted(outcomes) == ["created", "rejected"]
        assert Favourite.objects.for_user(user).count() == 2


@pytest.mark.django_db
class TestDeleteFavourite:
    """delete_favourite — owner-checked."""

    def test_deletes_owned_favourite(self) -> None:
        """A user can delete their own favourite."""
        user = UserFactory.create()
        elevation = 1500.0
        with (
            patch("apps.favourites.services.fetch_elevation", return_value=elevation),
            patch("apps.favourites.services.region_for_point", return_value=None),
        ):
            favourite = create_favourite(user, 46.1, 7.4)

        delete_favourite(user, favourite.uuid)

        assert not Favourite.objects.filter(pk=favourite.pk).exists()

    def test_cannot_delete_another_users_favourite(self) -> None:
        """Deleting a favourite owned by a different user raises DoesNotExist."""
        owner = UserFactory.create()
        other_user = UserFactory.create()
        elevation = 1500.0
        with (
            patch("apps.favourites.services.fetch_elevation", return_value=elevation),
            patch("apps.favourites.services.region_for_point", return_value=None),
        ):
            favourite = create_favourite(owner, 46.1, 7.4)

        with pytest.raises(Favourite.DoesNotExist):
            delete_favourite(other_user, favourite.uuid)


@pytest.mark.django_db
class TestFavouriteLocation:
    """Every favourite is a Location, and takes its anonymous one with it.

    SNOW-704: a favourite *is* a location, so creating one mints a row and
    deleting one takes that row away again — otherwise the orphan is a row
    nothing can ever reach.
    """

    def _location(self, favourite: Favourite) -> Location:
        """Return a favourite's location, narrowing the nullable FK.

        Every favourite these tests create goes through ``create_favourite``,
        which always mints one — the field is nullable only for rows the
        SNOW-704 backfill has not reached.

        Args:
            favourite: The favourite to read.

        Returns:
            Its location.

        """
        assert favourite.location is not None
        return favourite.location

    def _create(self, user: User, name: str = "") -> Favourite:
        """Create a favourite with both external calls patched out.

        Args:
            user: The owner.
            name: Optional label.

        Returns:
            The created Favourite.

        """
        elevation = 2410.0
        with (
            patch("apps.favourites.services.fetch_elevation", return_value=elevation),
            patch("apps.favourites.services.region_for_point", return_value=None),
        ):
            return create_favourite(user, 46.4321, 7.8765, name=name)

    def test_create_mints_an_anonymous_location(self) -> None:
        """The minted location copies the pin and carries no name.

        A pin's label is the user's own text and stays on the favourite —
        it must never reach a shared, curatable table.
        """
        favourite = self._create(UserFactory.create(), name="Powder stash")

        location = self._location(favourite)
        assert location.latitude == 46.4321
        assert location.longitude == 7.8765
        assert location.elevation_m == 2410.0
        assert location.name == ""
        assert location.kind == ""

    def test_resort_favourite_mints_one_too(self) -> None:
        """create_resort_favourite takes the same path."""
        resort = ResortFactory.create(geocoded=True)
        elevation = 1500.0
        with patch("apps.favourites.services.fetch_elevation", return_value=elevation):
            favourite = create_resort_favourite(UserFactory.create(), resort)

        assert favourite.location is not None
        assert favourite.location.name == ""

    def test_delete_removes_the_orphaned_location(self) -> None:
        """Deleting the last referent deletes the anonymous location."""
        user = UserFactory.create()
        favourite = self._create(user)
        location_pk = self._location(favourite).pk

        delete_favourite(user, favourite.uuid)

        assert not Location.objects.filter(pk=location_pk).exists()

    def test_delete_keeps_a_location_another_favourite_still_holds(self) -> None:
        """A shared location outlives one of its favourites."""
        user = UserFactory.create()
        favourite = self._create(user)
        location = self._location(favourite)
        other = FavouriteFactory.create(location=location)

        delete_favourite(user, favourite.uuid)

        assert Location.objects.filter(pk=location.pk).exists()
        other.refresh_from_db()
        assert other.location_id == location.pk

    def test_delete_never_removes_a_curated_location(self) -> None:
        """A named location is curated data and survives regardless.

        A user deleting a favourite that happened to sit on Mont Fort must
        not delete Mont Fort.
        """
        user = UserFactory.create()
        favourite = self._create(user)
        location = self._location(favourite)
        location.name = "Mont Fort"
        location.save(update_fields=["name"])

        delete_favourite(user, favourite.uuid)

        assert Location.objects.filter(pk=location.pk).exists()

    def test_delete_keeps_a_location_a_resort_links_to(self) -> None:
        """A location a ResortLocation points at is not the pin's to delete.

        The PROTECT-based orphan test must answer "something references
        this" for referents ``delete_favourite`` has never heard of.
        """
        user = UserFactory.create()
        favourite = self._create(user)
        location = self._location(favourite)
        ResortLocationFactory.create(location=location)

        delete_favourite(user, favourite.uuid)

        assert Location.objects.filter(pk=location.pk).exists()


@pytest.mark.django_db
class TestDeleteFavouritesForUser:
    """delete_favourites_for_user — the whole roster, orphans included.

    Account erasure cannot lean on ``Favourite.user``'s CASCADE: a bulk
    cascade runs no Python, so every anonymous Location the favourites
    minted would survive with the person's real coordinates on it.
    """

    def _pinned(self, favourite: Favourite) -> Location:
        """Return a favourite's location, narrowing the nullable FK.

        Args:
            favourite: The favourite to read.

        Returns:
            Its location.

        """
        assert favourite.location is not None
        return favourite.location

    def test_deletes_every_favourite_and_its_location(self) -> None:
        """Both rows of both favourites go."""
        user = UserFactory.create()
        first = self._pinned(FavouriteFactory.create(user=user))
        second = self._pinned(FavouriteFactory.create(user=user))

        assert delete_favourites_for_user(user) == 2

        assert not Favourite.objects.for_user(user).exists()
        assert not Location.objects.filter(pk__in=[first.pk, second.pk]).exists()

    def test_leaves_another_users_favourites_alone(self) -> None:
        """Erasure is scoped to one person."""
        user = UserFactory.create()
        FavouriteFactory.create(user=user)
        bystander = FavouriteFactory.create()

        delete_favourites_for_user(user)

        assert Favourite.objects.filter(pk=bystander.pk).exists()
        assert Location.objects.filter(pk=self._pinned(bystander).pk).exists()

    def test_keeps_a_location_someone_else_still_holds(self) -> None:
        """A shared location outlives the roster that referenced it."""
        user = UserFactory.create()
        location = self._pinned(FavouriteFactory.create(user=user))
        FavouriteFactory.create(location=location)

        delete_favourites_for_user(user)

        assert Location.objects.filter(pk=location.pk).exists()

    def test_keeps_a_curated_location(self) -> None:
        """A named location is curated data, whoever pinned it."""
        user = UserFactory.create()
        curated = LocationFactory.create(name="Mont Fort")
        FavouriteFactory.create(user=user, location=curated)

        delete_favourites_for_user(user)

        assert Location.objects.filter(pk=curated.pk).exists()

    def test_a_user_with_no_favourites_is_a_no_op(self) -> None:
        """Nothing to delete is not an error — most accounts are this."""
        assert delete_favourites_for_user(UserFactory.create()) == 0

    def test_survives_a_region_pin_with_no_location(self) -> None:
        """``Favourite.location`` is null on a region pin; that must not raise."""
        user = UserFactory.create()
        favourite = FavouriteFactory.create(
            user=user, region_pin=True, region=MicroRegionFactory.create()
        )

        assert delete_favourites_for_user(user) == 1

        assert not Favourite.objects.filter(pk=favourite.pk).exists()


@pytest.mark.django_db
class TestFavouriteThreeWordAddress:
    """A saved pin gets its three word address at mint (SNOW-881).

    This path already pays an Open-Meteo round trip, so a second call is
    the same shape of cost — which is the rule that decides where a
    mint-time fill belongs and where ``fill_what3words`` picks it up
    instead. What matters here is that a what3words outage costs the save
    nothing: ``convert_to_3wa`` never raises, and a pin with no address is
    a pin that renders its coordinate pair.
    """

    def test_a_new_pin_carries_its_address(self) -> None:
        """Both columns are written, so nothing has to sweep the row later."""
        user = UserFactory.create()
        with (
            patch("apps.favourites.services.fetch_elevation", return_value=1834.0),
            patch("apps.favourites.services.region_for_point", return_value=None),
            patch(
                "apps.favourites.services.convert_to_3wa",
                return_value="filled.count.soap",
            ),
        ):
            favourite = create_favourite(user, 46.1, 7.4, name="My pin")

        # Nullable on the model — a region pin has no location at all
        # (SNOW-802) — so a placed pin having one is part of the claim.
        assert favourite.location is not None
        assert favourite.location.what3words == "filled.count.soap"
        assert favourite.location.what3words_fetched_at is not None

    def test_a_failed_conversion_still_saves_the_pin(self) -> None:
        """A what3words outage must never cost somebody their saved place."""
        user = UserFactory.create()
        with (
            patch("apps.favourites.services.fetch_elevation", return_value=1834.0),
            patch("apps.favourites.services.region_for_point", return_value=None),
            patch("apps.favourites.services.convert_to_3wa", return_value=None),
        ):
            favourite = create_favourite(user, 46.1, 7.4, name="My pin")

        assert favourite.pk is not None
        assert favourite.location is not None
        assert favourite.location.what3words is None
        # No stamp either — the pair is written together or not at all, so
        # the row stays in fill_what3words' candidate set for the next run.
        assert favourite.location.what3words_fetched_at is None

    def test_a_saved_resort_carries_its_address_too(self) -> None:
        """The second mint site, and the same rule applies to it."""
        user = UserFactory.create()
        resort = ResortFactory.create(latitude=46.1, longitude=7.4)
        with (
            patch("apps.favourites.services.fetch_elevation", return_value=1200.0),
            patch(
                "apps.favourites.services.convert_to_3wa",
                return_value="filled.count.soap",
            ),
        ):
            favourite = create_resort_favourite(user, resort)

        assert favourite.location is not None
        assert favourite.location.what3words == "filled.count.soap"


@pytest.mark.django_db
class TestDeleteFavouriteInstance:
    """The one-row delete every path shares sweeps the minted location."""

    def test_deletes_the_row_and_its_anonymous_location(self) -> None:
        """The favourite and its anonymous location both go."""
        favourite = FavouriteFactory.create()
        favourite_pk = favourite.pk
        location_pk = favourite.location_id
        assert location_pk is not None

        delete_favourite_instance(favourite)

        assert not Favourite.objects.filter(pk=favourite_pk).exists()
        assert not Location.objects.filter(pk=location_pk).exists()


@pytest.mark.django_db
class TestSetRegionAlerts:
    """SNOW-1498: the write behind "Alerts for this region"."""

    def test_on_with_nothing_followed_pins_the_region(self) -> None:
        """No place in the region: a region pin, alerts on, and True."""
        user = UserFactory.create()
        region = MicroRegionFactory.create()
        assert set_region_alerts(user, region, True) is True
        pin = Favourite.objects.for_user(user).region_pins().get()
        assert pin.region == region
        assert pin.alerts is True

    def test_on_flips_existing_places_and_pins_nothing(self) -> None:
        """A region pin and a saved resort in the region, both off: both on."""
        user = UserFactory.create()
        region = MicroRegionFactory.create()
        pin = FavouriteFactory.create(
            user=user, region=region, region_pin=True, alerts=False
        )
        saved = FavouriteFactory.create(
            user=user, resort=ResortFactory.create(region=region), alerts=False
        )
        assert set_region_alerts(user, region, True) is False
        pin.refresh_from_db()
        saved.refresh_from_db()
        assert pin.alerts and saved.alerts
        assert Favourite.objects.for_user(user).count() == 2

    def test_off_flips_places_off_and_deletes_nothing(self) -> None:
        """Off keeps every place, with its alerts off."""
        user = UserFactory.create()
        region = MicroRegionFactory.create()
        pin = FavouriteFactory.create(user=user, region=region, region_pin=True)
        saved = FavouriteFactory.create(
            user=user, resort=ResortFactory.create(region=region)
        )
        assert set_region_alerts(user, region, False) is False
        pin.refresh_from_db()
        saved.refresh_from_db()
        assert not pin.alerts and not saved.alerts

    def test_off_with_nothing_followed_creates_nothing(self) -> None:
        """Off for an unfollowed region writes nothing."""
        user = UserFactory.create()
        assert set_region_alerts(user, MicroRegionFactory.create(), False) is False
        assert not Favourite.objects.for_user(user).exists()

    def test_leaves_other_regions_users_and_dropped_pins_alone(self) -> None:
        """Only this user's alertable places in this region are switched."""
        user = UserFactory.create()
        region = MicroRegionFactory.create()
        elsewhere = FavouriteFactory.create(
            user=user, region=MicroRegionFactory.create(), region_pin=True
        )
        dropped = FavouriteFactory.create(user=user, region=region)
        theirs = FavouriteFactory.create(region=region, region_pin=True)
        retired = FavouriteFactory.create(
            user=user,
            resort=ResortFactory.create(region=region, retired=True),
        )
        # The dropped pin and the retired resort cannot alert, so turning
        # the region on still pins it.
        assert set_region_alerts(user, region, False) is False
        assert set_region_alerts(user, region, True) is True
        for fav in (elsewhere, dropped, theirs, retired):
            fav.refresh_from_db()
            assert fav.alerts is True

    def test_cap_propagates(self, settings: Settings) -> None:
        """Pinning past the cap raises, and writes nothing."""
        settings.FAVOURITES_MAX_PER_USER = 1
        user = UserFactory.create()
        FavouriteFactory.create(user=user)
        with pytest.raises(FavouriteLimitReached):
            set_region_alerts(user, MicroRegionFactory.create(), True)
        assert Favourite.objects.for_user(user).count() == 1


@pytest.mark.django_db
class TestRegionAlertSwitch:
    """SNOW-1498: the state the switch renders."""

    def test_none_without_an_account(self) -> None:
        """A user with no Account has no alert settings to show."""
        assert (
            region_alert_switch(UserFactory.create(), MicroRegionFactory.create())
            is None
        )

    def test_on_when_a_resort_in_the_region_alerts(self) -> None:
        """A saved resort counts for its region."""
        account = AccountFactory.create(notify_when=Account.NotifyWhen.CHANGES)
        region = MicroRegionFactory.create()
        FavouriteFactory.create(
            user=account.user, resort=ResortFactory.create(region=region)
        )
        state = region_alert_switch(account.user, region)
        assert state is not None
        assert state["on"] is True
        assert state["account_off"] is False
        assert state["url"].endswith(f"/region/{region.region_id}/alerts/")

    def test_off_when_the_place_is_switched_off(self) -> None:
        """A followed place whose switch is off leaves the region off."""
        account = AccountFactory.create(notify_when=Account.NotifyWhen.CHANGES)
        region = MicroRegionFactory.create()
        FavouriteFactory.create(
            user=account.user, region=region, region_pin=True, alerts=False
        )
        state = region_alert_switch(account.user, region)
        assert state is not None
        assert state["on"] is False

    def test_account_off_is_reported_and_left_alone(self) -> None:
        """notify_when OFF says so; switching the region never changes it."""
        account = AccountFactory.create(notify_when=Account.NotifyWhen.OFF)
        region = MicroRegionFactory.create()
        set_region_alerts(account.user, region, True)
        state = region_alert_switch(account.user, region)
        assert state is not None
        assert state["on"] is True
        assert state["account_off"] is True
        account.refresh_from_db()
        assert account.notify_when == Account.NotifyWhen.OFF


_SQUARE = {
    "type": "Polygon",
    "coordinates": [[[7.0, 46.0], [7.5, 46.0], [7.5, 46.5], [7.0, 46.5], [7.0, 46.0]]],
}


@pytest.mark.django_db
class TestSavePlace:
    """SNOW-1608: a listed place is saved as itself, never as a minted copy."""

    def test_the_favourite_is_the_place_itself(self) -> None:
        """No Location is minted; the region comes from the point."""
        region = MicroRegionFactory.create(boundary=_SQUARE)
        place = LocationFactory.create(
            place=True, name="Bruson", latitude=46.2, longitude=7.2
        )
        user = UserFactory.create()

        favourite = save_place(user, place)

        assert favourite.location == place
        assert (favourite.name, favourite.region) == ("Bruson", region)
        assert Location.objects.count() == 1

    def test_saving_twice_returns_the_same_row(self) -> None:
        """One reader saves a place once."""
        place = LocationFactory.create(place=True)
        user = UserFactory.create()

        first = save_place(user, place)

        assert save_place(user, place) == first
        assert Favourite.objects.count() == 1

    def test_two_readers_share_the_place(self) -> None:
        """Every saver's row points at the one listed Location."""
        place = LocationFactory.create(place=True)

        save_place(UserFactory.create(), place)
        save_place(UserFactory.create(), place)

        assert set(Favourite.objects.values_list("location", flat=True)) == {place.pk}

    @pytest.mark.parametrize("curated", [True, False])
    def test_anything_but_a_place_is_refused(self, curated: bool) -> None:
        """A curated place or an unlisted point is not saved through here."""
        location = LocationFactory.create(place=True, listed=curated)
        if curated:
            ResortFactory.create(location=location)

        with pytest.raises(NotAPlace):
            save_place(UserFactory.create(), location)

    def test_the_cap_holds(self, settings: Settings) -> None:
        """A user at the cap cannot save a place either."""
        settings.FAVOURITES_MAX_PER_USER = 1
        user = UserFactory.create()
        FavouriteFactory.create(user=user)

        with pytest.raises(FavouriteLimitReached):
            save_place(user, LocationFactory.create(place=True))
