"""
tests/mcp_server/test_ops_tools.py — Tests for apps.mcp_server.ops_tools.

One class per tool in the staff ops catalogue (SNOW-1191): the four command
run register tools, the health tools and the two waffle setters. Each tool's logic is called
directly; the ``_handle_*`` adapters are exercised through ``protocol``
for argument validation, the way the endpoint reaches them.
"""

from __future__ import annotations

import datetime as dt
from datetime import UTC
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from django.contrib.admin.models import LogEntry
from django.test import override_settings
from django.utils import timezone
from waffle.models import Flag, Sample, Switch

from apps.bulletins.models import Bulletin, PipelineRun, RegionDayRating
from apps.core.models import CommandRun
from apps.mcp_server import ops_tools, protocol
from apps.weather.models import ForecastRecord, GridPoint, SnowStation
from tests.factories import (
    BulletinFactory,
    CommandRunFactory,
    ForecastRecordFactory,
    FrontFactory,
    FrontRunFactory,
    GridPointFactory,
    LocationFactory,
    MajorRegionFactory,
    MicroRegionFactory,
    PipelineRunFactory,
    RegionDayRatingFactory,
    ResortLocationFactory,
    SnowStationDayFactory,
    SnowStationFactory,
    StormCandidateFactory,
    SubRegionFactory,
    UserFactory,
    WeatherFactory,
)

OPS = protocol.ToolServer(name="snowdesk-ops", tools=ops_tools.OPS_TOOLS, resources={})


def _call(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Call an ops tool through the JSON-RPC dispatcher.

    Args:
        name: The tool name.
        arguments: The tool's arguments.

    Returns:
        The ``CallToolResult``.

    """
    response = protocol.dispatch(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        },
        OPS,
    )
    assert response is not None
    result: dict[str, Any] = response["result"]
    return result


@pytest.mark.django_db
class TestServer:
    """The ops server speaks the shared protocol under its own name."""

    def test_lists_only_ops_tools(self) -> None:
        """tools/list names the ops tools and none of the public ones."""
        response = protocol.dispatch(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, OPS
        )
        assert response is not None
        names = {tool["name"] for tool in response["result"]["tools"]}
        assert names == set(ops_tools.OPS_TOOLS)
        assert "get_current_conditions" not in names

    def test_initialize_names_the_server(self) -> None:
        """serverInfo carries the ops server's name."""
        response = protocol.dispatch(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, OPS
        )
        assert response is not None
        assert response["result"]["serverInfo"]["name"] == "snowdesk-ops"

    def test_has_no_views(self) -> None:
        """resources/list is empty: the ops server ships no MCP Apps views."""
        response = protocol.dispatch(
            {"jsonrpc": "2.0", "id": 1, "method": "resources/list"}, OPS
        )
        assert response is not None
        assert response["result"]["resources"] == []

    def test_public_server_cannot_call_an_ops_tool(self) -> None:
        """The public endpoint's dispatcher does not know the ops tools."""
        response = protocol.dispatch(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "list_command_runs", "arguments": {}},
            }
        )
        assert response is not None
        assert response["error"]["code"] == protocol.INVALID_PARAMS


@pytest.mark.django_db
class TestListCommands:
    """list_commands: what has run, and what never has."""

    def test_counts_and_last_run(self) -> None:
        """Each command reports its runs, commit runs and newest run."""
        now = timezone.now()
        CommandRunFactory.create(started_at=now - dt.timedelta(hours=2))
        CommandRunFactory.create(
            started_at=now - dt.timedelta(hours=1), mode=CommandRun.MODE.DRY_RUN
        )

        result = ops_tools.list_commands()

        [entry] = result["commands"]
        assert entry["command"] == "rebuild_render_models"
        assert entry["runs"] == 2
        assert entry["commit_runs"] == 1
        assert entry["last_run"]["mode"] == CommandRun.MODE.DRY_RUN

    def test_never_run_lists_project_commands_only(self) -> None:
        """A project command with no row is never_run; Django's own are not."""
        CommandRunFactory.create()

        result = ops_tools.list_commands()

        assert "fetch_bulletins" in result["never_run"]
        assert "rebuild_render_models" not in result["never_run"]
        assert "migrate" not in result["never_run"]


@pytest.mark.django_db
class TestListCommandRuns:
    """list_command_runs: filters, ordering and the limit."""

    def test_filters_combine(self) -> None:
        """Only runs matching every filter are returned."""
        CommandRunFactory.create(status=CommandRun.STATUS.FAILED, release="44")
        wanted = CommandRunFactory.create(status=CommandRun.STATUS.FAILED, release="45")
        CommandRunFactory.create(release="45")

        result = _call("list_command_runs", {"status": "failed", "release": "45"})

        runs = result["structuredContent"]["runs"]
        assert [run["id"] for run in runs] == [str(wanted.uuid)]

    def test_git_sha_prefix_and_since(self) -> None:
        """A SHA prefix matches, and since drops earlier days."""
        old = timezone.now() - dt.timedelta(days=10)
        CommandRunFactory.create(git_sha="abcdef1234", started_at=old)
        recent = CommandRunFactory.create(git_sha="abcdef1234")

        since = (timezone.now() - dt.timedelta(days=1)).date().isoformat()
        result = ops_tools._handle_list_command_runs(
            {"git_sha": "abcdef1", "since": since}
        )

        assert [run["id"] for run in result["runs"]] == [str(recent.uuid)]

    def test_newest_first_and_limited(self) -> None:
        """Rows come newest first, capped by limit, with the full total."""
        now = timezone.now()
        runs = [
            CommandRunFactory.create(started_at=now - dt.timedelta(minutes=i))
            for i in range(3)
        ]

        result = ops_tools.list_command_runs(limit=2)

        assert result["total"] == 3
        assert [run["id"] for run in result["runs"]] == [
            str(runs[0].uuid),
            str(runs[1].uuid),
        ]

    @pytest.mark.parametrize(
        "arguments",
        [
            {"status": "BOGUS"},
            {"limit": 0},
            {"limit": True},
            {"git_sha": "abc"},
            {"command": 7},
            {"since": "yesterday"},
        ],
    )
    def test_bad_arguments_are_tool_errors(self, arguments: dict[str, Any]) -> None:
        """A bad argument is reported as a tool error, not a protocol one."""
        assert _call("list_command_runs", arguments)["isError"] is True

    def test_limit_is_clamped(self) -> None:
        """A limit over the ceiling is clamped rather than refused."""
        assert ops_tools._limit({"limit": 10_000}) == ops_tools.MAX_LIMIT


@pytest.mark.django_db
class TestGetCommandRun:
    """get_command_run: the full record, with children."""

    def test_full_record_with_children(self) -> None:
        """Output, traceback and the runs it started are returned."""
        parent = CommandRunFactory.create(
            output_tail="done\n", error="Traceback …", host="web-1"
        )
        child = CommandRunFactory.create(command="fetch_weather", parent=parent)

        result = _call("get_command_run", {"run_id": str(parent.uuid)})

        record = result["structuredContent"]
        assert record["output_tail"] == "done\n"
        assert record["error"] == "Traceback …"
        assert record["host"] == "web-1"
        assert [c["id"] for c in record["children"]] == [str(child.uuid)]
        assert record["parent_id"] is None

    def test_child_names_its_parent(self) -> None:
        """A nested run carries its parent's id."""
        parent = CommandRunFactory.create()
        child = CommandRunFactory.create(parent=parent)

        assert ops_tools.get_command_run(str(child.uuid))["parent_id"] == str(
            parent.uuid
        )

    @pytest.mark.parametrize("run_id", ["not-a-uuid", "", None])
    def test_bad_id(self, run_id: str | None) -> None:
        """A missing or malformed id is a tool error."""
        assert _call("get_command_run", {"run_id": run_id})["isError"] is True

    def test_unknown_id(self) -> None:
        """A well-formed id that names no run is a tool error."""
        result = _call(
            "get_command_run", {"run_id": str(CommandRunFactory.build().uuid)}
        )
        assert result["isError"] is True


@pytest.mark.django_db
class TestCommandHistory:
    """command_history: runs grouped by build."""

    @override_settings(RELEASE_VERSION="sha-current")
    def test_committed_on_current_build(self) -> None:
        """A successful commit run on the current SHA reads as committed."""
        now = timezone.now()
        CommandRunFactory.create(git_sha="sha-old", release="44")
        CommandRunFactory.create(
            git_sha="sha-current",
            mode=CommandRun.MODE.DRY_RUN,
            started_at=now - dt.timedelta(minutes=5),
            counts={"relinked": 3},
        )
        CommandRunFactory.create(git_sha="sha-current", counts={"relinked": 3})

        result = ops_tools.command_history("rebuild_render_models")

        assert result["committed_on_current_build"] is True
        current = next(b for b in result["builds"] if b["git_sha"] == "sha-current")
        assert current["runs"] == 2
        assert current["last_dry_run"]["counts"] == current["last_commit_run"]["counts"]

    @override_settings(RELEASE_VERSION="sha-current")
    def test_failed_commit_is_not_committed(self) -> None:
        """A failed commit run on the current build does not count."""
        CommandRunFactory.create(
            git_sha="sha-current", status=CommandRun.STATUS.FAILED, exit_code=1
        )

        result = ops_tools.command_history("rebuild_render_models")

        assert result["committed_on_current_build"] is False
        assert "no successful commit" in result["summary"]

    def test_never_run_is_a_tool_error(self) -> None:
        """A command with no rows is a tool error naming list_commands."""
        result = _call("command_history", {"command": "fetch_weather"})
        assert result["isError"] is True
        assert "list_commands" in result["content"][0]["text"]

    def test_command_is_required(self) -> None:
        """No command is a tool error."""
        assert _call("command_history", {})["isError"] is True


@pytest.mark.django_db
class TestBuildInfo:
    """build_info: identity, timing and migrations."""

    @override_settings(
        RELEASE_VERSION="abcdef1234567890",
        APP_RELEASE="45",
        APP_RELEASED_AT="2026-10-22T09:00:00+00:00",
        APP_BOOTED_AT="2026-10-22T09:05:00+00:00",
    )
    def test_reports_release_and_its_time(self) -> None:
        """The release, its timestamp and the boot time are all reported."""
        result = _call("build_info")["structuredContent"]

        assert result["release"] == "45"
        assert result["released_at"] == "2026-10-22T09:00:00+00:00"
        assert result["booted_at"] == "2026-10-22T09:05:00+00:00"
        assert result["unapplied_count"] == 0
        assert result["summary"].startswith("Release 45 (abcdef1) released")

    def test_reports_unapplied_migrations(self) -> None:
        """A pending migration is named."""
        with patch.object(
            ops_tools,
            "_migration_state",
            return_value={"unapplied": ["core.0010_x"], "unapplied_count": 1},
        ):
            result = ops_tools.build_info()

        assert result["unapplied"] == ["core.0010_x"]


@pytest.mark.django_db
class TestIngestStatus:
    """ingest_status: per-provider freshness and the fetch's health."""

    def test_per_provider_freshness(self) -> None:
        """Hours since issue is measured from the newest bulletin."""
        now = dt.datetime(2026, 10, 22, 12, tzinfo=UTC)
        BulletinFactory.create(
            source=Bulletin.Source.SLF, issued_at=now - dt.timedelta(hours=6)
        )
        PipelineRunFactory.create(status=PipelineRun.Status.FAILED, started_at=now)
        CommandRunFactory.create(command="fetch_bulletins")

        result = ops_tools.ingest_status(now=now)

        slf = next(p for p in result["providers"] if p["source"] == "SLF")
        assert slf["hours_since_issue"] == 6.0
        albina = next(p for p in result["providers"] if p["source"] == "ALBINA")
        assert albina["bulletins"] == 0
        assert albina["hours_since_issue"] is None
        assert result["last_fetch"]["command"] == "fetch_bulletins"
        assert result["pipeline_runs_24h"][PipelineRun.Status.FAILED] == 1
        assert result["summary"].startswith("Stalest provider SLF")

    def test_partial_runs_are_counted_and_named(self) -> None:
        """SNOW-1228: a run with failed records is PARTIAL, and the summary says so."""
        now = dt.datetime(2026, 10, 22, 12, tzinfo=UTC)
        BulletinFactory.create(
            source=Bulletin.Source.SLF, issued_at=now - dt.timedelta(hours=1)
        )
        PipelineRunFactory.create(
            status=PipelineRun.Status.PARTIAL, records_failed=3, started_at=now
        )
        PipelineRunFactory.create(status=PipelineRun.Status.PARTIAL, started_at=now)
        PipelineRunFactory.create(status=PipelineRun.Status.SUCCESS, started_at=now)

        result = ops_tools.ingest_status(now=now)

        assert result["pipeline_runs_24h"][PipelineRun.Status.PARTIAL] == 2
        assert result["pipeline_runs_24h"][PipelineRun.Status.SUCCESS] == 1
        assert "0 failed and 2 partial pipeline run(s) in 24h" in result["summary"]

    def test_empty(self) -> None:
        """With nothing stored the summary says so."""
        result = ops_tools.ingest_status()
        assert result["summary"] == "No bulletins stored."
        assert result["last_fetch"] is None


@pytest.mark.django_db
class TestBulletinCoverage:
    """bulletin_coverage: rated versus expected regions per provider."""

    def test_missing_regions_are_named(self) -> None:
        """An unrated or no_rating region is missing; a rated one is not."""
        day = dt.date(2026, 1, 15)
        major = MajorRegionFactory.create(prefix="CH-4", country="CH")
        sub = SubRegionFactory.create(prefix="CH-41", major=major)
        rated = MicroRegionFactory.create(region_id="CH-4111", subregion=sub)
        no_rating = MicroRegionFactory.create(region_id="CH-4112", subregion=sub)
        MicroRegionFactory.create(region_id="CH-4113", subregion=sub)
        RegionDayRatingFactory.create(region=rated, date=day)
        RegionDayRatingFactory.create(
            region=no_rating,
            date=day,
            min_rating=RegionDayRating.Rating.NO_RATING,
            max_rating=RegionDayRating.Rating.NO_RATING,
        )

        result = _call("bulletin_coverage", {"date": "2026-01-15"})["structuredContent"]

        slf = next(p for p in result["providers"] if p["source"] == "SLF")
        assert (slf["expected"], slf["rated"]) == (3, 1)
        assert slf["missing"] == ["CH-4112", "CH-4113"]
        assert "SLF 1/3 rated" in result["summary"]

    def test_a_split_region_is_not_expected(self) -> None:
        """SNOW-1458: a region replaced by finer ones is not reported missing."""
        day = dt.date(2026, 12, 13)
        major = MajorRegionFactory.create(prefix="AT-03", country="AT")
        sub = SubRegionFactory.create(prefix="AT-03-01", major=major)
        MicroRegionFactory.create(region_id="AT-03-01", subregion=sub)
        first = MicroRegionFactory.create(region_id="AT-03-01-01", subregion=sub)
        second = MicroRegionFactory.create(region_id="AT-03-01-02", subregion=sub)
        RegionDayRatingFactory.create(region=first, date=day)
        RegionDayRatingFactory.create(region=second, date=day)

        result = ops_tools.bulletin_coverage(day)

        albina = next(p for p in result["providers"] if p["source"] == "ALBINA")
        assert (albina["expected"], albina["rated"]) == (2, 2)
        assert albina["missing"] == []

    def test_full_coverage(self) -> None:
        """No regions means nothing is missing."""
        result = ops_tools.bulletin_coverage(dt.date(2026, 1, 15))
        assert "every provider" in result["summary"]


@pytest.mark.django_db
class TestWeatherFreshness:
    """weather_freshness: today's row per active location."""

    def test_counts_missing(self) -> None:
        """An active location without today's row is missing."""
        today = timezone.localdate()
        fresh = ResortLocationFactory.create().location
        ResortLocationFactory.create()
        WeatherFactory.create(location=fresh, observed_on=today)

        result = ops_tools.weather_freshness(today=today)

        assert (result["active_locations"], result["with_today"]) == (2, 1)
        assert result["missing_today"] == 1


@pytest.mark.django_db
class TestStormCandidates:
    """storm_candidates: the storms detect_storms found (SNOW-1642)."""

    TODAY = dt.date(2026, 12, 10)

    def test_shape(self) -> None:
        """A row carries its window, pattern, N of M and regions."""
        StormCandidateFactory.create(
            forecast_on=self.TODAY,
            first_day=dt.date(2026, 12, 11),
            last_day=dt.date(2026, 12, 12),
            runs_seen=2,
            countries=["AT", "CH"],
        )
        result = ops_tools.storm_candidates(today=self.TODAY)
        [row] = result["candidates"]
        assert row["countries"] == ["AT", "CH"]
        assert "country" not in row
        assert (row["run"], row["first_day"], row["last_day"]) == (
            "2026-12-10",
            "2026-12-11",
            "2026-12-12",
        )
        assert (row["pattern"], row["pattern_label"]) == ("NORDSTAU", "Nordstau")
        assert row["confirmed"] is True
        assert row["resorts"] == "18 of 41 resorts"
        assert row["regions"] == [
            {"region_id": "CH-4115", "name": "Obergoms", "count": 18}
        ]
        assert result["summary"] == "1 storm candidate(s) in the runs since 2026-12-04."

    def test_filters(self) -> None:
        """country, confirmed_only and days each narrow the list."""
        StormCandidateFactory.create(forecast_on=self.TODAY, runs_seen=2)
        StormCandidateFactory.create(
            countries=["AT", "IT"],
            forecast_on=self.TODAY,
            first_day=self.TODAY + dt.timedelta(days=3),
        )
        StormCandidateFactory.create(forecast_on=self.TODAY - dt.timedelta(days=3))

        def count(**kwargs: Any) -> int:
            result = ops_tools.storm_candidates(today=self.TODAY, **kwargs)
            return int(result["total"])

        assert count() == 3
        assert count(country="at") == 1
        assert count(country="IT") == 1
        assert count(country="FR") == 0
        assert count(confirmed_only=True) == 1
        assert count(days=3) == 2

    def test_the_country_filter_applies_before_the_limit(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """SNOW-1694: the limit keeps matches only, and total counts them all."""
        monkeypatch.setattr(ops_tools, "MAX_LIMIT", 2)
        for lead in range(1, 4):
            StormCandidateFactory.create(
                forecast_on=self.TODAY - dt.timedelta(days=lead), countries=["CH"]
            )
        for lead in range(1, 4):
            StormCandidateFactory.create(
                forecast_on=self.TODAY - dt.timedelta(days=lead),
                first_day=self.TODAY + dt.timedelta(days=lead),
                countries=["AT", "CH"],
            )
        result = ops_tools.storm_candidates(today=self.TODAY, country="AT")
        assert result["total"] == 3
        assert len(result["candidates"]) == 2
        assert all("AT" in row["countries"] for row in result["candidates"])
        assert result["summary"].startswith("3 storm candidate(s) in AT ")

    def test_through_the_dispatcher(self) -> None:
        """The handler validates its arguments."""
        StormCandidateFactory.create(countries=["AT"])
        result = _call("storm_candidates", {"country": "AT", "days": 500})
        assert result["structuredContent"]["total"] == 1
        for bad in ({"country": "AUT"}, {"confirmed_only": "yes"}, {"days": 0}):
            assert _call("storm_candidates", bad)["isError"] is True


@pytest.mark.django_db
class TestFronts:
    """fronts: the fronts detect_fronts found, with their storms (SNOW-1676)."""

    RUN = dt.date(2026, 12, 18)
    LINK = "approximate: same run, same day, shared country"

    def _front(self, day: int, hour: int = 12, **kwargs: Any) -> Any:
        """A front of the run ending at ``hour`` UTC, ``day`` days after it."""
        return FrontFactory.create(
            forecast_on=kwargs.pop("forecast_on", self.RUN),
            valid_to=dt.datetime.combine(
                self.RUN + dt.timedelta(days=day), dt.time(hour), tzinfo=UTC
            ),
            **kwargs,
        )

    def test_shape_and_the_approximate_storm_link(self) -> None:
        """A front lists its matching storm under the caveat; one with none, []."""
        FrontRunFactory.create(forecast_on=self.RUN)
        StormCandidateFactory.create(
            forecast_on=self.RUN,
            first_day=self.RUN + dt.timedelta(days=1),
            last_day=self.RUN + dt.timedelta(days=2),
            countries=["AT", "CH"],
        )
        self._front(1, countries=["CH"])
        self._front(5, countries=["CH"])
        result = ops_tools.fronts()
        assert result["run"] == "2026-12-18"
        crossing, alone = result["fronts"]
        assert (crossing["kind"], crossing["kind_label"]) == ("COLD", "Cold")
        assert crossing["valid_from"] == "2026-12-19T06:00:00+00:00"
        assert crossing["valid_to"] == "2026-12-19T12:00:00+00:00"
        assert crossing["point_count"] == len(crossing["points"]) == 3
        assert crossing["direction_deg"] == 110.0
        assert crossing["storm_link"] == self.LINK
        assert crossing["matching_storms"] == [
            {
                "countries": ["AT", "CH"],
                "first_day": "2026-12-19",
                "last_day": "2026-12-20",
                "pattern": "NORDSTAU",
                "pattern_label": "Nordstau",
            }
        ]
        assert alone["storm_link"] == self.LINK
        assert alone["matching_storms"] == []
        assert result["summary"] == "2 front(s) in the 2026-12-18 run."

    def test_filters(self) -> None:
        """day, kind and country each narrow the list; day picks the run."""
        FrontRunFactory.create(forecast_on=self.RUN)
        FrontRunFactory.create(forecast_on=self.RUN - dt.timedelta(days=1))
        self._front(1, countries=["CH"])
        self._front(1, kind="WARM", countries=["AT", "IT"])
        self._front(2, countries=["FR"])
        self._front(0, forecast_on=self.RUN - dt.timedelta(days=1))

        def count(**kwargs: Any) -> int:
            return int(ops_tools.fronts(**kwargs)["total"])

        assert count() == 3
        assert count(day=self.RUN + dt.timedelta(days=1)) == 2
        assert count(kind="WARM") == 1
        assert count(country="it") == 1
        assert count(country="CH", kind="WARM") == 0
        older = ops_tools.fronts(day=self.RUN - dt.timedelta(days=1))
        assert older["run"] == "2026-12-17"
        assert older["total"] == 0  # its front ends on the 18th
        assert ops_tools.fronts(day=self.RUN)["run"] == "2026-12-18"
        summary = ops_tools.fronts(
            day=self.RUN + dt.timedelta(days=1), kind="WARM", country="AT"
        )["summary"]
        assert summary == (
            "1 warm front(s) crossing AT ending on 2026-12-19 in the 2026-12-18 run."
        )

    def test_no_run_yet(self) -> None:
        """Nothing reconciled: an empty answer that says so."""
        assert ops_tools.fronts()["summary"] == "No front run recorded."
        assert ops_tools.fronts(day=self.RUN)["fronts"] == []

    def test_through_the_dispatcher(self) -> None:
        """The handler validates its arguments."""
        FrontRunFactory.create(forecast_on=self.RUN)
        self._front(1, countries=["AT"])
        result = _call("fronts", {"country": "AT", "kind": "cold", "day": "2026-12-19"})
        assert result["structuredContent"]["total"] == 1
        for bad in ({"country": "AUT"}, {"kind": "SQUALL"}, {"day": "soon"}):
            assert _call("fronts", bad)["isError"] is True

    def test_a_storm_row_summarises_its_fronts(self) -> None:
        """storm_candidates: each storm counts its fronts by kind, under the caveat."""
        storm = StormCandidateFactory.create(
            forecast_on=self.RUN,
            first_day=self.RUN + dt.timedelta(days=1),
            last_day=self.RUN + dt.timedelta(days=1),
            countries=["CH"],
        )
        self._front(1, countries=["CH"])
        self._front(1, hour=18, kind="WARM", countries=["AT", "CH"])
        self._front(1, countries=["FR"])
        [row] = ops_tools.storm_candidates(today=self.RUN)["candidates"]
        assert row["fronts"] == {
            "link": self.LINK,
            "total": 2,
            "by_kind": {"WARM": 1, "COLD": 1, "OCCLUDED": 0},
        }
        storm.first_day = storm.last_day = self.RUN + dt.timedelta(days=3)
        storm.save()
        [row] = ops_tools.storm_candidates(today=self.RUN)["candidates"]
        assert row["fronts"]["total"] == 0


@pytest.mark.django_db
class TestStormGridForecast:
    """storm_grid_forecast: one run's day at every grid point (SNOW-1654)."""

    RUN = dt.date(2026, 12, 10)
    FRIDAY = dt.date(2026, 12, 11)

    def _record(
        self,
        point: GridPoint,
        snow: float,
        *,
        run: dt.date | None = None,
        day: dt.date | None = None,
        **kwargs: Any,
    ) -> ForecastRecord:
        """Return a live grid record of ``snow`` cm for ``point``."""
        return ForecastRecordFactory.create(
            location=None,
            grid_point=point,
            forecast_on=run or self.RUN,
            observed_on=day or self.FRIDAY,
            snowfall_cm=snow,
            **kwargs,
        )

    def test_defaults_to_todays_run_and_tomorrow(self) -> None:
        """With no arguments: today's run, the day after, every column."""
        point = GridPointFactory.create(latitude=46.87, longitude=9.01)
        self._record(
            point,
            31.24,
            freezing_level_min_m=1650.4,
            temperature_min_c=-12.26,
            gust_max_kmh=70.2,
            wind_direction_700_deg=308.0,
            wind_speed_700_kmh=55.0,
            rain_mm=0.0,
            temperature_max_c=2.46,
            freezing_level_max_m=2810.6,
        )
        result = ops_tools.storm_grid_forecast(today=self.RUN)
        assert (result["run"], result["day"]) == ("2026-12-10", "2026-12-11")
        assert result["columns"] == list(ops_tools.GRID_COLUMNS)
        assert result["points"] == [
            [
                46.87,
                9.01,
                2250.0,
                "CH",
                31.2,
                1650.0,
                -12.3,
                70.0,
                308.0,
                55.0,
                0.0,
                2.5,
                2811.0,
            ]
        ]
        row = dict(zip(result["columns"], result["points"][0], strict=True))
        assert (row["temperature_max_c"], row["freezing_level_max_m"]) == (
            2.5,
            2811.0,
        )
        assert result["countries"] == {
            "CH": {"significant": 1, "total": 1, "share": 1.0}
        }
        assert result["summary"] == (
            "1 grid point(s), 2026-12-10 run, 2026-12-11. At 10 cm or more: CH 1 of 1."
        )

    def test_points_come_in_grid_point_order(self) -> None:
        """Rows follow the grid points' ids, whatever order records came in."""
        first, second = GridPointFactory.create(), GridPointFactory.create()
        self._record(second, 2.0)
        self._record(first, 1.0)
        result = ops_tools.storm_grid_forecast(run=self.RUN)
        assert [row[4] for row in result["points"]] == [1.0, 2.0]

    def test_a_null_figure_stays_null(self) -> None:
        """A missing figure is None, not zero."""
        self._record(
            GridPointFactory.create(),
            4.0,
            freezing_level_min_m=None,
            wind_direction_700_deg=None,
            temperature_max_c=None,
            freezing_level_max_m=None,
        )
        [row] = ops_tools.storm_grid_forecast(run=self.RUN)["points"]
        assert (row[5], row[8], row[11], row[12]) == (None, None, None, None)

    def test_run_and_day_are_honoured(self) -> None:
        """Another run or day is not mixed in."""
        point = GridPointFactory.create()
        self._record(point, 5.0)
        self._record(point, 9.0, day=dt.date(2026, 12, 12))
        self._record(point, 7.0, run=dt.date(2026, 12, 9))
        result = ops_tools.storm_grid_forecast(run=self.RUN, day=dt.date(2026, 12, 12))
        assert [row[4] for row in result["points"]] == [9.0]

    def test_country_filters_case_insensitively(self) -> None:
        """country keeps only its points and its own tally."""
        self._record(GridPointFactory.create(), 12.0)
        self._record(GridPointFactory.create(country="AT"), 12.0)
        result = ops_tools.storm_grid_forecast(run=self.RUN, country="at")
        assert [row[3] for row in result["points"]] == ["AT"]
        assert list(result["countries"]) == ["AT"]
        assert " in AT" in result["summary"]

    def test_min_snow_drops_points_but_not_the_share(self) -> None:
        """The share is the detector's, counted before min_snow_cm filters."""
        for snow in (2.0, 11.0, 25.0, 40.0):
            self._record(GridPointFactory.create(), snow)
        result = ops_tools.storm_grid_forecast(run=self.RUN, min_snow_cm=20)
        assert [row[4] for row in result["points"]] == [25.0, 40.0]
        assert result["countries"]["CH"] == {
            "significant": 3,
            "total": 4,
            "share": 0.75,
        }

    @override_settings(STORM_POINT_SNOW_CM=30.0)
    def test_share_follows_the_detector_setting(self) -> None:
        """A point counts at STORM_POINT_SNOW_CM, over all the country's points."""
        self._record(GridPointFactory.create(), 25.0)
        self._record(GridPointFactory.create(), 35.0)
        GridPointFactory.create()  # no record this run, still in the total
        result = ops_tools.storm_grid_forecast(run=self.RUN)
        assert result["countries"]["CH"] == {
            "significant": 1,
            "total": 3,
            "share": 0.333,
        }

    def test_location_and_backfill_records_are_left_out(self) -> None:
        """Only live records of grid points are read."""
        ForecastRecordFactory.create(forecast_on=self.RUN, observed_on=self.FRIDAY)
        self._record(
            GridPointFactory.create(), 20.0, source=ForecastRecord.Source.BACKFILL
        )
        result = ops_tools.storm_grid_forecast(run=self.RUN)
        assert result["points"] == []
        assert "hasn't landed" in result["summary"]

    def test_an_empty_run_says_it_has_not_landed(self) -> None:
        """No records: empty lists and a summary that says why."""
        GridPointFactory.create()
        result = ops_tools.storm_grid_forecast(run=self.RUN)
        assert (result["points"], result["countries"]) == ([], {})
        assert result["summary"] == (
            "No grid records for the 2026-12-10 run on 2026-12-11: "
            "the grid run hasn't landed."
        )

    def test_through_the_dispatcher(self) -> None:
        """The handler parses dates and filters."""
        self._record(GridPointFactory.create(), 12.0)
        result = _call(
            "storm_grid_forecast",
            {"run": "2026-12-10", "day": "2026-12-11", "min_snow_cm": 10},
        )
        assert len(result["structuredContent"]["points"]) == 1

    @pytest.mark.parametrize(
        "bad",
        [
            {"run": "10 Dec"},
            {"run": "2026-12-10", "day": "2026-12-17"},
            {"run": "2026-12-10", "day": "2026-12-09"},
            {"country": "AUT"},
            {"min_snow_cm": -1},
            {"min_snow_cm": "lots"},
            {"min_snow_cm": True},
        ],
    )
    def test_bad_arguments_are_refused(self, bad: dict[str, Any]) -> None:
        """Each invalid argument is a tool error, not a crash."""
        assert _call("storm_grid_forecast", bad)["isError"] is True

    def test_is_listed(self) -> None:
        """The ops server offers it."""
        assert "storm_grid_forecast" in ops_tools.OPS_TOOLS


@pytest.mark.django_db
class TestForecastCheck:
    """forecast_check: a day's measured new snow beside its forecasts (SNOW-1782)."""

    DAY = dt.date(2026, 12, 25)

    def _forecast(self, lead: int, snow: float | None, **owner: Any) -> None:
        """Record a live forecast of ``snow`` cm for DAY made ``lead`` days before."""
        ForecastRecordFactory.create(
            forecast_on=self.DAY - dt.timedelta(days=lead),
            observed_on=self.DAY,
            snowfall_cm=snow,
            **owner,
        )

    def test_pairs_measured_snow_with_leads_through_the_linked_location(self) -> None:
        """A linked station reads its weather point's records, leads 0 to 6."""
        place = LocationFactory.create(name="Weissfluhjoch")
        station = SnowStationFactory.create(
            code="SLF2", label="Weissfluhjoch", elevation_m=2549.6, location=place
        )
        SnowStationDayFactory.create(
            station=station, day=self.DAY, new_snow_cm=9.74, snow_depth_cm=64.0
        )
        for lead, snow in ((0, 8.14), (1, 14.7), (3, 3.8), (4, 0.0)):
            self._forecast(lead, snow, location=place)
        self._forecast(5, 99.0, location=place, source=ForecastRecord.Source.BACKFILL)
        result = ops_tools.forecast_check(self.DAY)
        assert (result["day"], result["country"]) == ("2026-12-25", "CH")
        assert result["stations"] == [
            {
                "network": "IMIS",
                "code": "SLF2",
                "label": "Weissfluhjoch",
                "elevation_m": 2550,
                "new_snow_cm": 9.7,
                "snow_depth_cm": 64.0,
                "forecast_from": {
                    "kind": "location",
                    "location_id": place.pk,
                    "label": "Weissfluhjoch",
                },
                "leads": {
                    "0": 8.1,
                    "1": 14.7,
                    "2": None,
                    "3": 3.8,
                    "4": 0.0,
                    "5": None,
                    "6": None,
                },
            }
        ]
        assert result["totals"]["1"] == {
            "forecast_cm": 14.7,
            "measured_cm": 9.7,
            "stations": 1,
        }
        assert "forecast 14.7 cm, measured 9.7 cm" in result["summary"]

    def test_an_unlinked_station_falls_back_to_the_nearest_grid_point(self) -> None:
        """With no weather point, the nearest same-country grid point, with its distance."""
        station = SnowStationFactory.create(latitude=46.0, longitude=7.0, location=None)
        SnowStationDayFactory.create(station=station, day=self.DAY)
        near = GridPointFactory.create(latitude=46.09, longitude=7.0)
        GridPointFactory.create(latitude=46.5, longitude=7.0)
        GridPointFactory.create(latitude=46.0, longitude=7.001, country="IT")
        self._forecast(2, 20.0, location=None, grid_point=near)
        [row] = ops_tools.forecast_check(self.DAY)["stations"]
        assert row["forecast_from"] == {
            "kind": "grid_point",
            "grid_point_id": near.pk,
            "distance_km": 10.0,
        }
        assert row["leads"]["2"] == 20.0
        assert row["leads"]["1"] is None

    def test_no_forecast_source_gives_nulls(self) -> None:
        """No link and no grid point in the country: every lead is null."""
        SnowStationDayFactory.create(
            station=SnowStationFactory.create(location=None), day=self.DAY
        )
        [row] = ops_tools.forecast_check(self.DAY)["stations"]
        assert row["forecast_from"] is None
        assert set(row["leads"].values()) == {None}

    def test_totals_count_only_pairs_with_both_figures(self) -> None:
        """A null measurement or a null forecast leaves the station out of a lead's total."""
        places = [LocationFactory.create() for _ in range(3)]
        measured = (10.0, None, 4.0)
        for n, (place, snow) in enumerate(zip(places, measured, strict=True)):
            SnowStationDayFactory.create(
                station=SnowStationFactory.create(code=f"S{n}", location=place),
                day=self.DAY,
                new_snow_cm=snow,
            )
        self._forecast(1, 12.0, location=places[0])
        self._forecast(1, 30.0, location=places[1])
        self._forecast(1, None, location=places[2])
        self._forecast(0, 5.0, location=places[2])
        totals = ops_tools.forecast_check(self.DAY)["totals"]
        assert totals["1"] == {"forecast_cm": 12.0, "measured_cm": 10.0, "stations": 1}
        assert totals["0"] == {"forecast_cm": 5.0, "measured_cm": 4.0, "stations": 1}
        assert totals["6"] == {"forecast_cm": 0.0, "measured_cm": 0.0, "stations": 0}

    def test_leaves_out_foreign_and_ridge_stations_and_other_days(self) -> None:
        """Only depth stations in the country, on the day; ordered by network then code."""
        for code, fields in (
            ("WND", {"station_type": "WIND"}),
            ("AUT", {"country": "AT"}),
            ("B", {}),
            ("A", {"network": SnowStation.Network.STUDY_PLOT, "station_type": ""}),
            ("C", {}),
        ):
            SnowStationDayFactory.create(
                station=SnowStationFactory.create(code=code, **fields), day=self.DAY
            )
        SnowStationDayFactory.create(
            station=SnowStation.objects.get(code="C"),
            day=self.DAY - dt.timedelta(days=1),
        )
        result = ops_tools.forecast_check(self.DAY, "ch")
        assert [r["code"] for r in result["stations"]] == ["B", "C", "A"]
        assert ops_tools.forecast_check(self.DAY, "AT")["stations"][0]["code"] == "AUT"

    def test_an_empty_day_says_so(self) -> None:
        """No measured days: an empty list and a plain summary."""
        result = ops_tools.forecast_check(self.DAY)
        assert result["stations"] == []
        assert result["summary"] == "No measured days for CH on 2026-12-25."

    def test_through_the_dispatcher(self) -> None:
        """The handler parses the day and defaults the country."""
        SnowStationDayFactory.create(day=self.DAY)
        result = _call("forecast_check", {"day": "2026-12-25"})
        assert result["structuredContent"]["country"] == "CH"
        assert len(result["structuredContent"]["stations"]) == 1

    @pytest.mark.parametrize(
        "bad", [{}, {"day": "25 Dec"}, {"day": "2026-12-25", "country": "CHE"}]
    )
    def test_bad_arguments_are_refused(self, bad: dict[str, Any]) -> None:
        """A missing or malformed day, or a long country code, is a tool error."""
        assert _call("forecast_check", bad)["isError"] is True

    def test_is_listed(self) -> None:
        """The ops server offers it."""
        assert "forecast_check" in ops_tools.OPS_TOOLS


@pytest.mark.django_db
class TestLocationEstateHealth:
    """location_estate_health: the fill commands' outstanding work."""

    def test_gaps(self) -> None:
        """Missing elevation, missing address and orphans are counted."""
        LocationFactory.create(anonymous=True)
        LocationFactory.create(elevation_m=2000.0, what3words="a.b.c")

        result = _call("location_estate_health")["structuredContent"]

        assert result["total"] == 2
        assert result["missing_elevation"] == 1
        assert result["missing_what3words"] == 1
        assert result["orphaned"] == 1


@pytest.mark.django_db
class TestFeatureFlags:
    """feature_flags: live targeting and drift from the manifest."""

    def test_drift(self) -> None:
        """A rogue flag and a deleted manifest flag are both reported."""
        Flag.objects.filter(name="sync_log").delete()
        Flag.objects.create(name="rogue_flag", everyone=True, note="")

        result = _call("feature_flags")["structuredContent"]

        assert "rogue_flag" in result["not_in_manifest"]
        assert "sync_log" in result["missing_from_db"]
        rogue = next(f for f in result["flags"] if f["name"] == "rogue_flag")
        assert rogue["everyone"] is True

    def test_switches_samples_and_recent_changes(self) -> None:
        """Switch notes, sample percents and the admin-log tail are returned."""
        Switch.objects.update_or_create(
            name="schedule_backfill_weather", defaults={"active": True}
        )
        Sample.objects.create(name="half", percent=50, note="a coin")
        ops_tools.set_switch(
            "schedule_backfill_weather", "off", "cut-over", UserFactory.create()
        )

        result = _call("feature_flags")["structuredContent"]

        switch = next(
            s for s in result["switches"] if s["name"] == "schedule_backfill_weather"
        )
        assert switch["active"] is False
        assert "note" in switch
        assert result["samples"] == [
            {"name": "half", "percent": 50.0, "note": "a coin"}
        ]
        latest = result["recent_changes"][0]
        assert latest["kind"] == "switch"
        assert latest["name"] == "schedule_backfill_weather"
        assert "cut-over" in latest["change"]
        assert "1 sample(s)" in result["summary"]


def _write(name: str, arguments: dict[str, Any], actor: Any = None) -> dict[str, Any]:
    """Call a writing ops tool through the dispatcher with ``actor`` bound.

    Args:
        name: The tool name.
        arguments: The tool's arguments.
        actor: The user bound to the server, as the view binds it.

    Returns:
        The ``CallToolResult``.

    """
    response = protocol.dispatch(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
        OPS._replace(actor=actor),
    )
    assert response is not None
    result: dict[str, Any] = response["result"]
    return result


@pytest.mark.django_db
class TestSetSwitch:
    """set_switch: turn an existing switch on or off, audited."""

    @pytest.fixture
    def switch(self) -> Switch:
        """The backfill schedule switch, on."""
        Switch.objects.update_or_create(
            name="schedule_backfill_weather", defaults={"active": True}
        )
        switch: Switch = Switch.objects.get(name="schedule_backfill_weather")
        return switch

    def test_turns_off_and_audits(self, switch: Switch) -> None:
        """The switch flips, and the admin log names who, what and why."""
        staff = UserFactory.create()

        result = _write(
            "set_switch",
            {"name": switch.name, "state": "off", "reason": "Reference data cut-over"},
            staff,
        )

        assert result["isError"] is False
        payload = result["structuredContent"]
        assert payload["changed"] is True
        assert payload["previous"] == "on"
        assert (
            payload["summary"]
            == "Switch schedule_backfill_weather turned off (was on)."
        )
        switch.refresh_from_db()
        assert switch.active is False
        entry = LogEntry.objects.get(pk=payload["log_entry_id"])
        assert entry.user == staff
        assert entry.object_id == str(switch.pk)
        assert entry.get_change_message() == (
            "Switch turned off (was on) via the ops MCP server: Reference data cut-over"
        )

    def test_already_in_state_changes_nothing(self, switch: Switch) -> None:
        """Turning on a switch that is on writes no row and no log entry."""
        result = _write(
            "set_switch",
            {"name": switch.name, "state": "on", "reason": "check"},
            UserFactory.create(),
        )["structuredContent"]

        assert result["changed"] is False
        assert result["log_entry_id"] is None
        assert not LogEntry.objects.exists()

    def test_waffle_reads_the_new_state(
        self, switch: Switch, django_capture_on_commit_callbacks: Any
    ) -> None:
        """The cache is flushed on commit, so waffle sees the change at once."""
        from waffle import switch_is_active

        assert switch_is_active(switch.name) is True
        # waffle flushes its cache in an on_commit hook.
        with django_capture_on_commit_callbacks(execute=True):
            ops_tools.set_switch(switch.name, "off", "pause", UserFactory.create())
        assert switch_is_active(switch.name) is False

    def test_unknown_name_never_creates_a_row(self) -> None:
        """A typo is an error, not a new switch."""
        result = _write(
            "set_switch",
            {"name": "schedule_nope", "state": "on", "reason": "typo"},
            UserFactory.create(),
        )

        assert result["isError"] is True
        assert "No switch named 'schedule_nope'" in result["content"][0]["text"]
        assert not Switch.objects.filter(name="schedule_nope").exists()

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            ({"state": "off", "reason": "x"}, "'name' is required"),
            ({"name": "s", "reason": "x"}, "'state' is required"),
            ({"name": "s", "state": "maybe", "reason": "x"}, "'state' must be one of"),
            ({"name": "s", "state": "off"}, "'reason' is required"),
            ({"name": "s", "state": "off", "reason": "  "}, "'reason' is required"),
            ({"name": "s", "state": "off", "reason": "x" * 501}, "at most 500"),
        ],
    )
    def test_requires_name_state_and_reason(
        self, switch: Switch, arguments: dict[str, Any], message: str
    ) -> None:
        """Every argument is required and validated before anything is read."""
        result = _write("set_switch", arguments, UserFactory.create())

        assert result["isError"] is True
        assert message in result["content"][0]["text"]
        switch.refresh_from_db()
        assert switch.active is True

    def test_refused_without_an_actor(self, switch: Switch) -> None:
        """A server with no signed-in user bound cannot write."""
        result = _write(
            "set_switch", {"name": switch.name, "state": "off", "reason": "x"}
        )

        assert result["isError"] is True
        assert "needs a signed-in account" in result["content"][0]["text"]
        switch.refresh_from_db()
        assert switch.active is True


@pytest.mark.django_db
class TestSetFlag:
    """set_flag: on, off or back to its targeting, audited."""

    @pytest.fixture
    def flag(self) -> Flag:
        """A staff-targeted flag with no everyone override."""
        Flag.objects.create(name="ops_test_flag", everyone=None, staff=True)
        flag: Flag = Flag.objects.get(name="ops_test_flag")
        return flag

    @pytest.mark.parametrize(
        ("state", "everyone"), [("on", True), ("off", False), ("targeted", None)]
    )
    def test_each_state(self, flag: Flag, state: str, everyone: bool | None) -> None:
        """Each state writes the matching everyone and only that."""
        flag.everyone = None if state != "targeted" else True
        flag.save()

        result = _write(
            "set_flag",
            {"name": flag.name, "state": state, "reason": "trial"},
            UserFactory.create(),
        )["structuredContent"]

        flag.refresh_from_db()
        assert flag.everyone is everyone
        assert flag.staff is True
        assert result["changed"] is True
        assert LogEntry.objects.filter(pk=result["log_entry_id"]).exists()

    def test_already_in_state_changes_nothing(self, flag: Flag) -> None:
        """Targeted to targeted is a no-op."""
        result = _write(
            "set_flag",
            {"name": flag.name, "state": "targeted", "reason": "check"},
            UserFactory.create(),
        )["structuredContent"]

        assert result["changed"] is False
        assert (
            result["summary"]
            == "Flag ops_test_flag was already targeted; nothing changed."
        )
        assert not LogEntry.objects.exists()

    def test_unknown_name_never_creates_a_row(self) -> None:
        """A typo is an error, not a new flag."""
        result = _write(
            "set_flag",
            {"name": "no_such_flag", "state": "on", "reason": "typo"},
            UserFactory.create(),
        )

        assert result["isError"] is True
        assert not Flag.objects.filter(name="no_such_flag").exists()


def test_write_tools_are_annotated_as_writes() -> None:
    """tools/list marks the setters as writing and leaves the readers bare."""
    response = protocol.dispatch(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, OPS
    )
    assert response is not None
    listed = {tool["name"]: tool for tool in response["result"]["tools"]}
    for name in ("set_switch", "set_flag"):
        assert listed[name]["annotations"]["readOnlyHint"] is False
        assert listed[name]["annotations"]["destructiveHint"] is True
    assert "annotations" not in listed["feature_flags"]


@pytest.mark.django_db
class TestDeployStepsStatus:
    """deploy_steps_status: the release's steps against the register."""

    @pytest.fixture(autouse=True)
    def _release_46(self, settings: Any) -> None:
        """Deploy release 46 for every test in the class."""
        settings.APP_RELEASE = "46"

    @pytest.fixture
    def steps_file(self, tmp_path: Path) -> Path:
        """A DEPLOY_STEPS file as bin/cut-release writes it for v46."""
        path = tmp_path / "DEPLOY_STEPS"
        path.write_text(
            "# Deploy steps for release v46: run each once after production "
            "deploys.\n"
            "# Written by bin/cut-release from the Deploy-Step: trailers.\n"
            "rebuild_render_models --commit\n"
            "fill_what3words --commit\n"
            "fetch_weather --commit\n"
            "rebuild_track_renders --commit\n"
            "no_such_command --commit\n"
        )
        return path

    def test_each_state(self, steps_file: Path) -> None:
        """Done, failed, rehearsed, pending and unknown are told apart."""
        CommandRunFactory.create(release="46")
        CommandRunFactory.create(
            command="fill_what3words",
            release="46",
            status=CommandRun.STATUS.PARTIAL,
            exit_code=1,
        )
        CommandRunFactory.create(
            command="fetch_weather", release="46", mode=CommandRun.MODE.DRY_RUN
        )
        # Committed on the previous release: rehearsed, not done here.
        CommandRunFactory.create(command="rebuild_track_renders", release="45")

        result = ops_tools.deploy_steps_status(steps_file)

        states = {entry["command"]: entry["state"] for entry in result["steps"]}
        assert states == {
            "rebuild_render_models": "DONE",
            "fill_what3words": "FAILED",
            "fetch_weather": "DRY_RUN_ONLY",
            "rebuild_track_renders": "PENDING",
            "no_such_command": "UNKNOWN_COMMAND",
        }
        assert result["outstanding"] == 4
        assert result["summary"] == "Release 46: 1/5 deploy step(s) done."

    def test_a_later_success_outranks_an_earlier_failure(
        self, steps_file: Path
    ) -> None:
        """A retry that succeeded makes the step done."""
        now = timezone.now()
        CommandRunFactory.create(
            release="46",
            status=CommandRun.STATUS.FAILED,
            started_at=now - dt.timedelta(minutes=10),
        )
        ok = CommandRunFactory.create(release="46", started_at=now)

        result = ops_tools.deploy_steps_status(steps_file)

        relink = result["steps"][0]
        assert relink["state"] == "DONE"
        assert relink["run"]["id"] == str(ok.uuid)

    def test_no_file(self, tmp_path: Path) -> None:
        """A build without the file says so rather than reporting zero steps."""
        result = ops_tools.deploy_steps_status(tmp_path / "DEPLOY_STEPS")
        assert result["file_release"] is None
        assert "no DEPLOY_STEPS file" in result["summary"]

    def test_header_only_and_mismatched_release(self, tmp_path: Path) -> None:
        """A step-less file reads as none; a lagging file is called out."""
        path = tmp_path / "DEPLOY_STEPS"
        path.write_text("# Deploy steps for release v45: run each once.\n")

        result = ops_tools.deploy_steps_status(path)

        assert result["steps"] == []
        assert result["summary"] == (
            "Release 46 ships no deploy steps. The file names release 45, not 46."
        )

    def test_is_registered(self) -> None:
        """The tool is callable through the ops server."""
        result = _call("deploy_steps_status")
        assert result["isError"] is False


@pytest.mark.django_db
class TestIngestReport:
    """ingest_report: the staff ingest report over MCP (SNOW-1423)."""

    def test_default_window(self) -> None:
        """No window is the last day, JSON-safe, with a summary."""
        result = _call("ingest_report")
        report = result["structuredContent"]
        assert report["window"] == "24h"
        assert isinstance(report["now"], str)
        assert [group["name"] for group in report["groups"]] == [
            "Bulletins",
            "Weather",
            "Reference data",
        ]
        assert report["summary"]

    def test_window(self) -> None:
        """A named window is honoured."""
        report = _call("ingest_report", {"window": "7d"})["structuredContent"]
        assert report["window"] == "7d"
        assert len(report["groups"][0]["feeds"][0]["strip"]) == 42

    def test_unknown_window_is_a_tool_error(self) -> None:
        """An unknown window is the caller's error, not a crash."""
        assert _call("ingest_report", {"window": "30d"})["isError"] is True
