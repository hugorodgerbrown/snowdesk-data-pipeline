"""
tests/accounts/services/test_time_zone.py — the account's time zone (SNOW-1551).

Covers ``apps.accounts.services.time_zone``:
  - valid_zone accepts only names zoneinfo knows, and validate_zone puts the
    same rule on the model fields;
  - account_zone falls back to Swiss time;
  - set_zone saves the zone and clears a decline, and refuses an unknown one;
  - zone_label takes the city segment; zone_groups lists every zone by area.
"""

from __future__ import annotations

from zoneinfo import ZoneInfo, available_timezones

import pytest
from django.core.exceptions import ValidationError

from apps.accounts.services.time_zone import (
    DEFAULT_ZONE,
    account_zone,
    set_zone,
    valid_zone,
    validate_zone,
    zone_groups,
    zone_label,
)
from tests.factories import AccountFactory


class TestValidZone:
    """valid_zone is the one rule every write path calls."""

    @pytest.mark.parametrize("name", ["Europe/London", "America/New_York", "UTC"])
    def test_known_zone_is_returned(self, name: str) -> None:
        """A name zoneinfo knows comes back unchanged."""
        assert valid_zone(name) == name

    def test_surrounding_whitespace_is_stripped(self) -> None:
        """Whitespace round a known name does not make it invalid."""
        assert valid_zone("  Europe/Zurich ") == "Europe/Zurich"

    @pytest.mark.parametrize(
        "name", ["", "Mars/Olympus_Mons", "europe/london", "../etc/passwd", None, 5]
    )
    def test_unknown_or_blank_is_none(self, name: object) -> None:
        """Blank, unknown, wrongly-cased and non-string values are refused."""
        assert valid_zone(name) is None  # type: ignore[arg-type]  # deliberately wrong types


class TestValidateZone:
    """validate_zone is the model fields' validator."""

    def test_blank_passes(self) -> None:
        """A blank value is allowed: the fields are optional."""
        validate_zone("")

    def test_known_zone_passes(self) -> None:
        """A known zone raises nothing."""
        validate_zone("Asia/Tokyo")

    def test_unknown_zone_raises(self) -> None:
        """An unknown zone is a ValidationError."""
        with pytest.raises(ValidationError):
            validate_zone("Nowhere/Special")

    @pytest.mark.django_db
    def test_model_full_clean_rejects_unknown_zone(self) -> None:
        """The fields carry the validator, so full_clean refuses a bad zone."""
        account = AccountFactory.create()
        account.time_zone = "Nowhere/Special"
        with pytest.raises(ValidationError) as excinfo:
            account.full_clean()
        assert "time_zone" in excinfo.value.message_dict


@pytest.mark.django_db
class TestAccountZone:
    """account_zone reads the saved zone, or Swiss time."""

    def test_saved_zone(self) -> None:
        """A saved zone is the one returned."""
        account = AccountFactory.create(time_zone="Europe/London")
        assert account_zone(account) == ZoneInfo("Europe/London")

    def test_blank_falls_back_to_zurich(self) -> None:
        """An account with no saved zone is treated as Swiss time."""
        account = AccountFactory.create(time_zone="")
        assert account_zone(account) == ZoneInfo(DEFAULT_ZONE)
        assert DEFAULT_ZONE == "Europe/Zurich"

    def test_unknown_saved_zone_falls_back_to_zurich(self) -> None:
        """A stored name zoneinfo no longer knows is treated as Swiss time."""
        account = AccountFactory.create(time_zone="Gone/Away")
        assert account_zone(account) == ZoneInfo(DEFAULT_ZONE)


@pytest.mark.django_db
class TestSetZone:
    """set_zone saves the zone and clears any decline."""

    def test_saves_zone_and_clears_decline(self) -> None:
        """An old decline cannot suppress a later offer."""
        account = AccountFactory.create(
            time_zone="Europe/Zurich", time_zone_declined="Europe/London"
        )
        set_zone(account, "America/New_York")
        account.refresh_from_db()
        assert account.time_zone == "America/New_York"
        assert account.time_zone_declined == ""

    def test_unknown_zone_raises_and_changes_nothing(self) -> None:
        """An unknown zone is refused before anything is written."""
        account = AccountFactory.create(
            time_zone="Europe/Zurich", time_zone_declined="Europe/London"
        )
        with pytest.raises(ValueError, match="Unknown time zone"):
            set_zone(account, "Nowhere/Special")
        account.refresh_from_db()
        assert account.time_zone == "Europe/Zurich"
        assert account.time_zone_declined == "Europe/London"


class TestZoneLabel:
    """zone_label is the IANA city segment, underscores as spaces."""

    @pytest.mark.parametrize(
        ("name", "label"),
        [
            ("Europe/London", "London"),
            ("America/New_York", "New York"),
            ("America/Argentina/Buenos_Aires", "Buenos Aires"),
            ("UTC", "UTC"),
            ("", ""),
        ],
    )
    def test_label(self, name: str, label: str) -> None:
        """The last segment is the friendly name."""
        assert zone_label(name) == label


class TestZoneGroups:
    """zone_groups lists every zone, grouped by area."""

    def test_every_zone_is_listed_once(self) -> None:
        """No curated subset: every available zone appears exactly once."""
        names = [name for _area, choices in zone_groups() for name, _ in choices]
        assert sorted(names) == sorted(available_timezones())

    def test_grouped_by_area_with_labels(self) -> None:
        """Europe/London sits under Europe, labelled London."""
        groups = dict(zone_groups())
        assert ("Europe/London", "London") in groups["Europe"]

    def test_names_without_area_go_last_under_other(self) -> None:
        """UTC has no area, so it is in the trailing Other group."""
        area, choices = zone_groups()[-1]
        assert str(area) == "Other"
        assert ("UTC", "UTC") in choices
