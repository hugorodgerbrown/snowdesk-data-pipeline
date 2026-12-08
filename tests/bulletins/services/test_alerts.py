"""
tests/bulletins/services/test_alerts.py — Who is told what, and when (SNOW-942).

The decision rules as a pure function, then evaluate_account / deliver
against real rows: one message per account, the send log as the previous
state, push to every device, email only as the account asks.
"""

from __future__ import annotations

import datetime
import smtplib
from collections.abc import Iterator
from io import StringIO
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.core.management import call_command
from django.db import IntegrityError, connection
from django.test.utils import CaptureQueriesContext
from freezegun import freeze_time

from apps.accounts.models import Account
from apps.bulletins.models import (
    BulletinAlert,
    PowderAlert,
    PowderSendDay,
    RegionDayRating,
)
from apps.bulletins.services import alerts
from apps.bulletins.services.alert_wording import AlertMessage, snow_line, weekday
from apps.bulletins.services.alerts import (
    ALERT_TZ,
    CountryMessage,
    account_places,
    accounts_to_evaluate,
    decide,
    deliver,
    evaluate_account,
    forecast_new_snow,
    had_bulletin_in_season,
    in_night_hold,
    last_evaluated_at,
    places_on,
    recent_alerts,
    since_previous_day,
    today_target,
    trip_places,
)
from apps.bulletins.services.bulletin_change import (
    BulletinState,
    ProblemState,
    bulletin_state,
)
from apps.bulletins.services.push_delivery import Delivery
from apps.core.models import CommandRun
from apps.ingest.public import build_derived
from apps.locations.models import Location, ResortLocation
from apps.regions.models import Resort
from apps.trips.models import Trip
from tests.factories import (
    AccountFactory,
    BulletinAlertFactory,
    BulletinFactory,
    CommandRunFactory,
    FavouriteFactory,
    LocationFactory,
    MicroRegionFactory,
    PowderAlertFactory,
    PowderSendDayFactory,
    PushSubscriptionFactory,
    RegionBulletinFactory,
    RegionDayRatingFactory,
    ResortFactory,
    ResortLocationFactory,
    SnowOutlookFactory,
    TripFactory,
    TripParticipantFactory,
    WeatherFactory,
    non_swiss_micro_region,
)

TODAY = datetime.date(2026, 1, 16)
TOMORROW = TODAY + datetime.timedelta(days=1)
# 18:00 local on TODAY: inside the evening window, outside the night hold.
NOW = datetime.datetime(2026, 1, 16, 18, 0, tzinfo=ALERT_TZ)

WIND = ProblemState("wind_slab", ("N",), lower=2400)

# dispatch_push's result for an accepted push, and for a refused one.
OK = {"ok": True, "status": 201, "trusted": True, "retired": False}
GONE = {"ok": False, "status": 410, "trusted": False, "retired": False, "error": "Gone"}
# Accepted for a device that still owes a receipt for its last alert (SNOW-1494).
UNTRUSTED = {"ok": True, "status": 201, "trusted": False, "retired": False}


def render(key: str = "moderate", problems: list[dict[str, Any]] | None = None) -> dict:
    """Return a minimal render model."""
    return {"danger": {"key": key}, "traits": [{"problems": problems or []}]}


WIND_RM = {
    "problem_type": "wind_slab",
    "aspects": ["N"],
    "elevation": {"lower": 2400, "upper": None},
}


def publish(
    region: Any,
    day: datetime.date,
    rm: dict,
    valid_to: datetime.datetime | None = None,
) -> Any:
    """Make ``rm`` the authoritative bulletin for (region, day)."""
    extra = {} if valid_to is None else {"valid_to": valid_to}
    bulletin = BulletinFactory.create(render_model=rm, **extra)
    RegionDayRatingFactory.create(region=region, date=day, source_bulletin=bulletin)
    return bulletin


def state(key: str = "moderate", problems: tuple = ()) -> BulletinState:
    """Return a state."""
    return BulletinState(rating=key, problems=problems)


class TestNightHold:
    """The overnight hold."""

    @pytest.mark.parametrize(
        ("hour", "minute", "held"),
        [(21, 59, False), (22, 0, True), (3, 0, True), (6, 29, True), (6, 30, False)],
    )
    def test_window(self, hour: int, minute: int, held: bool) -> None:
        """22:00–06:30 Zurich time holds."""
        now = datetime.datetime(2026, 1, 16, hour, minute, tzinfo=ALERT_TZ)
        assert in_night_hold(now) is held


class TestDecide:
    """The pure decision."""

    def kwargs(self, **over: Any) -> dict[str, Any]:
        """Return decide() kwargs for an establishing issue."""
        base: dict[str, Any] = {
            "mode": "NEW_BULLETIN",
            "day": TOMORROW,
            "today": TODAY,
            "current": state(),
            "logged": None,
            "has_row": False,
            "previous_day": state(),
            "enabled_before_day": True,
        }
        return base | over

    def test_new_bulletin_sends_a_restatement(self) -> None:
        """Every-new-bulletin sends the establishing issue, changed or not."""
        d = decide(**self.kwargs())
        assert d.sends and d.kind == "new" and d.compared_to == TODAY

    def test_changes_skips_an_unchanged_day(self) -> None:
        """Only-changes logs an unchanged establishing issue as skipped."""
        d = decide(**self.kwargs(mode="CHANGES"))
        assert d.outcome == BulletinAlert.Outcome.SKIPPED

    def test_changes_sends_a_changed_day(self) -> None:
        """Only-changes sends when something moved."""
        d = decide(**self.kwargs(mode="CHANGES", current=state("considerable")))
        assert d.sends

    def test_season_start(self) -> None:
        """No bulletin the day before: bulletins are back."""
        d = decide(**self.kwargs(previous_day=None))
        assert d.sends and d.kind == "season_start"

    def test_resumption_inside_the_season(self) -> None:
        """No bulletin yesterday but one earlier this season: a new bulletin."""
        d = decide(**self.kwargs(previous_day=None, rated_in_season=True))
        assert d.sends and d.kind == "new" and d.change.previous is None

    def test_changes_skips_a_shifted_problem(self) -> None:
        """A problem moving its aspects is not a change worth telling."""
        north = ProblemState("wind_slab", ("N",))
        south = ProblemState("wind_slab", ("S",))
        d = decide(
            **self.kwargs(
                mode="CHANGES",
                previous_day=state(problems=(north,)),
                current=state(problems=(south,)),
            )
        )
        assert d.outcome == BulletinAlert.Outcome.SKIPPED

    def test_changes_update_with_a_shifted_problem_is_skipped(self) -> None:
        """Only-changes logs an update that only shifts a band, untold."""
        low = ProblemState("wind_slab", ("N",), lower=2000)
        high = ProblemState("wind_slab", ("N",), lower=2400)
        d = decide(
            **self.kwargs(
                mode="CHANGES",
                has_row=True,
                logged=state(problems=(low,)),
                current=state(problems=(high,)),
            )
        )
        assert d.kind == "update" and d.outcome == BulletinAlert.Outcome.SKIPPED

    def test_new_bulletin_update_that_reads_differently_sends(self) -> None:
        """Every-new-bulletin tells a reissue that only shifts a band."""
        low = ProblemState("wind_slab", ("N",), lower=2000)
        high = ProblemState("wind_slab", ("N",), lower=2400)
        d = decide(
            **self.kwargs(
                has_row=True,
                logged=state(problems=(low,)),
                current=state(problems=(high,)),
            )
        )
        assert d.kind == "update" and d.sends

    def test_new_bulletin_update_that_reads_the_same_is_skipped(self) -> None:
        """Every-new-bulletin does not tell a reissue that reads the same."""
        d = decide(**self.kwargs(has_row=True, logged=state(), current=state()))
        assert d.outcome == BulletinAlert.Outcome.SKIPPED

    def test_update_with_an_added_problem_sends(self) -> None:
        """An update that adds a problem is told."""
        wind = ProblemState("wind_slab", ("N",))
        d = decide(
            **self.kwargs(has_row=True, logged=state(), current=state(problems=(wind,)))
        )
        assert d.sends

    def test_today_baseline_when_enabled_mid_day(self) -> None:
        """A day under way when alerts were turned on is recorded silently."""
        d = decide(**self.kwargs(day=TODAY, enabled_before_day=False))
        assert d.outcome == BulletinAlert.Outcome.BASELINE

    def test_today_sends_when_enabled_before(self) -> None:
        """A day that began with alerts on is announced."""
        assert decide(**self.kwargs(day=TODAY)).sends

    def test_update_sends_in_both_modes(self) -> None:
        """A changed update to a logged day sends whatever the mode."""
        for mode in ("NEW_BULLETIN", "CHANGES"):
            d = decide(
                **self.kwargs(
                    mode=mode, has_row=True, logged=state(), current=state("high")
                )
            )
            assert d.sends and d.kind == "update"

    def test_update_that_moves_nothing_is_skipped(self) -> None:
        """A reissue a reader could not tell apart is skipped."""
        d = decide(**self.kwargs(has_row=True, logged=None, current=state("high")))
        assert d.outcome == BulletinAlert.Outcome.SKIPPED


@pytest.mark.django_db
class TestAccountPlaces:
    """account_places groups favourites by region."""

    def test_region_pins_and_resorts(self) -> None:
        """A region pin and a resort in one region are one place, both named."""
        account = AccountFactory.create()
        region = MicroRegionFactory.create(name="Martigny-Verbier")
        FavouriteFactory.create(user=account.user, region=region, region_pin=True)
        resort = ResortFactory.create(name="Verbier", region=region)
        FavouriteFactory.create(user=account.user, resort=resort, region=region)
        # A dropped pin never alerts.
        FavouriteFactory.create(user=account.user, region=MicroRegionFactory.create())
        (place,) = account_places(account.user)
        assert place.region == region
        assert place.label == "Martigny-Verbier, Verbier"

    def test_switched_off_place_is_left_out(self) -> None:
        """A place with alerts off is not a place."""
        account = AccountFactory.create()
        FavouriteFactory.create(
            user=account.user,
            region=MicroRegionFactory.create(),
            region_pin=True,
            alerts=False,
        )
        assert account_places(account.user) == []

    def test_every_followed_place_on_request(self) -> None:
        """alerts_only=False lists a switched-off place, never a dropped pin."""
        account = AccountFactory.create()
        region = MicroRegionFactory.create(name="Arolla")
        FavouriteFactory.create(
            user=account.user, region=region, region_pin=True, alerts=False
        )
        FavouriteFactory.create(user=account.user, region=MicroRegionFactory.create())
        (place,) = account_places(account.user, alerts_only=False)
        assert place.region == region


@pytest.mark.django_db
class TestTodayTarget:
    """today_target: the day the Today page opens on (SNOW-1497)."""

    def test_as_of_before_the_release(self) -> None:
        """No bulletin for the next day: the day itself."""
        region = MicroRegionFactory.create()
        publish(region, TODAY, render())
        assert today_target([alerts.AlertPlace(region=region)], TODAY) == TODAY

    def test_next_day_once_one_place_has_it(self) -> None:
        """One region with the next day's bulletin is enough."""
        waiting, out = MicroRegionFactory.create(), MicroRegionFactory.create()
        publish(out, TOMORROW, render())
        places = [alerts.AlertPlace(region=waiting), alerts.AlertPlace(region=out)]
        assert today_target(places, TODAY) == TOMORROW

    def test_a_trip_region_counts(self) -> None:
        """Any region a place covers counts, not only its first."""
        first, second = MicroRegionFactory.create(), MicroRegionFactory.create()
        publish(second, TOMORROW, render())
        trip = alerts.AlertPlace(region=first, regions=[first, second])
        assert today_target([trip], TODAY) == TOMORROW

    def test_no_places(self) -> None:
        """Following nothing: the day itself."""
        assert today_target([], TODAY) == TODAY


@pytest.fixture()
def follower(db: Any) -> tuple[Account, Any]:
    """Return an account following one region, alerts on since last week."""
    account = AccountFactory.create(
        notify_when=Account.NotifyWhen.NEW_BULLETIN,
        alerts_enabled_at=NOW - datetime.timedelta(days=7),
    )
    region = MicroRegionFactory.create(region_id="CH-4115", name="Verbier")
    FavouriteFactory.create(user=account.user, region=region, region_pin=True)
    return account, region


@pytest.mark.django_db
class TestEvaluateAndDeliver:
    """evaluate_account and deliver against real rows."""

    def test_establishing_issue_is_sent_once(self, follower: tuple) -> None:
        """Tomorrow's first issue sends; the same state never sends twice."""
        account, region = follower
        publish(region, TODAY, render())
        publish(region, TOMORROW, render("considerable", [WIND_RM]))
        PushSubscriptionFactory.create(account=account)

        with patch.object(alerts, "dispatch_push", return_value=OK) as push:
            run = deliver(evaluate_account(account, NOW))
        assert run.message is not None
        # SNOW-1550: the push names tomorrow (a Saturday) and the place.
        assert run.message.title == "Switzerland · Saturday's bulletin"
        assert run.message.body.startswith("Verbier. Released ")
        assert run.message.url == "/today/"
        push.assert_called_once()
        assert push.call_args.args[1]["title"] == "Switzerland · Saturday's bulletin"
        # Tomorrow's bulletin goes at normal urgency, topic its day (SNOW-1495).
        delivery = push.call_args.kwargs["delivery"]
        assert delivery.urgency == "normal"
        assert delivery.topic == "alert-ch-20260117"
        # Today fired too (no row, alerts predate it) but one place is named
        # once: today is logged skipped, tomorrow is the message.
        today_row = BulletinAlert.objects.get(account=account, target_date=TODAY)
        assert today_row.outcome == BulletinAlert.Outcome.SKIPPED
        assert BulletinAlert.objects.get(
            account=account, target_date=TOMORROW
        ).sent_push

        again = evaluate_account(account, NOW)
        assert again.message is None and again.rows == []

    def test_update_to_a_logged_day(self, follower: tuple) -> None:
        """A new state for a logged day is an update."""
        account, region = follower
        publish(region, TOMORROW, render("considerable"))
        BulletinAlertFactory.create(
            account=account,
            region=region,
            target_date=TOMORROW,
            fingerprint="old",
            state=state("moderate").to_json(),
        )
        run = evaluate_account(account, NOW)
        (row,) = run.rows
        assert row.decision.kind == "update"
        assert run.message is not None
        assert run.message.title == "Switzerland · Saturday's bulletin"

    @pytest.mark.parametrize(
        ("mode", "told"),
        [(Account.NotifyWhen.NEW_BULLETIN, True), (Account.NotifyWhen.CHANGES, False)],
    )
    def test_morning_reissue_that_shifts_a_band(
        self, follower: tuple, mode: str, told: bool
    ) -> None:
        """A same-day reissue that only moves a band: told in every-new mode."""
        account, region = follower
        account.notify_when = mode
        account.save(update_fields=["notify_when"])
        low = ProblemState("wind_slab", ("N",), lower=2000)
        BulletinAlertFactory.create(
            account=account,
            region=region,
            target_date=TOMORROW,
            fingerprint=state(problems=(low,)).fingerprint(),
            state=state(problems=(low,)).to_json(),
        )
        publish(region, TOMORROW, render(problems=[WIND_RM]))
        run = evaluate_account(account, NOW)
        (row,) = run.rows
        assert row.decision.kind == "update"
        assert (run.message is not None) is told

    def test_a_state_that_recurs_is_told_once(self, follower: tuple) -> None:
        """A, then B, then A again: the return of A sends once, not every run."""
        account, region = follower
        PushSubscriptionFactory.create(account=account)
        bulletin = publish(region, TOMORROW, render())
        with patch.object(alerts, "dispatch_push", return_value=OK) as push:
            deliver(evaluate_account(account, NOW))  # A
            bulletin.render_model = render("considerable")
            bulletin.save()
            deliver(evaluate_account(account, NOW))  # B
            bulletin.render_model = render()
            bulletin.save()
            deliver(evaluate_account(account, NOW))  # A again
            assert push.call_count == 3
            again = evaluate_account(account, NOW)
        assert again.rows == []
        assert BulletinAlert.objects.filter(target_date=TOMORROW).count() == 2

    def test_email_fallback_without_push(self, follower: tuple) -> None:
        """No push device: the FALLBACK account is emailed."""
        account, region = follower
        publish(region, TOMORROW, render())
        run = deliver(evaluate_account(account, NOW))
        assert len(mail.outbox) == 1
        assert run.emailed
        row = BulletinAlert.objects.get(account=account, target_date=TOMORROW)
        assert row.sent_email and not row.sent_push
        assert row.outcome == BulletinAlert.Outcome.SENT

    def test_failed_push_falls_back_to_email(self, follower: tuple) -> None:
        """Every push refused (an expired device): FALLBACK emails instead."""
        account, region = follower
        publish(region, TOMORROW, render())
        PushSubscriptionFactory.create(account=account)
        with patch.object(alerts, "dispatch_push", return_value=GONE):
            deliver(evaluate_account(account, NOW))
        assert len(mail.outbox) == 1
        row = BulletinAlert.objects.get(account=account, target_date=TOMORROW)
        assert row.outcome == BulletinAlert.Outcome.SENT
        assert row.sent_email and not row.sent_push

    def test_alert_pushes_are_counted(self, follower: tuple) -> None:
        """The worker asks dispatch_push to count the push (SNOW-1494)."""
        account, region = follower
        publish(region, TOMORROW, render())
        PushSubscriptionFactory.create(account=account)
        with patch.object(alerts, "dispatch_push", return_value=OK) as push:
            deliver(evaluate_account(account, NOW))
        assert push.call_args.kwargs["count_unconfirmed"] is True
        assert mail.outbox == []

    def test_an_untrusted_push_falls_back_to_email(self, follower: tuple) -> None:
        """Accepted but unconfirmed: FALLBACK emails, and the push still counts."""
        account, region = follower
        publish(region, TOMORROW, render())
        PushSubscriptionFactory.create(account=account)
        with patch.object(alerts, "dispatch_push", return_value=UNTRUSTED):
            deliver(evaluate_account(account, NOW))
        assert len(mail.outbox) == 1
        row = BulletinAlert.objects.get(account=account, target_date=TOMORROW)
        assert row.outcome == BulletinAlert.Outcome.SENT
        assert row.sent_push and row.sent_email

    def test_one_trusted_device_is_enough(self, follower: tuple) -> None:
        """One device confirmed, another not: no FALLBACK email."""
        account, region = follower
        publish(region, TOMORROW, render())
        PushSubscriptionFactory.create(account=account)
        PushSubscriptionFactory.create(account=account)
        with patch.object(alerts, "dispatch_push", side_effect=[UNTRUSTED, OK]):
            deliver(evaluate_account(account, NOW))
        assert mail.outbox == []

    def test_a_device_owing_a_receipt_gets_the_email_too(self, follower: tuple) -> None:
        """End to end through dispatch_push: an unconfirmed device means email."""
        account, region = follower
        publish(region, TOMORROW, render())
        sub = PushSubscriptionFactory.create(
            account=account, unconfirmed_pushes=1, unconfirmed_since=NOW
        )
        accepted = MagicMock(status_code=201)
        with patch("apps.accounts.push_service.webpush", return_value=accepted):
            deliver(evaluate_account(account, NOW))
        assert len(mail.outbox) == 1
        sub.refresh_from_db()
        assert sub.unconfirmed_pushes == 2

    def test_unreached_alert_is_retried(self, follower: tuple) -> None:
        """Push refused and email off: FAILED, and the next run sends again."""
        account, region = follower
        account.alert_email = Account.AlertEmail.NEVER
        account.save()
        publish(region, TOMORROW, render())
        PushSubscriptionFactory.create(account=account)
        with patch.object(alerts, "dispatch_push", return_value=GONE):
            deliver(evaluate_account(account, NOW))
        row = BulletinAlert.objects.get(account=account, target_date=TOMORROW)
        assert row.outcome == BulletinAlert.Outcome.FAILED

        retry = evaluate_account(account, NOW)
        assert retry.message is not None
        with patch.object(alerts, "dispatch_push", return_value=OK):
            deliver(retry)
        row.refresh_from_db()
        assert row.outcome == BulletinAlert.Outcome.SENT and row.sent_push
        assert evaluate_account(account, NOW).rows == []

    def test_failed_enqueue_leaves_no_pending_row(self, follower: tuple) -> None:
        """An enqueue that raises rolls the rows back, so the day stays untold."""
        account, region = follower
        publish(region, TOMORROW, render())
        PushSubscriptionFactory.create(account=account)
        run = evaluate_account(account, NOW)
        worker = MagicMock()
        worker.enqueue.side_effect = RuntimeError
        with (
            patch.object(alerts, "_worker_deliver_alert", worker),
            pytest.raises(RuntimeError),
        ):
            deliver(run)
        assert not BulletinAlert.objects.filter(account=account).exists()
        assert evaluate_account(account, NOW).message is not None

    def test_worker_settles_only_pending_rows(self, follower: tuple) -> None:
        """A replayed delivery task never rewrites a row already settled."""
        account, region = follower
        settled = BulletinAlertFactory.create(
            account=account,
            region=region,
            target_date=TOMORROW,
            outcome=BulletinAlert.Outcome.SENT,
            sent_push=True,
        )
        with patch.object(alerts, "dispatch_push", return_value=GONE):
            alerts._worker_deliver_alert.call(
                account.pk,
                [settled.pk],
                settled.updated_at.isoformat(),
                {},
                "t",
                "b",
                "/",
            )
        settled.refresh_from_db()
        assert settled.outcome == BulletinAlert.Outcome.SENT and settled.sent_push

    def test_worker_stamps_one_send_time_on_every_row(self, follower: tuple) -> None:
        """A bundle's rows share one updated_at, so the bell folds them."""
        account, region = follower
        rows = [
            BulletinAlertFactory.create(
                account=account,
                region=region,
                target_date=TOMORROW,
                outcome=BulletinAlert.Outcome.PENDING,
            )
            for _ in range(3)
        ]
        claimed = rows[0].updated_at
        BulletinAlert.objects.filter(pk__in=[r.pk for r in rows]).update(
            updated_at=claimed
        )
        PushSubscriptionFactory.create(account=account)
        with patch.object(alerts, "dispatch_push", return_value=OK):
            alerts._worker_deliver_alert.call(
                account.pk, [r.pk for r in rows], claimed.isoformat(), {}, "t", "b", "/"
            )
        stamps = set(
            BulletinAlert.objects.filter(pk__in=[r.pk for r in rows]).values_list(
                "updated_at", flat=True
            )
        )
        assert len(stamps) == 1

    def test_deliver_stores_and_sends_the_delivery(self, follower: tuple) -> None:
        """Every row of a bundle stores its delivery, which the push carries."""
        account, region = follower
        other = MicroRegionFactory.create(name="Davos")
        FavouriteFactory.create(user=account.user, region=other, region_pin=True)
        early = datetime.datetime(2026, 1, 17, 15, 0, tzinfo=ALERT_TZ)
        late = datetime.datetime(2026, 1, 17, 17, 0, tzinfo=ALERT_TZ)
        publish(region, TODAY, render())
        publish(other, TODAY, render())
        publish(region, TOMORROW, render(), valid_to=early)
        publish(other, TOMORROW, render("considerable"), valid_to=late)
        PushSubscriptionFactory.create(account=account)
        with patch.object(alerts, "dispatch_push", return_value=OK) as push:
            deliver(evaluate_account(account, NOW))
        rows = BulletinAlert.objects.filter(account=account, target_date=TOMORROW)
        assert rows.count() == 2
        assert {(r.push_urgency, r.push_expires_at) for r in rows} == {("normal", late)}
        assert push.call_args.kwargs["delivery"] == Delivery(
            urgency="normal", expires_at=late, topic="alert-ch-20260117"
        )

    def test_worker_sends_the_queued_delivery(self, follower: tuple) -> None:
        """The worker rebuilds the delivery from the task's primitives."""
        account, region = follower
        row = BulletinAlertFactory.create(
            account=account, region=region, outcome=BulletinAlert.Outcome.PENDING
        )
        PushSubscriptionFactory.create(account=account)
        ends = datetime.datetime(2026, 1, 16, 17, 0, tzinfo=ALERT_TZ)
        with patch.object(alerts, "dispatch_push", return_value=OK) as push:
            alerts._worker_deliver_alert.call(
                account.pk,
                [row.pk],
                row.updated_at.isoformat(),
                {},
                "t",
                "b",
                "/",
                urgency="high",
                expires_at=ends.isoformat(),
                topic="alert-ch-20260116",
            )
        assert push.call_args.kwargs["delivery"] == Delivery(
            urgency="high", expires_at=ends, topic="alert-ch-20260116"
        )

    def test_worker_queued_before_delivery_still_sends(self, follower: tuple) -> None:
        """A task with the old arguments goes at normal urgency with no topic."""
        account, region = follower
        row = BulletinAlertFactory.create(
            account=account, region=region, outcome=BulletinAlert.Outcome.PENDING
        )
        PushSubscriptionFactory.create(account=account)
        with patch.object(alerts, "dispatch_push", return_value=OK) as push:
            alerts._worker_deliver_alert.call(
                account.pk, [row.pk], row.updated_at.isoformat(), {}, "t", "b", "/"
            )
        delivery = push.call_args.kwargs["delivery"]
        assert (delivery.urgency, delivery.topic) == ("normal", "")
        row.refresh_from_db()
        assert row.outcome == BulletinAlert.Outcome.SENT

    def test_no_email_when_push_reaches(self, follower: tuple) -> None:
        """FALLBACK with a live device sends push only."""
        account, region = follower
        publish(region, TOMORROW, render())
        PushSubscriptionFactory.create(account=account)
        with patch.object(alerts, "dispatch_push", return_value=OK):
            deliver(evaluate_account(account, NOW))
        assert mail.outbox == []

    def test_always_emails_as_well(self, follower: tuple) -> None:
        """ALWAYS emails alongside push."""
        account, region = follower
        account.alert_email = Account.AlertEmail.ALWAYS
        account.save()
        publish(region, TOMORROW, render())
        PushSubscriptionFactory.create(account=account)
        with patch.object(alerts, "dispatch_push", return_value=OK):
            deliver(evaluate_account(account, NOW))
        assert len(mail.outbox) == 1
        row = BulletinAlert.objects.get(account=account, target_date=TOMORROW)
        assert row.sent_push and row.sent_email

    def test_unreachable_account_logs_skipped(self, follower: tuple) -> None:
        """NEVER email and no device: the state advances, nothing is sent."""
        account, region = follower
        account.alert_email = Account.AlertEmail.NEVER
        account.save()
        publish(region, TOMORROW, render())
        with patch.object(alerts, "send_alert_email") as email:
            deliver(evaluate_account(account, NOW))
        email.assert_not_called()
        row = BulletinAlert.objects.get(account=account, target_date=TOMORROW)
        assert row.outcome == BulletinAlert.Outcome.SKIPPED

    def test_unverified_account_is_not_emailed(self, follower: tuple) -> None:
        """An unproven address is never emailed."""
        account, region = follower
        account.is_verified = False
        account.save()
        publish(region, TOMORROW, render())
        with patch.object(alerts, "send_alert_email") as email:
            deliver(evaluate_account(account, NOW))
        email.assert_not_called()

    def test_bundles_every_place(self, follower: tuple) -> None:
        """Two places that fire make one message."""
        account, region = follower
        other = MicroRegionFactory.create(name="Davos")
        FavouriteFactory.create(user=account.user, region=other, region_pin=True)
        publish(region, TOMORROW, render())
        publish(other, TOMORROW, render("considerable"))
        run = evaluate_account(account, NOW)
        assert run.message is not None
        assert sorted(p.label for p in run.message.places) == ["Davos", "Verbier"]
        assert run.message.url == "/today/"

    def test_bulletin_without_render_model_is_ignored(self, follower: tuple) -> None:
        """A row with no render model is not compared."""
        account, region = follower
        publish(region, TOMORROW, {})
        assert evaluate_account(account, NOW).rows == []


def hold(
    account: Account,
    region: Any,
    fingerprint: str,
    outcome: str = BulletinAlert.Outcome.PENDING,
    age: datetime.timedelta | None = None,
) -> BulletinAlert:
    """Write tomorrow's send-log row for ``fingerprint``, ``age`` old if given."""
    row = BulletinAlertFactory.create(
        account=account,
        region=region,
        target_date=TOMORROW,
        fingerprint=fingerprint,
        outcome=outcome,
        sent_push=False,
    )
    if age is not None:
        BulletinAlert.objects.filter(pk=row.pk).update(updated_at=NOW - age)
        row.refresh_from_db()
    return row


def tomorrows_fingerprint(account: Account) -> str:
    """Return the fingerprint tomorrow's row is evaluated under."""
    (row,) = [r for r in evaluate_account(account, NOW).rows if r.day == TOMORROW]
    return row.fingerprint


@pytest.mark.django_db
class TestClaimAndSettle:
    """SNOW-1362: one alert is sent once, and a failed one is sent again."""

    def test_two_overlapping_runs_send_once(self, follower: tuple) -> None:
        """Two runs evaluated before either delivers queue one worker."""
        account, region = follower
        PushSubscriptionFactory.create(account=account)
        publish(region, TOMORROW, render())
        first = evaluate_account(account, NOW)
        second = evaluate_account(account, NOW)
        worker = MagicMock()
        with patch.object(alerts, "_worker_deliver_alert", worker):
            deliver(first)
            deliver(second)
        worker.enqueue.assert_called_once()
        assert second.message is None
        with patch.object(alerts, "dispatch_push", return_value=OK) as push:
            alerts._worker_deliver_alert.call(*worker.enqueue.call_args.args)
        push.assert_called_once()
        row = BulletinAlert.objects.get(account=account, target_date=TOMORROW)
        assert row.outcome == BulletinAlert.Outcome.SENT and row.sent_push

    def test_a_run_overtaken_by_a_settled_one_sends_nothing(
        self, follower: tuple
    ) -> None:
        """The first run delivers and settles SENT; the second sends nothing."""
        account, region = follower
        PushSubscriptionFactory.create(account=account)
        publish(region, TOMORROW, render())
        first = evaluate_account(account, NOW)
        second = evaluate_account(account, NOW)
        with patch.object(alerts, "dispatch_push", return_value=OK) as push:
            # The immediate backend runs the worker inline: SENT at once.
            deliver(first)
            row = BulletinAlert.objects.get(account=account, target_date=TOMORROW)
            assert row.outcome == BulletinAlert.Outcome.SENT
            worker = MagicMock()
            with patch.object(alerts, "_worker_deliver_alert", worker):
                deliver(second)
        push.assert_called_once()
        worker.enqueue.assert_not_called()
        assert second.message is None
        row.refresh_from_db()
        assert row.outcome == BulletinAlert.Outcome.SENT

    def test_a_recurring_state_written_before_the_run_is_claimed(
        self, follower: tuple
    ) -> None:
        """A SENT row last written before evaluation is still rewritten."""
        account, region = follower
        PushSubscriptionFactory.create(account=account)
        publish(region, TOMORROW, render())
        run = evaluate_account(account, NOW)
        held = hold(
            account,
            region,
            run.rows[0].fingerprint,
            BulletinAlert.Outcome.SENT,
            datetime.timedelta(hours=1),
        )
        worker = MagicMock()
        with patch.object(alerts, "_worker_deliver_alert", worker):
            deliver(run)
        _, alert_ids, *_ = worker.enqueue.call_args.args
        assert alert_ids == [held.pk]

    def test_a_create_collision_loses_only_that_row(self, follower: tuple) -> None:
        """Another run creating the row first loses it; the others still go."""
        account, region = follower
        other = MicroRegionFactory.create(name="Davos")
        FavouriteFactory.create(user=account.user, region=other, region_pin=True)
        PushSubscriptionFactory.create(account=account)
        publish(region, TOMORROW, render())
        publish(other, TOMORROW, render("considerable"))
        run = evaluate_account(account, NOW)
        create = BulletinAlert.objects.create

        def racing_create(**fields: Any) -> BulletinAlert:
            """Collide on Verbier's key, as another run's insert would."""
            if fields["region"] == region:
                # A real IntegrityError inside the claim's savepoint.
                create(**fields)
            return create(**fields)

        worker = MagicMock()
        with (
            patch.object(BulletinAlert.objects, "create", side_effect=racing_create),
            patch.object(alerts, "_worker_deliver_alert", worker),
        ):
            delivered = deliver(run)
        _, alert_ids, *_ = worker.enqueue.call_args.args
        davos = BulletinAlert.objects.get(account=account, region=other)
        assert alert_ids == [davos.pk]
        assert delivered.message is not None
        assert [p.label for p in delivered.message.places] == ["Davos"]
        # The savepoint rolled back only the collision; the run carried on.
        assert not BulletinAlert.objects.filter(region=region).exists()

    def test_a_partly_claimed_bundle_sends_only_its_winners(
        self, follower: tuple
    ) -> None:
        """One place held fresh PENDING by another run: the message names the rest."""
        account, region = follower
        other = MicroRegionFactory.create(name="Davos")
        FavouriteFactory.create(user=account.user, region=other, region_pin=True)
        PushSubscriptionFactory.create(account=account)
        publish(region, TOMORROW, render())
        publish(other, TOMORROW, render("considerable"))
        run = evaluate_account(account, NOW)
        assert run.message is not None and len(run.message.places) == 2
        (verbier,) = [r for r in run.rows if r.log_region == region]
        held = hold(account, region, verbier.fingerprint)
        worker = MagicMock()
        with patch.object(alerts, "_worker_deliver_alert", worker):
            delivered = deliver(run)
        _, alert_ids, _, push, title, body, _ = worker.enqueue.call_args.args
        davos = BulletinAlert.objects.get(account=account, region=other)
        assert alert_ids == [davos.pk]
        assert delivered.message is not None
        assert [p.label for p in delivered.message.places] == ["Davos"]
        # The row stores the push copy; the email's heading is the push's
        # title and its body who released it (SNOW-1552).
        assert davos.title == push["title"] == delivered.message.title
        assert push["body"].startswith("Davos. Released ")
        assert title == push["title"]
        assert body == "SLF"
        held.refresh_from_db()
        assert held.outcome == BulletinAlert.Outcome.PENDING and held.title == ""

    @pytest.mark.parametrize(
        ("outcome", "age", "claims"),
        [
            (BulletinAlert.Outcome.FAILED, datetime.timedelta(hours=1), True),
            (BulletinAlert.Outcome.PENDING, datetime.timedelta(hours=1), True),
            (BulletinAlert.Outcome.PENDING, None, False),
        ],
        ids=["failed", "stale-pending", "fresh-pending"],
    )
    def test_which_rows_a_run_may_claim(
        self,
        follower: tuple,
        outcome: str,
        age: datetime.timedelta | None,
        claims: bool,
    ) -> None:
        """FAILED and stale PENDING are claimed again; fresh PENDING is not."""
        account, region = follower
        PushSubscriptionFactory.create(account=account)
        publish(region, TOMORROW, render())
        run = evaluate_account(account, NOW)
        held = hold(account, region, run.rows[0].fingerprint, outcome, age)
        # Off, so only the PENDING-freshness rule decides: ``hold`` writes
        # the row after evaluation, which the evaluated_at rule would lose.
        run.evaluated_at = None
        worker = MagicMock()
        with patch.object(alerts, "_worker_deliver_alert", worker):
            deliver(run)
        assert worker.enqueue.called is claims
        if claims:
            _, alert_ids, claimed_at, *_ = worker.enqueue.call_args.args
            assert alert_ids == [held.pk]
            held.refresh_from_db()
            assert held.outcome == BulletinAlert.Outcome.PENDING
            assert held.updated_at.isoformat() == claimed_at

    def test_a_stale_pending_row_is_sent_again(self, follower: tuple) -> None:
        """A PENDING row whose worker was lost stops counting as told."""
        account, region = follower
        PushSubscriptionFactory.create(account=account)
        publish(region, TOMORROW, render())
        fingerprint = tomorrows_fingerprint(account)
        held = hold(account, region, fingerprint)
        assert evaluate_account(account, NOW).rows == []
        BulletinAlert.objects.filter(pk=held.pk).update(
            updated_at=NOW - alerts.STALE_PENDING - datetime.timedelta(minutes=1)
        )
        retry = evaluate_account(account, NOW)
        assert retry.message is not None
        with patch.object(alerts, "dispatch_push", return_value=OK) as push:
            deliver(retry)
        push.assert_called_once()
        held.refresh_from_db()
        assert held.outcome == BulletinAlert.Outcome.SENT

    def test_a_push_raising_after_one_went_still_settles_sent(
        self, follower: tuple
    ) -> None:
        """One device accepted, the next raised: SENT, and not sent again."""
        account, region = follower
        PushSubscriptionFactory.create(account=account)
        PushSubscriptionFactory.create(account=account)
        publish(region, TOMORROW, render())
        with patch.object(
            alerts, "dispatch_push", side_effect=[OK, RuntimeError("boom")]
        ):
            deliver(evaluate_account(account, NOW))
        row = BulletinAlert.objects.get(account=account, target_date=TOMORROW)
        assert row.outcome == BulletinAlert.Outcome.SENT and row.sent_push
        assert mail.outbox == []
        assert evaluate_account(account, NOW).rows == []

    def test_every_channel_raising_is_failed_and_retried(self, follower: tuple) -> None:
        """Push and email both raise: FAILED, and the next run tries again."""
        account, region = follower
        PushSubscriptionFactory.create(account=account)
        publish(region, TOMORROW, render())
        with (
            patch.object(alerts, "dispatch_push", side_effect=RuntimeError),
            patch.object(alerts, "send_alert_email", side_effect=smtplib.SMTPException),
        ):
            deliver(evaluate_account(account, NOW))
        row = BulletinAlert.objects.get(account=account, target_date=TOMORROW)
        assert row.outcome == BulletinAlert.Outcome.FAILED
        assert not row.sent_push and not row.sent_email
        assert evaluate_account(account, NOW).message is not None

    @pytest.mark.parametrize(
        ("push", "outcome"),
        [(OK, BulletinAlert.Outcome.SENT), (GONE, BulletinAlert.Outcome.FAILED)],
        ids=["after-a-push", "before-any-channel"],
    )
    def test_a_crashing_worker_settles_then_reraises(
        self, follower: tuple, push: dict, outcome: str
    ) -> None:
        """A crash past the channels settles from what went, then re-raises."""
        account, region = follower
        account.alert_email = Account.AlertEmail.ALWAYS
        account.save()
        PushSubscriptionFactory.create(account=account)
        publish(region, TOMORROW, render())
        worker = MagicMock()
        with patch.object(alerts, "_worker_deliver_alert", worker):
            deliver(evaluate_account(account, NOW))
        with (
            patch.object(alerts, "dispatch_push", return_value=push),
            patch.object(alerts, "_can_email", side_effect=RuntimeError("boom")),
            pytest.raises(RuntimeError),
        ):
            alerts._worker_deliver_alert.call(*worker.enqueue.call_args.args)
        row = BulletinAlert.objects.get(account=account, target_date=TOMORROW)
        assert row.outcome == outcome
        assert row.sent_push is (outcome == BulletinAlert.Outcome.SENT)
        retried = evaluate_account(account, NOW).message is not None
        assert retried is (outcome == BulletinAlert.Outcome.FAILED)

    @pytest.mark.parametrize(
        "email",
        [{"return_value": False}, {"side_effect": smtplib.SMTPException("down")}],
        ids=["not-accepted", "smtp-error"],
    )
    def test_an_unsent_email_is_failed_and_retried(
        self, follower: tuple, email: dict
    ) -> None:
        """Email the only channel, and it did not go: FAILED, sent again later."""
        account, region = follower
        publish(region, TOMORROW, render())
        with patch.object(alerts, "send_alert_email", **email):
            deliver(evaluate_account(account, NOW))
        row = BulletinAlert.objects.get(account=account, target_date=TOMORROW)
        assert row.outcome == BulletinAlert.Outcome.FAILED and not row.sent_email
        retry = evaluate_account(account, NOW)
        assert retry.message is not None
        deliver(retry)
        sent = BulletinAlert.objects.get(pk=row.pk)
        assert sent.outcome == BulletinAlert.Outcome.SENT and sent.sent_email
        assert len(mail.outbox) == 1

    def test_an_old_worker_for_a_reclaimed_row_sends_nothing(
        self, follower: tuple
    ) -> None:
        """A worker whose claim was taken over by a newer run does nothing."""
        account, region = follower
        PushSubscriptionFactory.create(account=account)
        row = hold(account, region, "fp-reclaimed")
        old_claim = row.updated_at - datetime.timedelta(hours=1)
        with patch.object(alerts, "dispatch_push", return_value=OK) as push:
            alerts._worker_deliver_alert.call(
                account.pk, [row.pk], old_claim.isoformat(), {}, "t", "b", "/"
            )
        push.assert_not_called()
        assert mail.outbox == []
        row.refresh_from_db()
        assert row.outcome == BulletinAlert.Outcome.PENDING

    def test_an_old_worker_for_a_partly_reclaimed_bundle_sends_nothing(
        self, follower: tuple
    ) -> None:
        """One row of the bundle claimed again: nothing sent, the rest retried."""
        account, region = follower
        other = MicroRegionFactory.create(name="Davos")
        PushSubscriptionFactory.create(account=account)
        kept = hold(account, region, "fp-kept")
        taken = hold(account, other, "fp-taken")
        claim = kept.updated_at
        BulletinAlert.objects.filter(pk=kept.pk).update(updated_at=claim)
        BulletinAlert.objects.filter(pk=taken.pk).update(
            updated_at=claim + datetime.timedelta(minutes=40)
        )
        with patch.object(alerts, "dispatch_push", return_value=OK) as push:
            alerts._worker_deliver_alert.call(
                account.pk, [kept.pk, taken.pk], claim.isoformat(), {}, "t", "b", "/"
            )
        push.assert_not_called()
        assert mail.outbox == []
        kept.refresh_from_db()
        taken.refresh_from_db()
        assert kept.outcome == BulletinAlert.Outcome.FAILED
        assert taken.outcome == BulletinAlert.Outcome.PENDING
        assert taken.updated_at == claim + datetime.timedelta(minutes=40)

    def test_a_delivered_email_names_each_place(self, follower: tuple) -> None:
        """deliver queues the email's rows, subject and day (SNOW-1552)."""
        account, region = follower
        publish(region, TOMORROW, render("considerable", [WIND_RM]))
        deliver(evaluate_account(account, NOW))
        (message,) = mail.outbox
        day = weekday(TOMORROW)
        assert message.subject == f"Switzerland · {day}'s bulletin: Verbier"
        assert "Verbier: 3 Considerable" in message.body
        assert f"See {day}'s bulletins:" in message.body
        assert message.extra_headers["X-Entity-Ref-ID"]

    def test_email_names_the_bulletins_lead_problem(self, follower: tuple) -> None:
        """The lead is the bulletin's first problem, not the state's A–Z first."""
        account, region = follower
        weak = {"problem_type": "persistent_weak_layers", "aspects": ["N"]}
        publish(region, TOMORROW, render("considerable", [WIND_RM, weak]))
        deliver(evaluate_account(account, NOW))
        (message,) = mail.outbox
        assert "  Wind slab on N above 2,400 m" in message.body.splitlines()
        assert "Persistent weak layers" not in message.body

    def test_a_task_queued_before_snow_1552_sends_the_old_email(
        self, follower: tuple
    ) -> None:
        """The old signature: title as subject, body, "Open the bulletin"."""
        account, region = follower
        row = hold(account, region, "fp-old-task")
        alerts._worker_deliver_alert.call(
            account.pk,
            [row.pk],
            row.updated_at.isoformat(),
            {},
            "New avalanche bulletin",
            "Bulletin released at 17:00 by SLF.",
            "/today/",
        )
        (message,) = mail.outbox
        assert message.subject == "New avalanche bulletin"
        assert "Bulletin released at 17:00 by SLF." in message.body
        assert "Open the bulletin:" in message.body
        row.refresh_from_db()
        assert row.outcome == BulletinAlert.Outcome.SENT and row.sent_email

    def test_a_task_queued_before_snow_1575_still_runs(self, follower: tuple) -> None:
        """The SNOW-1552 signature, with no powder_ids or email_snow_rows."""
        account, region = follower
        row = hold(account, region, "fp-1552-task")
        alerts._worker_deliver_alert.call(
            account.pk,
            [row.pk],
            row.updated_at.isoformat(),
            {"title": "Saturday's avalanche bulletin", "body": "Verbier · SLF"},
            "Saturday's avalanche bulletin",
            "SLF",
            "/today/",
            urgency="normal",
            expires_at=(NOW + datetime.timedelta(hours=12)).isoformat(),
            topic="alert-20260117",
            email_rows=[
                {
                    "label": "Verbier",
                    "level": 2,
                    "figure": "2",
                    "word": "Moderate",
                    "problem": "",
                    "trend": "",
                    "level_class": "moderate",
                }
            ],
            email_subject="Saturday's avalanche bulletin: Verbier",
            released_at="",
            email_day="Saturday",
        )
        (message,) = mail.outbox
        assert message.subject == "Saturday's avalanche bulletin: Verbier"
        assert "See Saturday's bulletins:" in message.body
        assert "New snow" not in message.body
        row.refresh_from_db()
        assert row.outcome == BulletinAlert.Outcome.SENT and row.sent_email
        assert not PowderAlert.objects.exists()


@pytest.mark.django_db
class TestTripDay:
    """A saved trip alerts for its start region on its own day (SNOW-947)."""

    @pytest.fixture()
    def traveller(self, db: Any) -> tuple[Account, Any]:
        """Return an account with alerts on and no pins, and a region."""
        account = AccountFactory.create(
            notify_when=Account.NotifyWhen.CHANGES,
            alerts_enabled_at=NOW - datetime.timedelta(days=7),
        )
        return account, MicroRegionFactory.create(region_id="CH-4115", name="Verbier")

    def test_trip_tomorrow_sends_in_changes_mode(self, traveller: tuple) -> None:
        """The evening before, the trip's day sends even when nothing moved."""
        account, region = traveller
        TripFactory.create(
            created_by=account.user, date=TOMORROW, name="Mont Fort loop"
        )
        BulletinAlertFactory.create(
            account=account,
            region=region,
            target_date=TODAY,
            fingerprint=state("considerable").fingerprint(),
            state=state("considerable").to_json(),
        )
        publish(region, TODAY, render("considerable"))
        publish(region, TOMORROW, render("considerable"))
        PushSubscriptionFactory.create(account=account)
        with (
            patch.object(alerts, "track_regions", return_value=[region]),
            patch.object(alerts, "dispatch_push", return_value=OK),
        ):
            run = deliver(evaluate_account(account, NOW))
        assert run.message is not None
        assert run.message.places[0].label == "Mont Fort loop"
        assert run.message.url == "/today/"
        row = BulletinAlert.objects.get(account=account, target_date=TOMORROW)
        assert row.outcome == BulletinAlert.Outcome.SENT

    def test_trip_saved_after_a_quiet_skip_still_sends(self, traveller: tuple) -> None:
        """A pin's SKIPPED quiet day does not swallow a trip saved after it."""
        account, region = traveller
        FavouriteFactory.create(user=account.user, region=region, region_pin=True)
        for day in (TODAY, TOMORROW):
            BulletinAlertFactory.create(
                account=account,
                region=region,
                target_date=day,
                fingerprint=state("considerable").fingerprint(),
                state=state("considerable").to_json(),
                outcome=(
                    BulletinAlert.Outcome.SENT
                    if day == TODAY
                    else BulletinAlert.Outcome.SKIPPED
                ),
            )
        publish(region, TODAY, render("considerable"))
        publish(region, TOMORROW, render("considerable"))
        assert evaluate_account(account, NOW).message is None

        TripFactory.create(created_by=account.user, date=TOMORROW, name="Mont Fort")
        PushSubscriptionFactory.create(account=account)
        with (
            patch.object(alerts, "track_regions", return_value=[region]),
            patch.object(alerts, "dispatch_push", return_value=OK),
        ):
            run = deliver(evaluate_account(account, NOW))
            assert run.message is not None
            row = BulletinAlert.objects.get(account=account, target_date=TOMORROW)
            assert row.outcome == BulletinAlert.Outcome.SENT
            # Told now: the next run is quiet.
            assert evaluate_account(account, NOW).message is None

    def test_pinned_place_in_changes_mode_stays_quiet(self, traveller: tuple) -> None:
        """Without the trip the same quiet day sends nothing."""
        account, region = traveller
        FavouriteFactory.create(user=account.user, region=region, region_pin=True)
        # Today is already logged, so only tomorrow is in question.
        BulletinAlertFactory.create(
            account=account,
            region=region,
            target_date=TODAY,
            fingerprint=state("considerable").fingerprint(),
            state=state("considerable").to_json(),
        )
        publish(region, TODAY, render("considerable"))
        publish(region, TOMORROW, render("considerable"))
        assert evaluate_account(account, NOW).message is None

    def test_trip_on_another_day_is_not_a_place(self, traveller: tuple) -> None:
        """A trip dated next week adds nothing today or tomorrow."""
        account, region = traveller
        TripFactory.create(
            created_by=account.user, date=TODAY + datetime.timedelta(days=7)
        )
        publish(region, TOMORROW, render())
        with patch.object(alerts, "track_regions", return_value=[region]):
            assert evaluate_account(account, NOW).rows == []

    def test_trip_and_pin_in_one_region_are_one_place(self, traveller: tuple) -> None:
        """A pin and a trip in one region make one row, both named."""
        account, region = traveller
        FavouriteFactory.create(
            user=account.user, region=region, region_pin=True, name="Verbier"
        )
        TripFactory.create(created_by=account.user, date=TOMORROW, name="Mont Fort")
        with patch.object(alerts, "track_regions", return_value=[region]):
            (place,) = places_on(
                account_places(account.user), trip_places(account.user, TOMORROW)
            )
        assert place.label == "Verbier, Mont Fort"
        assert place.trip_url

    def test_joined_trip_alerts_the_joiner(self, traveller: tuple) -> None:
        """Anyone who saved the trip is told, not only its organiser."""
        account, region = traveller
        trip = TripFactory.create(date=TOMORROW)
        TripParticipantFactory.create(trip=trip, user=account.user)
        with patch.object(alerts, "track_regions", return_value=[region]):
            (place,) = trip_places(account.user, TOMORROW)
        assert place.region == region

    def test_track_outside_every_region_adds_nothing(self, traveller: tuple) -> None:
        """A track in no region is no place, and no error."""
        account, _region = traveller
        TripFactory.create(created_by=account.user, date=TOMORROW)
        with patch.object(alerts, "track_regions", return_value=[]):
            assert trip_places(account.user, TOMORROW) == []

    def test_someone_elses_trip_is_not_a_place(self, traveller: tuple) -> None:
        """A trip the account never saved is not its place."""
        account, region = traveller
        TripFactory.create(date=TOMORROW)
        with patch.object(alerts, "track_regions", return_value=[region]):
            assert trip_places(account.user, TOMORROW) == []


class TestTripAcrossRegions:
    """A trip crossing several regions is one place covering all (SNOW-945)."""

    @pytest.fixture()
    def crossing(self, db: Any) -> tuple[Account, Any, Any]:
        """Return an account with alerts on, and two neighbouring regions."""
        account = AccountFactory.create(
            notify_when=Account.NotifyWhen.CHANGES,
            alerts_enabled_at=NOW - datetime.timedelta(days=7),
        )
        first = MicroRegionFactory.create(region_id="CH-4115", name="Verbier")
        second = MicroRegionFactory.create(region_id="CH-4116", name="Arolla")
        return account, first, second

    def _logged(self, account: Account, region: Any, day: datetime.date) -> None:
        """Log a considerable state for (region, day) as already told."""
        BulletinAlertFactory.create(
            account=account,
            region=region,
            target_date=day,
            fingerprint=state("considerable").fingerprint(),
            state=state("considerable").to_json(),
        )

    def test_two_region_trip_is_one_place(self, crossing: tuple) -> None:
        """Both regions, one place, the trip's name and link."""
        account, first, second = crossing
        trip = TripFactory.create(
            created_by=account.user, date=TOMORROW, name="Haute Route"
        )
        with patch.object(alerts, "track_regions", return_value=[first, second]):
            (place,) = trip_places(account.user, TOMORROW)
        assert place.covered == [first, second]
        assert place.label == "Haute Route"
        assert place.trip_url == f"/trips/{trip.uuid}/"

    def test_one_alert_names_both_bulletins(self, crossing: tuple) -> None:
        """One message for the trip, one log row per region."""
        account, first, second = crossing
        TripFactory.create(created_by=account.user, date=TOMORROW, name="Haute Route")
        for region in (first, second):
            publish(region, TOMORROW, render("considerable"))
        PushSubscriptionFactory.create(account=account)
        with (
            patch.object(alerts, "track_regions", return_value=[first, second]),
            patch.object(alerts, "dispatch_push", return_value=OK),
        ):
            run = deliver(evaluate_account(account, NOW))
        assert run.message is not None
        (place,) = run.message.places
        assert place.label == "Haute Route"
        assert len(place.releases) == 2
        assert run.message.url == "/today/"
        logged = BulletinAlert.objects.filter(account=account, target_date=TOMORROW)
        assert {row.region_id for row in logged} == {first.pk, second.pk}

    def test_email_gives_each_region_a_row(self, crossing: tuple) -> None:
        """Moderate and High: a row and chip per region, the trip named once."""
        account, first, second = crossing
        TripFactory.create(created_by=account.user, date=TOMORROW, name="Haute Route")
        publish(first, TOMORROW, render("moderate"))
        publish(second, TOMORROW, render("high"))
        with patch.object(alerts, "track_regions", return_value=[first, second]):
            deliver(evaluate_account(account, NOW))
        (message,) = mail.outbox
        assert message.subject == (
            f"Switzerland · {weekday(TOMORROW)}'s bulletin: Haute Route"
        )
        assert "Haute Route · Verbier: 2 Moderate" in message.body
        assert "Haute Route · Arolla: 4 High" in message.body
        assert isinstance(message, EmailMultiAlternatives)
        html = str(message.alternatives[0][0])
        assert "background: #ffff00" in html and "background: #ff0000" in html

    def test_a_change_in_either_region_fires(self, crossing: tuple) -> None:
        """Only the second region moved: the trip is still told."""
        account, first, second = crossing
        TripFactory.create(created_by=account.user, date=TOMORROW, name="Haute Route")
        for region in (first, second):
            self._logged(account, region, TODAY)
            publish(region, TODAY, render("considerable"))
            self._logged(account, region, TOMORROW)
        publish(first, TOMORROW, render("considerable"))
        publish(second, TOMORROW, render("high"))
        with patch.object(alerts, "track_regions", return_value=[first, second]):
            run = evaluate_account(account, NOW)
        assert run.message is not None
        (place,) = run.message.places
        # The release named is the bulletin that moved.
        assert place.region_id == second.region_id
        assert len(place.releases) == 1

    def test_a_region_yet_to_publish_is_not_counted(self, crossing: tuple) -> None:
        """Only one region has published: the trip names one bulletin."""
        account, first, _second = crossing
        TripFactory.create(created_by=account.user, date=TOMORROW, name="Haute Route")
        publish(first, TOMORROW, render("considerable"))
        with patch.object(alerts, "track_regions", return_value=[first, _second]):
            run = evaluate_account(account, NOW)
        assert run.message is not None
        (place,) = run.message.places
        assert place.label == "Haute Route"
        assert len(place.releases) == 1

    def test_one_region_trip_folds_into_a_pin(self, crossing: tuple) -> None:
        """A trip inside a pinned region is that pin's place, as before."""
        account, first, _second = crossing
        FavouriteFactory.create(
            user=account.user, region=first, region_pin=True, name="Verbier"
        )
        TripFactory.create(created_by=account.user, date=TOMORROW, name="Mont Fort")
        with patch.object(alerts, "track_regions", return_value=[first]):
            (place,) = places_on(
                account_places(account.user), trip_places(account.user, TOMORROW)
            )
        assert place.label == "Verbier, Mont Fort"

    def test_multi_region_trip_beside_a_pin_stays_apart(self, crossing: tuple) -> None:
        """A pin in the trip's first region is still its own place."""
        account, first, second = crossing
        FavouriteFactory.create(
            user=account.user, region=first, region_pin=True, name="Verbier"
        )
        TripFactory.create(created_by=account.user, date=TOMORROW, name="Haute Route")
        with patch.object(alerts, "track_regions", return_value=[first, second]):
            places = places_on(
                account_places(account.user), trip_places(account.user, TOMORROW)
            )
        assert [p.label for p in places] == ["Haute Route", "Verbier"]
        assert places[0].covered == [first, second]
        assert places[1].covered == [first]

    def test_a_quiet_pin_does_not_overwrite_the_trips_send(
        self, crossing: tuple
    ) -> None:
        """A pin and a trip sharing a region write one row, the trip's."""
        account, first, second = crossing
        FavouriteFactory.create(
            user=account.user, region=first, region_pin=True, name="Verbier"
        )
        TripFactory.create(created_by=account.user, date=TOMORROW, name="Haute Route")
        for region in (first, second):
            self._logged(account, region, TODAY)
            publish(region, TODAY, render("considerable"))
            publish(region, TOMORROW, render("considerable"))
        PushSubscriptionFactory.create(account=account)
        with (
            patch.object(alerts, "track_regions", return_value=[first, second]),
            patch.object(alerts, "dispatch_push", return_value=OK),
        ):
            run = deliver(evaluate_account(account, NOW))
            assert run.message is not None
            (row,) = BulletinAlert.objects.filter(
                account=account, region=first, target_date=TOMORROW
            )
            assert row.outcome == BulletinAlert.Outcome.SENT
            assert row.title == "Switzerland · Saturday's bulletin"
            # Told now: the next run is quiet.
            assert evaluate_account(account, NOW).message is None

    def test_stored_regions_are_read_without_resolving(self, crossing: tuple) -> None:
        """A trip carrying its regions is placed from them, in route order."""
        account, first, second = crossing
        TripFactory.create(
            created_by=account.user,
            date=TOMORROW,
            name="Haute Route",
            crossed_regions=[second.region_id, first.region_id],
        )
        with patch(
            "apps.regions.services.track_regions.resolve_track_regions"
        ) as resolve:
            (place,) = trip_places(account.user, TOMORROW)
        resolve.assert_not_called()
        assert place.covered == [second, first]


@pytest.mark.django_db
def test_since_previous_day() -> None:
    """The change from the day before, or None without both days."""
    region = MicroRegionFactory.create()
    assert since_previous_day(region, TOMORROW) is None
    publish(region, TODAY, render())
    publish(region, TOMORROW, render("considerable"))
    result = since_previous_day(region, TOMORROW)
    assert result is not None
    change, previous = result
    assert change.rating_direction == 1
    assert previous == TODAY


class TestRecentAlerts:
    """SNOW-1333: what the map's bell lists."""

    def _row(self, account: Account, **kwargs: Any) -> BulletinAlert:
        """Write one sent row with a message, then backdate it if asked."""
        when = kwargs.pop("when", None)
        row = BulletinAlertFactory.create(
            account=account,
            title=kwargs.pop("title", "Verbier – Saturday bulletin"),
            body=kwargs.pop("body", "Considerable, no change."),
            url=kwargs.pop("url", "/alerts/2026-10-31/"),
            **kwargs,
        )
        if when is not None:
            BulletinAlert.objects.filter(pk=row.pk).update(updated_at=when)
        return row

    def test_newest_first_within_the_week(self, db: Any) -> None:
        """A week back, newest first; older rows drop off."""
        account = AccountFactory.create()
        now = datetime.datetime(2026, 10, 30, 18, tzinfo=datetime.UTC)
        self._row(account, title="Old", when=now - datetime.timedelta(days=8))
        self._row(account, title="Thursday", when=now - datetime.timedelta(days=1))
        self._row(account, title="Friday", when=now - datetime.timedelta(hours=1))
        assert [a.title for a in recent_alerts(account, now)] == ["Friday", "Thursday"]

    def test_a_bundle_is_one_message(self, db: Any) -> None:
        """A bundle's one row per place collapses into its one message."""
        account = AccountFactory.create()
        now = datetime.datetime(2026, 10, 30, 18, tzinfo=datetime.UTC)
        for _ in range(3):
            self._row(account, title="Bulletins for your 3 places", when=now)
        assert len(recent_alerts(account, now)) == 1

    def test_two_sends_with_the_same_words_stay_two(self, db: Any) -> None:
        """A second update in one validity window is its own entry."""
        account = AccountFactory.create()
        now = datetime.datetime(2026, 10, 30, 18, tzinfo=datetime.UTC)
        self._row(account, when=now - datetime.timedelta(hours=3))
        self._row(account, when=now)
        assert len(recent_alerts(account, now)) == 2

    def test_only_sent_messages_of_this_account(self, db: Any) -> None:
        """Skipped rows, wordless rows and other accounts' rows are left out."""
        account = AccountFactory.create()
        now = datetime.datetime(2026, 10, 30, 18, tzinfo=datetime.UTC)
        self._row(account, outcome=BulletinAlert.Outcome.SKIPPED, when=now)
        self._row(account, title="", when=now)
        self._row(AccountFactory.create(), when=now)
        assert recent_alerts(account, now) == []


@pytest.mark.django_db
class TestStoredState:
    """SNOW-1341: the run reads the state the service stored with the model."""

    def test_the_stored_fingerprint_is_the_send_logs(self, follower: tuple) -> None:
        """The row records derived.state's fingerprint, not a recomputed one."""
        account, region = follower
        rm = render("considerable")
        stored = state("considerable")
        rm["derived"] = {
            **build_derived(rm),
            "state": {**stored.to_json(), "fingerprint": "from-service"},
        }
        publish(region, TOMORROW, rm)
        run = evaluate_account(account, NOW)
        (row,) = [r for r in run.rows if r.day == TOMORROW]
        assert row.fingerprint == "from-service"
        assert row.state == stored
        deliver(run)
        logged = BulletinAlert.objects.get(account=account, target_date=TOMORROW)
        assert logged.fingerprint == "from-service"
        # The next run compares on the same stored value: nothing new.
        assert [
            r for r in evaluate_account(account, NOW).rows if r.day == TOMORROW
        ] == []

    def test_day_state_reads_the_stored_state(self, follower: tuple) -> None:
        """The "since" strip's previous side comes from derived.state too."""
        _, region = follower
        rm = render("moderate")
        stored = state("high", (WIND,))
        rm["derived"] = {
            **build_derived(rm),
            "state": {**stored.to_json(), "fingerprint": "x"},
        }
        publish(region, TODAY, rm)
        assert alerts.day_state(region, TODAY) == stored

    def test_a_model_without_one_is_reduced_as_before(self, follower: tuple) -> None:
        """A pre-v10 model: the state is computed from it."""
        _, region = follower
        publish(region, TODAY, render("considerable", [WIND_RM]))
        assert alerts.day_state(region, TODAY) == bulletin_state(
            render("considerable", [WIND_RM])
        )


@pytest.mark.django_db
class TestForecastNewSnow:
    """The new snow line reads the day's own row at the region's centroid.

    One row per day, refined by every fetch until it passes (SNOW-1337).
    """

    def centroid_region(self) -> Any:
        """Return a region with a centroid location."""
        location = LocationFactory.create()
        return MicroRegionFactory.create(centroid_location=location)

    def test_tomorrow_reads_its_own_row(self) -> None:
        """A later day reads that day's row, not today's."""
        region = self.centroid_region()
        WeatherFactory.create(
            location=region.centroid_location, observed_on=TODAY, snowfall_sum=1.0
        )
        WeatherFactory.create(
            location=region.centroid_location, observed_on=TOMORROW, snowfall_sum=22.4
        )
        assert forecast_new_snow(region, TOMORROW, TODAY) == 22.4

    def test_today_reads_the_row(self) -> None:
        """Today reads the row's own snowfall."""
        region = self.centroid_region()
        WeatherFactory.create(
            location=region.centroid_location, observed_on=TODAY, snowfall_sum=8.0
        )
        assert forecast_new_snow(region, TODAY, TODAY) == 8.0

    def test_nothing_known(self) -> None:
        """No centroid, no row, no figure, or a past day: None."""
        assert forecast_new_snow(MicroRegionFactory.create(), TODAY, TODAY) is None
        region = self.centroid_region()
        assert forecast_new_snow(region, TODAY, TODAY) is None
        WeatherFactory.create(
            location=region.centroid_location, observed_on=TOMORROW, snowfall_sum=None
        )
        assert forecast_new_snow(region, TOMORROW, TODAY) is None
        later = TODAY + datetime.timedelta(days=3)
        assert forecast_new_snow(region, later, TODAY) is None
        yesterday = TODAY - datetime.timedelta(days=1)
        WeatherFactory.create(
            location=region.centroid_location, observed_on=yesterday, snowfall_sum=5.0
        )
        assert forecast_new_snow(region, yesterday, TODAY) is None


@pytest.mark.django_db
class TestSeasonGap:
    """A gap inside the season is a resumption, not a new season (SNOW-1356)."""

    def test_recent_bulletin_is_in_season(self) -> None:
        """A bulletin ten days back keeps the season going."""
        region = MicroRegionFactory.create()
        publish(region, TODAY - datetime.timedelta(days=10), render())
        assert had_bulletin_in_season(region, TODAY)

    def test_old_bulletin_is_last_season(self) -> None:
        """Nothing in the last sixty days: a new season."""
        region = MicroRegionFactory.create()
        publish(region, TODAY - datetime.timedelta(days=61), render())
        assert not had_bulletin_in_season(region, TODAY)

    def test_no_rating_bulletin_is_no_bulletin(self) -> None:
        """A provider's ``no_rating`` bulletin does not keep the season going."""
        region = MicroRegionFactory.create()
        RegionDayRatingFactory.create(
            region=region,
            date=TODAY - datetime.timedelta(days=10),
            source_bulletin=BulletinFactory.create(render_model=render()),
            min_rating=RegionDayRating.Rating.NO_RATING,
            max_rating=RegionDayRating.Rating.NO_RATING,
        )
        assert not had_bulletin_in_season(region, TODAY)

    def test_resumed_alert_says_bulletins_are_back(self, follower: tuple) -> None:
        """After a pause the alert says bulletins are back, not a season start."""
        account, region = follower
        publish(region, TODAY - datetime.timedelta(days=10), render())
        publish(region, TOMORROW, render("low"))
        run = evaluate_account(account, NOW)
        assert run.message is not None
        (row,) = run.sending
        assert row.decision.kind == "new"
        assert row.decision.change.previous is None


# ---------------------------------------------------------------------------
# The gate (SNOW-1491)
# ---------------------------------------------------------------------------

# The previous evaluating run started here; the gate looks back from it.
SINCE = datetime.datetime(2026, 1, 16, 17, 10, tzinfo=ALERT_TZ)
# Well before SINCE less GATE_OVERLAP: what the previous run already saw.
BEFORE = SINCE - datetime.timedelta(hours=1)
# After SINCE: what changed since.
AFTER = SINCE + datetime.timedelta(minutes=10)


def _alerting(**kwargs: Any) -> Account:
    """Return an account with alerts on since well before the run."""
    return AccountFactory.create(
        notify_when=Account.NotifyWhen.NEW_BULLETIN,
        alerts_enabled_at=BEFORE - datetime.timedelta(days=7),
        **kwargs,
    )


class World:
    """Accounts following region R by every kind of place, and one elsewhere."""

    def __init__(self) -> None:
        """Build the rows, all written at BEFORE."""
        self.region = MicroRegionFactory.create(region_id="CH-4115", name="Verbier")
        self.other = MicroRegionFactory.create(region_id="CH-4116", name="Arolla")
        self.pinned = _alerting()
        self.pin = FavouriteFactory.create(
            user=self.pinned.user, region=self.region, region_pin=True
        )
        self.resort_saver = _alerting()
        FavouriteFactory.create(
            user=self.resort_saver.user,
            resort=ResortFactory.create(region=self.region),
        )
        self.one_trip = _alerting()
        TripFactory.create(
            created_by=self.one_trip.user,
            date=TOMORROW,
            crossed_regions=[self.region.region_id],
        )
        self.multi_trip = _alerting()
        self.joiner = _alerting()
        self.crossing = TripFactory.create(
            created_by=self.multi_trip.user,
            date=TOMORROW,
            crossed_regions=[self.other.region_id, self.region.region_id],
        )
        TripParticipantFactory.create(trip=self.crossing, user=self.joiner.user)
        self.elsewhere = _alerting()
        FavouriteFactory.create(
            user=self.elsewhere.user, region=self.other, region_pin=True
        )
        self.bulletin = BulletinFactory.create(render_model=render())
        RegionBulletinFactory.create(bulletin=self.bulletin, region=self.region)
        RegionDayRatingFactory.create(
            region=self.region, date=TOMORROW, source_bulletin=self.bulletin
        )

    @property
    def followers(self) -> set[int]:
        """Return every account following R."""
        return {
            a.pk
            for a in (
                self.pinned,
                self.resort_saver,
                self.one_trip,
                self.multi_trip,
                self.joiner,
            )
        }


@pytest.fixture()
def world(db: Any) -> World:
    """Return the gate's scenario, written at BEFORE."""
    with freeze_time(BEFORE):
        return World()


def gate(now: datetime.datetime = NOW) -> set[int]:
    """Return ``accounts_to_evaluate`` from SINCE."""
    return accounts_to_evaluate(SINCE, now)


class TestAccountsToEvaluate:
    """Who the gate lets through."""

    def test_nothing_changed(self, world: World) -> None:
        """With nothing written since the run, nobody is evaluated."""
        assert gate() == set()

    def test_changed_bulletin_selects_every_place_type(self, world: World) -> None:
        """A bulletin in R reaches its pin, resort and both trips' people only."""
        with freeze_time(AFTER):
            bulletin = BulletinFactory.create(render_model=render("high"))
            RegionBulletinFactory.create(bulletin=bulletin, region=world.region)
        assert gate() == world.followers

    def test_updated_bulletin_selects(self, world: World) -> None:
        """An existing bulletin saved again is a change in its regions."""
        with freeze_time(AFTER):
            world.bulletin.save()
        assert gate() == world.followers

    def test_deleted_rating_still_selects(self, world: World) -> None:
        """A failed recompute deletes the rating; the bulletin still counts."""
        with freeze_time(AFTER):
            world.bulletin.save()
            RegionDayRating.objects.filter(region=world.region).delete()
        assert gate() == world.followers

    def test_changed_rating_selects(self, world: World) -> None:
        """A rating rewritten for tomorrow is a change in its region."""
        with freeze_time(AFTER):
            RegionDayRating.objects.get(region=world.region).save()
        assert gate() == world.followers

    def test_rating_on_another_day_does_not_select(self, world: World) -> None:
        """A rating written for a day after tomorrow is not looked at."""
        with freeze_time(AFTER):
            RegionDayRatingFactory.create(
                region=world.region, date=TOMORROW + datetime.timedelta(days=1)
            )
        assert gate() == set()

    def test_a_day_the_last_run_did_not_cover(self, db: Any) -> None:
        """The morning after, tomorrow's ratings count, however old."""
        since = datetime.datetime(2026, 1, 15, 21, 10, tzinfo=ALERT_TZ)
        morning = datetime.datetime(2026, 1, 16, 6, 30, tzinfo=ALERT_TZ)
        with freeze_time(since - datetime.timedelta(hours=1)):
            world = World()
        # Seen as tomorrow on the 15th: no change.
        RegionDayRating.objects.filter(region=world.region).update(date=TODAY)
        assert accounts_to_evaluate(since, morning) == set()
        # Tomorrow (the 17th) was not a day the run on the 15th looked at.
        RegionDayRating.objects.filter(region=world.region).update(date=TOMORROW)
        assert accounts_to_evaluate(since, morning) == world.followers

    def test_trip_on_another_day_is_not_selected(self, world: World) -> None:
        """A trip dated next week does not reach its people."""
        Trip.objects.filter(pk=world.crossing.pk).update(
            date=TODAY + datetime.timedelta(days=7)
        )
        with freeze_time(AFTER):
            world.bulletin.save()
        assert gate() == world.followers - {world.multi_trip.pk, world.joiner.pk}

    def test_alerts_off_is_never_selected(self, world: World) -> None:
        """An account with alerts off is not returned whatever changed."""
        Account.objects.filter(pk=world.pinned.pk).update(
            notify_when=Account.NotifyWhen.OFF
        )
        with freeze_time(AFTER):
            world.bulletin.save()
        assert world.pinned.pk not in gate()

    @pytest.mark.parametrize(
        "outcome", [BulletinAlert.Outcome.FAILED, BulletinAlert.Outcome.PENDING]
    )
    def test_undelivered_row_selects(self, world: World, outcome: str) -> None:
        """A FAILED row, or a PENDING one gone stale, is retried."""
        with freeze_time(BEFORE):
            BulletinAlertFactory.create(
                account=world.elsewhere,
                region=world.other,
                target_date=TOMORROW,
                outcome=outcome,
            )
        assert gate() == {world.elsewhere.pk}

    def test_fresh_pending_row_does_not_select(self, world: World) -> None:
        """A PENDING row its worker may still settle is not retried."""
        with freeze_time(NOW - datetime.timedelta(minutes=5)):
            BulletinAlertFactory.create(
                account=world.elsewhere,
                region=world.other,
                target_date=TOMORROW,
                outcome=BulletinAlert.Outcome.PENDING,
            )
        assert gate() == set()

    def test_failed_row_on_another_day_does_not_select(self, world: World) -> None:
        """A FAILED row for yesterday is not today's or tomorrow's."""
        with freeze_time(BEFORE):
            BulletinAlertFactory.create(
                account=world.elsewhere,
                region=world.other,
                target_date=TODAY - datetime.timedelta(days=1),
                outcome=BulletinAlert.Outcome.FAILED,
            )
        assert gate() == set()

    def test_superseded_failure_does_not_select(self, world: World) -> None:
        """A failure a later send has superseded leaves nothing to retry."""
        with freeze_time(BEFORE - datetime.timedelta(minutes=30)):
            BulletinAlertFactory.create(
                account=world.elsewhere,
                region=world.other,
                target_date=TOMORROW,
                fingerprint="a" * 16,
                outcome=BulletinAlert.Outcome.FAILED,
            )
        with freeze_time(BEFORE):
            BulletinAlertFactory.create(
                account=world.elsewhere,
                region=world.other,
                target_date=TOMORROW,
                fingerprint="b" * 16,
                outcome=BulletinAlert.Outcome.SENT,
            )
        assert gate() == set()

    def test_failure_after_a_send_still_selects(self, world: World) -> None:
        """A failure newer than the last send is still undelivered."""
        with freeze_time(BEFORE - datetime.timedelta(minutes=30)):
            BulletinAlertFactory.create(
                account=world.elsewhere,
                region=world.other,
                target_date=TOMORROW,
                fingerprint="a" * 16,
                outcome=BulletinAlert.Outcome.SENT,
            )
        with freeze_time(BEFORE):
            BulletinAlertFactory.create(
                account=world.elsewhere,
                region=world.other,
                target_date=TOMORROW,
                fingerprint="b" * 16,
                outcome=BulletinAlert.Outcome.FAILED,
            )
        assert gate() == {world.elsewhere.pk}

    @pytest.mark.parametrize("extra", [0, 6])
    def test_trip_queries_do_not_grow_with_trips(
        self, world: World, extra: int, django_assert_max_num_queries: Any
    ) -> None:
        """Stored trips are matched without a query each (Codex, PR #1567)."""
        with freeze_time(BEFORE):
            for _ in range(extra):
                TripFactory.create(
                    date=TOMORROW, crossed_regions=[world.other.region_id]
                )
        with freeze_time(AFTER):
            world.bulletin.save()
        with django_assert_max_num_queries(6):
            assert gate() == world.followers

    def test_new_favourite_selects_its_account(self, world: World) -> None:
        """A place saved since is evaluated for its owner only."""
        with freeze_time(AFTER):
            FavouriteFactory.create(
                user=world.elsewhere.user,
                resort=ResortFactory.create(region=world.region),
            )
        assert gate() == {world.elsewhere.pk}

    def test_favourite_alerts_toggle_selects(self, world: World) -> None:
        """Switching a place's alerts is a change for its owner."""
        with freeze_time(AFTER):
            world.pin.alerts = not world.pin.alerts
            world.pin.save()
        assert gate() == {world.pinned.pk}

    def test_saving_a_shared_trip_selects_the_saver(self, world: World) -> None:
        """Joining a trip reaches the joiner, not the people already on it."""
        newcomer = _alerting()
        with freeze_time(AFTER):
            TripParticipantFactory.create(trip=world.crossing, user=newcomer.user)
        assert gate() == {newcomer.pk}

    def test_trip_date_change_selects_its_people(self, world: World) -> None:
        """A trip moved to today reaches everyone on it."""
        with freeze_time(AFTER):
            world.crossing.date = TODAY
            world.crossing.save()
        assert gate() == {world.multi_trip.pk, world.joiner.pk}

    def test_alerts_turned_on_selects(self, world: World) -> None:
        """alerts_enabled_at after the watermark is a reason."""
        world.elsewhere.alerts_enabled_at = AFTER
        world.elsewhere.save()
        assert gate() == {world.elsewhere.pk}

    def test_profile_save_does_not_select(self, world: World) -> None:
        """A profile edit moves updated_at, which is not a reason."""
        with freeze_time(AFTER):
            world.elsewhere.display_name = "Hugo"
            world.elsewhere.save()
        assert gate() == set()

    def test_change_just_before_the_watermark_selects(self, world: World) -> None:
        """A row written inside GATE_OVERLAP before SINCE is still looked at."""
        with freeze_time(SINCE - alerts.GATE_OVERLAP / 2):
            world.bulletin.save()
        assert gate() == world.followers


class TestLastEvaluatedAt:
    """The gate's watermark."""

    COMMAND = "send_bulletin_alerts"

    def _run(self, at: datetime.datetime, **kwargs: Any) -> CommandRun:
        """Record a run of the alert command starting at ``at``."""
        fields: dict[str, Any] = {
            "command": self.COMMAND,
            "app_label": "bulletins",
            "arguments": {"commit": True},
            "counts": {"accounts": 1, "held": 0, "gated": 0},
            "started_at": at,
        }
        fields.update(kwargs)
        return CommandRunFactory.create(**fields)

    def test_no_runs(self, db: Any) -> None:
        """With nothing recorded there is no watermark."""
        assert last_evaluated_at() is None

    def test_latest_evaluating_run(self, db: Any) -> None:
        """The most recent committed, successful, evaluating run wins."""
        self._run(SINCE - datetime.timedelta(hours=1))
        self._run(SINCE)
        assert last_evaluated_at() == SINCE

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"mode": CommandRun.MODE.DRY_RUN},
            {"mode": CommandRun.MODE.READ_ONLY},
            {"status": CommandRun.STATUS.FAILED},
            {"status": CommandRun.STATUS.PARTIAL},
            {"status": CommandRun.STATUS.RUNNING},
            {"counts": {"accounts": 0, "held": 1, "gated": 0}},
            {"counts": {"accounts": 0, "held": 0, "gated": 1}},
            # Before SNOW-1491 a night run tallied no ``held``.
            {"counts": {"accounts": 0}, "started_at": NOW.replace(hour=23)},
            {"command": "fetch_bulletins"},
        ],
    )
    def test_ignored_runs(self, db: Any, kwargs: dict[str, Any]) -> None:
        """Runs that did not evaluate everyone are not the watermark."""
        self._run(SINCE)
        self._run(kwargs.pop("started_at", NOW), **kwargs)
        assert last_evaluated_at() == SINCE

    def test_legacy_night_run_told_to_ignore_the_hold(self, db: Any) -> None:
        """A night run recorded before ``held`` counts if it ignored the hold."""
        self._run(SINCE)
        late = NOW.replace(hour=23)
        self._run(
            late,
            counts={"accounts": 1},
            arguments={"commit": True, "ignore_night_hold": True},
        )
        assert last_evaluated_at() == late

    def test_legacy_day_run_counts(self, db: Any) -> None:
        """A daytime run recorded before ``held`` and ``gated`` evaluated."""
        self._run(SINCE, counts={"accounts": 1})
        assert last_evaluated_at() == SINCE


# ---------------------------------------------------------------------------
# Powder alerts (SNOW-1575)
# ---------------------------------------------------------------------------


def snowfall(
    location: Any,
    totals: tuple[float | None, float | None] = (30.0, 30.0),
    onset_in: float = 4.0,
    now: datetime.datetime = NOW,
) -> None:
    """Write two outlooks for ``location``: six hours apart, the newest an hour old.

    ``totals`` is (older, newer); both start ``onset_in`` hours after ``now``.
    Each is written at its fetch.
    """
    onset = now + datetime.timedelta(hours=onset_in)
    for hours, total in zip((7, 1), totals, strict=True):
        fetched = now - datetime.timedelta(hours=hours)
        with freeze_time(fetched):
            SnowOutlookFactory.create(
                location=location,
                fetched_at=fetched,
                total_48h_cm=total,
                onset_at=onset if total is not None else None,
            )


def told(account: Account, region: Any, day: datetime.date, key: str) -> None:
    """Publish ``key`` for (region, day), already told, so it sends nothing."""
    publish(region, day, render(key))
    BulletinAlertFactory.create(
        account=account,
        region=region,
        target_date=day,
        fingerprint=bulletin_state(render(key)).fingerprint(),
    )


def centred(region: Any) -> Any:
    """Give ``region`` a centroid forecast point and return the point."""
    region.centroid_location = LocationFactory.create()
    region.save(update_fields=["centroid_location"])
    return region.centroid_location


@pytest.fixture()
def powder(db: Any) -> Iterator[tuple[Account, Any, Any]]:
    """Return a follower of Verbier, its centroid, and the clock frozen at NOW."""
    account = AccountFactory.create(
        notify_when=Account.NotifyWhen.NEW_BULLETIN,
        alerts_enabled_at=NOW - datetime.timedelta(days=7),
    )
    region = MicroRegionFactory.create(region_id="CH-4115", name="Verbier")
    FavouriteFactory.create(user=account.user, region=region, region_pin=True)
    location = centred(region)
    PushSubscriptionFactory.create(account=account)
    with freeze_time(NOW, tick=True):
        yield account, region, location


def send(account: Account, now: datetime.datetime = NOW) -> Any:
    """Evaluate and deliver ``account`` at ``now``, pushes accepted."""
    with patch.object(alerts, "dispatch_push", return_value=OK) as push:
        run = deliver(evaluate_account(account, now))
    run.pushed = push  # type: ignore[attr-defined]
    return run


@pytest.mark.django_db
class TestPowderQualifies:
    """The bar: 20 cm in 48 h, starting within 24 h, in two updates that agree."""

    @pytest.mark.parametrize(
        ("totals", "onset_in", "sends"),
        [
            ((30.0, 30.0), 4.0, True),
            ((20.0, 20.0), 4.0, True),
            ((19.0, 30.0), 4.0, False),
            ((30.0, 19.5), 4.0, False),
            ((30.0, None), 4.0, False),
            ((30.0, 30.0), 23.5, True),
            ((30.0, 30.0), 25.0, False),
        ],
    )
    def test_the_bar_and_the_onset(
        self,
        powder: tuple,
        totals: tuple[float | None, float | None],
        onset_in: float,
        sends: bool,
    ) -> None:
        """Both outlooks at 20 cm or more, the snow within a day."""
        account, _, location = powder
        snowfall(location, totals, onset_in)
        run = evaluate_account(account, NOW)
        assert bool(run.powder) is sends

    def test_one_update_is_not_enough(self, powder: tuple) -> None:
        """A one-off model spike: a single outlook sends nothing."""
        account, _, location = powder
        SnowOutlookFactory.create(location=location, fetched_at=NOW, total_48h_cm=60)
        assert evaluate_account(account, NOW).powder == []

    def test_the_lower_total_is_told(self, powder: tuple) -> None:
        """The pushed total is the lower of the two."""
        account, _, location = powder
        snowfall(location, (41.0, 35.0))
        run = send(account)
        assert run.message.body == "35 cm by Saturday."
        row = PowderAlert.objects.get()
        assert row.total_cm == 35.0 and row.outcome == PowderAlert.Outcome.SENT
        assert row.sent_push

    @pytest.mark.parametrize(("newest_age_h", "sends"), [(11.0, True), (13.0, False)])
    def test_a_stale_outlook_sends_nothing(
        self, powder: tuple, newest_age_h: float, sends: bool
    ) -> None:
        """A newest outlook older than POWDER_OUTLOOK_MAX_AGE: the fetch has stopped."""
        account, _, location = powder
        onset = NOW + timedelta_h(4)
        for age in (newest_age_h + 6, newest_age_h):
            SnowOutlookFactory.create(
                location=location,
                fetched_at=NOW - timedelta_h(age),
                total_48h_cm=30.0,
                onset_at=onset,
            )
        assert bool(evaluate_account(account, NOW).powder) is sends


@pytest.mark.django_db
class TestPowderEvents:
    """One push per snow event; re-sends on growth or an earlier start."""

    def test_an_event_sends_once(self, powder: tuple) -> None:
        """The same forecast again sends nothing."""
        account, _, location = powder
        snowfall(location)
        assert send(account).pushed.call_count == 1
        snowfall(location, (31.0, 32.0), onset_in=5.0, now=NOW)
        assert evaluate_account(account, NOW).powder == []
        assert PowderAlert.objects.count() == 1

    def test_a_collapse_and_a_return_match_the_open_event(self, powder: tuple) -> None:
        """A forecast that collapses then returns is the same event, not a new one."""
        account, _, location = powder
        snowfall(location)
        send(account)
        later = NOW + datetime.timedelta(hours=12)
        snowfall(location, (8.0, 3.0), onset_in=2.0, now=later)
        assert evaluate_account(account, later).powder == []
        snowfall(location, (30.0, 33.0), onset_in=-6.0, now=later + timedelta_h(6))
        assert evaluate_account(account, later + timedelta_h(6)).powder == []
        assert PowderAlert.objects.count() == 1

    def test_snow_more_than_a_day_later_is_a_new_event(self, powder: tuple) -> None:
        """An onset over 24 h from the logged one opens a new event."""
        account, _, location = powder
        old = PowderAlertFactory.create(
            account=account,
            location=location,
            onset_at=NOW - timedelta_h(21),
            total_cm=30.0,
        )
        snowfall(location, onset_in=4.0)
        run = send(account)
        assert run.message is not None
        assert PowderAlert.objects.count() == 2
        old.refresh_from_db()
        assert old.total_cm == 30.0

    @pytest.mark.parametrize(
        ("total", "onset_in", "sends"),
        [
            (45.0, 12.0, True),
            (44.0, 12.0, False),
            (30.0, 6.0, True),
            (30.0, 7.0, False),
            (25.0, 12.0, False),
        ],
    )
    def test_resends(
        self, powder: tuple, total: float, onset_in: float, sends: bool
    ) -> None:
        """Up by half, or due six hours earlier; a shrinking forecast sends nothing."""
        account, _, location = powder
        event = PowderAlertFactory.create(
            account=account, location=location, onset_at=NOW + timedelta_h(12)
        )
        snowfall(location, (total, total), onset_in=onset_in)
        run = send(account)
        assert (run.message is not None) is sends
        event.refresh_from_db()
        assert PowderAlert.objects.count() == 1
        if sends:
            assert event.total_cm == total
            assert event.onset_at == NOW + timedelta_h(onset_in)

    def test_a_failed_event_is_sent_again(self, powder: tuple) -> None:
        """A failed delivery is not told: the next run tries it again."""
        account, _, location = powder
        PowderAlertFactory.create(
            account=account,
            location=location,
            onset_at=NOW + timedelta_h(4),
            outcome=PowderAlert.Outcome.FAILED,
        )
        snowfall(location)
        assert send(account).message is not None
        assert PowderAlert.objects.get().outcome == PowderAlert.Outcome.SENT


@pytest.mark.django_db
class TestPowderStorms:
    """A long storm is one event; a later storm is another (review of SNOW-1575)."""

    def _fetch(
        self, account: Account, location: Any, at: datetime.datetime, onset: Any
    ) -> int:
        """Write one outlook fetched at ``at``, run at ``at``; return the pushes."""
        with freeze_time(at, tick=True):
            SnowOutlookFactory.create(
                location=location,
                fetched_at=at,
                total_48h_cm=40.0 if onset is not None else 0.0,
                onset_at=onset,
            )
            return int(send(account, at).pushed.call_count)

    def test_three_days_of_snow_push_once(self, powder: tuple) -> None:
        """Fetches six hours apart through a three-day storm: one push."""
        account, _, location = powder
        start = NOW + timedelta_h(4)
        pushes = 0
        for step in range(-1, 13):  # NOW - 6 h to NOW + 72 h
            at = NOW + timedelta_h(6 * step)
            pushes += self._fetch(account, location, at, max(start, at))
        assert pushes == 1
        assert PowderAlert.objects.count() == 1
        assert PowderAlert.objects.get().onset_at == start

    def test_a_new_storm_after_the_event_closes_pushes_again(
        self, powder: tuple
    ) -> None:
        """The storm ends, its event closes, a storm days later is news."""
        account, _, location = powder
        start = NOW + timedelta_h(4)
        pushes = 0
        for step in range(-1, 5):  # a day of snow
            at = NOW + timedelta_h(6 * step)
            pushes += self._fetch(account, location, at, max(start, at))
        for step in range(5, 12):  # dry
            pushes += self._fetch(account, location, NOW + timedelta_h(6 * step), None)
        later = NOW + timedelta_h(72)
        second = later + timedelta_h(6)
        for at in (later, later + timedelta_h(1)):
            pushes += self._fetch(account, location, at, second)
        assert pushes == 2
        assert PowderAlert.objects.count() == 2

    def test_snow_that_comes_early_resends(self, powder: tuple) -> None:
        """Told for 16:00, already falling when next fetched: earlier, so resent."""
        account, _, location = powder
        due = NOW + timedelta_h(22)  # 16:00 tomorrow
        early = NOW + timedelta_h(13.5)  # 07:30 tomorrow
        pushes = [
            self._fetch(account, location, NOW + timedelta_h(h), onset)
            for h, onset in ((-6, due), (0, due), (13, early), (14, early))
        ]
        assert pushes == [0, 1, 1, 0]
        assert PowderAlert.objects.get().onset_at == early

    def test_snow_already_falling_opens_no_event(self, powder: tuple) -> None:
        """Alerts on mid-storm: snow that is falling is no longer about to fall."""
        account, _, location = powder
        for hours in (6, 0):
            at = NOW - timedelta_h(hours)
            SnowOutlookFactory.create(
                location=location, fetched_at=at, total_48h_cm=40.0, onset_at=at
            )
        assert evaluate_account(account, NOW).powder == []


@pytest.mark.django_db
class TestPowderQueries:
    """evaluate_powder reads in a fixed number of queries."""

    def _places(self, account: Account, n: int) -> list[Any]:
        """Return ``n`` qualifying places, each in a region with a bulletin."""
        places = []
        for i in range(n):
            region = MicroRegionFactory.create(name=f"Q{i}")
            location = centred(region)
            publish(region, TODAY, render("moderate"))
            publish(region, TOMORROW, render("considerable"))
            snowfall(location)
            places.append(alerts.PowderPlace(location.pk, [region.name], region, "/x/"))
        return places

    def _count(self, n: int) -> int:
        """Return the queries evaluate_powder makes for ``n`` places."""
        account = AccountFactory.create()
        places = self._places(account, n)
        with CaptureQueriesContext(connection) as queries:
            rows = alerts.evaluate_powder(
                account, NOW, places, NOW - datetime.timedelta(minutes=30)
            )
        assert len(rows) == n
        assert {r.snow.snow_day_level for r in rows} == {3}
        return len(queries)

    def test_one_place_and_five_cost_the_same(self) -> None:
        """No query per place."""
        assert self._count(1) == self._count(5)


def timedelta_h(hours: float) -> datetime.timedelta:
    """Return ``hours`` as a timedelta."""
    return datetime.timedelta(hours=hours)


@pytest.mark.django_db
class TestPowderCap:
    """No more than one powder message a day, and none overnight or with alerts off."""

    def test_one_powder_message_a_day(self, powder: tuple) -> None:
        """A second place qualifying the same day waits for tomorrow."""
        account, _, location = powder
        snowfall(location)
        send(account)
        assert PowderSendDay.objects.get(account=account, day=TODAY).delivered
        other = MicroRegionFactory.create(name="Arolla")
        FavouriteFactory.create(user=account.user, region=other, region_pin=True)
        snowfall(centred(other))
        assert evaluate_account(account, NOW).powder == []
        tomorrow = NOW + timedelta_h(13)
        snowfall(other.centroid_location, now=tomorrow)
        assert [r.place.label for r in evaluate_account(account, tomorrow).powder] == [
            "Arolla"
        ]

    def test_a_failed_day_may_be_claimed_again(self, powder: tuple) -> None:
        """Nothing reached the person: a later run that day may send."""
        account, _, location = powder
        account.alert_email = Account.AlertEmail.NEVER
        account.save(update_fields=["alert_email"])
        snowfall(location)
        with patch.object(alerts, "dispatch_push", return_value=GONE):
            deliver(evaluate_account(account, NOW))
        day = PowderSendDay.objects.get()
        assert not day.delivered
        assert PowderAlert.objects.get().outcome == PowderAlert.Outcome.FAILED
        later = NOW + timedelta_h(1)
        with freeze_time(later, tick=True):
            assert send(account, later).message is not None
        day.refresh_from_db()
        assert day.delivered

    def test_the_night_hold(self, powder: tuple) -> None:
        """Between 22:00 and 06:30 the run sends nothing, snow or not."""
        account, _, location = powder
        night = datetime.datetime(2026, 1, 16, 23, 0, tzinfo=ALERT_TZ)
        snowfall(location, now=night)
        with freeze_time(night):
            call_command("send_bulletin_alerts", "--commit", stdout=StringIO())
        assert not PowderAlert.objects.exists()
        assert CommandRun.objects.latest("id").counts["held"] == 1

    def test_alerts_off(self, powder: tuple) -> None:
        """An account with alerts off is never evaluated, so never sent snow."""
        account, _, location = powder
        account.notify_when = Account.NotifyWhen.OFF
        account.save(update_fields=["notify_when"])
        snowfall(location)
        call_command("send_bulletin_alerts", "--commit", stdout=StringIO())
        assert not PowderAlert.objects.exists()
        assert account.pk not in accounts_to_evaluate(NOW - timedelta_h(3), NOW)


@pytest.mark.django_db
class TestPowderPlaces:
    """Which places are read, and at which forecast point."""

    def test_resort_region_pin_and_dropped_pins(self, powder: tuple) -> None:
        """Every kind of place; a pin with its switch off is left out."""
        account, region, location = powder
        resort_region = MicroRegionFactory.create(name="Zermatt region")
        FavouriteFactory.create(
            user=account.user,
            resort=ResortFactory.create(name="Zermatt", region=resort_region),
        )
        resort_point = centred(resort_region)
        # A public point with today's forecast for the dropped pins to borrow.
        pin_region = MicroRegionFactory.create(name="Arolla")
        pin_point = centred(pin_region)
        pin_point.latitude, pin_point.longitude = 45.9, 7.5
        pin_point.save()
        WeatherFactory.create(location=pin_point, observed_on=TODAY)
        FavouriteFactory.create(
            user=account.user, name="Lac Bleu", region=pin_region, latitude=45.9
        )
        FavouriteFactory.create(user=account.user, name="Outside", latitude=45.91)
        FavouriteFactory.create(
            user=account.user, name="Switched off", latitude=45.9, alerts=False
        )
        places = {p.location_id: p for p in alerts.powder_places(account.user, TODAY)}
        assert places[location.pk].label == "Verbier"
        assert places[resort_point.pk].label == "Zermatt"
        assert places[pin_point.pk].label == "Lac Bleu, Outside"
        assert places[pin_point.pk].region == pin_region
        assert places[location.pk].url == f"/weather/{location.short_id}/"
        assert len(places) == 3

    def test_a_dropped_pin_outside_every_region_names_no_danger(
        self, powder: tuple
    ) -> None:
        """A pin with no region: the push has the snow and no danger phrase."""
        account, region, _ = powder
        account.user.favourites.all().delete()
        point = centred(MicroRegionFactory.create(name="Far away"))
        WeatherFactory.create(location=point, observed_on=TODAY)
        FavouriteFactory.create(user=account.user, name="Lac de Vaux")
        snowfall(point)
        run = send(account)
        assert run.message.title == "New snow at Lac de Vaux"
        assert run.message.body == "30 cm by Saturday."
        assert "level" not in run.pushed.call_args.args[1]

    def test_a_trip_day_on_its_own(self, db: Any) -> None:
        """A saved trip's regions qualify with nothing pinned."""
        account = AccountFactory.create(
            notify_when=Account.NotifyWhen.CHANGES,
            alerts_enabled_at=NOW - datetime.timedelta(days=7),
        )
        region = MicroRegionFactory.create(name="Arolla")
        trip = TripFactory.create(
            created_by=account.user,
            date=TOMORROW,
            name="Pigne d'Arolla",
            crossed_regions=[region.region_id],
        )
        PushSubscriptionFactory.create(account=account)
        snowfall(centred(region))
        with freeze_time(NOW, tick=True):
            run = send(account)
        assert run.message.title == "New snow at Pigne d'Arolla"
        assert run.message.url == f"/trips/{trip.uuid}/"
        assert run.pushed.call_args.kwargs["delivery"].urgency == "high"


ROLE = ResortLocation.ROLE


def saved_resort(account: Account, region: Any, name: str = "Verbier") -> Any:
    """Save a resort in ``region`` for ``account``, alerts on, and return it."""
    resort = ResortFactory.create(name=name, region=region)
    FavouriteFactory.create(user=account.user, resort=resort)
    return resort


def link(resort: Any, role: str, **kwargs: Any) -> Any:
    """Link ``resort`` to a new point in ``role`` and return the point."""
    point = kwargs.pop("location", None) or LocationFactory.create(**kwargs)
    ResortLocationFactory.create(resort=resort, location=point, role=role)
    return point


@pytest.mark.django_db
class TestPowderResortPoints:
    """A saved resort is read at its own Mid, Top or Base point (SNOW-1638)."""

    @pytest.fixture()
    def follower(self, powder: tuple) -> tuple[Account, Any, Any]:
        """The powder follower, with the region pin swapped for nothing."""
        account, region, centroid = powder
        account.user.favourites.all().delete()
        return account, region, centroid

    def places(self, account: Account) -> dict[int, Any]:
        """Return the account's powder places by forecast point."""
        return {p.location_id: p for p in alerts.powder_places(account.user, TODAY)}

    @pytest.mark.parametrize(
        ("roles", "read"),
        [
            ((ROLE.MID, ROLE.TOP, ROLE.BASE), ROLE.MID),
            ((ROLE.TOP, ROLE.BASE), ROLE.TOP),
            ((ROLE.BASE,), ROLE.BASE),
        ],
    )
    def test_mid_then_top_then_base(
        self, follower: tuple, roles: tuple[str, ...], read: str
    ) -> None:
        """The skiable mountain first, then the village."""
        account, region, _ = follower
        resort = saved_resort(account, region)
        points = {role: link(resort, role) for role in roles}
        places = self.places(account)
        assert list(places) == [points[read].pk]
        assert places[points[read].pk].label == "Verbier"
        assert places[points[read].pk].region == region
        assert places[points[read].pk].url == f"/weather/{points[read].short_id}/"

    def test_within_a_role_the_primary_then_the_name(self, follower: tuple) -> None:
        """Two Mids: the primary link wins, then the first by name."""
        account, region, _ = follower
        resort = saved_resort(account, region)
        link(resort, ROLE.MID, name="Attelas")
        primary = LocationFactory.create(name="Ruinettes")
        ResortLocationFactory.create(
            resort=resort, location=primary, role=ROLE.MID, is_primary=True
        )
        assert list(self.places(account)) == [primary.pk]
        ResortLocation.objects.filter(location=primary).update(is_primary=False)
        first = ResortLocation.objects.get(resort=resort, location__name="Attelas")
        assert list(self.places(account)) == [first.location_id]

    def test_with_no_link_the_pin_is_read(self, follower: tuple) -> None:
        """The resort's own pin beats the region's centre (Hugo, 2026-12-08)."""
        account, region, _ = follower
        pin = LocationFactory.create()
        resort = ResortFactory.create(name="Verbier", region=region, location=pin)
        FavouriteFactory.create(user=account.user, resort=resort)
        assert list(self.places(account)) == [pin.pk]
        base = link(resort, ROLE.BASE)
        assert list(self.places(account)) == [base.pk]

    def test_no_point_of_its_own_reads_the_centroid(self, follower: tuple) -> None:
        """A resort with no link and no pin stays at the centroid."""
        account, region, centroid = follower
        saved_resort(account, region)
        assert list(self.places(account)) == [centroid.pk]

    def test_an_unfetched_point_is_skipped(self, follower: tuple) -> None:
        """A listed resort's points are not fetched, so it reads the centroid."""
        account, region, centroid = follower
        resort = ResortFactory.create(name="Verbier", region=region, curated=False)
        FavouriteFactory.create(user=account.user, resort=resort)
        link(resort, ROLE.MID)
        assert list(self.places(account)) == [centroid.pk]

    def test_a_requested_point_of_a_listed_resort_is_read(
        self, follower: tuple
    ) -> None:
        """Once its weather is requested, a listed resort reads its own point."""
        account, region, _ = follower
        resort = ResortFactory.create(name="Verbier", region=region, curated=False)
        FavouriteFactory.create(user=account.user, resort=resort)
        mid = link(resort, ROLE.MID, weather_requested_at=NOW)
        assert list(self.places(account)) == [mid.pk]

    def test_a_resort_and_a_region_pin_in_one_region(self, powder: tuple) -> None:
        """The resort moves to its Mid; the region pin stays at the centroid."""
        account, region, centroid = powder
        mid = link(saved_resort(account, region, name="Bruson"), ROLE.MID)
        places = self.places(account)
        assert places[mid.pk].label == "Bruson"
        assert places[centroid.pk].label == "Verbier"
        assert len(places) == 2

    def test_a_region_pin_named_like_the_resort_keeps_its_centroid(
        self, powder: tuple
    ) -> None:
        """Places are split by favourite, not by their merged names."""
        account, region, centroid = powder
        mid = link(saved_resort(account, region, name="Verbier"), ROLE.MID)
        places = self.places(account)
        assert places[mid.pk].label == "Verbier"
        assert places[centroid.pk].label == "Verbier"
        assert len(places) == 2

    def test_two_resorts_sharing_a_mid_are_one_place(self, follower: tuple) -> None:
        """One point, one alert naming both."""
        account, region, _ = follower
        mid = link(saved_resort(account, region, name="Verbier"), ROLE.MID)
        link(saved_resort(account, region, name="Nendaz"), ROLE.MID, location=mid)
        places = self.places(account)
        assert list(places) == [mid.pk]
        assert places[mid.pk].label == "Verbier, Nendaz"

    def test_snow_at_the_mid_alone_sends(self, follower: tuple) -> None:
        """The Mid's outlook decides, end to end."""
        account, region, _ = follower
        mid = link(saved_resort(account, region), ROLE.MID)
        snowfall(mid)
        run = send(account)
        assert run.message.title == "New snow at Verbier"
        assert run.message.url == f"/weather/{mid.short_id}/"

    def test_snow_at_the_centroid_alone_does_not(self, follower: tuple) -> None:
        """With a Mid of its own, the region centre no longer speaks for it."""
        account, region, centroid = follower
        link(saved_resort(account, region), ROLE.MID)
        snowfall(centroid)
        assert not PowderAlert.objects.filter(account=account).exists()
        send(account)
        assert not PowderAlert.objects.filter(account=account).exists()


@pytest.mark.django_db
class TestPowderMessage:
    """The words: alone, bundled, merged, and the danger."""

    @pytest.mark.parametrize(
        ("today_key", "tomorrow_key", "phrase", "level"),
        [
            ("moderate", "considerable", "Danger rising to 3.", 3),
            ("moderate", "moderate", "Danger stays at 2.", 2),
            ("considerable", "low", "Danger easing to 1.", 1),
            ("moderate", None, "Danger today: 2.", 2),
        ],
    )
    def test_the_danger_phrase(
        self,
        powder: tuple,
        today_key: str,
        tomorrow_key: str | None,
        phrase: str,
        level: int,
    ) -> None:
        """The snow day's level against today's, or today's alone."""
        account, region, location = powder
        told(account, region, TODAY, today_key)
        if tomorrow_key is not None:
            told(account, region, TOMORROW, tomorrow_key)
        snowfall(location, (35.0, 35.0))
        run = evaluate_account(account, NOW)
        (row,) = run.powder
        assert row.snow.snow_day == TOMORROW
        assert snow_line(row.snow) == f"35 cm by Saturday. {phrase}"
        assert row.snow.level == level

    def test_alone(self, powder: tuple) -> None:
        """One place: its name, the snow and the danger, opening its forecast."""
        account, region, location = powder
        told(account, region, TODAY, "moderate")
        snowfall(location, (35.0, 35.0))
        run = send(account)
        push = run.pushed.call_args.args[1]
        assert push["title"] == "New snow at Verbier"
        assert push["body"] == "35 cm by Saturday. Danger today: 2."
        assert push["level"] == 2
        assert push["url"] == f"/weather/{location.short_id}/"
        assert run.pushed.call_args.kwargs["delivery"].topic == "snow-20260117"

    def test_several_places_bundle(self, powder: tuple) -> None:
        """Several places are one push."""
        account, _, location = powder
        for name, cm in (("Arolla", 41.0), ("Zinal", 22.0)):
            other = MicroRegionFactory.create(name=name)
            FavouriteFactory.create(user=account.user, region=other, region_pin=True)
            snowfall(centred(other), (cm, cm))
        snowfall(location, (30.0, 30.0))
        run = send(account)
        assert run.pushed.call_count == 1
        push = run.pushed.call_args.args[1]
        assert push["title"] == "New snow at Arolla, Verbier +1 more"
        assert push["body"] == "Up to 41 cm by Saturday."
        assert push["url"] == "/today/"
        assert PowderAlert.objects.sent().count() == 3

    def test_merged_into_a_bulletin_alert(self, powder: tuple) -> None:
        """A bulletin alert in the same run carries the snow: one push."""
        account, region, location = powder
        publish(region, TOMORROW, render("considerable"))
        snowfall(location, (35.0, 35.0))
        run = send(account)
        assert run.pushed.call_count == 1
        push = run.pushed.call_args.args[1]
        assert push["title"] == "Switzerland · Saturday's bulletin"
        assert push["body"].startswith(
            "35 cm at Verbier by Saturday · Verbier. Released "
        )
        assert push["body_template"].endswith("Released {time}.")
        assert PowderAlert.objects.get().outcome == PowderAlert.Outcome.SENT
        assert BulletinAlert.objects.get(target_date=TOMORROW).outcome == (
            BulletinAlert.Outcome.SENT
        )

    def test_email_carries_the_snow(self, powder: tuple) -> None:
        """With no device, the email carries the snow line."""
        account, region, location = powder
        account.push_subscriptions.all().delete()
        told(account, region, TODAY, "moderate")
        snowfall(location, (35.0, 35.0))
        deliver(evaluate_account(account, NOW))
        (email,) = mail.outbox
        assert email.subject == "New snow at Verbier"
        assert "Verbier: 35 cm by Saturday. Danger today: 2." in email.body
        assert PowderAlert.objects.get().sent_email

    def test_a_long_label_is_cut_to_the_title_column(self, powder: tuple) -> None:
        """Pins merging at one forecast point: the stored title fits its column."""
        account, _, _ = powder
        account.user.favourites.all().delete()
        point = centred(MicroRegionFactory.create(name="Far away"))
        WeatherFactory.create(location=point, observed_on=TODAY)
        for letter in "ABCD":
            FavouriteFactory.create(user=account.user, name=letter * 100)
        snowfall(point)
        send(account)
        title = PowderAlert.objects.get(location=point).title
        max_length = PowderAlert._meta.get_field("title").max_length
        assert max_length is not None
        assert len("New snow at " + ", ".join(c * 100 for c in "ABCD")) > max_length
        assert len(title) == max_length
        assert title.startswith("New snow at AAAA")


@pytest.mark.django_db
class TestPowderClaims:
    """Overlapping runs send one powder message."""

    def test_a_claim_race_on_one_location(self, powder: tuple) -> None:
        """Two runs evaluated before either delivers queue one worker."""
        account, _, location = powder
        snowfall(location)
        first = evaluate_account(account, NOW)
        second = evaluate_account(account, NOW)
        worker = MagicMock()
        with patch.object(alerts, "_worker_deliver_alert", worker):
            deliver(first)
            deliver(second)
        worker.enqueue.assert_called_once()
        assert second.message is None
        assert PowderAlert.objects.count() == 1
        with patch.object(alerts, "dispatch_push", return_value=OK) as push:
            alerts._worker_deliver_alert.call(
                *worker.enqueue.call_args.args, **worker.enqueue.call_args.kwargs
            )
        push.assert_called_once()
        assert PowderAlert.objects.get().outcome == PowderAlert.Outcome.SENT
        assert PowderSendDay.objects.get().delivered

    def test_a_cross_location_race(self, powder: tuple) -> None:
        """Two runs claiming different places: one message, every place in it."""
        account, _, location = powder
        other = MicroRegionFactory.create(name="Arolla")
        FavouriteFactory.create(user=account.user, region=other, region_pin=True)
        snowfall(location)
        snowfall(centred(other), (25.0, 25.0))
        first = evaluate_account(account, NOW)
        second = evaluate_account(account, NOW)
        # The second run found only Arolla (its outlook landed in between).
        second.powder = [r for r in second.powder if r.place.label == "Arolla"]
        reworded: AlertMessage | None = alerts._bundle_message([], TODAY, second.powder)
        second.messages = [CountryMessage("", reworded)] if reworded else []
        worker = MagicMock()
        with patch.object(alerts, "_worker_deliver_alert", worker):
            deliver(first)
            deliver(second)
        worker.enqueue.assert_called_once()
        assert second.message is None
        assert first.message is not None
        assert first.message.title == "New snow at Verbier, Arolla"
        powder_ids = worker.enqueue.call_args.kwargs["powder_ids"]
        assert len(powder_ids) == 2
        # Both rows are the first run's claim; the second created none.
        assert PowderAlert.objects.count() == 2
        assert set(PowderAlert.objects.values_list("pk", flat=True)) == set(powder_ids)
        claim = PowderSendDay.objects.get()
        assert set(PowderAlert.objects.values_list("send_day", flat=True)) == {claim.pk}

    def test_a_lost_day_rewords_the_bulletin_alert_without_snow(
        self, powder: tuple
    ) -> None:
        """The day claimed by another run: the bulletin goes, the snow does not."""
        account, region, location = powder
        publish(region, TOMORROW, render("considerable"))
        snowfall(location)
        run = evaluate_account(account, NOW)
        PowderSendDayFactory.create(account=account, day=TODAY, delivered=False)
        worker = MagicMock()
        with patch.object(alerts, "_worker_deliver_alert", worker):
            deliver(run)
        assert run.message is not None and run.message.snow == ()
        assert run.message.body.startswith("Verbier. Released ")
        assert worker.enqueue.call_args.kwargs["powder_ids"] == []

    def test_a_partly_reclaimed_bundle_sends_nothing(self, powder: tuple) -> None:
        """A powder row claimed again since: nothing sent, the rest FAILED."""
        account, _, location = powder
        snowfall(location)
        worker = MagicMock()
        with patch.object(alerts, "_worker_deliver_alert", worker):
            deliver(evaluate_account(account, NOW))
        PowderAlert.objects.update(updated_at=NOW + timedelta_h(1))
        with patch.object(alerts, "dispatch_push", return_value=OK) as push:
            alerts._worker_deliver_alert.call(
                *worker.enqueue.call_args.args, **worker.enqueue.call_args.kwargs
            )
        push.assert_not_called()
        assert PowderAlert.objects.get().outcome == PowderAlert.Outcome.PENDING

    def test_a_send_day_create_collision_loses_the_day(self, powder: tuple) -> None:
        """Another run inserting the day first: this run claims no powder row."""
        account, _, location = powder
        snowfall(location)
        run = evaluate_account(account, NOW)
        worker = MagicMock()
        with (
            patch.object(
                PowderSendDay.objects, "create", side_effect=IntegrityError("taken")
            ),
            patch.object(alerts, "_worker_deliver_alert", worker),
        ):
            deliver(run)
        worker.enqueue.assert_not_called()
        assert run.message is None
        assert not PowderAlert.objects.exists()

    def test_an_event_held_fresh_by_another_run_is_lost(self, powder: tuple) -> None:
        """An event row another run holds PENDING is not claimed again."""
        account, _, location = powder
        event = PowderAlertFactory.create(
            account=account,
            location=location,
            onset_at=NOW + timedelta_h(12),
            outcome=PowderAlert.Outcome.FAILED,
        )
        snowfall(location, onset_in=12.0)
        run = evaluate_account(account, NOW)
        PowderAlert.objects.filter(pk=event.pk).update(
            outcome=PowderAlert.Outcome.PENDING, updated_at=NOW
        )
        worker = MagicMock()
        with patch.object(alerts, "_worker_deliver_alert", worker):
            deliver(run)
        worker.enqueue.assert_not_called()
        # Nothing went under the day's claim, so it does not hold the day.
        assert not PowderSendDay.objects.exists()

    def test_a_reclaimed_day_that_loses_every_place_keeps_its_history(
        self, powder: tuple
    ) -> None:
        """An existing day row is handed back with its old time, not deleted."""
        account, _, location = powder
        earlier = NOW - timedelta_h(2)
        day = PowderSendDayFactory.create(account=account, day=TODAY, delivered=False)
        PowderSendDay.objects.filter(pk=day.pk).update(updated_at=earlier)
        event = PowderAlertFactory.create(
            account=account,
            location=location,
            onset_at=NOW + timedelta_h(12),
            outcome=PowderAlert.Outcome.FAILED,
            send_day=day,
        )
        snowfall(location, onset_in=12.0)
        run = evaluate_account(account, NOW)
        PowderAlert.objects.filter(pk=event.pk).update(
            outcome=PowderAlert.Outcome.PENDING, updated_at=NOW
        )
        worker = MagicMock()
        with patch.object(alerts, "_worker_deliver_alert", worker):
            deliver(run)
        worker.enqueue.assert_not_called()
        day.refresh_from_db()
        assert day.updated_at == earlier
        event.refresh_from_db()
        assert event.send_day_id == day.pk

    def test_a_settled_day_is_claimed_again_at_once(self, powder: tuple) -> None:
        """A FAILED delivery holds nothing: a run minutes later may send."""
        account, _, location = powder
        account.alert_email = Account.AlertEmail.NEVER
        account.save(update_fields=["alert_email"])
        snowfall(location)
        with patch.object(alerts, "dispatch_push", return_value=GONE):
            deliver(evaluate_account(account, NOW))
        assert PowderAlert.objects.get().outcome == PowderAlert.Outcome.FAILED
        later = NOW + datetime.timedelta(minutes=10)
        with freeze_time(later, tick=True):
            assert send(account, later).message is not None
        assert PowderSendDay.objects.get().delivered


@pytest.mark.django_db
class TestClaimSendDay:
    """_claim_send_day: when an existing day row is lost, and what it returns."""

    STALE_BEFORE = NOW - alerts.STALE_PENDING

    def _day(self, account: Account, outcome: str) -> PowderSendDay:
        """Return a fresh, undelivered day row holding one powder row at ``outcome``."""
        day = PowderSendDayFactory.create(account=account, day=TODAY, delivered=False)
        PowderSendDay.objects.filter(pk=day.pk).update(updated_at=NOW)
        PowderAlertFactory.create(account=account, outcome=outcome, send_day=day)
        day.refresh_from_db()
        return day

    def test_a_fresh_day_whose_rows_settled_is_reclaimed(self, powder: tuple) -> None:
        """No row PENDING: claimed again inside STALE_PENDING, its old time returned."""
        account, _, _ = powder
        day = self._day(account, PowderAlert.Outcome.FAILED)

        claim = alerts._claim_send_day(account, TODAY, self.STALE_BEFORE, None)

        assert claim is not None
        claimed, previous = claim
        assert claimed.pk == day.pk
        assert previous == NOW

    def test_a_fresh_day_with_a_pending_row_is_lost(self, powder: tuple) -> None:
        """Another run's delivery is still in flight."""
        account, _, _ = powder
        self._day(account, PowderAlert.Outcome.PENDING)

        assert alerts._claim_send_day(account, TODAY, self.STALE_BEFORE, None) is None

    def test_a_new_day_returns_no_previous_time(self, powder: tuple) -> None:
        """A row this run created has nothing to hand back."""
        account, _, _ = powder

        claim = alerts._claim_send_day(account, TODAY, self.STALE_BEFORE, None)

        assert claim is not None
        assert claim[1] is None
        assert PowderSendDay.objects.filter(account=account, day=TODAY).exists()

    def test_no_channel_writes_nothing(self, powder: tuple) -> None:
        """No device and email off: the snow stays untold."""
        account, _, location = powder
        account.push_subscriptions.all().delete()
        account.alert_email = Account.AlertEmail.NEVER
        account.save(update_fields=["alert_email"])
        snowfall(location)
        deliver(evaluate_account(account, NOW))
        assert not PowderAlert.objects.exists()
        assert not PowderSendDay.objects.exists()


class PowderWorld:
    """Accounts reading one forecast point P by every kind of place."""

    def __init__(self) -> None:
        """Build the rows, all written at BEFORE."""
        self.region = MicroRegionFactory.create(name="Verbier")
        self.point = centred(self.region)
        WeatherFactory.create(location=self.point, observed_on=TODAY)
        self.pinned = _alerting()
        FavouriteFactory.create(
            user=self.pinned.user, region=self.region, region_pin=True
        )
        self.resort_saver = _alerting()
        FavouriteFactory.create(
            user=self.resort_saver.user,
            resort=ResortFactory.create(region=self.region),
        )
        self.dropper = _alerting()
        FavouriteFactory.create(
            user=self.dropper.user,
            latitude=self.point.latitude,
            longitude=self.point.longitude,
        )
        self.traveller = _alerting()
        TripFactory.create(
            created_by=self.traveller.user,
            date=TOMORROW,
            crossed_regions=[self.region.region_id],
        )
        self.elsewhere = _alerting()
        other = MicroRegionFactory.create(name="Arolla")
        FavouriteFactory.create(user=self.elsewhere.user, region=other, region_pin=True)
        self.other_point = centred(other)
        # A dropped pin with its switch off is never read.
        self.switched_off = _alerting()
        FavouriteFactory.create(
            user=self.switched_off.user,
            latitude=self.point.latitude,
            longitude=self.point.longitude,
            alerts=False,
        )

    @property
    def readers(self) -> set[int]:
        """Return every account reading P."""
        return {
            a.pk for a in (self.pinned, self.resort_saver, self.dropper, self.traveller)
        }


@pytest.fixture()
def powder_world(db: Any) -> PowderWorld:
    """Return the powder gate's scenario, written at BEFORE."""
    with freeze_time(BEFORE):
        return PowderWorld()


class TestPowderGate:
    """A new outlook reopens the gate for whoever reads its point."""

    def test_nothing_new(self, powder_world: PowderWorld) -> None:
        """Outlooks fetched before the window select nobody."""
        snowfall(powder_world.point, now=BEFORE + timedelta_h(1))
        assert gate() == set()

    def test_an_outlook_under_the_bar_selects_nobody(
        self, powder_world: PowderWorld
    ) -> None:
        """Every fetch writes an outlook; only one over 20 cm opens the gate."""
        snowfall(powder_world.point, (19.0, 19.9), now=AFTER + timedelta_h(1))
        assert gate() == set()

    def test_a_new_outlook_selects_every_place_type(
        self, powder_world: PowderWorld
    ) -> None:
        """A resort, a region pin, a dropped pin and a trip day."""
        snowfall(powder_world.point, now=AFTER + timedelta_h(1))
        assert gate() == powder_world.readers

    def test_a_new_outlook_at_a_resort_mid_selects_its_follower(
        self, powder_world: PowderWorld
    ) -> None:
        """A saved resort is read at its own Mid (SNOW-1638)."""
        saver = _alerting()
        resort = ResortFactory.create(region=powder_world.region)
        FavouriteFactory.create(user=saver.user, resort=resort)
        mid = link(resort, ROLE.MID)
        snowfall(mid, now=AFTER + timedelta_h(1))
        assert gate() == {saver.pk}

    def test_a_new_outlook_at_a_resort_pin_selects_its_follower(
        self, powder_world: PowderWorld
    ) -> None:
        """A saved resort with no link is read at its pin (SNOW-1638)."""
        saver = _alerting()
        pin = LocationFactory.create()
        resort = ResortFactory.create(region=powder_world.region, location=pin)
        FavouriteFactory.create(user=saver.user, resort=resort)
        snowfall(pin, now=AFTER + timedelta_h(1))
        assert gate() == {saver.pk}

    def test_an_undelivered_powder_alert_selects(
        self, powder_world: PowderWorld
    ) -> None:
        """A FAILED powder row for an open event is retried."""
        PowderAlertFactory.create(
            account=powder_world.elsewhere,
            location=powder_world.other_point,
            onset_at=NOW,
            outcome=PowderAlert.Outcome.FAILED,
        )
        assert gate() == {powder_world.elsewhere.pk}


@pytest.mark.django_db
def test_recent_alerts_include_a_sent_powder_alert() -> None:
    """The recent-alerts list carries each powder place sent, newest first."""
    account = AccountFactory.create()
    now = datetime.datetime(2026, 10, 30, 18, tzinfo=datetime.UTC)
    bulletin = BulletinAlertFactory.create(account=account, title="Bulletin")
    BulletinAlert.objects.filter(pk=bulletin.pk).update(updated_at=now - timedelta_h(2))
    sent = PowderAlertFactory.create(
        account=account, title="New snow at Verbier", url="/weather/x/"
    )
    PowderAlert.objects.filter(pk=sent.pk).update(updated_at=now - timedelta_h(1))
    PowderAlertFactory.create(account=account, outcome=PowderAlert.Outcome.FAILED)
    listed = recent_alerts(account, now)
    assert [(a.title, a.url) for a in listed] == [
        ("New snow at Verbier", "/weather/x/"),
        ("Bulletin", bulletin.url),
    ]
    assert listed[0].body == "30 cm by Saturday."


def publish_at(
    region: Any, day: datetime.date, rm: dict, issued_at: datetime.datetime
) -> Any:
    """Make ``rm`` the bulletin for (region, day), released at ``issued_at``."""
    bulletin = BulletinFactory.create(
        render_model=rm, issued_at=issued_at, valid_to=NOW + datetime.timedelta(days=1)
    )
    RegionDayRatingFactory.create(region=region, date=day, source_bulletin=bulletin)
    return bulletin


@pytest.mark.django_db
class TestOneMessagePerCountry:
    """A run sends one message per country, in release order (SNOW-1622)."""

    @pytest.fixture()
    def account(self, db: Any) -> Account:
        """Return an account with alerts on and one active device."""
        account = AccountFactory.create(
            notify_when=Account.NotifyWhen.NEW_BULLETIN,
            alerts_enabled_at=NOW - datetime.timedelta(days=7),
        )
        PushSubscriptionFactory.create(account=account)
        return account

    def _follow(self, account: Account, *regions: Any) -> None:
        """Follow each region with alerts on."""
        for region in regions:
            FavouriteFactory.create(user=account.user, region=region, region_pin=True)

    def _queue(self, account: Account) -> tuple[Any, MagicMock]:
        """Evaluate and deliver, returning the run and the mocked worker."""
        worker = MagicMock()
        with patch.object(alerts, "_worker_deliver_alert", worker):
            run = deliver(evaluate_account(account, NOW))
        return run, worker

    def test_switzerland_and_france_are_two_messages(self, account: Account) -> None:
        """Two countries: two messages, two tasks, the earlier release first."""
        verbier = MicroRegionFactory.create(region_id="CH-4115", name="Verbier")
        chamonix = non_swiss_micro_region(
            country="FR",
            major_prefix="FR-74",
            name_en="Haute-Savoie",
            name="Mont-Blanc",
        )
        self._follow(account, verbier, chamonix)
        publish_at(verbier, TOMORROW, render(), NOW - datetime.timedelta(hours=1))
        publish_at(chamonix, TOMORROW, render(), NOW - datetime.timedelta(hours=2))
        run, worker = self._queue(account)
        assert [m.country for m in run.messages] == ["FR", "CH"]
        assert [m.message.title for m in run.messages] == [
            "France · Saturday's bulletin",
            "Switzerland · Saturday's bulletin",
        ]
        assert worker.enqueue.call_count == 2
        pushes = [c.args[3] for c in worker.enqueue.call_args_list]
        assert [p["title"] for p in pushes] == [
            "France · Saturday's bulletin",
            "Switzerland · Saturday's bulletin",
        ]
        assert pushes[0]["body"].startswith("Mont-Blanc. Released ")
        assert pushes[1]["body"].startswith("Verbier. Released ")
        topics = [c.kwargs["topic"] for c in worker.enqueue.call_args_list]
        # Each country's first bulletin of the season, so its season topic.
        assert topics == ["season-fr", "season-ch"]
        # The tag is the topic, so the phone shows both side by side.
        assert [p["tag"] for p in pushes] == topics
        # The email's heading is the push title.
        assert [c.args[4] for c in worker.enqueue.call_args_list] == [
            p["title"] for p in pushes
        ]
        subjects = [c.kwargs["email_subject"] for c in worker.enqueue.call_args_list]
        assert subjects == [
            "France · Saturday's bulletin: Mont-Blanc",
            "Switzerland · Saturday's bulletin: Verbier",
        ]
        # Each task carries only its own country's rows.
        for call, name in zip(
            worker.enqueue.call_args_list, ("Mont-Blanc", "Verbier"), strict=True
        ):
            (row,) = BulletinAlert.objects.filter(pk__in=call.args[1])
            assert row.region.name == name
            assert [r["label"] for r in call.kwargs["email_rows"]] == [name]

    def test_austria_and_italy_split_even_released_together(
        self, account: Account
    ) -> None:
        """One ALBINA release is still two messages, ordered by country code."""
        tyrol = non_swiss_micro_region(
            country="AT", major_prefix="AT-07", name_en="Tyrol", name="Ötztal"
        )
        bolzano = non_swiss_micro_region(
            country="IT", major_prefix="IT-32-BZ", name_en="South Tyrol", name="Ortler"
        )
        self._follow(account, bolzano, tyrol)
        at = NOW - datetime.timedelta(hours=1)
        publish_at(tyrol, TOMORROW, render(), at)
        publish_at(bolzano, TOMORROW, render(), at)
        run, worker = self._queue(account)
        assert [m.message.title for m in run.messages] == [
            "Austria · Saturday's bulletin",
            "Italy · Saturday's bulletin",
        ]
        assert worker.enqueue.call_count == 2

    def test_a_trip_crossing_countries_is_named_in_each(self, account: Account) -> None:
        """A trip over the border is in each country's message, with its rows."""
        verbier = MicroRegionFactory.create(region_id="CH-4115", name="Verbier")
        chamonix = non_swiss_micro_region(
            country="FR",
            major_prefix="FR-74",
            name_en="Haute-Savoie",
            name="Mont-Blanc",
        )
        TripFactory.create(created_by=account.user, date=TOMORROW, name="Haute Route")
        publish_at(verbier, TOMORROW, render(), NOW - datetime.timedelta(hours=1))
        publish_at(chamonix, TOMORROW, render(), NOW - datetime.timedelta(hours=2))
        with patch.object(alerts, "track_regions", return_value=[chamonix, verbier]):
            run, worker = self._queue(account)
        assert [m.country for m in run.messages] == ["FR", "CH"]
        for cm in run.messages:
            (place,) = cm.message.places
            assert place.label == "Haute Route"
        rows = [c.kwargs["email_rows"] for c in worker.enqueue.call_args_list]
        # One region of the trip in each message, so one row named by the trip.
        assert [[r["label"] for r in group] for group in rows] == [
            ["Haute Route"],
            ["Haute Route"],
        ]
        assert [len(cm.message.places[0].releases) for cm in run.messages] == [1, 1]

    def test_a_reissue_sends_only_its_country(self, account: Account) -> None:
        """A told country stays quiet when the other one's bulletin lands."""
        verbier = MicroRegionFactory.create(region_id="CH-4115", name="Verbier")
        chamonix = non_swiss_micro_region(
            country="FR",
            major_prefix="FR-74",
            name_en="Haute-Savoie",
            name="Mont-Blanc",
        )
        self._follow(account, verbier, chamonix)
        publish_at(verbier, TOMORROW, render(), NOW - datetime.timedelta(hours=2))
        self._queue(account)
        publish_at(chamonix, TOMORROW, render(), NOW - datetime.timedelta(hours=1))
        run, worker = self._queue(account)
        assert [m.country for m in run.messages] == ["FR"]
        worker.enqueue.assert_called_once()
        assert worker.enqueue.call_args.kwargs["topic"] == "season-fr"

    def test_a_lost_claim_rewords_only_its_country(self, account: Account) -> None:
        """Another run holding the Swiss row leaves the French message whole."""
        verbier = MicroRegionFactory.create(region_id="CH-4115", name="Verbier")
        arolla = MicroRegionFactory.create(region_id="CH-4116", name="Arolla")
        chamonix = non_swiss_micro_region(
            country="FR",
            major_prefix="FR-74",
            name_en="Haute-Savoie",
            name="Mont-Blanc",
        )
        self._follow(account, verbier, arolla, chamonix)
        for region in (verbier, arolla):
            publish_at(region, TOMORROW, render(), NOW - datetime.timedelta(hours=1))
        publish_at(chamonix, TOMORROW, render(), NOW - datetime.timedelta(hours=2))
        run = evaluate_account(account, NOW)
        # Another run holds Arolla's row fresh PENDING.
        (arolla_row,) = [r for r in run.sending if r.log_region == arolla]
        BulletinAlertFactory.create(
            account=account,
            region=arolla,
            target_date=TOMORROW,
            fingerprint=arolla_row.fingerprint or arolla_row.state.fingerprint(),
            outcome=BulletinAlert.Outcome.PENDING,
        )
        worker = MagicMock()
        with patch.object(alerts, "_worker_deliver_alert", worker):
            deliver(run)
        bodies = [c.args[3]["body"] for c in worker.enqueue.call_args_list]
        assert bodies[0].startswith("Mont-Blanc. Released ")
        assert bodies[1].startswith("Verbier. Released ")
        assert "Arolla" not in bodies[1]

    def test_powder_rides_the_first_message_only(self, powder: tuple) -> None:
        """The day's snow is told once, in the earliest country's message."""
        account, verbier, location = powder
        chamonix = non_swiss_micro_region(
            country="FR",
            major_prefix="FR-74",
            name_en="Haute-Savoie",
            name="Mont-Blanc",
        )
        self._follow(account, chamonix)
        publish_at(verbier, TOMORROW, render(), NOW - datetime.timedelta(hours=1))
        publish_at(chamonix, TOMORROW, render(), NOW - datetime.timedelta(hours=2))
        snowfall(location, (35.0, 35.0))
        run, worker = self._queue(account)
        assert [m.country for m in run.messages] == ["FR", "CH"]
        first, second = worker.enqueue.call_args_list
        assert first.kwargs["powder_ids"] and first.kwargs["email_snow_rows"]
        assert first.args[3]["body"].startswith("35 cm at Verbier by Saturday")
        assert second.kwargs["powder_ids"] == []
        assert second.kwargs["email_snow_rows"] == []
        assert second.args[3]["body"].startswith("Verbier. Released ")

    def test_grouping_by_country_adds_no_query_per_region(
        self, account: Account
    ) -> None:
        """The country of each place and trip region comes with its region."""
        verbier = MicroRegionFactory.create(region_id="CH-4115", name="Verbier")
        arolla = MicroRegionFactory.create(region_id="CH-4116", name="Arolla")
        chamonix = non_swiss_micro_region(
            country="FR",
            major_prefix="FR-74",
            name_en="Haute-Savoie",
            name="Mont-Blanc",
        )
        self._follow(account, verbier, chamonix)
        TripFactory.create(
            created_by=account.user,
            date=TOMORROW,
            name="Haute Route",
            crossed_regions=[arolla.region_id, chamonix.region_id],
        )
        places = account_places(account.user)
        trips = trip_places(account.user, TOMORROW)
        with CaptureQueriesContext(connection) as queries:
            countries = {alerts.country_of(p.region) for p in places} | {
                alerts.country_of(r) for t in trips for r in t.covered
            }
        assert countries == {"CH", "FR"}
        assert len(queries) == 0


@pytest.mark.django_db
class TestRequestSavedResortWeather:
    """A saved listed resort gets weather at its own points (SNOW-1638)."""

    @pytest.fixture()
    def enqueued(self) -> Iterator[MagicMock]:
        """Replace the fetch task with a mock and return its enqueue."""
        with patch(
            "apps.weather.services.resort_weather_request.fetch_requested_weather_task"
        ) as task:
            yield task.enqueue

    def listed(self, **kwargs: Any) -> Any:
        """Return a listed resort with a pin, a Mid, a Top and a Base, saved."""
        resort = ResortFactory.create(
            curated=False, location=LocationFactory.create(), **kwargs
        )
        for role in (ROLE.MID, ROLE.TOP, ROLE.BASE):
            link(resort, role)
        FavouriteFactory.create(user=_alerting().user, resort=resort)
        return resort

    def requested(self, resort: Any) -> set[int]:
        """Return the pks of the resort's points with weather requested."""
        own = {resort.location_id} | set(
            resort.resort_locations.values_list("location_id", flat=True)
        )
        return set(
            Location.objects.filter(
                pk__in=own, weather_requested_at__isnull=False
            ).values_list("pk", flat=True)
        )

    def test_a_dry_run_counts_and_stamps_nothing(self, enqueued: MagicMock) -> None:
        """Without commit the points are counted, not stamped."""
        resort = self.listed()
        assert alerts.request_saved_resort_weather(commit=False) == 4
        assert self.requested(resort) == set()
        enqueued.assert_not_called()

    def test_commit_stamps_every_own_point_once(
        self, enqueued: MagicMock, django_capture_on_commit_callbacks: Any
    ) -> None:
        """The pin and each link are stamped and fetched, then left alone."""
        resort = self.listed()
        with django_capture_on_commit_callbacks(execute=True):
            assert alerts.request_saved_resort_weather(commit=True) == 4
        assert len(self.requested(resort)) == 4
        assert enqueued.call_count == 4
        assert alerts.request_saved_resort_weather(commit=True) == 0
        assert alerts.request_saved_resort_weather(commit=False) == 0

    @pytest.mark.parametrize("kind", ["curated", "retired", "alerts_off"])
    def test_these_are_left_alone(self, kind: str, enqueued: MagicMock) -> None:
        """A curated or retired resort, or one saved with alerts off."""
        if kind == "curated":
            resort = self.listed()
            Resort.objects.filter(pk=resort.pk).update(curated=True)
        elif kind == "retired":
            resort = self.listed(retired=True)
        else:
            resort = self.listed()
            resort.favourites.update(alerts=False)
        assert alerts.request_saved_resort_weather(commit=True) == 0
        assert self.requested(resort) == set()
