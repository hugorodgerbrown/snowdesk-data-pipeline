"""
tests/social/test_admin.py — SocialPost in the Django admin (SNOW-1631).

The changelist and change page render for staff, and nobody can add a
post by hand: a day's post is prepared by prepare_social_briefing.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from tests.factories import ResortFactory, SocialPostFactory


@pytest.fixture
def staff_client(client: Client) -> Client:
    """Return a client signed in as a superuser."""
    admin = User.objects.create_superuser("boss@example.com", "boss@example.com", "pw")
    client.force_login(admin)
    return client


@pytest.mark.django_db
class TestSocialPostAdmin:
    """The changelist and change page render and refuse adding."""

    def test_changelist_lists_posts(self, staff_client: Client) -> None:
        """The day's resort appears in the list."""
        SocialPostFactory.create(resort=ResortFactory.create(name="Verbier"))
        response = staff_client.get(reverse("admin:social_socialpost_changelist"))
        assert response.status_code == 200
        assert "Verbier" in response.content.decode()

    def test_change_page_renders(self, staff_client: Client) -> None:
        """One post opens, read-only."""
        post = SocialPostFactory.create()
        response = staff_client.get(
            reverse("admin:social_socialpost_change", args=[post.pk])
        )
        assert response.status_code == 200

    def test_add_is_refused(self, staff_client: Client) -> None:
        """No post is typed in."""
        response = staff_client.get(reverse("admin:social_socialpost_add"))
        assert response.status_code == 403
