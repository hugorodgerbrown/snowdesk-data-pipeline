"""
scripts/front_study/score.py — Score both front rule sets against charts (SNOW-1675).

Reads ``data/windows.csv``, ``data/passages.csv``, ``data/grid_points.csv``
and the hours ``fetch.py`` cached, runs both rule sets (``rules.py``), turns
their detections into passages (``passages.py``) and scores them
one-to-one against the reference passages. Prints the report's tables as
Markdown.

**Matching** is one-to-one within each window, method and kind. A candidate
pair has the same kind, an acceptable side (``passages.side_accepts``) and
``|Δt| ≤ MATCH_HOURS`` (6 h; exactly 6 h is a hit). Pairs are taken
greedily by smallest ``|Δt|``; ties go to the earlier reference, then the
lower detection id. A detected passage is in a window when its event time
is; one left unmatched there is a false alarm, so a duplicate counts once
as a false alarm. A reference left unmatched is a miss.

**Coverage.** A window whose share of evaluated point-steps for a method
is below ``COVERAGE_MIN`` (95%) is unscored for that method: its false
alarms are not counted and its passages are listed as unscored, never as
misses. A kind with any unscored passage shows "no verdict", and the
script exits 1.

**Verdict** per method and kind, in integers: ``hits*10 ≥ passages*7`` and
``false_alarms*2 ≤ hits``. A method is a go when any kind it is judged on
(``rules.JUDGED_KINDS``) is: a go for cold fronts only is a go. The 850 hPa
method is judged on cold and warm fronts only.

**Winner** (Hugo, Q3/Q7): of the methods that are a go, the higher hit
rate over the kinds both are judged on (cold and warm, pooled); a tie goes
to the smaller mean ``|Δt|``; a full tie to the freezing-level rules, which
the 850 hPa method must beat.

**Föhn.** The results per kind are also split by the reference's ``foehn``
flag, and false alarms by whether their event's UTC date is in the
window's ``foehn_dates``. For information only: the verdict uses every
passage.

**Calibration.** ``--calibrate`` reads the calibrate windows only, sweeps
``rules.SWEEP`` per method and writes the best set to ``data/params.json``:
the most kinds passing the bar, then the most hits, then (ties) the fewest
false alarms, then the smallest total ``|Δt|``, then sweep order. The
default run reads ``params.json`` (``PARAMS`` without it) and scores the
windows once; only the evaluate windows give the verdict. The calibrate
windows are tabled apart, for information.

Run::

    uv run python scripts/front_study/score.py --calibrate
    uv run python scripts/front_study/score.py

Exit status: 0 with every verdict given, 1 with any "no verdict", 2 when an
input is missing or malformed.
"""

from __future__ import annotations

import argparse
import datetime
import itertools
import json
import logging
import sys
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Imported after the repo root joins sys.path, so the script runs from a file.
from scripts.front_study import fetch, rules  # noqa: E402
from scripts.front_study.passages import (  # noqa: E402
    SIDES,
    Passage,
    build_passages,
    side_accepts,
)
from scripts.front_study.rules import (  # noqa: E402
    FREEZING_LEVEL,
    JUDGED_KINDS,
    KINDS,
    METHODS,
    PARAMS,
    T850,
    GridPoint,
)

logger = logging.getLogger(__name__)

PASSAGE_COLUMNS: tuple[str, ...] = (
    "passage_id",
    "window_id",
    "time_utc",
    "kind",
    "side",
    "foehn",
    "foehn_source",
    "chart_source",
    "chart_url",
)
PARAMS_FILE = "params.json"

GO = "go"
NO_GO = "no-go"
NO_VERDICT = "no verdict"

# The kinds the winner is compared on: those both methods are judged on.
COMPARED_KINDS: tuple[str, ...] = tuple(
    kind for kind in KINDS if all(kind in JUDGED_KINDS[m] for m in METHODS)
)


@dataclass(frozen=True)
class Reference:
    """One front passage drawn on the analysed charts."""

    passage_id: str
    window_id: str
    time: datetime.datetime
    kind: str
    side: str
    foehn: bool
    foehn_source: str
    chart_source: str
    chart_url: str


@dataclass(frozen=True)
class Match:
    """A reference and the detected passage that found it."""

    reference: Reference
    passage: Passage

    @property
    def abs_dt_hours(self) -> float:
        """Return ``|Δt|`` in hours."""
        return abs((self.passage.time - self.reference.time).total_seconds()) / 3600


@dataclass
class Tally:
    """One method's results for one kind over a set of windows."""

    passages: int = 0
    hits: int = 0
    misses: int = 0
    false_alarms: int = 0
    unscored: int = 0
    abs_dt: list[float] = field(default_factory=list)
    foehn_passages: int = 0
    foehn_hits: int = 0
    foehn_false_alarms: int = 0

    @property
    def mean_abs_dt(self) -> float | None:
        """Return the mean ``|Δt|`` of the hits, in hours, or None."""
        return sum(self.abs_dt) / len(self.abs_dt) if self.abs_dt else None

    def verdict(self) -> str:
        """Return ``go``, ``no-go`` or ``no verdict``."""
        if self.unscored or self.passages == 0:
            return NO_VERDICT
        if self.hits * 10 >= self.passages * 7 and self.false_alarms * 2 <= self.hits:
            return GO
        return NO_GO


@dataclass
class SplitResult:
    """Both methods' tallies over one split's windows."""

    split: str
    tallies: dict[str, dict[str, Tally]]
    coverage: dict[str, dict[str, float]]
    matches: dict[str, list[Match]]
    false_alarms: dict[str, list[Passage]]
    misses: dict[str, list[Reference]]
    unscored: dict[str, list[Reference]]

    def method_verdict(self, method: str) -> str:
        """Return a method's verdict: a go when any judged kind is."""
        verdicts = [
            self.tallies[method][kind].verdict() for kind in JUDGED_KINDS[method]
        ]
        if GO in verdicts:
            return GO
        if NO_VERDICT in verdicts:
            return NO_VERDICT
        return NO_GO

    def has_no_verdict(self) -> bool:
        """Return whether any judged kind of any method shows no verdict."""
        return any(
            self.tallies[method][kind].verdict() == NO_VERDICT
            for method in self.tallies
            for kind in JUDGED_KINDS[method]
        )


# ---------------------------------------------------------------------------
# Reading the reference
# ---------------------------------------------------------------------------


def read_passages(path: Path, windows: Iterable[fetch.Window]) -> list[Reference]:
    """Return the reference passages in ``passages.csv``.

    Args:
        path: The file.
        windows: The windows its ``window_id`` names.

    Returns:
        The passages, by time.

    Raises:
        fetch.DataFileError: A missing file, wrong columns or a bad value.

    """
    known = {window.window_id for window in windows}
    references: list[Reference] = []
    for row in fetch.read_rows(path, PASSAGE_COLUMNS):
        try:
            reference = Reference(
                passage_id=row["passage_id"].strip(),
                window_id=row["window_id"].strip(),
                time=fetch.parse_utc(row["time_utc"]),
                kind=row["kind"].strip(),
                side=row["side"].strip(),
                foehn=row["foehn"].strip() == "yes",
                foehn_source=row["foehn_source"].strip(),
                chart_source=row["chart_source"].strip(),
                chart_url=row["chart_url"].strip(),
            )
        except ValueError as exc:
            raise fetch.DataFileError(f"{path.name} row {row}: {exc}") from exc
        problems = [
            f"kind {reference.kind!r}" if reference.kind not in KINDS else "",
            f"side {reference.side!r}" if reference.side not in SIDES else "",
            "foehn must be yes/no" if row["foehn"].strip() not in fetch.YES_NO else "",
            f"window {reference.window_id!r}"
            if reference.window_id not in known
            else "",
        ]
        if any(problems):
            raise fetch.DataFileError(
                f"passage {reference.passage_id}: "
                + "; ".join(problem for problem in problems if problem)
            )
        references.append(reference)
    return sorted(references, key=lambda r: (r.time, r.passage_id))


# ---------------------------------------------------------------------------
# Matching and tallying
# ---------------------------------------------------------------------------


def match(
    references: Sequence[Reference],
    detected: Sequence[Passage],
    match_hours: float,
) -> tuple[list[Match], list[Passage], list[Reference]]:
    """Return the one-to-one matches within one window, method and kind.

    Args:
        references: The window's reference passages of one kind.
        detected: The window's detected passages of one method and kind.
        match_hours: The largest ``|Δt|`` that is a hit.

    Returns:
        ``(matches, false alarms, misses)``.

    """
    limit = match_hours * 3600
    candidates = sorted(
        (
            abs((passage.time - reference.time).total_seconds()),
            reference.time,
            reference.passage_id,
            passage.id,
            reference,
            passage,
        )
        for reference in references
        for passage in detected
        if passage.kind == reference.kind
        and side_accepts(reference.side, passage.bands)
        and abs((passage.time - reference.time).total_seconds()) <= limit
    )
    taken_references: set[str] = set()
    taken_passages: set[int] = set()
    matches: list[Match] = []
    for _dt, _at, ref_id, passage_id, reference, passage in candidates:
        if ref_id in taken_references or passage_id in taken_passages:
            continue
        taken_references.add(ref_id)
        taken_passages.add(passage_id)
        matches.append(Match(reference, passage))
    false_alarms = [p for p in detected if p.id not in taken_passages]
    misses = [r for r in references if r.passage_id not in taken_references]
    return matches, false_alarms, misses


def _band_map(points: Iterable[GridPoint]) -> dict[int, str]:
    """Return ``{point: climate band}``."""
    return {point.id: point.band for point in points}


SignalsFor = Callable[[fetch.Window], rules.WindowSignals]


def score_split(
    split: str,
    windows: Sequence[fetch.Window],
    references: Sequence[Reference],
    points: Sequence[GridPoint],
    signals_for: SignalsFor,
    params: Mapping[str, Any],
    methods: Sequence[str] = METHODS,
) -> SplitResult:
    """Return both methods' results over one split's windows.

    Args:
        split: ``calibrate`` or ``evaluate``; only its windows are read.
        windows: Every window; those of other splits are never touched.
        references: Every reference passage.
        points: The grid's points.
        signals_for: A window's prepared signals.
        params: The study's figures.
        methods: The methods to score.

    Returns:
        The tallies per method and kind, and what each passage became.

    """
    bands = _band_map(points)
    result = SplitResult(
        split=split,
        tallies={m: {k: Tally() for k in KINDS} for m in methods},
        coverage=defaultdict(dict),
        matches=defaultdict(list),
        false_alarms=defaultdict(list),
        misses=defaultdict(list),
        unscored=defaultdict(list),
    )
    next_id = 1
    for window in (w for w in windows if w.split == split):
        signals = signals_for(window)
        in_window = [r for r in references if r.window_id == window.window_id]
        for method in methods:
            coverage = signals.coverage(method)
            result.coverage[method][window.window_id] = coverage
            scored = coverage >= params["COVERAGE_MIN"]
            built = build_passages(
                rules.detect_window(signals, method, params),
                signals.adjacency,
                bands,
                params,
                first_id=next_id,
            )
            next_id += len(built)
            detected = [p for p in built if window.contains(p.time)]
            for kind in JUDGED_KINDS[method]:
                tally = result.tallies[method][kind]
                refs = [r for r in in_window if r.kind == kind]
                tally.passages += len(refs)
                tally.foehn_passages += sum(r.foehn for r in refs)
                if not scored:
                    tally.unscored += len(refs)
                    result.unscored[method].extend(refs)
                    continue
                matches, false_alarms, misses = match(
                    refs,
                    [p for p in detected if p.kind == kind],
                    params["MATCH_HOURS"],
                )
                tally.hits += len(matches)
                tally.foehn_hits += sum(m.reference.foehn for m in matches)
                tally.misses += len(misses)
                tally.false_alarms += len(false_alarms)
                tally.foehn_false_alarms += sum(
                    p.time.date() in window.foehn_dates for p in false_alarms
                )
                tally.abs_dt.extend(m.abs_dt_hours for m in matches)
                result.matches[method].extend(matches)
                result.false_alarms[method].extend(false_alarms)
                result.misses[method].extend(misses)
    return result


def _pooled(result: SplitResult, method: str) -> tuple[int, int, float | None]:
    """Return a method's hits, passages and mean ``|Δt|`` over ``COMPARED_KINDS``."""
    tallies = [result.tallies[method][kind] for kind in COMPARED_KINDS]
    hits = sum(t.hits for t in tallies)
    passages = sum(t.passages for t in tallies)
    deltas = [dt for t in tallies for dt in t.abs_dt]
    return hits, passages, (sum(deltas) / len(deltas) if deltas else None)


def winner(result: SplitResult) -> str | None:
    """Return the winning method, or None when neither is a go.

    Args:
        result: The evaluate split's results.

    Returns:
        ``FREEZING_LEVEL``, ``T850`` or None.

    """
    going = [
        m
        for m in (FREEZING_LEVEL, T850)
        if m in result.tallies and result.method_verdict(m) == GO
    ]
    if not going:
        return None
    if len(going) == 1:
        return going[0]
    fl_hits, fl_passages, fl_dt = _pooled(result, FREEZING_LEVEL)
    t_hits, t_passages, t_dt = _pooled(result, T850)
    # Compare hits/passages without floats: a·d against c·b.
    fl_rate, t_rate = fl_hits * max(t_passages, 1), t_hits * max(fl_passages, 1)
    if t_rate != fl_rate:
        return T850 if t_rate > fl_rate else FREEZING_LEVEL
    if t_dt is not None and (fl_dt is None or t_dt < fl_dt):
        return T850
    return FREEZING_LEVEL


# ---------------------------------------------------------------------------
# Calibration
# ---------------------------------------------------------------------------


def _objective(result: SplitResult, method: str) -> tuple[int, int, int, float]:
    """Return a sweep's rank: kinds passing, hits, fewer false alarms, less |Δt|."""
    tallies = [result.tallies[method][kind] for kind in JUDGED_KINDS[method]]
    return (
        sum(t.verdict() == GO for t in tallies),
        sum(t.hits for t in tallies),
        -sum(t.false_alarms for t in tallies),
        -sum(sum(t.abs_dt) for t in tallies),
    )


def calibrate(
    windows: Sequence[fetch.Window],
    references: Sequence[Reference],
    points: Sequence[GridPoint],
    signals_for: SignalsFor,
    base: Mapping[str, Any] = PARAMS,
    sweep: Mapping[str, Mapping[str, Sequence[Any]]] = rules.SWEEP,
) -> tuple[dict[str, Any], SplitResult]:
    """Return the best parameters on the calibrate windows, and their results.

    Only calibrate windows are passed to ``signals_for``; each is prepared
    once and re-thresholded for every set.

    Args:
        windows: Every window.
        references: Every reference passage.
        points: The grid's points.
        signals_for: A window's prepared signals.
        base: The figures not swept.
        sweep: Per method, the values each swept key takes.

    Returns:
        The chosen parameters and the calibrate split's results under them.

    """
    calibrating = [w for w in windows if w.split == "calibrate"]
    prepared = {w.window_id: signals_for(w) for w in calibrating}

    def cached(window: fetch.Window) -> rules.WindowSignals:
        """Return a calibrate window's signals, prepared once."""
        return prepared[window.window_id]

    chosen: dict[str, Any] = dict(base)
    for method in METHODS:
        keys = list(sweep.get(method, {}))
        best: tuple[tuple[int, int, int, float], dict[str, Any]] | None = None
        for values in itertools.product(*(sweep[method][key] for key in keys)):
            params = {**base, **dict(zip(keys, values, strict=True))}
            result = score_split(
                "calibrate", calibrating, references, points, cached, params, (method,)
            )
            rank = _objective(result, method)
            if best is None or rank > best[0]:
                best = (rank, dict(zip(keys, values, strict=True)))
            logger.debug(
                "%s %s → %s", method, dict(zip(keys, values, strict=True)), rank
            )
        if best is not None:
            chosen.update(best[1])
    final = score_split("calibrate", calibrating, references, points, cached, chosen)
    return chosen, final


def write_params(path: Path, params: Mapping[str, Any]) -> None:
    """Write the chosen parameters as JSON, tuples as lists."""
    path.write_text(
        json.dumps(dict(params), indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def read_params(path: Path) -> dict[str, Any]:
    """Return ``PARAMS`` overlaid with ``params.json`` when it exists."""
    params = dict(PARAMS)
    if path.exists():
        params.update(json.loads(path.read_text(encoding="utf-8")))
    return params


# ---------------------------------------------------------------------------
# The report
# ---------------------------------------------------------------------------


def _hours(value: float | None) -> str:
    """Return hours to one decimal, or a dash."""
    return "–" if value is None else f"{value:.1f} h"


def _bands(bands: Iterable[str]) -> str:
    """Return a passage's bands, or "no band"."""
    return ", ".join(sorted(bands)) or "no band"


def _results_table(result: SplitResult) -> list[str]:
    """Return the hits, misses and false alarms per method and kind."""
    lines = [
        "| Method | Kind | Passages | Unscored | Hits | Misses | False alarms "
        "| Hit rate | Mean \\|Δt\\| | Verdict |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for method, kinds in result.tallies.items():
        name = rules.METHOD_NAMES[method]
        for kind in JUDGED_KINDS[method]:
            t = kinds[kind]
            scored = t.passages - t.unscored
            rate = f"{t.hits}/{scored}" if scored else "–"
            lines.append(
                f"| {name} | {kind} | {t.passages} | {t.unscored} "
                f"| {t.hits} | {t.misses} | {t.false_alarms} | {rate} "
                f"| {_hours(t.mean_abs_dt)} | {t.verdict()} |"
            )
    return lines


def _foehn_table(result: SplitResult) -> list[str]:
    """Return the Föhn and non-Föhn split per method and kind."""
    lines = [
        "| Method | Kind | Föhn hits/passages | Other hits/passages "
        "| Föhn false alarms | Other false alarms |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for method, kinds in result.tallies.items():
        for kind in JUDGED_KINDS[method]:
            t = kinds[kind]
            lines.append(
                f"| {rules.METHOD_NAMES[method]} | {kind} "
                f"| {t.foehn_hits}/{t.foehn_passages} "
                f"| {t.hits - t.foehn_hits}/{t.passages - t.foehn_passages} "
                f"| {t.foehn_false_alarms} | {t.false_alarms - t.foehn_false_alarms} |"
            )
    return lines


def _coverage_table(result: SplitResult, windows: Sequence[fetch.Window]) -> list[str]:
    """Return each of the split's windows' coverage per method."""
    names = " | ".join(rules.METHOD_NAMES[m] for m in result.tallies)
    lines = [f"| Window | {names} |", "|---|" + "---:|" * len(result.tallies)]
    for window in windows:
        if window.split != result.split:
            continue
        cells = [
            "–" if share is None else f"{share:.1%}"
            for share in (
                result.coverage[method].get(window.window_id)
                for method in result.tallies
            )
        ]
        lines.append(f"| {window.window_id} | " + " | ".join(cells) + " |")
    return lines


def _passage_list(result: SplitResult) -> list[str]:
    """Return what each reference and false alarm became, per method."""
    lines: list[str] = []
    for method in result.tallies:
        name = rules.METHOD_NAMES[method]
        for m in sorted(result.matches[method], key=lambda m: m.reference.passage_id):
            lines.append(
                f"- {name}: {m.reference.passage_id} hit by #{m.passage.id} at "
                f"{m.passage.time:%Y-%m-%d %H:%M}Z "
                f"(Δt {_hours(m.abs_dt_hours)}, {_bands(m.passage.bands)})"
            )
        lines += [f"- {name}: {r.passage_id} missed" for r in result.misses[method]]
        lines += [f"- {name}: {r.passage_id} unscored" for r in result.unscored[method]]
        lines += [
            f"- {name}: false alarm #{p.id} {p.kind} at "
            f"{p.time:%Y-%m-%d %H:%M}Z ({_bands(p.bands)})"
            for p in result.false_alarms[method]
        ]
    return lines


def render(result: SplitResult, windows: Sequence[fetch.Window]) -> str:
    """Return one split's tables as Markdown.

    Args:
        result: The split's results.
        windows: Every window, for the coverage table.

    Returns:
        The Markdown.

    """
    lines = [f"### {result.split.capitalize()} windows", ""]
    lines += _results_table(result)
    lines += ["", "Föhn split (information only):", ""] + _foehn_table(result)
    lines += ["", "Coverage:", ""] + _coverage_table(result, windows)
    lines += ["", "Per passage:", ""] + _passage_list(result)
    return "\n".join(lines)


def render_verdict(result: SplitResult) -> str:
    """Return the evaluate split's verdicts and winner as Markdown."""
    lines = ["### Verdict (evaluate windows)", ""]
    for method in result.tallies:
        going = [
            kind
            for kind in JUDGED_KINDS[method]
            if result.tallies[method][kind].verdict() == GO
        ]
        detail = f" ({', '.join(going)})" if going else ""
        lines.append(
            f"- {rules.METHOD_NAMES[method]}: {result.method_verdict(method)}{detail}"
        )
    best = winner(result)
    lines.append(f"- Winner: {rules.METHOD_NAMES[best] if best else 'none'}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# The command
# ---------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    """Score, or calibrate with ``--calibrate``; return the exit status."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument(
        "--calibrate",
        action="store_true",
        help="Sweep PARAMS on the calibrate windows and write params.json.",
    )
    parser.add_argument("--data-dir", type=Path, default=fetch.DATA_DIR)
    parser.add_argument("--cache-dir", type=Path, default=fetch.CACHE_DIR)
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s"
    )
    try:
        windows = fetch.read_windows(args.data_dir / "windows.csv")
        references = read_passages(args.data_dir / "passages.csv", windows)
        points = fetch.read_grid_points(args.data_dir / "grid_points.csv")
        sources = fetch.read_manifest(args.cache_dir)
    except fetch.DataFileError as exc:
        logger.error("%s", exc)
        return 2
    params_path = args.data_dir / PARAMS_FILE
    params = read_params(params_path)
    grid = rules.grid_adjacency(points)

    def signals_for(window: fetch.Window) -> rules.WindowSignals:
        """Return a window's signals from the cache."""
        hours = fetch.load_hours(window, points, args.cache_dir, sources)
        steps = rules.step_times(window.start, window.end, params["STEP_HOURS"])
        return rules.prepare_window(hours, points, steps, params, grid)

    if args.calibrate:
        chosen, result = calibrate(windows, references, points, signals_for, params)
        write_params(params_path, chosen)
        sys.stdout.write(render(result, windows) + "\n")
        logger.info("Wrote %s", params_path)
        return 1 if result.has_no_verdict() else 0
    results = [
        score_split(split, windows, references, points, signals_for, params)
        for split in fetch.SPLITS
    ]
    for result in results:
        sys.stdout.write(render(result, windows) + "\n\n")
    evaluation = results[-1]
    sys.stdout.write(render_verdict(evaluation) + "\n")
    if evaluation.has_no_verdict():
        logger.error("A kind has no verdict: a window is unscored or has no passages")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
