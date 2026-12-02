"""
tests/feedback/test_admin.py — The feedback inbox in the Django admin (SNOW-1503).

The changelist and change page render for staff, and nobody can add a
message by hand.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from tests.factories import FeedbackMessageFactory


@pytest.fixture
def staff_client(client: Client) -> Client:
    """Return a client signed in as a superuser.

    Args:
        client: The Django test client.

    Returns:
        The signed-in client.

    """
    admin = User.objects.create_superuser("boss@example.com", "boss@example.com", "pw")
    client.force_login(admin)
    return client


@pytest.mark.django_db
class TestFeedbackAdmin:
    """The changelist and change page render and refuse adding."""

    def test_changelist_lists_messages(self, staff_client: Client) -> None:
        """The inbox shows the message's start, and no page column."""
        FeedbackMessageFactory.create(message="Hello from the map")
        response = staff_client.get(
            reverse("admin:feedback_feedbackmessage_changelist")
        )
        assert response.status_code == 200
        assert "Hello from the map" in response.content.decode()
        assert "column-page" not in response.content.decode()

    def test_change_page_renders(self, staff_client: Client) -> None:
        """One message opens, with status editable."""
        feedback = FeedbackMessageFactory.create()
        response = staff_client.get(
            reverse("admin:feedback_feedbackmessage_change", args=[feedback.pk])
        )
        assert response.status_code == 200
        assert 'name="status"' in response.content.decode()

    def test_status_moves_from_the_changelist(self, staff_client: Client) -> None:
        """list_editable status walks a message New → Read → Done."""
        from apps.feedback.models import FeedbackMessage

        feedback = FeedbackMessageFactory.create()
        url = reverse("admin:feedback_feedbackmessage_changelist")
        for status in (FeedbackMessage.STATUS.READ, FeedbackMessage.STATUS.DONE):
            response = staff_client.post(
                url,
                {
                    "form-TOTAL_FORMS": "1",
                    "form-INITIAL_FORMS": "1",
                    "form-0-id": str(feedback.pk),
                    "form-0-status": status,
                    "_save": "Save",
                },
            )
            assert response.status_code == 302
            feedback.refresh_from_db()
            assert feedback.status == status

    def test_cannot_add_by_hand(self, staff_client: Client) -> None:
        """Feedback comes from readers only."""
        response = staff_client.get(reverse("admin:feedback_feedbackmessage_add"))
        assert response.status_code == 403
