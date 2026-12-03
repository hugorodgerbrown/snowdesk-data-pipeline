"""
tests/bulletins/management/commands/test_seed_test_data.py — Tests for seed_test_data.

Covers:
  - Selection flags are required and mutually exclusive (--all / --include /
    --exclude); an unknown model name or no selection is rejected.
  - Dry-run (no --commit) writes nothing.
  - --commit --all creates the full navigable dataset via the factories, once the
    region fixtures are pre-loaded: 178 region-scoped rows (RegionBulletin /
    RegionDayRating) but only 39 Bulletins, since the map date
    is covered by 10 multi-region groups (SNOW-534).
  - The map-date bulletins group contiguous micro-regions, cover every region
    exactly once, and each gets a dissolved BulletinGrouping; CH-4115's April
    detail bulletins stay single-region.
  - ``_contiguous_groups`` partitions deterministically, respects the size cap,
    and only ever groups regions that touch.
  - Every seeded Bulletin has render_model_version == RENDER_MODEL_VERSION.
  - CH-4115 gets the full-April detail layer; a non-detail region gets a single
    map-date snapshot.
  - --include seeds only the named model plus its FK prerequisites; --exclude
    omits the named model.
  - --include user seeds the two named dev accounts (superuser + subscribed
    normal user, folded in from the former seed_dev_users command); --all
    includes them and the seeded Favourites are owned by the normal dev user;
  - --include route / trip seeds the dev user's one route and the trip planned
    off it (SNOW-834), both through the production services rather than the
    factories, so the derived fields and the roster are the real ones.
  - --include weather writes today's Weather row, with an hourly series and
    six forward days, for each seeded Location and the CH-4115 centroid,
    which the seed links offline so the map has a public weather symbol
    whose sheet draws the meteogram.

seed_test_data needs the ``eaws_CH`` and ``resorts`` fixtures pre-loaded (it
wires real MicroRegion FKs), so the commit tests load them first.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import date, timedelta
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone
from pytest_django import DjangoDbBlocker

from apps.accounts.models import Account
from apps.bulletins.management.commands.seed_test_data import (
    _EAWS_CH_FIXTURE,
    DEV_USER_PASSWORD,
    MAP_DATE,
    NORMAL_USER_EMAIL,
    SUBSCRIBED_REGION_ID,
    SUPERUSER_EMAIL,
    _adjacency_from_fixture,
    _contiguous_groups,
)
from apps.bulletins.models import (
    Bulletin,
    BulletinGrouping,
    RegionBulletin,
    RegionDayRating,
)
from apps.bulletins.services.render_model import RENDER_MODEL_VERSION
from apps.favourites.models import Favourite
from apps.locations.models import Location, LocationQuerySet
from apps.regions.models import MicroRegion, Resort
from apps.routes.models import Route
from apps.routes.services.canonical import canonical_paths
from apps.trips.models import Trip
from apps.weather.models import Weather
from apps.weather.services.fetch import FORECAST_DAYS
from tests.seeding import no_live_hosts
from track.timing import strip_time

User = get_user_model()

# The point layer seeded alongside the bulletin dataset.
_EXPECTED_LOCATIONS = 5
_EXPECTED_FAVOURITES = 5

# Region-scoped bulletin-layer rows: one per (region, date) pair — 149
# map-coverage regions on MAP_DATE + 29 CH-4115 detail days. Unchanged by
# SNOW-534's grouping: every region still gets its own RegionBulletin
# and RegionDayRating.
_EXPECTED_TOTAL = 178

# Bulletin rows. Far lower than _EXPECTED_TOTAL since SNOW-534: the map date is
# covered by contiguous GROUPS of up to _GROUP_TARGET_SIZE micro-regions
# (10 groups across the 149 CH regions), plus the 29 single-region CH-4115
# detail-day bulletins. A BulletinGrouping is computed only for the grouped
# ones — a single-region bulletin gets none (SNOW-1001), so the seeded
# grouping count is _EXPECTED_MAP_DATE_GROUPS, not _EXPECTED_BULLETINS.
_EXPECTED_BULLETINS = 39
_EXPECTED_MAP_DATE_GROUPS = 10


def _seeded_locations() -> LocationQuerySet:
    """Return the Locations the seeder minted — all but the resort pins.

    The ``_regions`` fixture runs ``import_resorts``, which since SNOW-1144
    gives every sheet-pinned resort its pin ``Location``. Those are the
    sheet's, not this command's, so the counts below leave them out.
    """
    return Location.objects.filter(pinned_resorts__isnull=True)


@pytest.fixture(scope="class")
def _regions(
    django_db_setup: None,
    django_db_blocker: DjangoDbBlocker,
) -> Iterator[None]:
    """Load the region reference data once per class, then clean the worker DB.

    Loading the region fixture and importing the resort sheet costs ~0.4s,
    and it used to run per *test* —
    around thirty times in this module alone. Class scope commits the rows
    outside any test transaction, so each test's own writes still roll back
    around them; the ``flush`` on teardown puts the worker database back to
    empty for whatever runs next, which is what lets
    ``TestUserSeedingWithoutRegion`` still observe a database with no
    CH-4115 in it. Mirrors the ``_regions`` fixture in
    ``test_seed_test_week.py``.
    """
    del django_db_setup
    with django_db_blocker.unblock():
        call_command(
            "loaddata", "eaws_CH", "eaws_AT", "eaws_IT", "eaws_FR", verbosity=0
        )
        call_command("import_resorts", commit=True, verbosity=0)

    yield

    with django_db_blocker.unblock():
        call_command("flush", interactive=False, verbosity=0)


@pytest.mark.django_db
class TestSelectionValidation:
    """The required, mutually-exclusive selection group is enforced."""

    def test_no_selection_is_rejected(self) -> None:
        """Running with none of --all/--include/--exclude exits non-zero."""
        with pytest.raises((CommandError, SystemExit)):
            call_command("seed_test_data")

    def test_two_selection_flags_are_rejected(self) -> None:
        """Passing two of the mutually-exclusive flags exits non-zero."""
        with pytest.raises((CommandError, SystemExit)):
            call_command("seed_test_data", "--all", "--include", "bulletin")

    def test_unknown_model_name_lists_available_models(self) -> None:
        """An --include value outside the enumeration errors and lists the models."""
        with pytest.raises(CommandError, match="Available models:.*location"):
            call_command("seed_test_data", "--include", "notamodel", "--commit")

    def test_include_without_a_model_lists_available_models(self) -> None:
        """--include with no model errors and lists the available models."""
        with pytest.raises(CommandError, match="at least one model.*Available models"):
            call_command("seed_test_data", "--include", "--commit")

    def test_exclude_without_a_model_lists_available_models(self) -> None:
        """--exclude with no model errors and lists the available models."""
        with pytest.raises(CommandError, match="at least one model.*Available models"):
            call_command("seed_test_data", "--exclude", "--commit")

    def test_help_lists_the_model_choices(self, capsys: pytest.CaptureFixture) -> None:
        """--help surfaces the exact seedable model names."""
        with pytest.raises(SystemExit):
            call_command("seed_test_data", "--help")
        out = capsys.readouterr().out
        for name in (
            "bulletin",
            "regionbulletin",
            "regiondayrating",
            "location",
            "favourite",
            "user",
            "route",
            "trip",
        ):
            assert name in out

    @override_settings(DEBUG=False)
    def test_refuses_to_run_when_debug_is_false(self) -> None:
        """The command refuses to touch a non-DEBUG (production) database."""
        with pytest.raises(CommandError, match="DEBUG=True"):
            call_command("seed_test_data", "--all", commit=True)


@pytest.mark.django_db
@pytest.mark.xdist_group(name="seed_data_dry_run")
@pytest.mark.usefixtures("_regions")
class TestDryRun:
    """Without --commit the command writes nothing.

    Region data is pre-loaded — --all seeds the USER model, which needs CH-4115.
    """

    def test_dry_run_writes_no_rows(self) -> None:
        """--all without --commit leaves the DB untouched (incl. the seeded users)."""
        call_command("seed_test_data", "--all", verbosity=0)
        assert Bulletin.objects.count() == 0
        # The USER layer is rolled back with everything else in dry-run.
        assert User.objects.count() == 0

    def test_dry_run_prints_read_only_banner(
        self, capsys: pytest.CaptureFixture
    ) -> None:
        """A READ-ONLY banner is printed in dry-run mode."""
        call_command("seed_test_data", "--all", verbosity=1)
        assert "READ-ONLY" in capsys.readouterr().out


@pytest.mark.django_db
@pytest.mark.xdist_group(name="seed_data_commit")
@pytest.mark.usefixtures("_regions")
class TestCommit:
    """--commit persists the dataset. Region fixtures are pre-loaded."""

    def test_include_regiondayrating_produces_ratings(self) -> None:
        """--include regiondayrating pulls in RegionBulletin so ratings are non-zero.

        apply_bulletin_day_ratings reads bulletin.regions.all() (the RegionBulletin
        M2M); without those links it would silently create zero ratings.
        """
        call_command(
            "seed_test_data", "--include", "regiondayrating", commit=True, verbosity=0
        )
        assert RegionDayRating.objects.count() == _EXPECTED_TOTAL
        assert Bulletin.objects.count() == _EXPECTED_BULLETINS
        assert RegionBulletin.objects.count() == _EXPECTED_TOTAL

    def test_include_regionbulletin_pulls_in_bulletin_prerequisite(self) -> None:
        """--include regionbulletin auto-creates the Bulletin prerequisite."""
        call_command(
            "seed_test_data", "--include", "regionbulletin", commit=True, verbosity=0
        )
        assert Bulletin.objects.count() == _EXPECTED_BULLETINS
        assert RegionBulletin.objects.count() == _EXPECTED_TOTAL
        assert RegionDayRating.objects.count() == 0

    def test_prerequisite_note_is_printed(self, capsys: pytest.CaptureFixture) -> None:
        """Pulled-in prerequisites are reported to the caller."""
        call_command(
            "seed_test_data", "--include", "regionbulletin", commit=True, verbosity=1
        )
        assert "bulletin" in capsys.readouterr().out

    def test_include_location_only(self) -> None:
        """--include location seeds locations but no favourites."""
        call_command(
            "seed_test_data", "--include", "location", commit=True, verbosity=0
        )
        assert _seeded_locations().count() == _EXPECTED_LOCATIONS
        assert Favourite.objects.count() == 0

    def test_include_favourite_pulls_in_location(self) -> None:
        """--include favourite auto-creates the Location prerequisite."""
        call_command(
            "seed_test_data", "--include", "favourite", commit=True, verbosity=0
        )
        assert _seeded_locations().count() == _EXPECTED_LOCATIONS
        # SNOW-802: placed pins only — the dev user's region pin is not one.
        assert Favourite.objects.placed().count() == _EXPECTED_FAVOURITES

    def test_every_seeded_location_carries_a_fake_address(self) -> None:
        """SNOW-881: the feature is invisible locally without one.

        Seeing a real three word address needs a paid plan and an API key,
        so a developer switching the ``what3words`` flag on against a
        freshly-seeded database would otherwise find five coordinate pairs
        and no evidence the feature exists.
        """
        call_command(
            "seed_test_data", "--include", "location", commit=True, verbosity=0
        )

        assert _seeded_locations().unaddressed().count() == 0
        for location in _seeded_locations():
            address = location.three_word_address
            assert address is not None
            # Three lowercase words, the shape convert-to-3wa returns —
            # and no ``///``, which is presentation and belongs to the
            # template.
            assert len(address.split(".")) == 3
            assert not address.startswith("/")
            assert location.what3words_fetched_at is not None

    def test_the_seeded_addresses_are_stable_and_distinct(self) -> None:
        """Deterministic per coordinate, so a reseed does not reshuffle them.

        ``fake_address`` hashes the rounded coordinate rather than using
        the built-in ``hash``, whose string seed is randomised per process
        — a meeting point that changed words on every restart would be a
        worse lie than the invented words themselves.
        """
        call_command(
            "seed_test_data", "--include", "location", commit=True, verbosity=0
        )
        first = dict(_seeded_locations().values_list("latitude", "what3words"))

        _seeded_locations().delete()
        call_command(
            "seed_test_data", "--include", "location", commit=True, verbosity=0
        )
        second = dict(_seeded_locations().values_list("latitude", "what3words"))

        assert first == second
        # Distinct places get distinct words, so the five seeded pins are
        # told apart by their addresses and not only by their coordinates.
        assert len(set(second.values())) == len(second)

    def test_seeding_makes_no_what3words_call(self) -> None:
        """Offline, for the reason the elevations are supplied not resolved."""
        with patch("apps.ingest.sources.what3words.requests.get") as mock_get:
            call_command(
                "seed_test_data", "--include", "location", commit=True, verbosity=0
            )
        mock_get.assert_not_called()

    def test_reseeding_populated_db_errors_cleanly(self) -> None:
        """Re-seeding a populated DB raises CommandError, not a raw IntegrityError."""
        call_command(
            "seed_test_data", "--include", "bulletin", commit=True, verbosity=0
        )
        with pytest.raises(CommandError, match="empty database"):
            call_command(
                "seed_test_data", "--include", "bulletin", commit=True, verbosity=0
            )


@pytest.mark.django_db
@pytest.mark.xdist_group(name="seed_data_users")
@pytest.mark.usefixtures("_regions")
class TestUserSeeding:
    """The USER model seeds the two named dev accounts (from seed_dev_users).

    Region fixtures are pre-loaded because the normal user is subscribed to the
    CH-4115 MicroRegion.
    """

    def test_include_user_creates_superuser(self) -> None:
        """--include user creates a superuser with is_staff and is_superuser."""
        call_command("seed_test_data", "--include", "user", commit=True, verbosity=0)
        user = User.objects.get(username=SUPERUSER_EMAIL.lower())
        assert user.is_staff
        assert user.is_superuser
        assert user.email == SUPERUSER_EMAIL.lower()
        assert user.check_password(DEV_USER_PASSWORD)

    def test_include_user_creates_subscribed_normal_user(self) -> None:
        """--include user creates a verified normal user subscribed to CH-4115."""
        call_command("seed_test_data", "--include", "user", commit=True, verbosity=0)
        user = User.objects.get(username=NORMAL_USER_EMAIL.lower())
        assert not user.is_staff
        assert user.email == NORMAL_USER_EMAIL.lower()
        assert user.check_password(DEV_USER_PASSWORD)
        account = Account.objects.get(user=user)
        assert account.is_verified
        # SNOW-802: the region is a region pin, not a Subscription row.
        pin = (
            Favourite.objects.for_user(user)
            .region_pins()
            .get(region__region_id=SUBSCRIBED_REGION_ID)
        )
        assert pin.is_region_pin

    def test_include_user_seeds_nothing_else(self) -> None:
        """--include user creates only the accounts, no bulletin/point rows."""
        call_command("seed_test_data", "--include", "user", commit=True, verbosity=0)
        assert Bulletin.objects.count() == 0
        assert _seeded_locations().count() == 0
        # The dev user's region pin is the one favourite — and it mints no Location.
        assert Favourite.objects.region_pins().count() == 1
        assert Favourite.objects.placed().count() == 0

    def test_include_user_is_idempotent(self) -> None:
        """--include user twice creates no duplicate users or subscriptions.

        User seeding uses update_or_create / get_or_create, so unlike the
        bulletin layer it can be re-run without hitting the empty-DB guard.
        """
        call_command("seed_test_data", "--include", "user", commit=True, verbosity=0)
        call_command("seed_test_data", "--include", "user", commit=True, verbosity=0)
        assert User.objects.filter(username=SUPERUSER_EMAIL.lower()).count() == 1
        assert User.objects.filter(username=NORMAL_USER_EMAIL.lower()).count() == 1
        account = Account.objects.get(user__username=NORMAL_USER_EMAIL.lower())
        assert (
            Favourite.objects.for_user(account.user)
            .region_pins()
            .filter(region__region_id=SUBSCRIBED_REGION_ID)
            .count()
            == 1
        )

    def test_include_favourite_pulls_in_user_as_owner(self) -> None:
        """--include favourite pulls in USER and the dev user owns the Favourites."""
        call_command(
            "seed_test_data", "--include", "favourite", commit=True, verbosity=0
        )
        dev_user = User.objects.get(username=NORMAL_USER_EMAIL.lower())
        favourites = Favourite.objects.select_related("user")
        assert favourites.exists()
        for favourite in favourites:
            assert favourite.user == dev_user

    def test_favourite_prerequisite_note_reports_user(
        self, capsys: pytest.CaptureFixture
    ) -> None:
        """--include favourite reports USER among the pulled-in prerequisites."""
        call_command(
            "seed_test_data", "--include", "favourite", commit=True, verbosity=1
        )
        assert "user" in capsys.readouterr().out


@pytest.mark.django_db
@pytest.mark.xdist_group(name="seed_data_no_region")
class TestUserSeedingWithoutRegion:
    """USER seeding requires the CH-4115 MicroRegion to exist."""

    def test_missing_ch4115_region_errors_cleanly(self) -> None:
        """--include user without region fixtures raises a clear CommandError."""
        with pytest.raises(CommandError, match=SUBSCRIBED_REGION_ID):
            call_command(
                "seed_test_data", "--include", "user", commit=True, verbosity=0
            )


class TestContiguousGroups:
    """``_contiguous_groups`` partitions regions into touching groups (SNOW-534)."""

    # A 2x3 grid: a-b-c on the top row, d-e-f beneath, each cell touching its
    # horizontal and vertical neighbours.
    GRID = {
        "a": {"b", "d"},
        "b": {"a", "c", "e"},
        "c": {"b", "f"},
        "d": {"a", "e"},
        "e": {"b", "d", "f"},
        "f": {"c", "e"},
    }

    def test_every_region_appears_exactly_once(self) -> None:
        """The partition covers the input with no duplicates and no drops."""
        groups = _contiguous_groups(list(self.GRID), self.GRID, target_size=2)
        flat = [region for group in groups for region in group]
        assert sorted(flat) == sorted(self.GRID)
        assert len(flat) == len(set(flat))

    def test_groups_respect_the_size_cap(self) -> None:
        """No group exceeds ``target_size``."""
        groups = _contiguous_groups(list(self.GRID), self.GRID, target_size=3)
        assert max(len(group) for group in groups) <= 3

    def test_every_group_is_connected(self) -> None:
        """Each region past the first touches one already in its group.

        Contiguity is the property the layer depends on: ``unary_union`` over a
        disconnected set yields a MultiPolygon of separate outlines, which reads
        as no grouping at all.
        """
        for group in _contiguous_groups(list(self.GRID), self.GRID, target_size=4):
            reached = {group[0]}
            for region in group[1:]:
                assert self.GRID[region] & reached, (
                    f"{region} touches nothing in {group}"
                )
                reached.add(region)

    def test_partition_is_deterministic(self) -> None:
        """Repeated calls produce identical groups, so bulletin IDs are stable."""
        first = _contiguous_groups(list(self.GRID), self.GRID, target_size=2)
        second = _contiguous_groups(sorted(self.GRID, reverse=True), self.GRID, 2)
        assert first == second

    def test_isolated_region_forms_its_own_group(self) -> None:
        """A region with no unassigned neighbours is a group of one."""
        adjacency = {**self.GRID, "z": set()}
        groups = _contiguous_groups([*self.GRID, "z"], adjacency, target_size=4)
        assert ["z"] in groups

    def test_real_fixture_partitions_into_ten_groups(self) -> None:
        """The CH fixture yields the group count the seeder's tests assume.

        Guards the tuned ``_GROUP_TARGET_SIZE``: a fixture change that shifts
        the adjacency graph would otherwise silently change how many bulletins
        the seeder creates.
        """
        region_data = json.loads(_EAWS_CH_FIXTURE.read_text())
        region_ids = [
            row["fields"]["region_id"]
            for row in region_data
            if row["model"] == "regions.microregion"
        ]
        groups = _contiguous_groups(region_ids, _adjacency_from_fixture(region_data))
        assert len(groups) == _EXPECTED_MAP_DATE_GROUPS
        assert sum(len(group) for group in groups) == len(region_ids)


class TestAdjacencyFromFixture:
    """``_adjacency_from_fixture`` flattens and symmetrises the fixture graph."""

    def test_natural_key_lists_are_flattened_and_symmetrised(self) -> None:
        """Neighbour entries are one-element natural keys; edges go both ways."""
        rows = [
            {
                "model": "regions.microregion",
                "fields": {"region_id": "CH-1", "neighbours": [["CH-2"]]},
            },
            {
                "model": "regions.microregion",
                "fields": {"region_id": "CH-2", "neighbours": []},
            },
            {"model": "regions.majorregion", "fields": {"prefix": "CH-1x"}},
        ]
        adjacency = _adjacency_from_fixture(rows)
        assert adjacency["CH-1"] == {"CH-2"}
        # CH-2 lists no neighbours, but the edge exists from CH-1's side.
        assert adjacency["CH-2"] == {"CH-1"}


@pytest.mark.django_db
@pytest.mark.xdist_group(name="seed_data_users")
@pytest.mark.usefixtures("_regions")
class TestTripSeeding:
    """The dev user's route and the trip planned off it (SNOW-834).

    Seeded so a developer can open /trips/ and the map's routes panel on a
    fresh database and find something there — the trips surfaces were
    otherwise empty until you uploaded a GPX by hand.
    """

    def test_include_trip_pulls_in_route_and_user(self) -> None:
        """Neither prerequisite has to be named."""
        call_command("seed_test_data", "--include", "trip", commit=True, verbosity=0)

        assert Route.objects.count() == 1 + len(canonical_paths())
        assert Trip.objects.count() == 1
        assert User.objects.filter(email=NORMAL_USER_EMAIL).exists()

    def test_the_trip_meeting_point_carries_a_fake_address(self) -> None:
        """``create_trip`` mints it with a null address; the seed stamps it.

        In production ``_fill_meeting_address`` converts it on the first
        trip-page render, and there is no page render in a seed run — so a
        seeded trip would show its meeting point as the coordinate pair
        that is the fallback for a conversion that never happened.
        """
        call_command("seed_test_data", "--include", "trip", commit=True, verbosity=0)

        meeting_point = Trip.objects.get().meeting_point
        address = meeting_point.three_word_address
        assert address is not None
        assert len(address.split(".")) == 3
        assert meeting_point.what3words_fetched_at is not None

    def test_include_route_seeds_no_trip(self) -> None:
        """The dependency runs one way only."""
        call_command("seed_test_data", "--include", "route", commit=True, verbosity=0)

        assert Route.objects.count() == 1 + len(canonical_paths())
        assert Trip.objects.count() == 0

    def test_the_route_derived_fields_come_from_the_parser(self) -> None:
        """Seeded through create_route, so the row agrees with its geometry.

        The failure this rules out is a hand-written distance or bounds that
        describes a different track from the one stored — which is what a
        factory call with the derived fields spelled out invites.
        """
        call_command("seed_test_data", "--include", "route", commit=True, verbosity=0)

        route = Route.objects.get(source_filename="seed-route.gpx")
        assert route.point_count == len(route.points)
        longitudes = [point[0] for point in route.points]
        latitudes = [point[1] for point in route.points]
        assert route.bounds == [
            min(longitudes),
            min(latitudes),
            max(longitudes),
            max(latitudes),
        ]
        assert route.distance_m > 0
        # The track only climbs, so this is a true zero rather than a null.
        assert route.ascent_m == pytest.approx(700.0)
        assert route.descent_m == 0.0
        # A recorded upload's shape: the GPX carries per-point times.
        assert route.started_at is not None
        assert route.finished_at is not None

    def test_the_trip_is_upcoming(self) -> None:
        """Dated ahead of today, alone in a seed of pinned April 2026 dates.

        A trip dated in the past files under "Past" and its share link is
        already dead, which is the one state manual testing cannot use.
        """
        call_command("seed_test_data", "--include", "trip", commit=True, verbosity=0)

        assert Trip.objects.get().date > timezone.localdate()

    def test_the_trip_went_through_the_service(self) -> None:
        """It carries a snapshot, a meeting point and the organiser's row.

        All three are create_trip's work. A trip built straight from the
        factory can be made to look like this; one that actually went
        through the service proves the path still works.
        """
        call_command("seed_test_data", "--include", "trip", commit=True, verbosity=0)

        trip = Trip.objects.get()
        route = Route.objects.get(source_filename="seed-route.gpx")
        # SNOW-751: the seed route is timed; a trip's snapshot is time-free.
        assert trip.points == strip_time(route.points)
        assert trip.meeting_point is not None
        assert trip.participants.filter(user=trip.created_by).exists()


@pytest.mark.django_db
@pytest.mark.usefixtures("_regions")
class TestWeatherSeeding:
    """Today's weather, so the meteogram draws in a fresh database (SNOW-1108)."""

    def test_include_weather_pulls_in_location(self) -> None:
        """Each seeded Location, the centroid and a resort pin get a week of rows."""
        call_command("seed_test_data", "--include", "weather", commit=True, verbosity=0)

        centroid = MicroRegion.objects.get(region_id="CH-4115").centroid_location
        assert centroid is not None
        today = timezone.localdate()
        assert _seeded_locations().count() == _EXPECTED_LOCATIONS + 1
        # The seeded pins, the centroid and one resort pin (SNOW-768).
        assert Weather.objects.count() == (_EXPECTED_LOCATIONS + 2) * FORECAST_DAYS
        assert set(Weather.objects.values_list("observed_on", flat=True)) == {
            today + timedelta(days=n) for n in range(FORECAST_DAYS)
        }
        assert Weather.objects.filter(location=centroid).exists()

    def test_the_first_ch4115_resort_pin_by_slug_gets_rows(self) -> None:
        """SNOW-768: a second public place, chosen by slug, never by row order."""
        call_command("seed_test_data", "--include", "weather", commit=True, verbosity=0)

        expected = (
            Resort.objects.filter(region__region_id="CH-4115", location__isnull=False)
            .order_by("slug")
            .first()
        )
        assert expected is not None
        resort_rows = Weather.objects.filter(
            location__pinned_resorts__isnull=False
        ).values_list("location__pinned_resorts__slug", flat=True)
        assert set(resort_rows) == {expected.slug}
        assert len(resort_rows) == FORECAST_DAYS
        public_with_rows = (
            Location.objects.public()
            .filter(weather__observed_on=timezone.localdate())
            .distinct()
        )
        assert public_with_rows.count() >= 2

    def test_no_ch4115_resort_pin_is_a_clear_error(self) -> None:
        """Without import_resorts' pins the seed fails rather than seed fewer rows."""
        Resort.objects.filter(region__region_id="CH-4115").update(location=None)

        with pytest.raises(CommandError, match="import_resorts --commit"):
            call_command(
                "seed_test_data", "--include", "weather", commit=True, verbosity=0
            )
        assert not Weather.objects.exists()

    def test_a_row_has_the_shape_fetch_writes(self) -> None:
        """One row per day, each with its own 24 hours, all forecast today."""
        call_command("seed_test_data", "--include", "weather", commit=True, verbosity=0)

        today = timezone.localdate()
        location = Weather.objects.values_list("location", flat=True).first()
        rows = list(Weather.objects.filter(location=location).order_by("observed_on"))
        assert len(rows) == FORECAST_DAYS
        for row in rows:
            assert row.forecast_on == today
            assert row.hourly is not None
            assert len(row.hourly) == 24
            assert row.hourly[0]["time"] == f"{row.observed_on.isoformat()}T00:00"

    def test_higher_pins_are_colder(self) -> None:
        """The lapse rate makes the 2700 m pin colder than the 1500 m one."""
        call_command("seed_test_data", "--include", "weather", commit=True, verbosity=0)

        today = timezone.localdate()
        low = Weather.objects.get(location__elevation_m=1500.0, observed_on=today)
        high = Weather.objects.get(location__elevation_m=2700.0, observed_on=today)
        assert high.temperature_2m_max is not None
        assert low.temperature_2m_max is not None
        assert high.temperature_2m_max < low.temperature_2m_max

    def test_the_centroid_sheet_draws_the_meteogram(self, client: Client) -> None:
        """The map's one public symbol opens a sheet with the hourly chart."""
        call_command("seed_test_data", "--include", "weather", commit=True, verbosity=0)
        centroid = MicroRegion.objects.get(region_id="CH-4115").centroid_location
        assert centroid is not None

        response = client.get(
            reverse("api:weather_detail", kwargs={"short_id": centroid.short_id})
        )

        assert response.status_code == 200
        html = response.json()["html"]
        assert 'data-testid="weather-detail-hourly' in html
        assert 'data-sheet-detents="peek,half,full"' in html


@pytest.fixture(scope="class")
def _seeded_all(_regions: None, django_db_blocker: DjangoDbBlocker) -> None:
    """Run ``seed_test_data --all --commit`` once for the class.

    The full seed takes ~2 s, and eleven tests used to run it each, only to
    read what it wrote. Committed outside any test transaction, the dataset
    survives each test's rollback; ``_regions`` flushes it on teardown. It
    runs before the autouse host stubs, so it applies them itself.
    """
    del _regions
    with django_db_blocker.unblock(), no_live_hosts():
        call_command("seed_test_data", "--all", commit=True, verbosity=0)


@pytest.mark.django_db
@pytest.mark.xdist_group(name="seed_data_all")
@pytest.mark.usefixtures("_seeded_all")
class TestSeedAll:
    """What one ``--all --commit`` run writes, seeded once for the class."""

    def test_all_creates_full_dataset(self) -> None:
        """--commit --all creates 178 region rows across 39 grouped bulletins."""
        assert Bulletin.objects.count() == _EXPECTED_BULLETINS
        assert RegionBulletin.objects.count() == _EXPECTED_TOTAL
        assert RegionDayRating.objects.count() == _EXPECTED_TOTAL

    def test_all_bulletins_have_current_render_model_version(self) -> None:
        """Every seeded Bulletin carries the current render-model version."""
        for bulletin in Bulletin.objects.all():
            assert bulletin.render_model_version == RENDER_MODEL_VERSION
            assert bulletin.render_model.get("version") == RENDER_MODEL_VERSION

    def test_ch4115_has_full_april_detail(self) -> None:
        """CH-4115 gets a rating for every April day (30)."""
        assert RegionDayRating.objects.filter(region__region_id="CH-4115").count() == 30

    def test_map_date_bulletins_cover_regions_in_groups(self) -> None:
        """The map date is covered by 10 multi-region bulletins (SNOW-534)."""
        map_date_bulletins = Bulletin.objects.filter(valid_from__date=MAP_DATE)
        assert map_date_bulletins.count() == _EXPECTED_MAP_DATE_GROUPS
        # Every CH micro-region is still covered, exactly once — the grouping
        # changes how many bulletins there are, not the region coverage.
        region_ids = list(
            RegionBulletin.objects.filter(bulletin__in=map_date_bulletins).values_list(
                "region__region_id", flat=True
            )
        )
        assert len(region_ids) == len(set(region_ids))
        assert len(region_ids) == _EXPECTED_TOTAL - 29
        # And at least one bulletin genuinely spans several regions, which is
        # the whole point — a pass with 10 single-region bulletins would be a
        # regression this assertion catches.
        biggest = max(b.regions.count() for b in map_date_bulletins)
        assert biggest > 1

    def test_detail_bulletins_stay_single_region(self) -> None:
        """CH-4115's April detail bulletins cover that region alone."""
        detail = Bulletin.objects.filter(valid_from__date=date(2026, 4, 9))
        assert detail.count() == 1
        links = RegionBulletin.objects.filter(bulletin=detail.get())
        assert [link.region.region_id for link in links] == ["CH-4115"]

    def test_bulletin_groupings_are_seeded_for_the_grouped_bulletins(self) -> None:
        """Each multi-region bulletin gets a dissolved BulletinGrouping with real geometry.

        The 29 single-region CH-4115 detail bulletins get none: their outline
        would duplicate that region's own boundary (SNOW-1001).
        """
        assert BulletinGrouping.objects.count() == _EXPECTED_MAP_DATE_GROUPS
        assert not BulletinGrouping.objects.exclude(target_date=MAP_DATE).exists()
        for grouping in BulletinGrouping.objects.filter(target_date=MAP_DATE):
            assert grouping.boundary["type"] in {"Polygon", "MultiPolygon"}
            assert grouping.countries == ["CH"]

    def test_all_seeds_the_new_models(self) -> None:
        """--all seeds the stage-2 Location/Favourite layer.

        Two Locations MORE than the seeded pins: ``create_trip`` mints an
        anonymous row for the trip's meeting point (SNOW-834), and the
        weather seed links the CH-4115 centroid (SNOW-1108). Counted here
        rather than filtered out, so the number stays an honest total.
        """
        # + the trip's meeting point + the CH-4115 centroid (weather).
        assert _seeded_locations().count() == _EXPECTED_LOCATIONS + 2
        assert Trip.objects.get().meeting_point is not None
        # SNOW-802: placed pins only — the dev user's region pin is not one.
        assert Favourite.objects.placed().count() == _EXPECTED_FAVOURITES

    def test_favourites_reference_seeded_locations(self) -> None:
        """Each placed Favourite points at a seeded Location."""
        seeded_ids = set(_seeded_locations().values_list("pk", flat=True))
        for favourite in Favourite.objects.placed().select_related("location"):
            assert favourite.location is not None
            assert favourite.location.pk in seeded_ids

    def test_all_seeds_dev_users(self) -> None:
        """--all includes the two named dev accounts."""
        assert User.objects.filter(username=SUPERUSER_EMAIL.lower()).exists()
        assert User.objects.filter(username=NORMAL_USER_EMAIL.lower()).exists()

    def test_all_seeds_the_routes_and_one_trip(self) -> None:
        """All belong to the seeded normal dev user, and the trip picks one.

        Five routes since SNOW-989: the synthetic one this command has
        always written, plus the four canonical tracks. The trip is still
        planned off the synthetic one, which ``_seed_routes`` returns first
        for exactly that reason.
        """
        routes = Route.objects.all()
        trip = Trip.objects.get()
        assert routes.count() == 1 + len(canonical_paths())
        assert {route.user.email for route in routes} == {NORMAL_USER_EMAIL}
        assert trip.created_by.email == NORMAL_USER_EMAIL
        assert trip.route is not None
        assert trip.route.source_filename == "seed-route.gpx"

    def test_the_weather_feed_carries_two_places_with_days(
        self, client: Client
    ) -> None:
        """After --all --commit the map's weather feed has two places to draw."""
        response = client.get(reverse("api:weather_geojson"))

        assert response.status_code == 200
        with_days = [f for f in response.json()["features"] if f["properties"]["days"]]
        assert len(with_days) >= 2
