"""
tests/locations/services/test_place_suggestions.py — readers' facts for places
(apps.locations.services.place_suggestions, SNOW-1610).

``suggest`` validates each field's value and requires a source; refuses a
place that is not a listed, uncurated place, a fact already checked, a
second open suggestion for one fact and a second "Not a ski village?"; and
caps a reader at ten in any 24 hours. ``check`` and ``reject`` are the only
writers of status, each audited; a checked removal clears ``listed`` and
keeps the row and its savers; a rejection emails the sender's lowercased
address, on commit, and skips a sender with none. Tests run on the
ImmediateBackend, so the task runs at commit and ``mail.outbox`` shows it.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.core import mail
from django.db import connection
from django.utils import timezone
from freezegun import freeze_time

from apps.locations.models import Location, PlaceCandidate, PlaceSuggestion
from apps.locations.services import place_suggestions as service
from tests.factories import (
    FavouriteFactory,
    LocationFactory,
    PlaceCandidateFactory,
    PlaceSuggestionFactory,
    ResortFactory,
    UserFactory,
)

pytestmark = pytest.mark.django_db

FIELD = PlaceSuggestion.FIELD
STATUS = PlaceSuggestion.STATUS


@pytest.fixture
def place() -> Location:
    """Return a listed village."""
    location: Location = LocationFactory.create(place=True, name="Bruson")
    return location


@pytest.fixture
def reader() -> Any:
    """Return a signed-in reader (not staff)."""
    return UserFactory.create(is_staff=False, email="skier@example.com")


@pytest.fixture
def staff() -> Any:
    """Return a staff account."""
    return UserFactory.create(is_staff=True)


def _suggest(place: Location, reader: Any, **overrides: Any) -> PlaceSuggestion:
    """Call suggest with a valid lifts suggestion, overridden as given."""
    arguments: dict[str, Any] = {
        "field": FIELD.LIFTS,
        "value": "12",
        "source": "The lift map at the station",
        **overrides,
    }
    return service.suggest(place, reader, **arguments)


class TestValidation:
    """Each field's value, and the source."""

    @pytest.mark.parametrize(
        ("field", "value", "stored"),
        [
            (FIELD.LIFTS, "12", "12"),
            (FIELD.BASE_HEIGHT, "1,050", "1050"),
            (FIELD.TOP_HEIGHT, "2'300", "2300"),
            (FIELD.WEBSITE, "bruson.ch", "https://bruson.ch"),
            (
                FIELD.WEBSITE,
                "http://www.bruson.ch/winter",
                "http://www.bruson.ch/winter",
            ),
            (
                FIELD.WHY_IT_MATTERS,
                "  Quiet  slopes,\nshort queues. ",
                "Quiet slopes, short queues.",
            ),
            (FIELD.REMOVAL, "ignored", ""),
        ],
    )
    def test_a_valid_value_is_stored_in_its_clean_form(
        self, place: Location, reader: Any, field: str, value: str, stored: str
    ) -> None:
        """Numbers lose their separators; a website gains its scheme."""
        suggestion = _suggest(place, reader, field=field, value=value)

        assert suggestion.value == stored
        assert suggestion.status == STATUS.OPEN
        assert suggestion.user == reader

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            (FIELD.LIFTS, "twelve"),
            (FIELD.LIFTS, "12.5"),
            (FIELD.LIFTS, "²"),
            (FIELD.TOP_HEIGHT, "2①"),
            (FIELD.LIFTS, "0"),
            (FIELD.BASE_HEIGHT, "-200"),
            (FIELD.TOP_HEIGHT, "9000"),
            (FIELD.WEBSITE, "not a web address"),
            (FIELD.WEBSITE, "ftp://bruson.ch"),
            (FIELD.WEBSITE, "https://bruson.ch/" + "a" * 250),
            (FIELD.WHY_IT_MATTERS, "x" * 256),
            (FIELD.WHY_IT_MATTERS, "   "),
            ("PISTES", "40"),
        ],
    )
    def test_an_invalid_value_is_refused_with_a_400(
        self, place: Location, reader: Any, field: str, value: str
    ) -> None:
        """Nothing is saved."""
        with pytest.raises(service.InvalidSuggestion) as refused:
            _suggest(place, reader, field=field, value=value)

        assert refused.value.status == 400
        assert refused.value.message
        assert not PlaceSuggestion.objects.exists()

    def test_a_sentence_of_255_characters_is_allowed(
        self, place: Location, reader: Any
    ) -> None:
        """The limit is 255, inclusive."""
        suggestion = _suggest(
            place, reader, field=FIELD.WHY_IT_MATTERS, value="x" * 255
        )
        assert len(suggestion.value) == 255

    @pytest.mark.parametrize("source", ["", "   ", "s" * 256])
    def test_a_missing_or_long_source_is_refused(
        self, place: Location, reader: Any, source: str
    ) -> None:
        """A source is required, and at most 255 characters."""
        with pytest.raises(service.InvalidSuggestion):
            _suggest(place, reader, source=source)

        assert not PlaceSuggestion.objects.exists()


class TestRefusals:
    """What suggest refuses besides a bad value."""

    def test_a_place_that_is_not_listed_is_a_404(self, reader: Any) -> None:
        """A removed place takes no suggestions."""
        removed = LocationFactory.create(place=True, listed=False)

        with pytest.raises(service.PlaceNotSuggestable) as refused:
            _suggest(removed, reader)

        assert refused.value.status == 404

    def test_a_place_that_is_now_a_resort_is_a_404(
        self, place: Location, reader: Any
    ) -> None:
        """A resort's facts are curated, never suggested."""
        ResortFactory.create(location=place)

        with pytest.raises(service.PlaceNotSuggestable):
            _suggest(place, reader)

    def test_a_checked_fact_is_a_409(self, place: Location, reader: Any) -> None:
        """A fact with a checked value cannot be changed by suggestion."""
        PlaceSuggestionFactory.create(location=place, status=STATUS.CHECKED)

        with pytest.raises(service.SuggestionConflict) as refused:
            _suggest(place, reader)

        assert refused.value.status == 409

    def test_a_second_open_suggestion_for_one_fact_is_a_409(
        self, place: Location, reader: Any
    ) -> None:
        """One open suggestion per reader, place and fact."""
        _suggest(place, reader)

        with pytest.raises(service.SuggestionConflict):
            _suggest(place, reader, value="14")

        assert PlaceSuggestion.objects.count() == 1

    def test_another_fact_or_another_reader_is_allowed(
        self, place: Location, reader: Any
    ) -> None:
        """The rule is per reader and per fact."""
        _suggest(place, reader)
        _suggest(place, reader, field=FIELD.TOP_HEIGHT, value="2300")
        _suggest(place, UserFactory.create(is_staff=False))

        assert PlaceSuggestion.objects.count() == 3

    def test_after_a_rejection_the_reader_may_suggest_again(
        self, place: Location, reader: Any
    ) -> None:
        """A rejected suggestion no longer holds the fact."""
        PlaceSuggestionFactory.create(
            location=place, user=reader, status=STATUS.REJECTED
        )

        assert _suggest(place, reader).status == STATUS.OPEN

    def test_a_second_removal_is_a_409_whatever_became_of_the_first(
        self, place: Location, reader: Any
    ) -> None:
        """A reader says "Not a ski village?" once per place."""
        PlaceSuggestionFactory.create(
            location=place,
            user=reader,
            field=FIELD.REMOVAL,
            value="",
            status=STATUS.REJECTED,
        )

        with pytest.raises(service.SuggestionConflict):
            _suggest(place, reader, field=FIELD.REMOVAL, value="")

    def test_a_lost_race_on_the_constraint_is_a_409(
        self, place: Location, reader: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The partial unique constraint is the backstop for the checks."""
        PlaceSuggestionFactory.create(location=place, user=reader)
        monkeypatch.setattr(service, "_refuse_repeat", lambda *args: None)

        with pytest.raises(service.SuggestionConflict):
            _suggest(place, reader)


class TestDailyCap:
    """At most ten in any 24 hours, removals included."""

    def _fill(self, reader: Any, count: int) -> None:
        """Make ``count`` suggestions from the reader, each for its own place."""
        for _ in range(count):
            PlaceSuggestionFactory.create(user=reader)

    def test_the_eleventh_in_24_hours_is_a_429(
        self, place: Location, reader: Any
    ) -> None:
        """Ten already, so the next is refused and nothing is saved."""
        self._fill(reader, 9)
        PlaceSuggestionFactory.create(user=reader, field=FIELD.REMOVAL, value="")

        with pytest.raises(service.SuggestionLimitReached) as refused:
            _suggest(place, reader)

        assert refused.value.status == 429
        assert not PlaceSuggestion.objects.for_place(place).exists()

    def test_a_rejected_one_still_counts(self, place: Location, reader: Any) -> None:
        """The cap counts rows, whatever their status."""
        self._fill(reader, 9)
        PlaceSuggestionFactory.create(user=reader, status=STATUS.REJECTED)

        with pytest.raises(service.SuggestionLimitReached):
            _suggest(place, reader)

    def test_the_window_rolls(self, place: Location, reader: Any) -> None:
        """A suggestion more than 24 hours old no longer counts."""
        with freeze_time("2026-12-01 09:00:00+00:00"):
            self._fill(reader, 10)
        with freeze_time("2026-12-02 08:59:00+00:00"):
            with pytest.raises(service.SuggestionLimitReached):
                _suggest(place, reader)
        with freeze_time("2026-12-02 09:00:01+00:00"):
            assert _suggest(place, reader).status == STATUS.OPEN

    def test_the_readers_row_is_locked_before_the_count(
        self, place: Location, reader: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Two sends at once queue on the reader's row, so neither reads a stale nine.

        The suite runs on SQLite, where ``select_for_update`` is a no-op and
        a two-thread race cannot be staged, so this pins the order instead:
        the lock on the reader's row is taken inside the transaction before
        the cap is counted.
        """
        calls: list[str] = []
        manager = type(get_user_model().objects)
        real_lock = manager.select_for_update
        real_count = type(PlaceSuggestion.objects.all()).count

        def lock(self: Any, *args: Any, **kwargs: Any) -> Any:
            calls.append(f"lock in_atomic={connection.in_atomic_block}")
            return real_lock(self, *args, **kwargs)

        def count(self: Any) -> int:
            calls.append("count")
            return int(real_count(self))

        monkeypatch.setattr(manager, "select_for_update", lock)
        monkeypatch.setattr(type(PlaceSuggestion.objects.all()), "count", count)

        _suggest(place, reader)

        assert calls[0] == "lock in_atomic=True"
        assert "count" in calls[1:]

    def test_another_readers_suggestions_do_not_count(
        self, place: Location, reader: Any
    ) -> None:
        """The cap is per reader."""
        self._fill(UserFactory.create(is_staff=False), 10)

        assert _suggest(place, reader).status == STATUS.OPEN


class TestCheck:
    """check: the fact's value becomes the checked one."""

    def test_check_records_who_and_when_and_audits(
        self, place: Location, staff: Any
    ) -> None:
        """Status, checked_by, checked_at and one LogEntry."""
        suggestion = PlaceSuggestionFactory.create(location=place)

        checked, entry = service.check(suggestion, actor=staff, note="Resort site")

        checked.refresh_from_db()
        assert checked.status == STATUS.CHECKED
        assert checked.checked_by == staff
        assert checked.checked_at is not None
        assert entry.user_id == staff.pk
        assert str(entry.object_id) == str(suggestion.pk)
        assert "Resort site" in entry.change_message

    def test_a_second_value_for_a_checked_fact_is_refused(
        self, place: Location, staff: Any
    ) -> None:
        """The other open suggestions stay for staff to reject."""
        first = PlaceSuggestionFactory.create(location=place)
        second = PlaceSuggestionFactory.create(location=place, value="14")
        service.check(first, actor=staff)

        with pytest.raises(service.ReviewRefused, match="already checked"):
            service.check(second, actor=staff)

        second.refresh_from_db()
        assert second.status == STATUS.OPEN

    def test_a_place_that_became_a_resort_is_refused(
        self, place: Location, staff: Any
    ) -> None:
        """Its facts are the resort's now."""
        suggestion = PlaceSuggestionFactory.create(location=place)
        ResortFactory.create(location=place)

        with pytest.raises(service.ReviewRefused, match="now a resort"):
            service.check(suggestion, actor=staff)

    def test_a_removed_place_is_refused(self, place: Location, staff: Any) -> None:
        """A place off the list takes no checked facts."""
        suggestion = PlaceSuggestionFactory.create(location=place)
        Location.objects.filter(pk=place.pk).update(listed=False)

        with pytest.raises(service.ReviewRefused, match="removed"):
            service.check(suggestion, actor=staff)

    def test_a_decided_suggestion_is_refused(self, place: Location, staff: Any) -> None:
        """Only an open suggestion is checked."""
        suggestion = PlaceSuggestionFactory.create(
            location=place, status=STATUS.REJECTED
        )

        with pytest.raises(service.ReviewRefused, match="already rejected"):
            service.check(suggestion, actor=staff)

    def test_a_removal_clears_listed_and_keeps_the_row_and_its_savers(
        self, place: Location, staff: Any
    ) -> None:
        """As remove_place does: the row and the readers' pins stay."""
        favourite = FavouriteFactory.create(location=place)
        candidate = PlaceCandidateFactory.create(
            location=place, status=PlaceCandidate.STATUS.APPROVED
        )
        removal = PlaceSuggestionFactory.create(
            location=place, field=FIELD.REMOVAL, value=""
        )

        service.check(removal, actor=staff)

        place.refresh_from_db()
        candidate.refresh_from_db()
        assert place.listed is False
        assert favourite.location_id == place.pk
        assert Location.objects.filter(pk=place.pk).exists()
        assert candidate.status == PlaceCandidate.STATUS.DROPPED
        assert LogEntry.objects.filter(
            content_type__model="location", object_id=str(place.pk)
        ).exists()

    def test_a_removal_lost_to_a_resort_under_the_lock_is_refused(
        self, place: Location, staff: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """unlist_place re-checks under the row lock."""
        removal = PlaceSuggestionFactory.create(
            location=place, field=FIELD.REMOVAL, value=""
        )
        monkeypatch.setattr(service, "check_refusal", lambda suggestion: None)
        ResortFactory.create(location=place)

        with pytest.raises(service.ReviewRefused, match="became a resort"):
            service.check(removal, actor=staff)

        place.refresh_from_db()
        assert place.listed is True


class TestReject:
    """reject: gone from the sheet, and the sender told."""

    def test_reject_audits_and_emails_the_lowercased_address(
        self,
        place: Location,
        staff: Any,
        django_capture_on_commit_callbacks: Any,
    ) -> None:
        """One email, to the sender's address in lower case."""
        sender = UserFactory.create(is_staff=False, email="Skier@Example.COM")
        suggestion = PlaceSuggestionFactory.create(
            location=place, user=sender, field=FIELD.TOP_HEIGHT, value="2300"
        )

        with django_capture_on_commit_callbacks(execute=True):
            rejected, entry = service.reject(suggestion, actor=staff, note="No")

        rejected.refresh_from_db()
        assert rejected.status == STATUS.REJECTED
        assert rejected.checked_by == staff
        assert entry.change_message.startswith("Rejected")
        (message,) = mail.outbox
        assert message.to == ["skier@example.com"]
        assert "Bruson" in message.subject
        assert "Top lift height, 2,300 m" in message.body
        assert "No" not in message.body.split()

    def test_a_removal_rejection_says_the_place_stays(
        self, place: Location, staff: Any, django_capture_on_commit_callbacks: Any
    ) -> None:
        """The email for "Not a ski village?" says it is kept."""
        removal = PlaceSuggestionFactory.create(
            location=place, field=FIELD.REMOVAL, value=""
        )

        with django_capture_on_commit_callbacks(execute=True):
            service.reject(removal, actor=staff)

        (message,) = mail.outbox
        assert "keeping it on the map" in message.body

    def test_a_sender_with_no_email_is_skipped(
        self, place: Location, staff: Any, django_capture_on_commit_callbacks: Any
    ) -> None:
        """No address, no email, no error."""
        suggestion = PlaceSuggestionFactory.create(
            location=place, user=UserFactory.create(is_staff=False, email="")
        )

        with django_capture_on_commit_callbacks(execute=True):
            service.reject(suggestion, actor=staff)

        assert mail.outbox == []

    def test_a_deleted_sender_is_skipped(
        self, place: Location, staff: Any, django_capture_on_commit_callbacks: Any
    ) -> None:
        """An account deleted since leaves nobody to tell."""
        suggestion = PlaceSuggestionFactory.create(location=place, user=None)

        with django_capture_on_commit_callbacks(execute=True):
            service.reject(suggestion, actor=staff)

        assert mail.outbox == []

    def test_a_suggestion_no_longer_rejected_is_not_emailed(
        self, place: Location
    ) -> None:
        """The task re-reads its row."""
        suggestion = PlaceSuggestionFactory.create(location=place)

        service.send_suggestion_rejected.call(suggestion.pk)

        assert mail.outbox == []

    def test_a_decided_suggestion_is_refused(self, place: Location, staff: Any) -> None:
        """Only an open suggestion is rejected."""
        suggestion = PlaceSuggestionFactory.create(
            location=place, status=STATUS.CHECKED
        )

        with pytest.raises(service.ReviewRefused):
            service.reject(suggestion, actor=staff)


class TestPreviews:
    """What the admin and the ops tools show before a decision."""

    def test_a_first_checked_fact_lights_described(self, place: Location) -> None:
        """The preview names the value and the status line."""
        suggestion = PlaceSuggestionFactory.create(
            location=place, field=FIELD.BASE_HEIGHT, value="1050"
        )

        text = service.preview_check(suggestion)

        assert "1,050 m" in text
        assert "From skiers · checked" in text
        assert "Described" in text

    def test_a_later_fact_does_not_repeat_described(self, place: Location) -> None:
        """Described is already lit."""
        PlaceSuggestionFactory.create(location=place, status=STATUS.CHECKED)
        suggestion = PlaceSuggestionFactory.create(
            location=place, field=FIELD.WEBSITE, value="https://bruson.ch"
        )

        assert "Described" not in service.preview_check(suggestion)

    def test_a_removal_preview_counts_the_savers(self, place: Location) -> None:
        """As remove_place's preview does."""
        FavouriteFactory.create(location=place)
        removal = PlaceSuggestionFactory.create(
            location=place, field=FIELD.REMOVAL, value=""
        )

        text = service.preview_check(removal)

        assert "leave search and the map" in text
        assert "1 reader(s)" in text

    def test_a_reject_preview_says_who_is_told(self, place: Location) -> None:
        """The sender is emailed, unless their account is gone."""
        suggestion = PlaceSuggestionFactory.create(location=place)
        orphan = PlaceSuggestionFactory.create(location=place, user=None)

        assert "emailed" in service.preview_reject(suggestion)
        assert "nobody is emailed" in service.preview_reject(orphan)

    def test_display_value(self) -> None:
        """Heights carry metres; the rest are shown as stored."""
        assert service.display_value(FIELD.TOP_HEIGHT, "2300") == "2,300 m"
        assert service.display_value(FIELD.LIFTS, "12") == "12"


def test_the_cap_window_is_24_hours() -> None:
    """The rule as Hugo set it (1 Dec 2026)."""
    assert service.DAILY_LIMIT == 10
    assert service.DAILY_WINDOW == timedelta(hours=24)
    assert timezone.is_aware(timezone.now())
