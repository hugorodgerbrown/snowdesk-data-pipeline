"""
tests/test_schedule.py — Unit tests for schedule.py.

Covers:
  - ``build_scheduler()`` returns a :class:`BlockingScheduler` with exactly
    twenty-five jobs.
  - The jobs have the expected IDs, one per wrapped command in
    ``schedule.py``.
  - Their ``CronTrigger``s have the correct non-default field expressions.
  - Firing each job's callable invokes ``run_command_in_child`` with the
    expected arguments.
  - ``run_command_in_child`` starts ``manage.py`` in a child process, streams
    its stderr, and turns its exit code into a return, a WARNING or
    ``ScheduledCommandFailed`` (SNOW-1565); one test runs a real command and
    reads its row in the command register.
  - Each job runs only while its ``schedule_<job id>`` switch is on, and
    runs when the switch is missing (SNOW-1201).
  - The three social briefing jobs run on Europe/Zurich time, the publish
    run passing ``--final`` only at 08:55, and their switches deploy off
    (SNOW-1631).
"""

from __future__ import annotations

import datetime
import logging
from typing import Any
from unittest import mock

import pytest
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

import schedule as schedule_module
from schedule import build_scheduler


@pytest.fixture
def scheduler() -> BlockingScheduler:
    """Return a freshly built scheduler (not started)."""
    return build_scheduler()


@pytest.fixture
def jobs(scheduler: BlockingScheduler) -> dict[str, object]:
    """Return a mapping of job ID → job for the scheduler fixture."""
    return {job.id: job for job in scheduler.get_jobs()}


# ---------------------------------------------------------------------------
# Structural tests
# ---------------------------------------------------------------------------


def test_build_scheduler_returns_blocking_scheduler(
    scheduler: BlockingScheduler,
) -> None:
    """build_scheduler() returns a BlockingScheduler instance."""
    assert isinstance(scheduler, BlockingScheduler)


def test_scheduler_has_exactly_twenty_five_jobs(scheduler: BlockingScheduler) -> None:
    """The scheduler has exactly twenty-five registered jobs."""
    assert len(scheduler.get_jobs()) == 25


def test_job_ids(jobs: dict) -> None:
    """The expected job IDs are registered."""
    assert set(jobs) == {
        "fetch_bulletins",
        "send_bulletin_alerts",
        "fetch_weather",
        "backfill_weather",
        "mirror_reference_data",
        "import_ski_tours",
        "import_rest_zones",
        "purge_request_logs",
        "fill_what3words",
        "import_suunto_workouts",
        "check_resort_locations",
        "purge_expired_oauth_tokens",
        "prune_command_runs",
        "reconcile_slope_samples",
        "render_ski_tours",
        "fetch_storm_grid",
        "detect_storms",
        "detect_fronts",
        "warm_weather_caches",
        "warm_map_feeds",
        "fetch_snow_depths",
        "check_ingest",
        "prepare_social_briefing",
        "publish_social_briefing",
        "check_social_token",
    }


def test_send_bulletin_alerts_runs_hourly_at_ten_past(jobs: dict) -> None:
    """:10 every hour — after both bulletin fetches (SNOW-942)."""
    trigger = jobs["send_bulletin_alerts"].trigger
    assert str(_get_field(trigger, "hour")) == "*"
    assert str(_get_field(trigger, "minute")) == "10"


def test_send_bulletin_alerts_commits() -> None:
    """Firing the job sends with --commit."""
    with mock.patch("schedule.run_command_in_child") as mock_cc:
        schedule_module._run_send_bulletin_alerts()
    mock_cc.assert_called_once_with("send_bulletin_alerts", "--commit")


def test_backfill_weather_runs_hourly_at_twenty_past(jobs: dict) -> None:
    """:20 every hour — clear of the :02 and :07 fetches (SNOW-1245)."""
    trigger = jobs["backfill_weather"].trigger
    assert str(_get_field(trigger, "hour")) == "*"
    assert str(_get_field(trigger, "minute")) == "20"


def test_backfill_weather_commits() -> None:
    """The scheduled sweep persists, at its default budget."""
    with mock.patch("schedule.run_command_in_child") as mock_cc:
        schedule_module._run_backfill_weather()
    mock_cc.assert_called_once_with("backfill_weather", "--commit")


def test_mirror_reference_data_runs_hourly_at_forty_past(jobs: dict) -> None:
    """:40 every hour — clear of the fetches and the :20 sweep (SNOW-1271)."""
    trigger = jobs["mirror_reference_data"].trigger
    assert str(_get_field(trigger, "hour")) == "*"
    assert str(_get_field(trigger, "minute")) == "40"


def test_mirror_reference_data_commits() -> None:
    """Firing the job runs the mirror with --commit."""
    with mock.patch("schedule.run_command_in_child") as mock_cc:
        schedule_module._run_mirror_reference_data()
    mock_cc.assert_called_once_with("mirror_reference_data", "--commit")


def test_import_ski_tours_runs_weekly_on_monday_morning(jobs: dict) -> None:
    """Mondays at 02:30 UTC — weekly, before the purges (SNOW-1276)."""
    trigger = jobs["import_ski_tours"].trigger
    assert str(_get_field(trigger, "day_of_week")) == "mon"
    assert str(_get_field(trigger, "hour")) == "2"
    assert str(_get_field(trigger, "minute")) == "30"


def test_import_ski_tours_commits() -> None:
    """Firing the job runs the import with --commit."""
    with mock.patch("schedule.run_command_in_child") as mock_cc:
        schedule_module._run_import_ski_tours()
    mock_cc.assert_called_once_with("import_ski_tours", "--commit")


def test_purge_expired_oauth_tokens_runs_daily_off_the_fetch_hours(jobs: dict) -> None:
    """03:45 UTC — once a day, beside the other retention sweep (SNOW-1035)."""
    trigger = jobs["purge_expired_oauth_tokens"].trigger
    assert str(_get_field(trigger, "hour")) == "3"
    assert str(_get_field(trigger, "minute")) == "45"


def test_prune_command_runs_runs_daily_after_the_purges(jobs: dict) -> None:
    """03:50 UTC — once a day, after the other retention sweeps (SNOW-1189)."""
    trigger = jobs["prune_command_runs"].trigger
    assert str(_get_field(trigger, "hour")) == "3"
    assert str(_get_field(trigger, "minute")) == "50"


def test_prune_command_runs_commits() -> None:
    """The scheduled run passes --commit; a dry run would change nothing."""
    with mock.patch("schedule.run_command_in_child", autospec=True) as mock_cc:
        schedule_module._run_prune_command_runs()
    mock_cc.assert_called_once_with("prune_command_runs", "--commit")


def test_purge_expired_oauth_tokens_commits() -> None:
    """The scheduled run passes --commit; a dry run would delete nothing."""
    with mock.patch("schedule.run_command_in_child", autospec=True) as mock_cc:
        schedule_module._run_purge_expired_oauth_tokens()
    mock_cc.assert_called_once_with("purge_expired_oauth_tokens", "--commit")


def test_check_resort_locations_runs_off_the_fetch_hours(jobs: dict) -> None:
    """05:00 UTC — after the other two daily jobs, on a quiet hour.

    A read-only detector competes for nothing, and there is no reason for
    the answer to be fresher than daily: the response to it is an operator
    running `link_resort_locations --commit` by hand.
    """
    trigger = jobs["check_resort_locations"].trigger
    assert str(_get_field(trigger, "hour")) == "5"
    assert str(_get_field(trigger, "minute")) == "0"


def test_check_resort_locations_calls_the_check_mode() -> None:
    """It must pass --check and NOT --commit.

    The one job here that writes nothing. Firing the linker's write path on
    a schedule is exactly what PR #758 took out of the deploy.
    """
    with mock.patch("schedule.run_command_in_child", autospec=True) as mock_cc:
        schedule_module._run_check_resort_locations()
    mock_cc.assert_called_once_with("link_resort_locations", "--check")


def test_check_ingest_runs_hourly_at_fifty_past(jobs: dict) -> None:
    """:50 every hour — after the :40 mirror, before the next :02 fetch."""
    trigger = jobs["check_ingest"].trigger
    assert {str(e) for e in _get_field(trigger, "minute").expressions} == {"50"}
    assert str(_get_field(trigger, "hour")) == "*"


def test_check_ingest_calls_the_command_with_no_flags() -> None:
    """It writes nothing, so there is no --commit to pass (SNOW-1423)."""
    with mock.patch("schedule.run_command_in_child", autospec=True) as mock_cc:
        schedule_module._run_check_ingest()
    mock_cc.assert_called_once_with("check_ingest")


# ---------------------------------------------------------------------------
# The social briefing (SNOW-1631)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("job_id", "hour", "minutes"),
    [
        ("prepare_social_briefing", "7", {"5"}),
        ("publish_social_briefing", "8", {"15", "35", "55"}),
        ("check_social_token", "9", {"0"}),
    ],
)
def test_the_social_jobs_run_on_swiss_time(
    jobs: dict, job_id: str, hour: str, minutes: set[str]
) -> None:
    """Each social job is a CronTrigger on Europe/Zurich, at its hour."""
    trigger = jobs[job_id].trigger
    assert isinstance(trigger, CronTrigger)
    assert str(trigger.timezone) == "Europe/Zurich"
    assert str(_get_field(trigger, "hour")) == hour
    assert {str(e) for e in _get_field(trigger, "minute").expressions} == minutes


def test_prepare_social_briefing_commits() -> None:
    """Firing the job writes the day's post."""
    with mock.patch("schedule.run_command_in_child", autospec=True) as mock_cc:
        schedule_module._run_prepare_social_briefing()
    mock_cc.assert_called_once_with("prepare_social_briefing", "--commit")


def test_check_social_token_commits() -> None:
    """Firing the job mails admins when the token is due."""
    with mock.patch("schedule.run_command_in_child", autospec=True) as mock_cc:
        schedule_module._run_check_social_token()
    mock_cc.assert_called_once_with("check_social_token", "--commit")


@pytest.mark.parametrize(
    ("utc", "args"),
    [
        # 08:15 and 08:35 CET (winter): not the last attempt.
        (datetime.datetime(2026, 12, 7, 7, 15, tzinfo=datetime.UTC), ("--commit",)),
        (datetime.datetime(2026, 12, 7, 7, 40, tzinfo=datetime.UTC), ("--commit",)),
        # 08:55 CET and 08:55 CEST (summer): the last.
        (
            datetime.datetime(2026, 12, 7, 7, 55, tzinfo=datetime.UTC),
            ("--commit", "--final"),
        ),
        (
            datetime.datetime(2027, 4, 7, 6, 55, tzinfo=datetime.UTC),
            ("--commit", "--final"),
        ),
    ],
)
def test_publish_passes_final_only_at_08_55(
    utc: datetime.datetime, args: tuple[str, ...]
) -> None:
    """The 08:55 Swiss run is the one that fails a post with no images."""
    clock = mock.Mock(wraps=datetime.datetime)
    clock.now.return_value = utc
    with (
        mock.patch("schedule.dt.datetime", clock),
        mock.patch("schedule.run_command_in_child", autospec=True) as mock_cc,
    ):
        schedule_module._run_publish_social_briefing()
    mock_cc.assert_called_once_with("publish_social_briefing", *args)


def test_the_social_switches_deploy_off() -> None:
    """Nothing posts until an operator turns the three switches on."""
    from pathlib import Path

    from apps.core.services.waffle_sync import load_switch_manifest

    manifest = Path(schedule_module.__file__).parent / (
        "apps/core/fixtures/waffle_switches.json"
    )
    social = {
        spec.name: spec.active
        for spec in load_switch_manifest(manifest)
        if spec.name.endswith(("social_briefing", "social_token"))
    }
    assert social == {
        "schedule_prepare_social_briefing": False,
        "schedule_publish_social_briefing": False,
        "schedule_check_social_token": False,
    }


def test_fill_what3words_runs_off_the_fetch_hours(jobs: dict) -> None:
    """04:00 UTC — after the purge, on an hour no fetch job runs.

    Nothing renders an address on a timetable, so the sweep competes for
    nothing but the outbound connection pool.
    """
    trigger = jobs["fill_what3words"].trigger
    assert str(_get_field(trigger, "hour")) == "4"
    assert str(_get_field(trigger, "minute")) == "0"


def test_import_suunto_workouts_runs_daily_at_half_past_six(jobs: dict) -> None:
    """06:30 UTC — the Suunto catch-up, clear of fetch_weather (SNOW-1652)."""
    trigger = jobs["import_suunto_workouts"].trigger
    assert str(_get_field(trigger, "hour")) == "6"
    assert str(_get_field(trigger, "minute")) == "30"


def test_import_suunto_workouts_commits() -> None:
    """The job runs the catch-up with --commit, in a child process."""
    with mock.patch.object(schedule_module, "run_command_in_child") as run:
        schedule_module._run_import_suunto_workouts()
    run.assert_called_once_with("import_suunto_workouts", "--commit")


def test_reconcile_slope_samples_runs_after_fill_what3words(jobs: dict) -> None:
    """04:30 UTC — on the quiet stretch, after fill_what3words (SNOW-1228)."""
    trigger = jobs["reconcile_slope_samples"].trigger
    assert str(_get_field(trigger, "hour")) == "4"
    assert str(_get_field(trigger, "minute")) == "30"


def test_reconcile_slope_samples_commits_every_backfill_uncapped() -> None:
    """Routes then trips, each --commit, no --limit (SNOW-1243).

    SAC's tours are not walked here since SNOW-1316: the service renders
    them (``render_ski_tours``) and every instance copies the result.

    A cap would let unsampleable newest rows starve older candidates.
    """
    with mock.patch("schedule.run_command_in_child", autospec=True) as mock_cc:
        schedule_module._run_reconcile_slope_samples()
    assert mock_cc.call_args_list == [
        mock.call("backfill_route_slope_samples", "--commit"),
        mock.call("backfill_trip_slope_samples", "--commit"),
    ]


def test_render_ski_tours_runs_after_the_detector(jobs: dict) -> None:
    """05:30 UTC — after the 04:30 reconcile and 05:00 detector (SNOW-1316)."""
    trigger = jobs["render_ski_tours"].trigger
    assert str(_get_field(trigger, "hour")) == "5"
    assert str(_get_field(trigger, "minute")) == "30"


def test_render_ski_tours_commits() -> None:
    """The service's tour render runs with --commit and no cap."""
    with mock.patch("schedule.run_command_in_child", autospec=True) as mock_cc:
        schedule_module._run_render_ski_tours()
    mock_cc.assert_called_once_with("render_ski_tours", "--commit")


def test_fetch_storm_grid_runs_daily_at_half_past_five(jobs: dict) -> None:
    """05:30 UTC — done before the 06:00 fetch_weather run (SNOW-1641)."""
    trigger = jobs["fetch_storm_grid"].trigger
    assert str(_get_field(trigger, "hour")) == "5"
    assert str(_get_field(trigger, "minute")) == "30"
    assert str(trigger.timezone) == "UTC"


def test_fetch_storm_grid_commits() -> None:
    """The scheduled grid fetch enqueues with --commit."""
    with mock.patch("schedule.run_command_in_child", autospec=True) as mock_cc:
        schedule_module._run_fetch_storm_grid()
    mock_cc.assert_called_once_with("fetch_storm_grid", "--commit")


def test_detect_storms_runs_daily_at_seven(jobs: dict) -> None:
    """07:00 UTC — after the grid fetch and fetch_weather (SNOW-1642)."""
    trigger = jobs["detect_storms"].trigger
    assert str(_get_field(trigger, "hour")) == "7"
    assert str(_get_field(trigger, "minute")) == "0"
    assert str(trigger.timezone) == "UTC"


def test_detect_storms_commits() -> None:
    """The scheduled detection writes with --commit."""
    with mock.patch("schedule.run_command_in_child", autospec=True) as mock_cc:
        schedule_module._run_detect_storms()
    mock_cc.assert_called_once_with("detect_storms", "--commit")


def test_detect_fronts_runs_daily_at_ten_past_seven(jobs: dict) -> None:
    """07:10 UTC — after the grid fetch and detect_storms (SNOW-1676)."""
    trigger = jobs["detect_fronts"].trigger
    assert str(_get_field(trigger, "hour")) == "7"
    assert str(_get_field(trigger, "minute")) == "10"
    assert str(trigger.timezone) == "UTC"


def test_detect_fronts_commits() -> None:
    """The scheduled detection writes with --commit."""
    with mock.patch("schedule.run_command_in_child", autospec=True) as mock_cc:
        schedule_module._run_detect_fronts()
    mock_cc.assert_called_once_with("detect_fronts", "--commit")


def test_fetch_snow_depths_runs_hourly_at_thirty_five_past(jobs: dict) -> None:
    """:35 every hour, clear of :25 and :40 (SNOW-1725)."""
    trigger = jobs["fetch_snow_depths"].trigger
    assert str(_get_field(trigger, "hour")) == "*"
    assert str(_get_field(trigger, "minute")) == "35"
    assert str(trigger.timezone) == "UTC"


def test_fetch_snow_depths_commits() -> None:
    """The scheduled fetch writes with --commit."""
    with mock.patch("schedule.run_command_in_child", autospec=True) as mock_cc:
        schedule_module._run_fetch_snow_depths()
    mock_cc.assert_called_once_with("fetch_snow_depths", "--commit")


def test_warm_weather_caches_runs_hourly_at_twenty_five_past(jobs: dict) -> None:
    """:25 every hour — within the hour of new grid data or a release (SNOW-1711)."""
    trigger = jobs["warm_weather_caches"].trigger
    assert str(_get_field(trigger, "hour")) == "*"
    assert str(_get_field(trigger, "minute")) == "25"
    assert str(trigger.timezone) == "UTC"


def test_warm_weather_caches_commits() -> None:
    """The scheduled warm builds with --commit."""
    with mock.patch("schedule.run_command_in_child", autospec=True) as mock_cc:
        schedule_module._run_warm_weather_caches()
    mock_cc.assert_called_once_with("warm_weather_caches", "--commit")


def test_warm_map_feeds_runs_every_five_minutes(jobs: dict) -> None:
    """Weather stations finish at any minute, so the warm is not hourly (SNOW-1787)."""
    trigger = jobs["warm_map_feeds"].trigger
    assert str(_get_field(trigger, "hour")) == "*"
    assert str(_get_field(trigger, "minute")) == "*/5"


def test_warm_map_feeds_commits() -> None:
    """The scheduled warm stores with --commit."""
    with mock.patch("schedule.run_command_in_child", autospec=True) as mock_cc:
        schedule_module._run_warm_map_feeds()
    mock_cc.assert_called_once_with("warm_map_feeds", "--commit")


def test_reconcile_slope_samples_runs_the_trip_pass_after_a_route_failure() -> None:
    """A failed route pass must not skip trips; its error still surfaces."""
    from django.core.management.base import CommandError

    with mock.patch(
        "schedule.run_command_in_child",
        autospec=True,
        side_effect=[CommandError("route pass failed"), None],
    ) as mock_cc:
        with pytest.raises(CommandError, match="route pass failed"):
            schedule_module._run_reconcile_slope_samples()
    assert mock_cc.call_count == 2
    assert mock_cc.call_args_list[1].args[0] == "backfill_trip_slope_samples"


# ---------------------------------------------------------------------------
# Trigger field tests
# ---------------------------------------------------------------------------


def _get_field(trigger: CronTrigger, name: str) -> Any:
    """Return the field object for ``name`` from a CronTrigger.

    APScheduler does not expose a public type for trigger field objects, so the
    return type is ``Any``.
    """
    for field in trigger.fields:
        if field.name == name:
            return field
    raise KeyError(f"No field named {name!r} in trigger")


def test_fetch_bulletins_trigger_type(jobs: dict) -> None:
    """fetch_bulletins job uses a CronTrigger."""
    assert isinstance(jobs["fetch_bulletins"].trigger, CronTrigger)


def test_fetch_bulletins_minute_field(jobs: dict) -> None:
    """fetch_bulletins fires at minute 2 and 7, off the top of the hour (SNOW-1380)."""
    trigger: CronTrigger = jobs["fetch_bulletins"].trigger
    minute_field = _get_field(trigger, "minute")
    assert not minute_field.is_default
    # Two expressions: one for 2 and one for 7.
    assert len(minute_field.expressions) == 2
    expr_strs = {str(e) for e in minute_field.expressions}
    assert expr_strs == {"2", "7"}


def test_fetch_bulletins_hour_field_is_wildcard(jobs: dict) -> None:
    """fetch_bulletins hour field is the wildcard default (fires every hour)."""
    trigger: CronTrigger = jobs["fetch_bulletins"].trigger
    hour_field = _get_field(trigger, "hour")
    assert hour_field.is_default


# ---------------------------------------------------------------------------
# Callable wiring tests
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_fetch_bulletins_calls_call_command() -> None:
    """The fetch runs with its args, then the map's feeds are stored."""
    with mock.patch("schedule.run_command_in_child", autospec=True) as mock_cc:
        # Call the private job function directly so we don't need to start the
        # scheduler.
        schedule_module._run_fetch_bulletins()

    assert mock_cc.call_args_list == [
        mock.call(
            "fetch_bulletins",
            "--source",
            "SLF",
            "ALBINA",
            "METEOFRANCE",
            "--commit",
        ),
        mock.call("warm_map_feeds", "--commit"),
    ]


@pytest.mark.django_db
def test_a_failed_fetch_still_stores_the_map_feeds() -> None:
    """One provider's failure leaves the others' bulletins to store (SNOW-1787)."""

    def child(name: str, *args: str) -> None:
        """Fail the fetch and nothing else."""
        if name == "fetch_bulletins":
            raise schedule_module.ScheduledCommandFailed(name, 1, "fetch failed")

    with (
        mock.patch("schedule.run_command_in_child", side_effect=child) as mock_cc,
        pytest.raises(schedule_module.ScheduledCommandFailed, match="fetch failed"),
    ):
        schedule_module._run_fetch_bulletins()
    assert mock_cc.call_args_list[-1] == mock.call("warm_map_feeds", "--commit")


@pytest.mark.django_db
def test_the_warm_after_a_fetch_obeys_its_own_switch() -> None:
    """With warm_map_feeds switched off, a fetch stores no feed."""
    from waffle.models import Switch

    Switch.objects.create(name="schedule_warm_map_feeds", active=False)
    with mock.patch("schedule.run_command_in_child", autospec=True) as mock_cc:
        schedule_module._run_fetch_bulletins()
    assert [call.args[0] for call in mock_cc.call_args_list] == ["fetch_bulletins"]


def test_fetch_weather_trigger_type(jobs: dict) -> None:
    """fetch_weather job uses a CronTrigger."""
    assert isinstance(jobs["fetch_weather"].trigger, CronTrigger)


def test_fetch_weather_hour_field(jobs: dict) -> None:
    """fetch_weather fires four times a day, at 00/06/12/18 UTC.

    Four runs because a location has no live on-demand fetch behind its
    page render the way a bulletin region does — the scheduled batch is the
    only thing keeping today's row current.
    """
    trigger: CronTrigger = jobs["fetch_weather"].trigger
    hour_field = _get_field(trigger, "hour")
    assert not hour_field.is_default
    assert {str(e) for e in hour_field.expressions} == {"0", "6", "12", "18"}


def test_fetch_weather_minute_field_is_on_the_hour(jobs: dict) -> None:
    """fetch_weather fires on the hour, not every minute of it."""
    trigger: CronTrigger = jobs["fetch_weather"].trigger
    minute_field = _get_field(trigger, "minute")
    assert not minute_field.is_default
    assert {str(e) for e in minute_field.expressions} == {"0"}


def test_fetch_weather_calls_call_command() -> None:
    """Firing the fetch_weather job invokes call_command with --commit.

    Without --commit the scheduled run would call the API four times a day
    and write nothing, which is the failure mode a read-only default is
    supposed to protect against everywhere except here.
    """
    with mock.patch("schedule.run_command_in_child", autospec=True) as mock_cc:
        schedule_module._run_fetch_weather()

    mock_cc.assert_called_once_with("fetch_weather", "--commit")


def test_purge_request_logs_calls_call_command() -> None:
    """Firing the purge job invokes call_command with --commit (SNOW-775).

    Without --commit the nightly run reports what it would delete and
    deletes nothing, so the retention period the Privacy Policy states
    would go on being enforced by nobody — which is the exact defect this
    job was added to fix.
    """
    with mock.patch("schedule.run_command_in_child", autospec=True) as mock_cc:
        schedule_module._run_purge_request_logs()

    mock_cc.assert_called_once_with("purge_request_logs", "--commit")


def test_purge_runs_clear_of_the_fetch_hours(jobs: dict) -> None:
    """03:30 UTC — no fetch job runs at hour 3, and none runs at :30.

    The purge holds a delete transaction over a table the request path
    writes to. Overlapping it with an ingest run would contend for no
    reason, so the separation is deliberate rather than incidental.
    """
    trigger = jobs["purge_request_logs"].trigger

    assert {str(e) for e in _get_field(trigger, "hour").expressions} == {"3"}
    assert {str(e) for e in _get_field(trigger, "minute").expressions} == {"30"}


# ---------------------------------------------------------------------------
# Switches (SNOW-1201)
# ---------------------------------------------------------------------------


def test_import_rest_zones_runs_weekly_after_the_ski_import(jobs: dict) -> None:
    """Mondays at 02:50 UTC — after import_ski_tours, before the purges (SNOW-1263)."""
    trigger = jobs["import_rest_zones"].trigger
    assert str(_get_field(trigger, "day_of_week")) == "mon"
    assert str(_get_field(trigger, "hour")) == "2"
    assert str(_get_field(trigger, "minute")) == "50"


def test_import_rest_zones_commits() -> None:
    """Firing the job runs the import with --commit."""
    with mock.patch("schedule.run_command_in_child") as mock_cc:
        schedule_module._run_import_rest_zones()
    mock_cc.assert_called_once_with("import_rest_zones", "--commit")


@pytest.mark.django_db
@pytest.mark.parametrize(
    "job_id",
    [
        "fetch_bulletins",
        "fetch_weather",
        "backfill_weather",
        "mirror_reference_data",
        "import_ski_tours",
        "import_rest_zones",
        "purge_request_logs",
        "fill_what3words",
        "check_resort_locations",
        "purge_expired_oauth_tokens",
        "prune_command_runs",
        "reconcile_slope_samples",
        "render_ski_tours",
        "fetch_storm_grid",
        "detect_storms",
        "detect_fronts",
        "warm_weather_caches",
        "warm_map_feeds",
        "check_ingest",
        "prepare_social_briefing",
        "publish_social_briefing",
        "check_social_token",
    ],
)
def test_each_job_obeys_its_own_switch(jobs: dict, job_id: str) -> None:
    """Off skips the job; on runs it. The switch named is the job's own."""
    from waffle.models import Switch

    switch = Switch.objects.create(name=f"schedule_{job_id}", active=False)
    with mock.patch("schedule.run_command_in_child", autospec=True) as mock_cc:
        jobs[job_id].func()
    mock_cc.assert_not_called()

    switch.active = True
    switch.save()
    with mock.patch("schedule.run_command_in_child", autospec=True) as mock_cc:
        jobs[job_id].func()
    # Called, not called once: reconcile_slope_samples runs two commands.
    assert mock_cc.called


def test_every_job_has_a_switch_in_the_manifest(jobs: dict) -> None:
    """A new job needs its schedule_<job id> entry in waffle_switches.json."""
    from pathlib import Path

    from apps.core.services.waffle_sync import load_switch_manifest

    manifest = Path(schedule_module.__file__).parent / (
        "apps/core/fixtures/waffle_switches.json"
    )
    declared = {spec.name for spec in load_switch_manifest(manifest)}
    wanted = {schedule_module.switch_name(job_id) for job_id in jobs}
    assert wanted <= declared, f"missing from the manifest: {wanted - declared}"


@pytest.mark.django_db
def test_a_missing_switch_runs_the_job_and_warns(
    jobs: dict, caplog: pytest.LogCaptureFixture
) -> None:
    """A deploy that races the sync must never stop ingest."""
    with mock.patch("schedule.run_command_in_child", autospec=True) as mock_cc:
        jobs["fetch_bulletins"].func()
    assert mock_cc.call_args_list[0].args[0] == "fetch_bulletins"
    assert "schedule_fetch_bulletins is missing" in caplog.text


class _FakeChild:
    """A stand-in for ``subprocess.Popen`` with a scripted stderr and exit."""

    def __init__(self, stderr_lines: list[str], returncode: int) -> None:
        """Hold the lines the child writes and the code it exits with."""
        self.stderr = iter(stderr_lines)
        self._returncode = returncode

    def wait(self) -> int:
        """Return the scripted exit code."""
        return self._returncode

    def __enter__(self) -> _FakeChild:
        """Popen is used as a context manager."""
        return self

    def __exit__(self, *exc: object) -> None:
        """Nothing to close."""


def _popen(stderr_lines: list[str], returncode: int) -> mock.MagicMock:
    """Patch target for ``subprocess.Popen`` returning one ``_FakeChild``."""
    return mock.MagicMock(return_value=_FakeChild(stderr_lines, returncode))


class TestRunCommandInChild:
    """run_command_in_child runs a command in its own process (SNOW-1565)."""

    def test_runs_manage_py_with_this_interpreter_and_environment(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The argv is this Python, our manage.py, the command and its args."""
        import sys  # noqa: PLC0415 — test-local import

        monkeypatch.setenv("SNOWDESK_INVOKED_VIA", "SCHEDULER")
        popen = _popen([], 0)
        with mock.patch("schedule.subprocess.Popen", popen):
            schedule_module.run_command_in_child("check_ingest", "--commit")

        argv = popen.call_args.args[0]
        assert argv[0] == sys.executable
        assert argv[1].endswith("manage.py")
        assert argv[1] == str(schedule_module.MANAGE_PY)
        assert argv[2:] == ["check_ingest", "--commit"]
        assert popen.call_args.kwargs["env"]["SNOWDESK_INVOKED_VIA"] == "SCHEDULER"

    def test_exit_zero_returns(self, caplog: pytest.LogCaptureFixture) -> None:
        """A clean exit logs nothing at WARNING or above."""
        with (
            mock.patch("schedule.subprocess.Popen", _popen([], 0)),
            caplog.at_level(logging.DEBUG, logger="schedule"),
        ):
            schedule_module.run_command_in_child("check_ingest")
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]

    def test_the_reported_code_logs_a_warning_and_returns(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Exit 3 is a ReportedCommandError: WARNING, not raised (SNOW-1425)."""
        lines = ["CommandError: One or more sources failed — ALBINA: x\n"]
        with (
            mock.patch("schedule.subprocess.Popen", _popen(lines, 3)),
            mock.patch("schedule._run_warm_map_feeds", autospec=True),
            caplog.at_level(logging.DEBUG, logger="schedule"),
        ):
            schedule_module.run_command_in_child("fetch_bulletins")

        records = [r for r in caplog.records if r.name == "schedule"]
        assert [r.levelno for r in records] == [logging.WARNING]
        assert "ALBINA" in caplog.text

    def test_any_other_code_raises_with_the_stderr_tail(self) -> None:
        """Exit 1 raises ScheduledCommandFailed carrying the command's message."""
        lines = ["CommandError: 2 feeds are red: SLF, ALBINA\n"]
        with (
            mock.patch("schedule.subprocess.Popen", _popen(lines, 1)),
            pytest.raises(schedule_module.ScheduledCommandFailed) as excinfo,
        ):
            schedule_module.run_command_in_child("check_ingest")

        assert excinfo.value.command == "check_ingest"
        assert excinfo.value.returncode == 1
        assert "2 feeds are red" in str(excinfo.value)

    def test_stderr_is_written_through_and_only_the_tail_is_kept(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Every stderr line reaches the worker; the error keeps the last 40."""
        lines = [f"line {n}\n" for n in range(100)]
        with (
            mock.patch("schedule.subprocess.Popen", _popen(lines, 1)),
            pytest.raises(schedule_module.ScheduledCommandFailed) as excinfo,
        ):
            schedule_module.run_command_in_child("check_ingest")

        assert capsys.readouterr().err == "".join(lines)
        kept = excinfo.value.stderr_tail.splitlines()
        assert len(kept) == schedule_module.STDERR_TAIL_LINES == 40
        assert kept[0] == "line 60"
        assert kept[-1] == "line 99"

    def test_stderr_is_written_as_it_arrives(self) -> None:
        """A line is written through before the child has finished."""
        written: list[str] = []

        def lines() -> Any:
            """Yield one line, then check it was written before the next."""
            yield "first\n"
            assert written == ["first\n"]
            yield "second\n"

        child = _FakeChild([], 0)
        child.stderr = lines()
        fake_stderr = mock.MagicMock()
        fake_stderr.write.side_effect = written.append
        with (
            mock.patch("schedule.subprocess.Popen", return_value=child),
            mock.patch("schedule.sys.stderr", fake_stderr),
        ):
            schedule_module.run_command_in_child("check_ingest")

        assert written == ["first\n", "second\n"]


@pytest.mark.django_db
def test_a_real_child_run_is_registered_as_a_scheduler_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """A real command run in a child lands in the register as SCHEDULER.

    The in-memory test database is copied to a file the child can open, with
    ``tests/scheduler_child_settings.py`` pointing it there.
    ``prune_command_runs`` without ``--commit`` writes nothing but its own
    run row, which is read back from that file.
    """
    import sqlite3  # noqa: PLC0415 — test-local import

    from django.db import connection  # noqa: PLC0415 — test-local import

    from apps.core.models import CommandRun  # noqa: PLC0415 — test-local import

    if connection.vendor != "sqlite":
        pytest.skip("copies the SQLite test database for the child")
    child_db = tmp_path / "child.sqlite3"
    connection.ensure_connection()
    with sqlite3.connect(child_db) as target:
        connection.connection.backup(target)
    monkeypatch.setenv("SNOWDESK_TEST_CHILD_DB", str(child_db))
    monkeypatch.setenv("DJANGO_SETTINGS_MODULE", "tests.scheduler_child_settings")
    monkeypatch.setenv("SNOWDESK_INVOKED_VIA", "SCHEDULER")

    schedule_module.run_command_in_child("prune_command_runs")

    table = CommandRun._meta.db_table
    with sqlite3.connect(child_db) as copy:
        rows = copy.execute(
            f"SELECT invoked_via, exit_code FROM {table} WHERE command = ?",  # noqa: S608 — the table name is the model's own, not input
            ("prune_command_runs",),
        ).fetchall()
    assert rows == [("SCHEDULER", 0)]


@pytest.mark.django_db
class TestFetchBulletinsJobReportsOnce:
    """The fetch_bulletins job does not re-log a reported failure (SNOW-1425)."""

    def test_reported_failure_is_logged_at_warning_and_swallowed(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A ReportedCommandError's exit never reaches APScheduler's ERROR log."""
        from waffle.models import Switch

        # Missing, it would warn of its own accord.
        Switch.objects.create(name="schedule_warm_map_feeds", active=True)
        lines = ["CommandError: One or more sources failed — ALBINA: x\n"]
        with (
            mock.patch("schedule.subprocess.Popen", _popen(lines, 3)),
            mock.patch("schedule._run_warm_map_feeds", autospec=True),
            caplog.at_level(logging.DEBUG, logger="schedule"),
        ):
            schedule_module._run_fetch_bulletins()

        records = [r for r in caplog.records if r.name == "schedule"]
        assert [r.levelno for r in records if r.levelno >= logging.WARNING] == [
            logging.WARNING
        ]
        assert "ALBINA" in caplog.text

    def test_any_other_exit_still_reaches_the_scheduler(self) -> None:
        """A plain CommandError's exit, or anything else, is raised."""
        lines = ["CommandError: bad arguments\n"]
        with (
            mock.patch("schedule.subprocess.Popen", _popen(lines, 1)),
            mock.patch("schedule._run_warm_map_feeds", autospec=True),
            pytest.raises(
                schedule_module.ScheduledCommandFailed, match="bad arguments"
            ),
        ):
            schedule_module._run_fetch_bulletins()


@pytest.mark.django_db
def test_a_job_recycles_a_dead_connection_before_reading_its_switch(
    jobs: dict,
) -> None:
    """A connection Postgres closed must not fail every later job (9 Dec 2026).

    The worker has no request cycle, so ``switched`` calls
    ``close_old_connections`` itself, before the switch read.
    """
    from waffle.models import Switch

    Switch.objects.create(name="schedule_fetch_weather", active=True)
    calls: list[str] = []
    real_filter = Switch.objects.filter

    def _filter(*args: object, **kwargs: object) -> object:
        calls.append("switch read")
        return real_filter(*args, **kwargs)

    with (
        mock.patch(
            "django.db.close_old_connections",
            side_effect=lambda: calls.append("recycle"),
        ) as mock_close,
        mock.patch.object(Switch.objects, "filter", side_effect=_filter),
        mock.patch("schedule.run_command_in_child", autospec=True) as mock_cc,
    ):
        jobs["fetch_weather"].func()
    mock_close.assert_called_once_with()
    assert calls == ["recycle", "switch read"]
    mock_cc.assert_called_once()
