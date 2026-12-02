"""
tests/regions/test_admin.py — ResortAdmin's pin handling (SNOW-1144).

Covers:
  ResortAdmin.save_model — routes the edited coordinate through
                           set_resort_pin: creates, moves in place, clears.
  ResortAdminForm.clean  — refuses half a coordinate pair, and a canton
                           wrong for the region's country (SNOW-1509).
  change page            — renders with the pin Location read-only.
"""

from __future__ import annotations

from typing import Any

import pytest
from django.contrib.admin.sites import site
from django.test import Client, RequestFactory
from django.urls import reverse, set_urlconf
from pytest_django.fixtures import Settings

from apps.core.admin_host import ADMIN_URLCONF
from apps.locations.models import Location
from apps.regions.admin import ResortAdmin, ResortAdminForm
from apps.regions.models import MicroRegion, Resort
from apps.regions.services.resort_pin import set_resort_pin
from tests.factories import (
    LocationFactory,
    MicroRegionFactory,
    ResortFactory,
    UserFactory,
    non_swiss_micro_region,
)

pytestmark = pytest.mark.django_db


def _save(resort: Resort, **changes: Any) -> None:
    """Apply ``changes`` to ``resort`` and save it as the admin would."""
    for field, value in changes.items():
        setattr(resort, field, value)
    request = RequestFactory().post("/admin/")
    request.user = UserFactory.create(is_superuser=True)
    ResortAdmin(Resort, site).save_model(request, resort, form=None, change=True)


class TestSaveModel:
    """The admin's coordinate edits reach the pin Location."""

    def test_setting_coordinates_creates_the_pin(self) -> None:
        """An unpinned resort given a pair gets a Location there."""
        resort = ResortFactory.create()

        _save(resort, latitude=46.2, longitude=7.3)

        resort.refresh_from_db()
        assert resort.location is not None
        assert (resort.location.latitude, resort.location.longitude) == (46.2, 7.3)

    def test_a_save_keeps_a_pin_curated_from_a_place(self) -> None:
        """SNOW-1608: an admin save does not re-anchor away from the place."""
        place = LocationFactory.create(place=True, latitude=46.2, longitude=7.3)
        resort = ResortFactory.create()
        set_resort_pin(resort, None, None, place=place)

        _save(resort, name="Bruson")

        resort.refresh_from_db()
        assert resort.location == place
        assert place not in Location.objects.places()

    def test_editing_coordinates_moves_the_same_location(self) -> None:
        """A corrected coordinate moves the existing row in place."""
        resort = ResortFactory.create(latitude=46.1, longitude=7.4)
        original_pk = resort.location_id

        _save(resort, latitude=46.3, longitude=7.5)

        resort.refresh_from_db()
        assert resort.location_id == original_pk
        assert resort.location is not None
        assert (resort.location.latitude, resort.location.longitude) == (46.3, 7.5)

    def test_clearing_coordinates_clears_the_pin(self) -> None:
        """Blanking both fields clears the FK."""
        resort = ResortFactory.create(latitude=46.1, longitude=7.4)

        _save(resort, latitude=None, longitude=None)

        resort.refresh_from_db()
        assert resort.location is None


class TestResortAdminForm:
    """Half a pair is a form error, not a save-time exception."""

    def _data(self, **overrides: Any) -> dict[str, Any]:
        """Return a minimal valid form payload."""
        region = MicroRegionFactory.create()
        data: dict[str, Any] = {
            "name": "Verbier",
            "kind": Resort.Kind.RESORT,
            "tier": Resort.Tier.STANDARD,
            "region": region.pk,
            "canton": "VS",
        }
        data.update(overrides)
        return data

    def test_a_latitude_alone_is_refused(self) -> None:
        """Only one half of the pair is an error."""
        form = ResortAdminForm(data=self._data(latitude="46.1"))
        assert not form.is_valid()
        assert "both latitude and longitude" in str(form.errors)

    def test_a_full_pair_is_accepted(self) -> None:
        """Both halves validate."""
        form = ResortAdminForm(data=self._data(latitude="46.1", longitude="7.4"))
        assert form.is_valid(), form.errors

    def test_a_swiss_resort_without_a_canton_is_refused(self) -> None:
        """SNOW-1509: a CH region still needs a canton, shown on the field."""
        form = ResortAdminForm(data=self._data(canton=""))
        assert not form.is_valid()
        assert "in Switzerland" in str(form.errors["canton"])

    def test_an_austrian_resort_without_a_canton_is_accepted(self) -> None:
        """SNOW-1509: an AT region takes no canton."""
        region = non_swiss_micro_region()
        form = ResortAdminForm(data=self._data(region=region.pk, canton=""))
        assert form.is_valid(), form.errors

    def test_an_austrian_resort_with_a_canton_is_refused(self) -> None:
        """SNOW-1509: a canton on an AT resort is an error on ``canton``."""
        region = non_swiss_micro_region()
        form = ResortAdminForm(data=self._data(region=region.pk, canton="GR"))
        assert not form.is_valid()
        assert "outside Switzerland" in str(form.errors["canton"])


def test_change_page_shows_the_pin_location() -> None:
    """The change page renders, with the pin Location among its fields."""
    client = Client()
    client.force_login(UserFactory.create(is_superuser=True, is_staff=True))
    resort = ResortFactory.create(latitude=46.1, longitude=7.4)

    response = client.get(reverse("admin:regions_resort_change", args=[resort.pk]))

    assert response.status_code == 200
    assert "field-location" in response.content.decode()


@pytest.mark.django_db
class TestRetiredResortsInTheAdmin:
    """SNOW-1404: the admin sees every resort and can filter by retirement."""

    def _client(self) -> Client:
        """Return a client signed in as a superuser."""
        client = Client()
        client.force_login(UserFactory.create(is_superuser=True, is_staff=True))
        return client

    def test_changelist_shows_retired_rows_and_filters(self) -> None:
        """Unfiltered shows both; the filter narrows to one state."""
        ResortFactory.create(name="Live Hill")
        ResortFactory.create(name="Gone Hill", retired=True)
        client = self._client()
        url = reverse("admin:regions_resort_changelist")

        everything = client.get(url).content.decode()
        assert "Live Hill" in everything and "Gone Hill" in everything
        retired = client.get(url, {"retired": "retired"}).content.decode()
        assert "Gone Hill" in retired and "Live Hill" not in retired
        live = client.get(url, {"retired": "live"}).content.decode()
        assert "Live Hill" in live and "Gone Hill" not in live

    def test_change_page_opens_a_retired_resort(self) -> None:
        """A retired resort opens, with its Retirement fieldset."""
        resort = ResortFactory.create(retired=True, retired_note="lifts shut")
        response = self._client().get(
            reverse("admin:regions_resort_change", args=[resort.pk])
        )
        assert response.status_code == 200
        assert "Retirement" in response.content.decode()
        assert "lifts shut" in response.content.decode()


class TestViewOnSite:
    """SNOW-1612: View on site is on SITE_BASE_URL, whatever the admin's host."""

    def test_a_resort_links_to_its_page(self, settings: Settings) -> None:
        """The resort's page, absolute on the main site."""
        settings.SITE_BASE_URL = "https://snowdesk.example"
        resort = ResortFactory.create(name="Verbier")
        admin = site._registry[Resort]

        assert admin.get_view_on_site_url(resort) == (
            f"https://snowdesk.example/resorts/{resort.slug}/"
        )

    def test_a_resort_with_no_slug_has_no_link(self) -> None:
        """No slug, no page, no link."""
        resort = ResortFactory.build(slug="")

        assert site._registry[Resort].get_view_on_site_url(resort) is None

    def test_a_region_links_to_its_bulletin(self, settings: Settings) -> None:
        """The region's evergreen bulletin page, absolute on the main site."""
        settings.SITE_BASE_URL = "https://snowdesk.example"
        region = MicroRegionFactory.create()

        assert site._registry[MicroRegion].get_view_on_site_url(region) == (
            f"https://snowdesk.example{region.get_absolute_url()}"
        )

    def test_a_region_with_no_name_has_no_link(self) -> None:
        """An unnamed region's URL would have no slug, so there is no link."""
        region = MicroRegionFactory.build(name="")

        assert site._registry[MicroRegion].get_view_on_site_url(region) is None

    def test_public_urls_reverse_under_the_admin_urlconf(self) -> None:
        """get_absolute_url names main-site pages even on the admin host."""
        resort = ResortFactory.create()
        region = MicroRegionFactory.create()
        expected = (resort.get_absolute_url(), region.get_absolute_url())
        set_urlconf(ADMIN_URLCONF)
        try:
            assert (resort.get_absolute_url(), region.get_absolute_url()) == expected
        finally:
            set_urlconf(None)
