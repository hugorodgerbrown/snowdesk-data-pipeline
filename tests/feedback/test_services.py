"""
tests/feedback/test_services.py — submit_feedback and its email (SNOW-1503).

The row is saved; the notification is a task (invariant 3) that emails the
feedback address with Reply-To set to the sender, and nothing is sent when
the address is unset. Tests run on the ImmediateBackend, so the task runs
at commit and mail.outbox shows the result.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest
from django.core import mail

from apps.feedback.models import FeedbackMessage
from apps.feedback.services import send_feedback_notification, submit_feedback
from tests.factories import FeedbackMessageFactory


def _submit(**overrides: Any) -> FeedbackMessage:
    """Call submit_feedback with plain defaults.

    Args:
        **overrides: Arguments to replace.

    Returns:
        The saved message.

    """
    kwargs: dict[str, Any] = {
        "message": "The slope layer is great.",
        "email": "reader@example.com",
        "user": None,
        "release": "v74",
        "user_agent": "UA",
    }
    kwargs.update(overrides)
    return submit_feedback(**kwargs)


@pytest.mark.django_db(transaction=True)
class TestSubmitFeedback:
    """Saving a message and queueing its email."""

    def test_saves_the_row(self, settings: Any) -> None:
        """Every argument lands on the row; the user agent is truncated."""
        settings.FEEDBACK_NOTIFY_EMAIL = ""
        feedback = _submit(user_agent="x" * 400)
        feedback.refresh_from_db()
        assert feedback.message == "The slope layer is great."
        assert feedback.release == "v74"
        assert len(feedback.user_agent) == 300

    def test_emails_the_feedback_address_with_reply_to(self, settings: Any) -> None:
        """One email to the feedback address, answerable with Reply."""
        settings.FEEDBACK_NOTIFY_EMAIL = "feedback@example.com"
        feedback = _submit()
        (message,) = mail.outbox
        assert message.to == ["feedback@example.com"]
        assert message.reply_to == ["reader@example.com"]
        assert message.subject.startswith("Snowdesk feedback: The slope layer")
        assert "The slope layer is great." in message.body
        assert "Page:" not in message.body
        assert f"/admin/feedback/feedbackmessage/{feedback.pk}/change/" in message.body

    def test_the_admin_link_is_on_the_admin_host(self, settings: Any) -> None:
        """SNOW-1612: with ADMIN_HOST set, the email links to that host."""
        settings.FEEDBACK_NOTIFY_EMAIL = "feedback@example.com"
        settings.ADMIN_HOST = "admin.example.test"
        settings.SITE_BASE_URL = "https://snowdesk.example"
        feedback = _submit()
        (message,) = mail.outbox
        assert (
            f"https://admin.example.test/feedback/feedbackmessage/{feedback.pk}/change/"
            in message.body
        )

    def test_no_reply_to_without_an_email(self, settings: Any) -> None:
        """An anonymous message has no Reply-To and says so in the body."""
        settings.FEEDBACK_NOTIFY_EMAIL = "feedback@example.com"
        _submit(email="")
        (message,) = mail.outbox
        assert message.reply_to == []
        assert "anonymous" in message.body

    def test_nothing_sent_when_unset(self, settings: Any) -> None:
        """With no feedback address the task is never enqueued."""
        settings.FEEDBACK_NOTIFY_EMAIL = ""
        with patch("apps.feedback.services.send_feedback_notification") as task:
            _submit()
        task.enqueue.assert_not_called()
        assert mail.outbox == []

    def test_dispatch_is_a_task(self, settings: Any) -> None:
        """Invariant 3: the email goes through the task's enqueue."""
        settings.FEEDBACK_NOTIFY_EMAIL = "feedback@example.com"
        with patch("apps.feedback.services.send_feedback_notification") as task:
            feedback = _submit()
        task.enqueue.assert_called_once_with(feedback.pk)


@pytest.mark.django_db
class TestSendFeedbackNotification:
    """The task itself."""

    def test_a_deleted_row_is_skipped(self, settings: Any) -> None:
        """A message gone before the worker ran sends nothing."""
        settings.FEEDBACK_NOTIFY_EMAIL = "feedback@example.com"
        send_feedback_notification.call(999_999)
        assert mail.outbox == []

    def test_unset_address_at_send_time_sends_nothing(self, settings: Any) -> None:
        """The setting is read again when the task runs."""
        settings.FEEDBACK_NOTIFY_EMAIL = ""
        send_feedback_notification.call(FeedbackMessageFactory.create().pk)
        assert mail.outbox == []
