"""
tests/feedback/test_forms.py — FeedbackForm (SNOW-1503).

One required message, an optional email lowercased, a length limit and a
honeypot the form reports through is_bot.
"""

from __future__ import annotations

from apps.feedback.forms import FeedbackForm
from apps.feedback.models import MESSAGE_MAX_LENGTH


class TestFeedbackForm:
    """Validation of the feedback page's form."""

    def test_message_alone_is_enough(self) -> None:
        """Nothing but the message is required."""
        form = FeedbackForm({"message": "Great map."})
        assert form.is_valid()
        assert form.cleaned_data["email"] == ""
        assert not form.is_bot

    def test_empty_message_is_refused_plainly(self) -> None:
        """A blank or whitespace-only message gets the plain error."""
        form = FeedbackForm({"message": "   "})
        assert not form.is_valid()
        assert form.errors["message"] == ["Write a few words first."]

    def test_too_long_is_refused(self) -> None:
        """A message over the limit is refused, not truncated."""
        form = FeedbackForm({"message": "x" * (MESSAGE_MAX_LENGTH + 1)})
        assert not form.is_valid()
        assert "longer than" in form.errors["message"][0]

    def test_email_is_lowercased(self) -> None:
        """Invariant 2 at the form: the address is lowercased and stripped."""
        form = FeedbackForm({"message": "Hi", "email": " Reader@Example.COM "})
        assert form.is_valid()
        assert form.cleaned_data["email"] == "reader@example.com"

    def test_bad_email_is_refused(self) -> None:
        """An address that is not one is an error, not silently dropped."""
        form = FeedbackForm({"message": "Hi", "email": "not-an-email"})
        assert not form.is_valid()
        assert "email" in form.errors

    def test_email_longer_than_the_column_is_refused(self) -> None:
        """An address over 254 characters is a form error, not a 500."""
        from apps.feedback.models import FeedbackMessage

        limit = FeedbackMessage._meta.get_field("email").max_length
        assert limit is not None
        long_email = "a" * 64 + "@" + ".".join(["b" * 60] * 4) + ".com"
        assert len(long_email) > limit
        form = FeedbackForm({"message": "Hi", "email": long_email})
        assert not form.is_valid()
        assert "email" in form.errors

    def test_honeypot_marks_a_bot(self) -> None:
        """A filled honeypot leaves the form valid but flags it."""
        form = FeedbackForm({"message": "Buy now", "website": "spam.example"})
        assert form.is_valid()
        assert form.is_bot
