"""
apps/locations/services/place_suggestions.py — readers' facts for places (SNOW-1610).

A listed place starts with a name and a point (SNOW-1608). A signed-in reader
can suggest one of its facts — lifts, base lift height, top lift height,
website, why it matters — with a source, or say it is not a ski village
(``REMOVAL``). Everyone sees an open suggestion at once, marked unchecked;
staff check or reject each one from the admin or the ops tools.

Three writers, and nothing else writes a suggestion's ``status``:

* ``suggest`` — a reader's suggestion. Validates the value for its field and
  refuses a missing source (400); refuses a place outside
  ``Location.objects.places()`` (404), a fact that already has a checked
  value, a second open suggestion for the same fact and a second "Not a ski
  village?" (409), and an eleventh suggestion in 24 hours (429). The cap is
  counted exactly, under a lock on the reader's user row, so two requests at
  once cannot both pass it.
* ``check`` — staff accept an open suggestion. Refused when the fact already
  has a checked value, when the place has become a resort, and when it has
  been removed. A checked REMOVAL takes the place off the list through
  ``places.unlist_place``, the step ``remove_place`` takes.
* ``reject`` — staff turn one down. Its sender is emailed, on commit, by
  ``send_suggestion_rejected`` (a django-tasks task, invariant 3).

``check`` and ``reject`` each record an admin ``LogEntry`` against the staff
account, as ``apps.mcp_server.place_tools._audit`` does.

See docs/decisions/place-suggestions-are-unchecked-until-staff-check-them.md.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from django.conf import settings
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core.validators import URLValidator
from django.db import IntegrityError, transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django_tasks import task

from apps.accounts.logging_utils import mask_email
from apps.locations.models import Location, PlaceSuggestion
from apps.locations.services.places import PlaceIsCurated, unlist_place

logger = logging.getLogger(__name__)

FIELD = PlaceSuggestion.FIELD
STATUS = PlaceSuggestion.STATUS

# How many suggestions a reader may send in any 24 hours, "Not a ski
# village?" included (Hugo, 1 Dec 2026).
DAILY_LIMIT: int = 10
DAILY_WINDOW = timedelta(hours=24)

# The longest value and source: the columns' own width.
MAX_TEXT: int = PlaceSuggestion._meta.get_field("value").max_length or 255
MAX_SOURCE: int = PlaceSuggestion._meta.get_field("source").max_length or 255

# The whole-number facts and the range each may take: at least one lift,
# and no lift station in the Alps near 5,000 m.
WHOLE_NUMBER_RANGES: dict[str, tuple[int, int]] = {
    FIELD.LIFTS: (1, 999),
    FIELD.BASE_HEIGHT: (0, 5000),
    FIELD.TOP_HEIGHT: (0, 5000),
}

# The facts a reader can suggest a value for, in the sheet's reading order.
VALUE_FIELDS: tuple[str, ...] = (
    FIELD.LIFTS,
    FIELD.BASE_HEIGHT,
    FIELD.TOP_HEIGHT,
    FIELD.WEBSITE,
    FIELD.WHY_IT_MATTERS,
)


class SuggestionRefused(Exception):
    """A reader's suggestion was refused; nothing was saved.

    ``status`` is the HTTP status the submit view answers with, ``code`` a
    stable key for the client and ``message`` the translated sentence the
    reader is shown.
    """

    status: int = 400
    code: str = "invalid"

    def __init__(self, message: str) -> None:
        """Keep the translated message.

        Args:
            message: What the reader is told.

        """
        super().__init__(message)
        self.message = message


class InvalidSuggestion(SuggestionRefused):
    """The value or the source does not pass (400)."""


class PlaceNotSuggestable(SuggestionRefused):
    """The place is not a listed, uncurated place (404)."""

    status = 404
    code = "not_a_place"


class SuggestionConflict(SuggestionRefused):
    """The fact is checked, or the reader already sent this one (409)."""

    status = 409
    code = "conflict"


class SuggestionLimitReached(SuggestionRefused):
    """The reader has sent ``DAILY_LIMIT`` in the last 24 hours (429)."""

    status = 429
    code = "limit"


class ReviewRefused(Exception):
    """Staff cannot check or reject this suggestion now; nothing changed."""


# ---------------------------------------------------------------------------
# Values
# ---------------------------------------------------------------------------


def _clean_number(field: str, raw: str) -> str:
    """Return a whole number as its digits, or raise.

    Thousands separators are allowed ("1,250", "1'250", "1 250").

    Raises:
        InvalidSuggestion: Not a whole number, or out of the field's range.

    """
    digits = raw.replace(",", "").replace("'", "").replace(" ", "")
    # isdigit() alone accepts "²" and "①", which int() then refuses.
    if not (digits.isascii() and digits.isdigit()):
        raise InvalidSuggestion(_("Enter a whole number."))
    number = int(digits)
    low, high = WHOLE_NUMBER_RANGES[field]
    if not low <= number <= high:
        raise InvalidSuggestion(
            _("Enter a whole number from %(low)s to %(high)s.")
            % {"low": f"{low:,}", "high": f"{high:,}"}
        )
    return str(number)


def _clean_website(raw: str) -> str:
    """Return a web address, ``https://`` added when it has no scheme.

    Raises:
        InvalidSuggestion: Not an http or https address, or too long.

    """
    address = raw if "://" in raw else f"https://{raw}"
    try:
        URLValidator(schemes=["http", "https"])(address)
    except ValidationError as exc:
        raise InvalidSuggestion(_("Enter a web address.")) from exc
    if len(address) > MAX_TEXT:
        raise InvalidSuggestion(_("That web address is too long."))
    return address


def clean_value(field: str, value: str) -> str:
    """Return a suggested value in its stored form, or raise.

    Args:
        field: A ``PlaceSuggestion.FIELD`` value.
        value: What the reader typed.

    Returns:
        The value as stored: digits for a whole number, a full web address,
        a sentence with its spacing collapsed, or "" for a removal.

    Raises:
        InvalidSuggestion: The value does not pass for its field.

    """
    if field == FIELD.REMOVAL:
        return ""
    raw = " ".join((value or "").split())
    if not raw:
        raise InvalidSuggestion(_("Enter a value."))
    if field in WHOLE_NUMBER_RANGES:
        return _clean_number(field, raw)
    if field == FIELD.WEBSITE:
        return _clean_website(raw)
    if len(raw) > MAX_TEXT:
        raise InvalidSuggestion(
            _("Keep it to %(limit)s characters.") % {"limit": MAX_TEXT}
        )
    return raw


def _clean_source(source: str) -> str:
    """Return the source, stripped, or raise.

    Raises:
        InvalidSuggestion: No source, or too long.

    """
    cleaned = " ".join((source or "").split())
    if not cleaned:
        raise InvalidSuggestion(_("Say where this comes from."))
    if len(cleaned) > MAX_SOURCE:
        raise InvalidSuggestion(
            _("Keep the source to %(limit)s characters.") % {"limit": MAX_SOURCE}
        )
    return cleaned


def display_value(field: str, value: str) -> str:
    """Return a stored value as the sheet shows it.

    Args:
        field: A ``PlaceSuggestion.FIELD`` value.
        value: The stored value.

    Returns:
        "1,250 m" for a height, the number for lifts, the value otherwise.

    """
    if field in (FIELD.BASE_HEIGHT, FIELD.TOP_HEIGHT) and value.isdigit():
        return f"{int(value):,} m"
    return value


# ---------------------------------------------------------------------------
# suggest
# ---------------------------------------------------------------------------


def _refuse_repeat(location: Location, user: Any, field: str) -> None:
    """Refuse a suggestion the place or this reader already has.

    Raises:
        SuggestionConflict: The fact is checked, or the reader already sent
            an open one for it, or already said it is not a ski village.

    """
    mine = PlaceSuggestion.objects.for_place(location).filter(user=user, field=field)
    if field == FIELD.REMOVAL:
        if mine.exists():
            raise SuggestionConflict(_("You have already told us about this place."))
        return
    if (
        PlaceSuggestion.objects.for_place(location)
        .checked()
        .filter(field=field)
        .exists()
    ):
        raise SuggestionConflict(_("This fact has already been checked."))
    if mine.open().exists():
        raise SuggestionConflict(
            _("You have already suggested this. Staff will check it soon.")
        )


def suggest(
    location: Location,
    user: Any,
    field: str,
    value: str,
    source: str,
    *,
    now: datetime | None = None,
) -> PlaceSuggestion:
    """Save a reader's suggestion for a place, or refuse it.

    Args:
        location: The place.
        user: The signed-in reader.
        field: A ``PlaceSuggestion.FIELD`` value.
        value: What they typed; ignored for a removal.
        source: Where they say it comes from.
        now: The time to count the last 24 hours back from; now by default.

    Returns:
        The new, open suggestion.

    Raises:
        SuggestionRefused: One of its subclasses, saying why; nothing saved.

    """
    if field not in FIELD.values:
        raise InvalidSuggestion(_("That fact cannot be suggested."))
    cleaned = clean_value(field, value)
    cleaned_source = _clean_source(source)
    now = now or timezone.now()
    with transaction.atomic():
        # The cap is a count, so two requests at once could both read nine.
        # Locking the reader's own row makes the second wait for the first.
        get_user_model().objects.select_for_update().filter(pk=user.pk).first()
        if not Location.objects.places().filter(pk=location.pk).exists():
            raise PlaceNotSuggestable(_("This place is no longer on the map."))
        _refuse_repeat(location, user, field)
        sent = PlaceSuggestion.objects.filter(user=user).since(now - DAILY_WINDOW)
        if sent.count() >= DAILY_LIMIT:
            raise SuggestionLimitReached(
                _(
                    "You have sent %(limit)s suggestions in the last 24 hours. "
                    "Try again tomorrow."
                )
                % {"limit": DAILY_LIMIT}
            )
        try:
            with transaction.atomic():
                suggestion = PlaceSuggestion.objects.create(
                    location=location,
                    user=user,
                    field=field,
                    value=cleaned,
                    source=cleaned_source,
                )
        except IntegrityError as exc:
            # A constraint the checks above also hold, lost to a race.
            raise SuggestionConflict(
                _("You have already suggested this. Staff will check it soon.")
            ) from exc
    logger.info(
        "Place suggestion %s: user id=%s, place %s, %s",
        suggestion.pk,
        user.pk,
        location.short_id,
        field,
    )
    return suggestion


# ---------------------------------------------------------------------------
# check / reject
# ---------------------------------------------------------------------------


def check_refusal(suggestion: PlaceSuggestion) -> str | None:
    """Say why staff cannot check this suggestion now, or None when they can.

    Read by ``check`` under its lock, and by the previews, so a preview says
    what the commit would refuse.

    Args:
        suggestion: The suggestion, its location loaded.

    Returns:
        The reason, for staff, or None.

    """
    if suggestion.status != STATUS.OPEN:
        return f"Suggestion {suggestion.pk} is already {suggestion.status.lower()}."
    location = suggestion.location
    if not location.listed:
        return f"{location.name} has been removed from the places list."
    if not Location.objects.places().filter(pk=location.pk).exists():
        return f"{location.name} is now a resort; its facts are curated."
    if (
        suggestion.field != FIELD.REMOVAL
        and PlaceSuggestion.objects.for_place(location)
        .checked()
        .filter(field=suggestion.field)
        .exists()
    ):
        return (
            f"{location.name}'s {suggestion.get_field_display().lower()} is "
            "already checked; reject this one."
        )
    return None


def _audit(actor: Any, suggestion: PlaceSuggestion, verb: str, note: str) -> LogEntry:
    """Record one review in the admin log and the application log.

    Args:
        actor: The staff user.
        suggestion: The suggestion reviewed (already saved).
        verb: "Checked" or "Rejected".
        note: Where the decision came from and why.

    Returns:
        The new ``LogEntry``.

    """
    message = f"{verb} {suggestion.get_field_display().lower()} suggestion."
    if note:
        message += f" Source: {note}"
    entry: LogEntry = LogEntry.objects.log_actions(
        user_id=actor.pk,
        queryset=[suggestion],
        action_flag=CHANGE,
        change_message=message,
        single_object=True,
    )
    logger.warning(
        "Place suggestion %s %s by user id=%s (admin log entry %s)",
        suggestion.pk,
        verb.lower(),
        actor.pk,
        entry.pk,
    )
    return entry


def _lock(suggestion: PlaceSuggestion) -> PlaceSuggestion:
    """Return the suggestion under a row lock, its location loaded."""
    locked: PlaceSuggestion = (
        PlaceSuggestion.objects.select_for_update()
        .select_related("location")
        .get(pk=suggestion.pk)
    )
    return locked


def check(
    suggestion: PlaceSuggestion, *, actor: Any, note: str = ""
) -> tuple[PlaceSuggestion, LogEntry]:
    """Accept an open suggestion: its value becomes the fact's checked one.

    A REMOVAL takes the place off the list (``places.unlist_place``), and
    the place's own History records that too. Other open suggestions for
    the same fact stay in the queue for staff to reject.

    Args:
        suggestion: The suggestion.
        actor: The staff user checking it.
        note: Where the decision came from; recorded with it.

    Returns:
        The checked suggestion and its ``LogEntry``.

    Raises:
        ReviewRefused: ``check_refusal`` gave a reason.

    """
    with transaction.atomic():
        locked = _lock(suggestion)
        reason = check_refusal(locked)
        if reason is not None:
            raise ReviewRefused(reason)
        if locked.field == FIELD.REMOVAL:
            try:
                place = unlist_place(locked.location)
            except PlaceIsCurated as exc:
                raise ReviewRefused(
                    f"{locked.location.name} became a resort while this ran."
                ) from exc
            LogEntry.objects.log_actions(
                user_id=actor.pk,
                queryset=[place],
                action_flag=CHANGE,
                change_message=(
                    "Removed from the places list: a reader's 'Not a ski "
                    f"village?' was checked (suggestion {locked.pk})."
                ),
                single_object=True,
            )
        locked.status = STATUS.CHECKED
        locked.checked_by = actor
        locked.checked_at = timezone.now()
        locked.save(update_fields=["status", "checked_by", "checked_at", "updated_at"])
        entry = _audit(actor, locked, "Checked", note)
    return locked, entry


def reject_refusal(suggestion: PlaceSuggestion) -> str | None:
    """Say why staff cannot reject this suggestion, or None when they can.

    Args:
        suggestion: The suggestion.

    Returns:
        The reason, for staff, or None.

    """
    if suggestion.status != STATUS.OPEN:
        return f"Suggestion {suggestion.pk} is already {suggestion.status.lower()}."
    return None


def reject(
    suggestion: PlaceSuggestion, *, actor: Any, note: str = ""
) -> tuple[PlaceSuggestion, LogEntry]:
    """Turn an open suggestion down; it leaves the sheet and its sender is told.

    Args:
        suggestion: The suggestion.
        actor: The staff user rejecting it.
        note: Where the decision came from; recorded with it, never sent.

    Returns:
        The rejected suggestion and its ``LogEntry``.

    Raises:
        ReviewRefused: It is not open.

    """
    with transaction.atomic():
        locked = _lock(suggestion)
        reason = reject_refusal(locked)
        if reason is not None:
            raise ReviewRefused(reason)
        locked.status = STATUS.REJECTED
        locked.checked_by = actor
        locked.checked_at = timezone.now()
        locked.save(update_fields=["status", "checked_by", "checked_at", "updated_at"])
        entry = _audit(actor, locked, "Rejected", note)
        pk = locked.pk
        # On commit, so the worker never looks for a decision that rolled back.
        transaction.on_commit(lambda: send_suggestion_rejected.enqueue(pk))
    return locked, entry


def preview_check(suggestion: PlaceSuggestion) -> str:
    """Say what the place's sheet will show once this suggestion is checked.

    Args:
        suggestion: The suggestion, its location loaded.

    Returns:
        One sentence for staff.

    """
    place = suggestion.location
    if suggestion.field == FIELD.REMOVAL:
        saved_by = place.favourites.count()
        kept = (
            f" {saved_by} reader(s) who saved it keep it as their own pin."
            if saved_by
            else ""
        )
        return f"{place.name} will leave search and the map; the row is kept.{kept}"
    described = (
        ""
        if PlaceSuggestion.objects.for_place(place)
        .checked()
        .exclude(field=FIELD.REMOVAL)
        .exists()
        else " The status line will light Described."
    )
    return (
        f"{place.name}'s {suggestion.get_field_display().lower()} will read "
        f"{display_value(suggestion.field, suggestion.value)}, "
        f"From skiers · checked, with no Add.{described}"
    )


def preview_reject(suggestion: PlaceSuggestion) -> str:
    """Say what rejecting this suggestion will do.

    Args:
        suggestion: The suggestion, its location loaded.

    Returns:
        One sentence for staff.

    """
    told = (
        "its sender is emailed that it was not accepted"
        if suggestion.user_id is not None
        else "its sender's account is gone, so nobody is emailed"
    )
    return f"The suggestion leaves {suggestion.location.name}'s sheet, and {told}."


# ---------------------------------------------------------------------------
# Telling the sender
# ---------------------------------------------------------------------------


@task()
def send_suggestion_rejected(suggestion_id: int) -> None:
    """Email a suggestion's sender that it was not accepted.

    Skipped, with a log line, when the suggestion is gone, is no longer
    rejected, or its sender has no account or no email address.

    Args:
        suggestion_id: The PlaceSuggestion's primary key.

    """
    suggestion = (
        PlaceSuggestion.objects.select_related("location", "user")
        .filter(pk=suggestion_id, status=STATUS.REJECTED)
        .first()
    )
    if suggestion is None:
        logger.info("Place suggestion %s is not rejected; no email", suggestion_id)
        return
    email = (suggestion.user.email if suggestion.user else "").strip().lower()
    if not email:
        logger.info("Place suggestion %s has no sender email; skipped", suggestion_id)
        return
    context = {
        "place_name": suggestion.location.name,
        "fact": suggestion.get_field_display(),
        "value": display_value(suggestion.field, suggestion.value),
        "removal": suggestion.field == FIELD.REMOVAL,
        "map_url": f"{settings.SITE_BASE_URL.rstrip('/')}{reverse('public:map')}",
    }
    send_mail(
        subject=_("Your suggestion for %(place)s was not accepted")
        % {"place": suggestion.location.name},
        message=render_to_string("locations/emails/suggestion_rejected.txt", context),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[email],
        fail_silently=False,
    )
    logger.info(
        "Place suggestion %s: rejection emailed to %s", suggestion.pk, mask_email(email)
    )
