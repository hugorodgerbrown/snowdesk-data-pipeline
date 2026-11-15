"""
apps/feedback/forms.py — The feedback page's one form (SNOW-1503).

One required box, one optional email, and a honeypot. ``website`` is the
honeypot: hidden from people by the template, filled in by the bots that
fill in every field. A form with it set is reported valid to the view,
which then pretends to accept it and stores nothing, so a bot learns
nothing from the response.
"""

import logging

from django import forms
from django.utils.translation import gettext_lazy as _

from apps.feedback.models import MESSAGE_MAX_LENGTH
from apps.public.templatetags.components import input_classes

logger = logging.getLogger(__name__)

_INPUT_CLASSES = input_classes(size="standard")


class FeedbackForm(forms.Form):
    """The feedback form: a message, an optional email and a honeypot."""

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
        required=False,
        # The model column's width (EmailField's default), so a longer
        # address is a form error rather than a database one.
        max_length=254,
        error_messages={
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

    def clean_email(self) -> str:
        """Normalise the email address to lowercase with whitespace stripped."""
        email: str = self.cleaned_data.get("email") or ""
        return email.strip().lower()

    @property
    def is_bot(self) -> bool:
        """Return whether the honeypot was filled in.

        Returns:
            True when ``website`` carries anything but whitespace.

        """
        return bool((self.cleaned_data.get("website") or "").strip())
