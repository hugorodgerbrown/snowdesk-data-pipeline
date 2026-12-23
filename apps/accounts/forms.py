"""
apps/accounts/forms.py — Django forms for the accounts application.

Provides forms used in the account flow:
  - EmailForm: captures an email address for the standalone manage page
    (unauthenticated entry point).
  - RegisterForm: captures an email address (required) and an optional
    display name for the standalone registration page (SNOW-430), plus the
    browser's time zone in a hidden field (SNOW-1551).
  - SnowdeskSetPasswordForm: Django's SetPasswordForm restyled with the
    account design tokens, for the credential-setup card (SNOW-431).
  - PasswordSignInForm: email + password for the password sign-in path
    (SNOW-431).
  - TimeZoneForm: the settings page's time-zone select, every IANA zone
    grouped by area (SNOW-1551).
"""

from decimal import Decimal

from django import forms
from django.contrib.auth.forms import SetPasswordForm
from django.utils.translation import gettext_lazy as _

from apps.accounts.services.time_zone import valid_zone, zone_groups
from apps.public.templatetags.components import input_classes, select_classes

# Tailwind classes for the text inputs used across the account forms.
# SNOW-672: the string used to be defined here, which meant the staff panels
# and the debug pages carried their own near-copies with no way to tell they
# had drifted. It lives with the rest of the design system's class logic now,
# and the templates reach the same string through {% input_classes %}.
_INPUT_CLASSES = input_classes(size="standard")


class RegisterForm(forms.Form):
    """Form for the standalone registration page (SNOW-430).

    Email is the only mandatory field; ``name`` is optional and, when
    supplied, is stored on ``Account.display_name``.
    """

    email = forms.EmailField(
        max_length=254,
        widget=forms.EmailInput(
            attrs={
                "placeholder": "your@email.com",
                "class": _INPUT_CLASSES,
                "autofocus": True,
                "autocomplete": "email",
            }
        ),
    )
    name = forms.CharField(
        max_length=150,
        required=False,
        widget=forms.TextInput(
            attrs={
                "placeholder": "Your name (optional)",
                "class": _INPUT_CLASSES,
                "autocomplete": "name",
            }
        ),
    )

    # SNOW-1551: filled by static/js/account_time_zone.js from the browser's
    # Intl zone. Never asked of the person, so it can never fail the form.
    time_zone = forms.CharField(
        required=False,
        widget=forms.HiddenInput(attrs={"data-browser-time-zone": ""}),
    )

    def clean_email(self) -> str:
        """Normalise the email address to lowercase with whitespace stripped."""
        email: str = self.cleaned_data["email"]
        return email.lower().strip()

    def clean_time_zone(self) -> str:
        """Return the browser's zone when it is a known one, else ``""``.

        Missing (no JavaScript) or invalid input is not an error: the
        account is then treated as Swiss time and filled on a later visit.
        """
        return valid_zone(self.cleaned_data.get("time_zone")) or ""

    def clean_name(self) -> str:
        """Strip surrounding whitespace from the optional display name."""
        name: str = self.cleaned_data.get("name", "")
        return name.strip()


class SnowdeskSetPasswordForm(SetPasswordForm):
    """Django's SetPasswordForm restyled with the account design tokens.

    Used for the optional "set a password" card on the credential-setup page
    (SNOW-431) and the password-reset confirm page (SNOW-432).  Validation
    (mismatch + ``AUTH_PASSWORD_VALIDATORS``) is inherited unchanged.
    """

    def __init__(self, *args: object, **kwargs: object) -> None:
        """Apply the shared input styling to both password fields."""
        super().__init__(*args, **kwargs)
        for field_name in ("new_password1", "new_password2"):
            self.fields[field_name].widget.attrs["class"] = _INPUT_CLASSES


class PasswordSignInForm(forms.Form):
    """Email + password for the password sign-in path (SNOW-431).

    ``username == email`` (per ``get_or_create_for_email``), so the email is
    the authentication username.  Errors are surfaced generically by the view
    (no user enumeration), so this form only normalises the email.
    """

    email = forms.EmailField(
        max_length=254,
        widget=forms.EmailInput(
            attrs={"placeholder": "your@email.com", "class": _INPUT_CLASSES}
        ),
    )
    password = forms.CharField(
        widget=forms.PasswordInput(
            attrs={"placeholder": "Your password", "class": _INPUT_CLASSES}
        ),
    )

    def clean_email(self) -> str:
        """Normalise the email address to lowercase with whitespace stripped."""
        email: str = self.cleaned_data["email"]
        return email.lower().strip()


class ChangeEmailForm(forms.Form):
    """Form for requesting an account email change (SNOW-433).

    A single field for the new address; the view handles the silent
    uniqueness check and verification flow.
    """

    email = forms.EmailField(
        max_length=254,
        label="New email address",
        widget=forms.EmailInput(
            attrs={
                "placeholder": "new@email.com",
                "class": _INPUT_CLASSES,
                "autofocus": True,
                "autocomplete": "email",
            }
        ),
    )

    def clean_email(self) -> str:
        """Normalise the email address to lowercase with whitespace stripped."""
        email: str = self.cleaned_data["email"]
        return email.lower().strip()


class EmailForm(forms.Form):
    """Form for capturing the subscriber's email address on the manage page."""

    email = forms.EmailField(
        max_length=254,
        widget=forms.EmailInput(
            attrs={
                "placeholder": "your@email.com",
                "class": (
                    "w-full px-4 py-2.5 rounded-tag border border-text-3/30 "
                    "bg-card text-text-1 placeholder:text-text-3 "
                    "focus:outline-none focus:ring-2 focus:ring-text-1/30"
                ),
                # Required for WebAuthn conditional UI (passkey autofill).
                # The browser surfaces registered passkeys inline in this field.
                "autocomplete": "username webauthn",
            }
        ),
    )

    def clean_email(self) -> str:
        """Normalise the email address to lowercase with whitespace stripped."""
        email: str = self.cleaned_data["email"]
        return email.lower().strip()


class TimeZoneForm(forms.Form):
    """The settings page's time-zone select (SNOW-1551).

    Every zone ``zoneinfo`` knows, as ``<optgroup>``s by area and labelled
    by ``zone_label`` — no curated subset, so an unusual zone can be picked
    and is shown selected once saved.
    """

    time_zone = forms.ChoiceField(
        choices=zone_groups,
        widget=forms.Select(attrs={"class": select_classes()}),
    )

    def clean_time_zone(self) -> str:
        """Return the chosen zone, or raise when it is not a known one."""
        zone = valid_zone(self.cleaned_data.get("time_zone"))
        if zone is None:
            raise forms.ValidationError(
                _("Choose a time zone from the list."), code="invalid_time_zone"
            )
        return zone


#: The range a pace set by hand may take, Munter units an hour (SNOW-1650).
PACE_MIN = Decimal("1.0")
PACE_MAX = Decimal("20.0")


class PaceForm(forms.Form):
    """Settings' "Your pace" editor: Up and Down, set by hand (SNOW-1650).

    Two Munter rates in steps of 0.1. static/js/pace_stepper.js draws the
    − and + around each input and keeps its "≈ m/h" line in step; without
    script they are plain number inputs and save the same.
    """

    up = forms.DecimalField(
        min_value=PACE_MIN,
        max_value=PACE_MAX,
        max_digits=3,
        decimal_places=1,
        label=_("Up"),
        widget=forms.NumberInput(
            attrs={"step": "0.1", "min": "1", "max": "20", "inputmode": "decimal"}
        ),
    )
    down = forms.DecimalField(
        min_value=PACE_MIN,
        max_value=PACE_MAX,
        max_digits=3,
        decimal_places=1,
        label=_("Down"),
        widget=forms.NumberInput(
            attrs={"step": "0.1", "min": "1", "max": "20", "inputmode": "decimal"}
        ),
    )
