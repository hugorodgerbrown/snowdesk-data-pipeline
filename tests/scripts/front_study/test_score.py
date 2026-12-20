"""
tests/scripts/front_study/test_score.py — Scoring the rule sets against the charts (SNOW-1675).

scripts/front_study/score.py matches detected passages to the chart
reference one-to-one, tallies hits, misses and false alarms per method and
kind, gives each kind a verdict in integers and picks a winner. Calibration
reads the calibrate windows only; an unscored window gives "no verdict"
and a non-zero exit.
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any

import pytest

from scripts.front_study import rules, score
from scripts.front_study.fetch import HISTORICAL_FORECAST, RULE_VARIABLES, Window
from scripts.front_study.passages import Passage
from scripts.front_study.rules import (
    COLD,
    FREEZING_LEVEL,
    OCCLUDED,
    PARAMS,
    T850,
    WARM,
    GridPoint,
)
from scripts.front_study.score import GO, NO_GO, NO_VERDICT, Reference, Tally
from tests.scripts.front_study.helpers import T0, hours_for, lattice


def _at(hours: float) -> datetime.datetime:
    """Return ``T0`` plus some hours."""
    return T0 + datetime.timedelta(hours=hours)


def _reference(
    passage_id: str,
    hours: float = 0,
    *,
    kind: str = COLD,
    side: str = "north",
    window_id: str = "W1",
    foehn: bool = False,
) -> Reference:
    """Return a reference passage at ``T0 + hours``."""
    return Reference(
        passage_id, window_id, _at(hours), kind, side, foehn, "", "DWD", "https://x"
    )


def _passage(
    pk: int, hours: float = 0, *, kind: str = COLD, bands: frozenset[str] | None = None
) -> Passage:
    """Return a detected passage at ``T0 + hours``."""
    return Passage(
        pk, FREEZING_LEVEL, kind, _at(hours), bands or frozenset({"north"}), ()
    )


def _window(
    window_id: str = "W1",
    split: str = "evaluate",
    foehn_dates: frozenset[datetime.date] = frozenset(),
    start_hours: float = -12,
    end_hours: float = 12,
) -> Window:
    """Return a window around ``T0``."""
    return Window(
        window_id, _at(start_hours), _at(end_hours), split, "DWD", True, foehn_dates
    )


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("offset", "hit"),
    [
        (datetime.timedelta(hours=6), True),
        (-datetime.timedelta(hours=6), True),
        (datetime.timedelta(hours=6, minutes=1), False),
    ],
)
def test_six_hours_exactly_is_a_hit(offset: datetime.timedelta, hit: bool) -> None:
    reference = _reference("R1")
    detected = Passage(1, FREEZING_LEVEL, COLD, T0 + offset, frozenset({"north"}), ())
    matches, false_alarms, misses = score.match([reference], [detected], 6)
    assert (len(matches), len(false_alarms), len(misses)) == (
        (1, 0, 0) if hit else (0, 1, 1)
    )


def test_the_closest_pair_is_taken_first() -> None:
    refs = [_reference("R1", 0), _reference("R2", 5)]
    matches, false_alarms, misses = score.match(refs, [_passage(1, 4)], 6)
    assert [(m.reference.passage_id, m.passage.id) for m in matches] == [("R2", 1)]
    assert [r.passage_id for r in misses] == ["R1"]
    assert false_alarms == []


def test_a_tie_goes_to_the_earlier_reference_then_the_lower_detection() -> None:
    refs = [_reference("R2", 4), _reference("R1", 0)]
    matches, _fa, _misses = score.match(refs, [_passage(1, 2)], 6)
    assert matches[0].reference.passage_id == "R1"
    matches, false_alarms, _misses = score.match(
        [_reference("R1")], [_passage(7, 1), _passage(3, -1)], 6
    )
    assert matches[0].passage.id == 3
    assert [p.id for p in false_alarms] == [7]


def test_a_duplicate_detection_is_one_false_alarm() -> None:
    matches, false_alarms, misses = score.match(
        [_reference("R1")], [_passage(1, 0), _passage(2, 1)], 6
    )
    assert len(matches) == 1
    assert [p.id for p in false_alarms] == [2]
    assert misses == []


def test_a_wrong_side_or_kind_is_no_match() -> None:
    reference = _reference("R1", side="south")
    north = _passage(1)
    warm = _passage(2, kind=WARM, bands=frozenset({"south"}))
    matches, false_alarms, _misses = score.match([reference], [north, warm], 6)
    assert matches == []
    assert len(false_alarms) == 2


# ---------------------------------------------------------------------------
# Verdicts and the winner
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("hits", "passages", "verdict"), [(7, 10, GO), (69, 100, NO_GO)]
)
def test_the_hit_rate_bar_is_70_percent(hits: int, passages: int, verdict: str) -> None:
    assert Tally(passages=passages, hits=hits).verdict() == verdict


@pytest.mark.parametrize(("false_alarms", "verdict"), [(4, GO), (5, NO_GO)])
def test_one_false_alarm_per_two_hits_at_most(false_alarms: int, verdict: str) -> None:
    tally = Tally(passages=10, hits=8, false_alarms=false_alarms)
    assert tally.verdict() == verdict


def test_unscored_or_empty_is_no_verdict() -> None:
    assert Tally(passages=10, hits=10, unscored=1).verdict() == NO_VERDICT
    assert Tally().verdict() == NO_VERDICT


def _result(
    figures: dict[str, dict[str, tuple[int, int, int, list[float]]]],
) -> score.SplitResult:
    """Return a split result from ``{method: {kind: (passages, hits, FA, dts)}}``."""
    tallies = {method: {kind: Tally() for kind in rules.KINDS} for method in figures}
    for method, kinds in figures.items():
        for kind, (passages, hits, false_alarms, dts) in kinds.items():
            tallies[method][kind] = Tally(
                passages=passages, hits=hits, false_alarms=false_alarms, abs_dt=dts
            )
    return score.SplitResult("evaluate", tallies, {}, {}, {}, {}, {})


def test_a_go_for_cold_fronts_only_is_a_go() -> None:
    result = _result(
        {
            FREEZING_LEVEL: {
                COLD: (10, 8, 0, [1.0] * 8),
                WARM: (10, 3, 0, [1.0] * 3),
                OCCLUDED: (10, 1, 0, [1.0]),
            }
        }
    )
    assert result.method_verdict(FREEZING_LEVEL) == GO
    assert score.render_verdict(result).count("go (cold)") == 1


def test_the_winner_has_the_higher_hit_rate() -> None:
    result = _result(
        {
            FREEZING_LEVEL: {COLD: (10, 7, 0, [1.0] * 7), WARM: (10, 7, 0, [1.0] * 7)},
            T850: {COLD: (10, 8, 0, [5.0] * 8), WARM: (10, 7, 0, [5.0] * 7)},
        }
    )
    assert score.winner(result) == T850


def test_a_hit_rate_tie_goes_to_the_smaller_timing_error() -> None:
    result = _result(
        {
            FREEZING_LEVEL: {COLD: (10, 8, 0, [3.0] * 8), WARM: (10, 8, 0, [3.0] * 8)},
            T850: {COLD: (10, 8, 0, [2.0] * 8), WARM: (10, 8, 0, [2.0] * 8)},
        }
    )
    assert score.winner(result) == T850
    result.tallies[T850][COLD].abs_dt = [4.0] * 8
    result.tallies[T850][WARM].abs_dt = [4.0] * 8
    assert score.winner(result) == FREEZING_LEVEL


def test_a_full_tie_goes_to_the_freezing_level_rules() -> None:
    same = {COLD: (10, 8, 0, [2.0] * 8), WARM: (10, 8, 0, [2.0] * 8)}
    assert score.winner(_result({FREEZING_LEVEL: same, T850: same})) == FREEZING_LEVEL


def test_only_a_method_that_passes_can_win() -> None:
    result = _result(
        {
            FREEZING_LEVEL: {COLD: (10, 7, 0, [1.0] * 7)},
            T850: {COLD: (10, 9, 9, [1.0] * 9), WARM: (10, 9, 9, [1.0] * 9)},
        }
    )
    assert score.winner(result) == FREEZING_LEVEL
    result.tallies[FREEZING_LEVEL][COLD].hits = 1
    assert score.winner(result) is None


# ---------------------------------------------------------------------------
# Scoring windows end to end
# ---------------------------------------------------------------------------

POINTS = lattice(1, 10)


def _cold_hours(points: list[GridPoint]) -> dict[int, Any]:
    """Return hours where every point meets the cold rule at ``T0``."""
    return {
        p.id: hours_for(
            T0,
            levels=(2000.0, 2000.0, 2000.0, 2000.0, 1500.0),
            wind_before=270.0,
            wind_now=290.0,
        )
        for p in points
    }


def _signals_for(hours: dict[int, Any]) -> score.SignalsFor:
    """Return a ``signals_for`` that prepares ``T0`` from ``hours``."""

    def signals_for(window: Window) -> rules.WindowSignals:
        """Return the window's signals at ``T0`` alone."""
        return rules.prepare_window(hours, POINTS, [T0], PARAMS)

    return signals_for


def test_a_hit_and_the_foehn_split() -> None:
    foehn_day = frozenset({T0.date()})
    windows = [_window("W1"), _window("W2", foehn_dates=foehn_day)]
    references = [_reference("R1", foehn=True)]
    result = score.score_split(
        "evaluate",
        windows,
        references,
        POINTS,
        _signals_for(_cold_hours(POINTS)),
        PARAMS,
    )
    tally = result.tallies[FREEZING_LEVEL][COLD]
    assert (tally.passages, tally.hits, tally.false_alarms) == (1, 1, 1)
    assert (tally.foehn_passages, tally.foehn_hits) == (1, 1)
    assert tally.foehn_false_alarms == 1  # W2's detection falls on a Föhn date
    rendered = score.render(result, windows)
    assert "| Freezing-level rules | cold | 1/1 | 0/0 | 1 | 0 |" in rendered
    assert "R1 hit by" in rendered


def test_false_alarms_outside_windows_are_ignored() -> None:
    # The window ends before the detection's event time.
    windows = [_window("W1", start_hours=-24, end_hours=-6)]
    result = score.score_split(
        "evaluate", windows, [], POINTS, _signals_for(_cold_hours(POINTS)), PARAMS
    )
    assert result.tallies[FREEZING_LEVEL][COLD].false_alarms == 0


def test_an_unscored_window_gives_no_verdict() -> None:
    windows = [_window("W1")]
    hours = _cold_hours(POINTS[:9])  # 90% coverage
    result = score.score_split(
        "evaluate", windows, [_reference("R1")], POINTS, _signals_for(hours), PARAMS
    )
    tally = result.tallies[FREEZING_LEVEL][COLD]
    assert (tally.unscored, tally.misses, tally.hits) == (1, 0, 0)
    assert tally.verdict() == NO_VERDICT
    assert result.has_no_verdict()
    assert "R1 unscored" in score.render(result, windows)


def test_calibration_never_touches_an_evaluate_window() -> None:
    windows = [_window("C1", split="calibrate"), _window("E1", split="evaluate")]
    seen: list[str] = []
    prepare = _signals_for(_cold_hours(POINTS))

    def signals_for(window: Window) -> rules.WindowSignals:
        """Refuse an evaluate window."""
        assert window.split == "calibrate", window.window_id
        seen.append(window.window_id)
        return prepare(window)

    sweep = {
        FREEZING_LEVEL: {"MIN_POINTS": (5, 20)},
        T850: {"SMOOTHING_PASSES": (1, 2)},
    }
    chosen, result = score.calibrate(
        windows, [_reference("R1", window_id="C1")], POINTS, signals_for, PARAMS, sweep
    )
    assert seen == ["C1"]  # prepared once, however many sets are swept
    assert chosen["MIN_POINTS"] == 5  # 20 finds nothing: no hit
    assert result.split == "calibrate"
    assert result.tallies[FREEZING_LEVEL][COLD].hits == 1


# ---------------------------------------------------------------------------
# The reference file and the command
# ---------------------------------------------------------------------------

WINDOWS_CSV = (
    "window_id,start_utc,end_utc,split,chart_source,exhaustive,foehn_dates\n"
    "W1,2026-01-15T00:00Z,2026-01-16T00:00Z,evaluate,DWD,yes,\n"
)
PASSAGES_HEADER = "passage_id,window_id,time_utc,kind,side,foehn,foehn_source,chart_source,chart_url\n"


def test_read_passages(tmp_path: Path) -> None:
    path = tmp_path / "passages.csv"
    path.write_text(
        PASSAGES_HEADER + "P1,W1,2026-01-15T12:00Z,cold,both,no,,DWD,https://dwd\n",
        encoding="utf-8",
    )
    windows = [_window("W1")]
    (reference,) = score.read_passages(path, windows)
    assert (reference.kind, reference.side, reference.foehn) == (COLD, "both", False)
    assert reference.time == T0
    path.write_text(
        PASSAGES_HEADER + "P1,W9,2026-01-15T12:00Z,frontal,east,maybe,,DWD,u\n",
        encoding="utf-8",
    )
    with pytest.raises(score.fetch.DataFileError) as error:
        score.read_passages(path, windows)
    for problem in ("kind", "side", "foehn", "window"):
        assert problem in str(error.value)


def _data_dir(tmp_path: Path) -> Path:
    """Write a one-window study with one cold passage and no cached hours."""
    data = tmp_path / "data"
    data.mkdir()
    (data / "windows.csv").write_text(WINDOWS_CSV, encoding="utf-8")
    (data / "passages.csv").write_text(
        PASSAGES_HEADER + "P1,W1,2026-01-15T12:00Z,cold,north,no,,DWD,https://dwd\n",
        encoding="utf-8",
    )
    (data / "grid_points.csv").write_text(
        "id,latitude,longitude,country,region_id,band\n1,46.0,8.0,CH,CH-1111,north\n",
        encoding="utf-8",
    )
    return data


def test_main_exits_non_zero_on_an_unscored_window(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = _data_dir(tmp_path)
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "manifest.json").write_text(
        json.dumps({"variables": dict.fromkeys(RULE_VARIABLES, HISTORICAL_FORECAST)}),
        encoding="utf-8",
    )
    assert score.main(["--data-dir", str(data), "--cache-dir", str(cache)]) == 1
    out = capsys.readouterr().out
    assert "no verdict" in out
    assert "### Verdict (evaluate windows)" in out


def test_main_exits_2_without_its_inputs(tmp_path: Path) -> None:
    data = _data_dir(tmp_path)
    assert score.main(["--data-dir", str(data), "--cache-dir", str(tmp_path)]) == 2


def test_calibrate_writes_params(tmp_path: Path) -> None:
    data = _data_dir(tmp_path)
    (data / "windows.csv").write_text(
        WINDOWS_CSV.replace("evaluate", "calibrate"), encoding="utf-8"
    )
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "manifest.json").write_text(
        json.dumps({"variables": dict.fromkeys(RULE_VARIABLES, HISTORICAL_FORECAST)}),
        encoding="utf-8",
    )
    status = score.main(
        ["--calibrate", "--data-dir", str(data), "--cache-dir", str(cache)]
    )
    assert status == 1  # the one window has no hours: unscored
    written = json.loads((data / "params.json").read_text())
    assert written["MIN_POINTS"] in rules.SWEEP[FREEZING_LEVEL]["MIN_POINTS"]
    assert (
        score.read_params(data / "params.json")["MIN_POINTS"] == written["MIN_POINTS"]
    )
