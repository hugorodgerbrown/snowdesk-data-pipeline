"""
tests/feedback/test_forms.py — FeedbackForm (SNOW-1503).

A required message; an email required of a signed-out reader and taken from
the account for a signed-in one, lowercased; a length limit; a link limit;
and the two quiet bot checks, the honeypot and the signed ``started`` time,
which the form reports through is_bot. A form sent too fast is refused with
a request to press Send again.
"""

from __future__ import annotations

import time

import pytest

from apps.feedback import forms as feedback_forms
from apps.feedback.forms import MIN_SECONDS_TO_SEND, FeedbackForm, started_token
from apps.feedback.models import MESSAGE_MAX_LENGTH


def aged_token(seconds: float = 30.0) -> str:
    """Return a ``started`` token made ``seconds`` ago."""
    return feedback_forms._SIGNER.sign(f"{time.time() - seconds:.3f}")


def _data(**overrides: str) -> dict[str, str]:
    """Return a valid signed-out submission, with ``overrides`` applied."""
    data = {
        "message": "Great map.",
        "email": "reader@example.com",
        "started": aged_token(),
    }
    data.update(overrides)
    return data


class TestFeedbackForm:
    """Validation of the feedback page's form."""

    def test_message_and_email_are_enough(self) -> None:
        """A message, an email and a person's pace pass."""
        form = FeedbackForm(_data())
        assert form.is_valid(), form.errors
        assert not form.is_bot

    def test_email_is_required_when_signed_out(self) -> None:
        """No email, no send: the reply has to go somewhere."""
        form = FeedbackForm(_data(email=""))
        assert not form.is_valid()
        assert form.errors["email"] == ["Add your email so I can reply."]

    def test_account_email_is_used_when_signed_in(self) -> None:
        """A signed-in reader is not asked; the account's address is used."""
        form = FeedbackForm(
            _data(email="other@example.com"), account_email="Me@Example.com"
        )
        assert form.is_valid(), form.errors
        assert form.cleaned_data["email"] == "me@example.com"

    def test_signed_in_needs_no_typed_email(self) -> None:
        """The email field is not required when the account supplies it."""
        form = FeedbackForm(_data(email=""), account_email="me@example.com")
        assert form.is_valid(), form.errors

    def test_empty_message_is_refused_plainly(self) -> None:
        """A blank or whitespace-only message gets the plain error."""
        form = FeedbackForm(_data(message="   "))
        assert not form.is_valid()
        assert form.errors["message"] == ["Write a few words first."]

    def test_too_long_is_refused(self) -> None:
        """A message over the limit is refused, not truncated."""
        form = FeedbackForm(_data(message="x" * (MESSAGE_MAX_LENGTH + 1)))
        assert not form.is_valid()
        assert "longer than" in form.errors["message"][0]

    def test_a_few_links_are_fine(self) -> None:
        """Three links, the most real feedback tends to carry, pass."""
        message = "See https://a.example www.b.example http://c.example"
        assert FeedbackForm(_data(message=message)).is_valid()

    def test_https_www_counts_as_one_link(self) -> None:
        """``https://www.`` is one link, so three of them still pass."""
        message = "https://www.a.example https://www.b.example https://www.c.example"
        assert FeedbackForm(_data(message=message)).is_valid()

    def test_many_links_are_refused(self) -> None:
        """A fourth link marks link spam and is refused."""
        message = " ".join(f"https://spam{i}.example" for i in range(4))
        form = FeedbackForm(_data(message=message))
        assert not form.is_valid()
        assert "links" in form.errors["message"][0]

    def test_email_is_lowercased(self) -> None:
        """Invariant 2 at the form: the address is lowercased and stripped."""
        form = FeedbackForm(_data(email=" Reader@Example.COM "))
        assert form.is_valid()
        assert form.cleaned_data["email"] == "reader@example.com"

    def test_bad_email_is_refused(self) -> None:
        """An address that is not one is an error, not silently dropped."""
        form = FeedbackForm(_data(email="not-an-email"))
        assert not form.is_valid()
        assert "email" in form.errors

    def test_email_longer_than_the_column_is_refused(self) -> None:
        """An address over 254 characters is a form error, not a 500."""
        from apps.feedback.models import FeedbackMessage

        limit = FeedbackMessage._meta.get_field("email").max_length
        assert limit is not None
        long_email = "a" * 64 + "@" + ".".join(["b" * 60] * 4) + ".com"
        assert len(long_email) > limit
        form = FeedbackForm(_data(email=long_email))
        assert not form.is_valid()
        assert "email" in form.errors

    def test_honeypot_marks_a_bot(self) -> None:
        """A filled honeypot leaves the form valid but flags it."""
        form = FeedbackForm(_data(website="spam.example"))
        assert form.is_valid()
        assert form.is_bot

    @pytest.mark.parametrize("started", ["", "1700000000.000", "1700000000.000:forged"])
    def test_missing_or_forged_started_marks_a_bot(self, started: str) -> None:
        """Only a page this site drew carries a good signature."""
        form = FeedbackForm(_data(started=started))
        assert form.is_valid()
        assert form.is_bot

    def test_too_fast_asks_for_send_again(self) -> None:
        """Sent sooner than a person writes: refused, with a gentle reason."""
        form = FeedbackForm(_data(started=aged_token(MIN_SECONDS_TO_SEND / 3)))
        assert not form.is_valid()
        assert str(form.non_field_errors()[0]).startswith("That was quick.")

    def test_unbound_form_carries_a_fresh_token(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A new form is stamped with the time it was drawn."""
        monkeypatch.setattr(feedback_forms, "_now", lambda: 1_800_000_000.0)
        form = FeedbackForm()
        assert form.initial["started"] == started_token()
        assert feedback_forms._started_at(form.initial["started"]) == 1_800_000_000.0
