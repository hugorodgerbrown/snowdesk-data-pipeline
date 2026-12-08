"""
tests/bulletins/management/commands/test_send_bulletin_alerts.py — The send command.

Read-only without --commit, the night hold, the register tally, a
failed account making the run exit non-zero, the gate (SNOW-1491), and the
hourly re-enqueue of retirement emails still owed (SNOW-1494).
"""

from __future__ import annotations

import datetime
from io import StringIO
from typing import Any
from unittest.mock import patch

import pytest
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from freezegun import freeze_time

from apps.accounts.models import Account, PushSubscription
from apps.bulletins.models import BulletinAlert, RegionDayRating
from apps.bulletins.services.alerts import ALERT_TZ, evaluate_account
from apps.core.models import CommandRun
from apps.locations.models import Location
from tests.factories import (
    AccountFactory,
    BulletinFactory,
    FavouriteFactory,
    LocationFactory,
    MicroRegionFactory,
    PushSubscriptionFactory,
    RegionBulletinFactory,
    RegionDayRatingFactory,
    ResortFactory,
    ResortLocationFactory,
    SnowOutlookFactory,
    non_swiss_micro_region,
)

COMMAND = "apps.bulletins.management.commands.send_bulletin_alerts"
EVENING = datetime.datetime(2026, 1, 16, 18, 0, tzinfo=ALERT_TZ)
NIGHT = datetime.datetime(2026, 1, 16, 23, 0, tzinfo=ALERT_TZ)


def make_follower(name: str = "Verbier") -> Account:
    """Return an account following a region with tomorrow's bulletin out."""
    account = AccountFactory.create(
        notify_when=Account.NotifyWhen.NEW_BULLETIN,
        alerts_enabled_at=EVENING - datetime.timedelta(days=3),
    )
    region = MicroRegionFactory.create(name=name)
    FavouriteFactory.create(user=account.user, region=region, region_pin=True)
    bulletin = BulletinFactory.create(render_model={"danger": {"key": "moderate"}})
    RegionBulletinFactory.create(bulletin=bulletin, region=region)
    RegionDayRatingFactory.create(
        region=region, date=datetime.date(2026, 1, 17), source_bulletin=bulletin
    )
    return account


@pytest.fixture()
def follower(db: Any) -> Account:
    """Return an account following a region with tomorrow's bulletin out."""
    account = make_follower()
    # Not following anything, alerts off: never walked.
    AccountFactory.create()
    return account


def run(*args: str, now: datetime.datetime = EVENING) -> str:
    """Call the command at ``now`` and return stdout."""
    out = StringIO()
    with patch(f"{COMMAND}.timezone.now", return_value=now):
        call_command("send_bulletin_alerts", *args, stdout=out)
    return out.getvalue()


def test_dry_run_writes_nothing(follower: Account) -> None:
    """Without --commit the run reports and writes nothing."""
    out = run()
    assert "[READ-ONLY]" in out
    assert "Switzerland · " in out and "'s bulletin" in out
    # The body names the account's places: never written to the register.
    assert "Released" not in out
    # Nor is the account's email address.
    assert follower.user.email not in out
    assert not BulletinAlert.objects.exists()
    tally = CommandRun.objects.latest("id").counts
    assert tally["accounts"] == 1
    assert tally["messages"] == 1


def test_each_country_is_a_message(follower: Account) -> None:
    """SNOW-1622: a follower in two countries is two messages and two emails."""
    region = non_swiss_micro_region(
        country="FR", major_prefix="FR-74", name_en="Haute-Savoie", name="Mont-Blanc"
    )
    FavouriteFactory.create(user=follower.user, region=region, region_pin=True)
    bulletin = BulletinFactory.create(render_model={"danger": {"key": "moderate"}})
    RegionBulletinFactory.create(bulletin=bulletin, region=region)
    RegionDayRatingFactory.create(
        region=region, date=datetime.date(2026, 1, 17), source_bulletin=bulletin
    )
    out = run("--commit")
    assert "France · Saturday's bulletin" in out
    assert "Switzerland · Saturday's bulletin" in out
    tally = CommandRun.objects.latest("id").counts
    assert (tally["accounts"], tally["messages"], tally["emails"]) == (1, 2, 2)
    assert sorted(m.subject.split(" · ")[0] for m in mail.outbox) == [
        "France",
        "Switzerland",
    ]


def test_commit_sends_and_logs(follower: Account) -> None:
    """--commit delivers and writes the send log."""
    run("--commit")
    assert len(mail.outbox) == 1
    assert BulletinAlert.objects.filter(account=follower).exists()
    assert CommandRun.objects.latest("id").counts["emails"] == 1


def test_night_hold(follower: Account) -> None:
    """Overnight nothing is evaluated, unless the hold is overridden."""
    assert "Night hold" in run("--commit", now=NIGHT)
    assert not BulletinAlert.objects.exists()
    run("--commit", "--ignore-night-hold", now=NIGHT)
    assert BulletinAlert.objects.exists()


def test_failed_account_exits_non_zero(follower: Account) -> None:
    """One account raising fails the run, after the others are tried."""
    with (
        patch(f"{COMMAND}.evaluate_account", side_effect=RuntimeError("boom")),
        pytest.raises(CommandError),
    ):
        run("--commit")


def _owed_notice() -> PushSubscription:
    """Return a device retired as unconfirmed whose email never went."""
    return PushSubscriptionFactory.create(
        account=AccountFactory.create(),
        inactive_at=EVENING,
        retired_reason=PushSubscription.RetiredReason.UNCONFIRMED,
    )


def test_commit_enqueues_outstanding_retired_notices(db: Any) -> None:
    """--commit sends the retirement email a failed send left owed."""
    sub = _owed_notice()
    run("--commit")
    assert CommandRun.objects.latest("id").counts["retired_notices_enqueued"] == 1
    assert [m.subject for m in mail.outbox] == [
        "Alerts stopped reaching one of your devices"
    ]
    sub.refresh_from_db()
    assert sub.retired_notice_sent_at is not None
    run("--commit")
    assert CommandRun.objects.latest("id").counts["retired_notices_enqueued"] == 0
    assert len(mail.outbox) == 1


def test_dry_run_enqueues_no_retired_notice(db: Any) -> None:
    """Without --commit nothing is enqueued, and the tally says zero."""
    sub = _owed_notice()
    run()
    assert CommandRun.objects.latest("id").counts["retired_notices_enqueued"] == 0
    assert mail.outbox == []
    sub.refresh_from_db()
    assert sub.retired_notice_sent_at is None


@pytest.mark.parametrize("args", [(), ("--commit",)])
def test_saved_resort_points_are_requested(db: Any, args: tuple[str, ...]) -> None:
    """A saved listed resort's own points are tallied, stamped with --commit."""
    resort = ResortFactory.create(curated=False, location=LocationFactory.create())
    for role in ("MID", "TOP", "BASE"):
        ResortLocationFactory.create(resort=resort, role=role)
    FavouriteFactory.create(user=AccountFactory.create().user, resort=resort)
    with patch(
        "apps.weather.services.resort_weather_request.fetch_requested_weather_task"
    ):
        out = run(*args)
    assert CommandRun.objects.latest("id").counts["resort_points_requested"] == 4
    verb = "Requested" if args else "Would request"
    assert f"{verb} weather at 4 saved resort point(s)." in out
    stamped = Location.objects.filter(weather_requested_at__isnull=False).count()
    assert stamped == (4 if args else 0)


def test_night_hold_enqueues_no_retired_notice(db: Any) -> None:
    """The hold sends nothing overnight, retirement emails included."""
    _owed_notice()
    run("--commit", now=NIGHT)
    assert CommandRun.objects.latest("id").counts["retired_notices_enqueued"] == 0
    assert CommandRun.objects.latest("id").counts["resort_points_requested"] == 0
    assert mail.outbox == []


# ---------------------------------------------------------------------------
# The gate (SNOW-1491)
# ---------------------------------------------------------------------------

# The fixtures are written here, the afternoon before EVENING's run.
SETUP = EVENING - datetime.timedelta(hours=2)
LATER = EVENING + datetime.timedelta(hours=1)


def run_at(now: datetime.datetime, *args: str) -> dict[str, int]:
    """Call the command with the whole clock at ``now``; return its tally."""
    with freeze_time(now):
        call_command("send_bulletin_alerts", *args, stdout=StringIO())
    counts: dict[str, int] = CommandRun.objects.latest("id").counts
    return counts


def publish(account: Account, key: str) -> None:
    """Replace tomorrow's bulletin for the account's pinned region."""
    region = account.user.favourites.get().region
    bulletin = BulletinFactory.create(render_model={"danger": {"key": key}})
    RegionBulletinFactory.create(bulletin=bulletin, region=region)
    RegionDayRating.objects.filter(region=region).update(source_bulletin=bulletin)


@pytest.fixture()
def followers(db: Any) -> list[Account]:
    """Return three followers of three regions, written at SETUP."""
    with freeze_time(SETUP):
        return [make_follower(name) for name in ("Verbier", "Arolla", "Zinal")]


def test_no_previous_run_evaluates_everyone(followers: list[Account]) -> None:
    """With no watermark yet every alerting account is evaluated."""
    tally = run_at(EVENING, "--commit")
    assert tally["accounts"] == 3
    assert tally["messages"] == 3
    assert (tally["held"], tally["gated"]) == (0, 0)


def test_nothing_changed_is_skipped(followers: list[Account]) -> None:
    """After a committed run with nothing new, nobody is looked at."""
    run_at(EVENING, "--commit")
    out = StringIO()
    with (
        freeze_time(LATER),
        patch(f"{COMMAND}.evaluate_account") as evaluate,
    ):
        call_command("send_bulletin_alerts", "--commit", stdout=out)
    evaluate.assert_not_called()
    assert "Nothing changed since 2026-01-16 18:00: skipped." in out.getvalue()
    tally = CommandRun.objects.latest("id").counts
    assert tally == {
        "retired_notices_enqueued": 0,
        "resort_points_requested": 0,
        "held": 0,
        "gated": 1,
        "accounts": 0,
        "messages": 0,
        "powder_messages": 0,
        "pushes": 0,
        "emails": 0,
        "failed": 0,
    }


@pytest.mark.parametrize("n", [1, 5])
def test_skipped_run_query_count_is_flat(
    db: Any, n: int, django_assert_max_num_queries: Any
) -> None:
    """A skipped run costs the same few queries however many follow."""
    with freeze_time(SETUP):
        for i in range(n):
            make_follower(f"Region {i}")
    run_at(EVENING, "--commit")
    # Ten: the eight of SNOW-1491's gate, one for new snow outlooks
    # (SNOW-1575), which with none adds nothing more, and one for saved
    # resort points still to request (SNOW-1638).
    with django_assert_max_num_queries(10):
        tally = run_at(LATER, "--commit")
    assert tally["gated"] == 1


def test_changed_bulletin_evaluates_only_its_followers(
    followers: list[Account],
) -> None:
    """A bulletin in one region reaches that region's follower alone."""
    run_at(EVENING, "--commit")
    with freeze_time(LATER - datetime.timedelta(minutes=10)):
        publish(followers[0], "high")
    mail.outbox.clear()
    tally = run_at(LATER, "--commit")
    assert (tally["accounts"], tally["messages"], tally["gated"]) == (1, 1, 0)
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == [followers[0].user.email]


def test_full_evaluates_everyone(followers: list[Account]) -> None:
    """--full passes the gate by."""
    run_at(EVENING, "--commit")
    tally = run_at(LATER, "--commit", "--full")
    assert (tally["accounts"], tally["messages"], tally["gated"]) == (3, 0, 0)


def test_night_hold_tallies_held(followers: list[Account]) -> None:
    """A held run says so, and is not the gate's watermark."""
    tally = run_at(NIGHT, "--commit")
    assert (tally["held"], tally["gated"], tally["accounts"]) == (1, 0, 0)
    # The held run is no watermark: the next one evaluates everyone.
    assert run_at(NIGHT + datetime.timedelta(hours=8), "--commit")["accounts"] == 3


def test_overnight_bulletin_is_announced_in_the_morning(
    followers: list[Account],
) -> None:
    """An issue landing during the hold goes out at 06:30."""
    run_at(datetime.datetime(2026, 1, 16, 21, 10, tzinfo=ALERT_TZ), "--commit")
    for hour in (23, 0, 1):
        day = 16 if hour == 23 else 17
        run_at(datetime.datetime(2026, 1, day, hour, 10, tzinfo=ALERT_TZ), "--commit")
    with freeze_time(datetime.datetime(2026, 1, 17, 3, 0, tzinfo=ALERT_TZ)):
        publish(followers[1], "considerable")
    for hour in (4, 5):
        run_at(datetime.datetime(2026, 1, 17, hour, 10, tzinfo=ALERT_TZ), "--commit")
    mail.outbox.clear()
    tally = run_at(datetime.datetime(2026, 1, 17, 6, 30, tzinfo=ALERT_TZ), "--commit")
    assert (tally["held"], tally["gated"], tally["messages"]) == (0, 0, 1)
    assert [m.to for m in mail.outbox] == [[followers[1].user.email]]


def test_dry_run_is_gated_but_never_the_watermark(followers: list[Account]) -> None:
    """A dry run uses the gate, and the next committed run ignores it."""
    run_at(EVENING, "--commit")
    assert run_at(LATER)["gated"] == 1
    with freeze_time(LATER + datetime.timedelta(minutes=5)):
        publish(followers[2], "high")
    run_at(LATER + datetime.timedelta(minutes=10))
    # The dry run that saw the change did not move the watermark.
    tally = run_at(LATER + datetime.timedelta(minutes=20), "--commit")
    assert (tally["accounts"], tally["messages"]) == (1, 1)


def test_gated_messages_equal_full_messages(followers: list[Account]) -> None:
    """For one scenario the gate sends exactly what --full would."""
    run_at(EVENING, "--commit")
    with freeze_time(LATER - datetime.timedelta(minutes=10)):
        publish(followers[0], "high")
        newcomer = make_follower("Saas")

    def sent(*args: str) -> set[tuple[int, str, str]]:
        """Return each (account, title, body) a dry run would send."""
        seen: set[tuple[int, str, str]] = set()

        def record(account: Account, now: datetime.datetime) -> Any:
            """Evaluate for real and note the message."""
            run = evaluate_account(account, now)
            if run.message is not None:
                seen.add((account.pk, run.message.title, run.message.body))
            return run

        with patch(f"{COMMAND}.evaluate_account", side_effect=record):
            run_at(LATER, *args)
        return seen

    gated, full = sent(), sent("--full")
    assert gated == full
    assert {pk for pk, _title, _body in gated} == {followers[0].pk, newcomer.pk}


# ---------------------------------------------------------------------------
# Powder alerts (SNOW-1575)
# ---------------------------------------------------------------------------


def snowfall_at(
    account: Account,
    cm: float = 30.0,
    newest: datetime.datetime = EVENING - datetime.timedelta(hours=1),
) -> None:
    """Forecast ``cm`` at the account's pinned region, in two agreeing updates.

    The newest is fetched at ``newest``, the other six hours before; the
    snow starts five hours after ``newest``.
    """
    region = account.user.favourites.get().region
    assert region is not None
    region.centroid_location = LocationFactory.create()
    region.save(update_fields=["centroid_location"])
    for hours in (6, 0):
        fetched = newest - datetime.timedelta(hours=hours)
        with freeze_time(fetched):
            SnowOutlookFactory.create(
                location=region.centroid_location,
                fetched_at=fetched,
                total_48h_cm=cm,
                onset_at=newest + datetime.timedelta(hours=5),
            )


def test_powder_messages_are_tallied(followers: list[Account]) -> None:
    """A message carrying snow counts once in messages and in powder_messages."""
    snowfall_at(followers[0])
    tally = run_at(EVENING, "--commit")
    assert (tally["messages"], tally["powder_messages"]) == (3, 1)
    # Merged into the bulletin alert: one email, not two.
    assert len([m for m in mail.outbox if m.to == [followers[0].user.email]]) == 1


def test_a_powder_only_title_is_not_printed(db: Any) -> None:
    """A powder-only title names the place: the output says "New snow"."""
    account = AccountFactory.create(
        notify_when=Account.NotifyWhen.NEW_BULLETIN,
        alerts_enabled_at=EVENING - datetime.timedelta(days=3),
    )
    region = MicroRegionFactory.create(name="Saas")
    FavouriteFactory.create(user=account.user, region=region, region_pin=True)
    snowfall_at(account)
    out = StringIO()
    with freeze_time(EVENING):
        call_command("send_bulletin_alerts", stdout=out)
    assert "    New snow\n" in out.getvalue()
    assert "Saas" not in out.getvalue()
    tally = CommandRun.objects.latest("id").counts
    assert (tally["messages"], tally["powder_messages"]) == (1, 1)


def test_a_gated_run_opens_for_a_new_outlook(followers: list[Account]) -> None:
    """A new outlook at a place's forecast point reopens the gate for it."""
    run_at(EVENING, "--commit")
    snowfall_at(followers[1], newest=LATER - datetime.timedelta(minutes=10))
    tally = run_at(LATER, "--commit")
    assert (tally["accounts"], tally["gated"]) == (1, 0)
