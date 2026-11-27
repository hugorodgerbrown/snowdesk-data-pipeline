"""
tests/bulletins/test_powder_alert_model.py — The powder alert's send log (SNOW-1575).

The model kit for PowderAlert and PowderSendDay: ``to_string``, ordering,
the querysets, the one-a-day constraint, and the admin pages.
"""

from __future__ import annotations

import datetime

import pytest
from django.db import IntegrityError
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.bulletins.models import PowderAlert, PowderSendDay
from tests.factories import (
    PowderAlertFactory,
    PowderSendDayFactory,
    UserFactory,
)

DAY = datetime.date(2026, 1, 16)


@pytest.mark.django_db
class TestPowderSendDay:
    """The account-day claim."""

    def test_to_string(self) -> None:
        """__str__ delegates to to_string."""
        row = PowderSendDayFactory.create(day=DAY, delivered=False)
        assert str(row) == row.to_string()
        assert "2026-01-16" in str(row) and "open" in str(row)
        row.delivered = True
        assert "delivered" in str(row)

    def test_one_per_account_and_day(self) -> None:
        """A second claim for one account and day is refused."""
        row = PowderSendDayFactory.create(day=DAY)
        with pytest.raises(IntegrityError):
            PowderSendDayFactory.create(account=row.account, day=DAY)

    def test_delivered_and_ordering(self) -> None:
        """delivered() keeps the delivered days; newest first."""
        first = PowderSendDayFactory.create(delivered=True)
        second = PowderSendDayFactory.create(delivered=False)
        assert list(PowderSendDay.objects.all()) == [second, first]
        assert list(PowderSendDay.objects.delivered()) == [first]


@pytest.mark.django_db
class TestPowderAlert:
    """The per-event send log."""

    def test_to_string(self) -> None:
        """__str__ delegates to to_string."""
        row = PowderAlertFactory.create()
        assert str(row) == row.to_string()
        assert "SENT" in str(row)

    def test_open_at_and_sent(self) -> None:
        """open_at keeps events whose onset is recent enough; sent() SENT rows."""
        now = timezone.now()
        recent = PowderAlertFactory.create(onset_at=now - datetime.timedelta(hours=47))
        PowderAlertFactory.create(onset_at=now - datetime.timedelta(hours=49))
        failed = PowderAlertFactory.create(outcome=PowderAlert.Outcome.FAILED)
        open_ = PowderAlert.objects.open_at(now, datetime.timedelta(hours=48))
        assert set(open_) == {recent, failed}
        assert failed not in PowderAlert.objects.sent()

    def test_ordering(self) -> None:
        """Newest row first."""
        first = PowderAlertFactory.create()
        second = PowderAlertFactory.create()
        assert list(PowderAlert.objects.all()) == [second, first]


@pytest.mark.django_db
class TestPowderAdmin:
    """The two admin pages render."""

    def test_pages_render(self) -> None:
        """A superuser can list and open both models."""
        client = Client()
        client.force_login(UserFactory.create(is_superuser=True, is_staff=True))
        alert = PowderAlertFactory.create()
        day = PowderSendDayFactory.create()
        for name, pk in (
            ("powderalert", alert.pk),
            ("powdersendday", day.pk),
        ):
            assert (
                client.get(reverse(f"admin:bulletins_{name}_changelist")).status_code
                == 200
            )
            change = reverse(f"admin:bulletins_{name}_change", args=[pk])
            assert client.get(change).status_code == 200
