"""
tests/core/test_admin.py — Tests for the admin's "Defaults" page (SNOW-1713).

apps.core.admin.TunableValueAdmin replaces the TunableValue changelist with
one page of every declared tunable. Covers: it lists each group and row with
its code default and limits; a value within limits is saved and read at
once; a value out of limits is refused on its field; "Use code default"
clears a row; the add and change views lead to the page; and only staff
holding core.change_tunablevalue reach it (view-only staff and staff without
the permission get 403, a reader is sent to the admin login).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from django.contrib.auth.models import Permission
from django.core.cache import cache
from django.test import Client
from django.urls import reverse

from apps.core import tunables
from apps.core.models import TunableValue
from tests.factories import TunableValueFactory, UserFactory

PAGE = reverse("admin:core_tunablevalue_changelist")


@pytest.fixture(autouse=True)
def _empty_cache() -> Iterator[None]:
    """Start and end each test with no cached overrides."""
    cache.clear()
    yield
    cache.clear()


def _staff(*codenames: str) -> Client:
    """Return a client signed in as staff holding the given core permissions."""
    user = UserFactory.create(is_staff=True)
    for codename in codenames:
        user.user_permissions.add(
            Permission.objects.get(content_type__app_label="core", codename=codename)
        )
    client = Client()
    client.force_login(user)
    return client


def _form(**changes: Any) -> dict[str, Any]:
    """Return the page's POST data: every weather tunable on its code default, plus changes.

    A key in ``changes`` (dots as ``__``) sets that value and unticks its
    "Use code default" box; ``False`` for a switch is sent by leaving it out.
    """
    data: dict[str, Any] = {}
    for each in tunables.registered():
        name = each.key.replace(".", "__")
        if name in changes:
            if changes[name] is not False:
                data[name] = changes[name]
        else:
            data[f"{name}__use_default"] = "on"
            if each.kind == "int":
                data[name] = each.default
            elif each.default:
                data[name] = "on"
    return data


@pytest.mark.django_db
class TestDefaultsPage:
    """The page lists every tunable and saves it."""

    def test_lists_each_group_and_row(self) -> None:
        """Each weather map tunable shows with its code default and limits."""
        response = _staff("change_tunablevalue").get(PAGE)
        assert response.status_code == 200
        html = response.content.decode()
        assert "<caption>Weather map</caption>" in html
        for each in tunables.registered():
            assert f'data-tunable="{each.key}"' in html
            assert each.label in html
        assert "10–100, step 5" in html
        assert "15–100, step 5" in html
        assert "On or off" in html

    def test_saves_a_value_within_limits_and_drops_the_cache(
        self, django_capture_on_commit_callbacks: Any
    ) -> None:
        """A saved value writes a row and is read once the save commits."""
        assert tunables.value("weather.map.fade") == 60
        with django_capture_on_commit_callbacks(execute=True):
            response = _staff("change_tunablevalue").post(
                PAGE, _form(weather__map__fade=80)
            )
        assert response.status_code == 302
        assert response["Location"] == PAGE
        assert TunableValue.objects.get(key="weather.map.fade").value == 80
        assert tunables.value("weather.map.fade") == 80

    def test_saves_a_switch_off(self) -> None:
        """An unticked switch, off its default, is saved as False."""
        _staff("change_tunablevalue").post(PAGE, _form(weather__map__eaws=False))
        assert TunableValue.objects.get(key="weather.map.eaws").value is False

    def test_refuses_a_value_out_of_limits(self) -> None:
        """Out of limits: nothing saved, the field shows why."""
        response = _staff("change_tunablevalue").post(PAGE, _form(weather__map__fade=5))
        assert response.status_code == 200
        assert "Must be from 15 to 100." in response.content.decode()
        assert not TunableValue.objects.exists()

    def test_refuses_a_value_off_the_step(self) -> None:
        """Off the step of 5: refused."""
        response = _staff("change_tunablevalue").post(
            PAGE, _form(weather__map__regions=33)
        )
        assert "Must be 0 plus a multiple of 5." in response.content.decode()
        assert not TunableValue.objects.exists()

    def test_use_code_default_deletes_the_row(
        self, django_capture_on_commit_callbacks: Any
    ) -> None:
        """A ticked "Use code default" clears the override."""
        TunableValueFactory.create(key="weather.map.fade", value=80)
        with django_capture_on_commit_callbacks(execute=True):
            _staff("change_tunablevalue").post(PAGE, _form())
        assert not TunableValue.objects.exists()
        assert tunables.value("weather.map.fade") == 60

    @pytest.mark.parametrize("typed", ["", "abc"])
    def test_use_code_default_ignores_the_typed_value(
        self, typed: str, django_capture_on_commit_callbacks: Any
    ) -> None:
        """An empty or mistyped value beside a ticked box does not block the save."""
        TunableValueFactory.create(key="weather.map.fade", value=80)
        data = _form(weather__map__regions=50)
        data["weather__map__fade"] = typed
        with django_capture_on_commit_callbacks(execute=True):
            response = _staff("change_tunablevalue").post(PAGE, data)
        assert response.status_code == 302
        assert list(TunableValue.objects.values_list("key", "value")) == [
            ("weather.map.regions", 50)
        ]

    def test_an_empty_value_needs_the_default_box(self) -> None:
        """An empty value with the box unticked is refused, saying why."""
        data = _form(weather__map__fade="")
        response = _staff("change_tunablevalue").post(PAGE, data)
        assert response.status_code == 200
        assert "Enter a value, or tick Use code default." in response.content.decode()
        assert not TunableValue.objects.exists()

    def test_shows_a_saved_value_unticked(self) -> None:
        """A saved override shows as the field's value, its default box unticked."""
        TunableValueFactory.create(key="weather.map.fade", value=80)
        html = _staff("change_tunablevalue").get(PAGE).content.decode()
        assert 'name="weather__map__fade" value="80"' in html
        assert 'name="weather__map__fade__use_default" id' in html
        assert (
            'name="weather__map__regions__use_default" id="id_weather__map__regions__use_default" checked'
            in html
        )

    def test_add_and_change_lead_to_the_page(self) -> None:
        """A row is never added or edited alone."""
        row = TunableValueFactory.create()
        client = _staff("change_tunablevalue")
        add = client.get(reverse("admin:core_tunablevalue_add"))
        change = client.get(reverse("admin:core_tunablevalue_change", args=[row.pk]))
        assert (add.status_code, add["Location"]) == (302, PAGE)
        assert (change.status_code, change["Location"]) == (302, PAGE)


@pytest.mark.django_db
class TestDefaultsPermissions:
    """Only staff with core.change_tunablevalue reach the page."""

    def test_staff_without_the_permission_get_403(self) -> None:
        """Staff alone is not enough."""
        assert _staff().get(PAGE).status_code == 403

    def test_view_only_staff_get_403(self) -> None:
        """View permission alone does not show a read-only page."""
        client = _staff("view_tunablevalue")
        assert client.get(PAGE).status_code == 403
        assert client.post(PAGE, _form(weather__map__fade=80)).status_code == 403
        assert client.get(reverse("admin:core_tunablevalue_add")).status_code == 403
        assert not TunableValue.objects.exists()

    def test_a_reader_is_sent_to_the_admin_login(self) -> None:
        """A signed-in reader who is not staff never sees it."""
        client = Client()
        client.force_login(UserFactory.create(is_staff=False))
        response = client.get(PAGE)
        assert response.status_code == 302
        assert reverse("admin:login") in response["Location"]
