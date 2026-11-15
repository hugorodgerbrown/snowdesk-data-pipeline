"""
tests/feedback/test_models.py — FeedbackMessage (SNOW-1503).

to_string names the sender and the start of the message, the email is
lowercased on every save, and the queryset's unread() keeps only New rows.
"""

from __future__ import annotations

import pytest

from apps.feedback.models import FeedbackMessage
from tests.factories import FeedbackMessageFactory


@pytest.mark.django_db
class TestFeedbackMessage:
    """The model kit: to_string, ordering, lowercasing, queryset."""

    def test_to_string_names_sender_and_excerpt(self) -> None:
        """str() delegates to to_string: email, then the message's start."""
        feedback = FeedbackMessageFactory.create(email="a@example.com", message="Hi")
        assert str(feedback) == "a@example.com: Hi"

    def test_to_string_for_an_anonymous_sender(self) -> None:
        """A blank email reads as Anonymous."""
        feedback = FeedbackMessageFactory.create(email="", message="Hi")
        assert feedback.to_string() == "Anonymous: Hi"

    def test_excerpt_flattens_and_cuts_a_long_message(self) -> None:
        """Whitespace is collapsed and a long message ends in an ellipsis."""
        feedback = FeedbackMessageFactory.create(message="word\n\n" * 40)
        assert "\n" not in feedback.excerpt
        assert len(feedback.excerpt) <= 60
        assert feedback.excerpt.endswith("…")

    def test_email_is_lowercased_on_save(self) -> None:
        """Invariant 2: a mixed-case address is stored lowercased."""
        feedback = FeedbackMessageFactory.create(email="  Reader@Example.COM ")
        feedback.refresh_from_db()
        assert feedback.email == "reader@example.com"

    def test_new_messages_default_to_new(self) -> None:
        """A message starts in Hugo's triage as New."""
        assert FeedbackMessageFactory.create().status == FeedbackMessage.STATUS.NEW

    def test_unread_keeps_only_new(self) -> None:
        """unread() drops Read and Done rows."""
        new = FeedbackMessageFactory.create()
        FeedbackMessageFactory.create(status=FeedbackMessage.STATUS.READ)
        FeedbackMessageFactory.create(status=FeedbackMessage.STATUS.DONE)
        assert list(FeedbackMessage.objects.unread()) == [new]

    def test_newest_first(self) -> None:
        """Meta.ordering lists the latest message first."""
        older = FeedbackMessageFactory.create()
        newer = FeedbackMessageFactory.create()
        assert list(FeedbackMessage.objects.all()) == [newer, older]
