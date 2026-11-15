"""
apps/feedback/forms.py — The feedback page's one form (SNOW-1503).

One required box and an email for the reply, required of a signed-out
reader. A signed-in reader is not asked: the view passes their account
address in and the form uses that instead.

Spam is kept out without asking people to do anything:

- ``website`` is a honeypot, hidden from people by the template and filled
  in by the bots that fill in every field.
- ``started`` is a signed timestamp of when the page was drawn. A missing
  or forged one marks a bot; one younger than ``MIN_SECONDS_TO_SEND`` means
  the form was sent faster than a person writes, and the page comes back
  asking them to press Send again.
- A message with more than ``MAX_LINKS`` links is refused: real feedback
  rarely carries more, and link spam always does.

``is_bot`` reports the first two; the view then pretends to accept the
message and stores nothing, so a bot learns nothing from the response. The
rate limit is the view's (apps/feedback/views.py).
"""

import logging
import re
import time
from typing import Any

from django import forms
from django.core import signing
from django.utils.translation import gettext_lazy as _

from apps.feedback.models import MESSAGE_MAX_LENGTH
from apps.public.templatetags.components import input_classes

logger = logging.getLogger(__name__)

_INPUT_CLASSES = input_classes(size="standard")

# Seconds between the page being drawn and Send before it counts as a
# person. Typing even "Great map" and pressing Send takes longer.
MIN_SECONDS_TO_SEND: float = 3.0

# The most links a message may carry.
MAX_LINKS: int = 3

# A whole link, so ``https://www.`` counts once, not twice.
_LINK = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_SIGNER = signing.Signer(salt="feedback.started")


def _now() -> float:
    """Return the current time in seconds; a seam for the tests."""
    return time.time()


def started_token() -> str:
    """Return a signed token holding the current time.

    Returns:
        A value for the form's hidden ``started`` field.

    """
    return _SIGNER.sign(f"{_now():.3f}")


def _started_at(token: str) -> float | None:
    """Return the time a ``started`` token was made, or None if forged.

    Args:
        token: The posted ``started`` value.

    Returns:
        Seconds since the epoch, or None for a missing or bad signature.

    """
    try:
        return float(_SIGNER.unsign(token))
    except signing.BadSignature, ValueError:
        return None


class FeedbackForm(forms.Form):
    """The feedback form: a message, an email, and two quiet bot checks."""

    message = forms.CharField(
        max_length=MESSAGE_MAX_LENGTH,
        strip=True,
        error_messages={
            "required": _("Write a few words first."),
            "max_length": _(
                "That's longer than %(limit_value)d characters. Could you "
                "trim it, or send it in two?"
            ),
        },
        widget=forms.Textarea(
            attrs={
                "rows": 5,
                "class": _INPUT_CLASSES,
                "autofocus": True,
                "placeholder": _("What works, what doesn't, what's missing?"),
            }
        ),
    )
    email = forms.EmailField(
        # The model column's width (EmailField's default), so a longer
        # address is a form error rather than a database one.
        max_length=254,
        error_messages={
            "required": _("Add your email so I can reply."),
            "invalid": _("That doesn't look like an email address."),
            "max_length": _("That email address is too long."),
        },
        widget=forms.EmailInput(
            attrs={
                "class": _INPUT_CLASSES,
                "autocomplete": "email",
                "placeholder": _("you@example.com"),
            }
        ),
    )
    website = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={"autocomplete": "off", "tabindex": "-1"}),
    )
    started = forms.CharField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args: Any, account_email: str = "", **kwargs: Any) -> None:
        """Build the form, using the account's address when there is one.

        Args:
            *args: Passed to ``Form``.
            account_email: The signed-in reader's address, or blank. When
                set, the email field is not asked for and this is used.
            **kwargs: Passed to ``Form``.

        """
        super().__init__(*args, **kwargs)
        self.account_email = account_email
        if account_email:
            self.fields["email"].required = False
        if not self.is_bound:
            self.initial["started"] = started_token()

    def clean_message(self) -> str:
        """Refuse a message carrying more than ``MAX_LINKS`` links."""
        message: str = self.cleaned_data["message"]
        if len(_LINK.findall(message)) > MAX_LINKS:
            raise forms.ValidationError(
                _("That's a lot of links. Could you send it with fewer?")
            )
        return message

    def clean_email(self) -> str:
        """Return the account's address, else the typed one, lowercased."""
        if self.account_email:
            return self.account_email.strip().lower()
        email: str = self.cleaned_data.get("email") or ""
        return email.strip().lower()

    def clean(self) -> dict[str, object]:
        """Ask a person to press Send again when it came too fast.

        Returns:
            The cleaned data.

        """
        cleaned: dict[str, object] = super().clean() or {}
        started_at = _started_at(str(cleaned.get("started") or ""))
        if started_at is not None and _now() - started_at < MIN_SECONDS_TO_SEND:
            raise forms.ValidationError(
                _(
                    "That was quick. Check it reads as you meant, then press "
                    "Send again."
                ),
                code="too_fast",
            )
        return cleaned

    @property
    def is_bot(self) -> bool:
        """Return whether the honeypot was filled or ``started`` was forged.

        Returns:
            True when ``website`` carries anything, or ``started`` is
            missing or carries a bad signature.

        """
        if (self.cleaned_data.get("website") or "").strip():
            return True
        return _started_at(str(self.cleaned_data.get("started") or "")) is None
