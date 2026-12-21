"""
apps/trips/services/exposure.py — a line's steep ground in the day's problem terrain.

SNOW-1512. Planning a trip through Claude lists each option with its
**exposure**: how many metres of the line's steep ground (30° and over) fall
inside the aspects and heights the day's bulletin gives its avalanche
problems. It is the bulletin-rules half of the map's problem-terrain layer
(``static/js/bulletin_terrain_core.js``) asked about the ground under one
line rather than about every pixel. Since SNOW-1720 the map paints most
Swiss ground by the SLABS model instead, so there the two can differ on one
slope: these metres count what the bulletin describes, not modelled risk
(Hugo, 21 Dec 2026).

* the ground is the line's terrain record (``slope_samples``, the shape
  ``track.slope_samples`` writes): each segment's ``angle_deg`` and
  ``aspect_deg``, and the terrain model's ``heights`` at its two ends;
* the rules are the day's terrain rules for the segment's region
  (``apps.ingest.public.terrain_rules``, stored with the render model and
  read from its ``derived`` block as the map's feed reads them —
  ``apps.map.problem_terrain.bulletin_terrain_rules``, which only the URL
  modules may import), shaped
  ``{rating, aspects, lower, upper, decided}`` with octants N=0 … NW=7 and
  ``[]`` for every aspect;
* the precedence is the classifier's: the highest-rated **decided** rule
  that admits the segment makes it *described*; else an **undecided** rule
  that admits it makes it *undecided*; else it is *undescribed* — steep
  ground the bulletin does not describe, which is not the same as safe
  (``docs/decisions/the-bulletin-terrain-layer-paints-what-it-cannot-decide.md``).

Two cases the map's pixels never meet:

* **A segment with no height.** A record from before SNOW-1043 carries no
  ``heights``, and the model has holes. A rule with no height bounds still
  tests it on its aspect; a rule with bounds cannot place it, so an aspect
  match there counts as undecided — the classifier's "cannot tell" — rather
  than a match or a miss.
* **A segment in a region no bulletin rated that day** (a day too far
  ahead, a failed build). It is counted as *unrated*: there are no rules to
  test it against, and claiming it undescribed would say the bulletin named
  nothing there.

No record, or a record with no segment the terrain model answered (a line
outside Switzerland, where the terrain model has no ground), is
``NoExposure`` with a reason — never a guess. Exposure only describes; the
caller reorders options by it and never drops one
(``docs/decisions/location-first-information-model.md``).
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from apps.bulletins.services.selection import is_built, select_bulletins_for_regions
from apps.ingest.public import TerrainRule, derived_of
from apps.public.bulletin_panels import get_render_model
from apps.regions.models import MicroRegion
from track.geo import OCTANTS, haversine_m, octant_for

logger = logging.getLogger(__name__)

# Ground this steep or steeper is what the map's problem-terrain layer
# paints: its ``STEEP_BAND`` 6, the 30–35° band, and up.
STEEP_DEG = 30.0

DESCRIBED = "described"
UNDECIDED = "undecided"
UNDESCRIBED = "undescribed"
UNRATED = "unrated"

# NoExposure reasons.
NOT_SAMPLED = "not_sampled"
NO_TERRAIN_DATA = "no_terrain_data"

_NO_EXPOSURE_MESSAGES = {
    NOT_SAMPLED: "The steep ground on this line has not been measured yet.",
    NO_TERRAIN_DATA: (
        "No steep-ground data here: the terrain model does not reach this ground."
    ),
}


def _zero_octants() -> tuple[float, ...]:
    """Return eight zeros, one per octant."""
    return (0.0,) * len(OCTANTS)


@dataclass(frozen=True)
class NoExposure:
    """Why a line has no exposure figure.

    Attributes:
        reason: ``NOT_SAMPLED`` or ``NO_TERRAIN_DATA``.

    """

    reason: str

    @property
    def message(self) -> str:
        """Return the reason as a sentence a reader can act on."""
        return _NO_EXPOSURE_MESSAGES[self.reason]

    def to_string(self) -> str:
        """Return the reason, for logs and test failures."""
        return f"no exposure ({self.reason})"

    def __str__(self) -> str:
        """Delegate to ``to_string``."""
        return self.to_string()


@dataclass(frozen=True)
class TrackExposure:
    """A line's steep ground, measured against one day's problem rules.

    Every figure is metres along the line's terrain record.

    Attributes:
        steep_m: Steep ground (30° and over) the terrain model answered.
        described_m: Of it, inside a decided rule's aspects and heights.
        undecided_m: Of it, inside only what an undecided rule states.
        undescribed_m: Of it, steep ground no rule describes.
        unrated_m: Of it, in a region no bulletin rated that day.
        unknown_m: Ground the terrain model did not answer, steep or not.
        peak_rating: The highest decided rating over described ground.
        steep_octant_m: Steep metres per aspect octant, N=0 … NW=7.

    """

    steep_m: float = 0.0
    described_m: float = 0.0
    undecided_m: float = 0.0
    undescribed_m: float = 0.0
    unrated_m: float = 0.0
    unknown_m: float = 0.0
    peak_rating: int | None = None
    steep_octant_m: tuple[float, ...] = field(default_factory=_zero_octants)

    @property
    def described_share(self) -> float:
        """Return the described share of the steep ground, 0 to 1."""
        return self.described_m / self.steep_m if self.steep_m else 0.0

    def facing_m(self, octants: Iterable[int]) -> float:
        """Return the steep metres facing any of ``octants``.

        Args:
            octants: Octant indices, N=0 … NW=7.

        Returns:
            The metres, rounded to the metre.

        """
        return round(sum(self.steep_octant_m[i] for i in set(octants)))

    def sentence(self) -> str:
        """Return the exposure as one short line, for a phone.

        ``"420 m of 900 m steep ground (47%) is in the day's problem
        aspects and heights (peak 3)."``
        """
        unknown = round(self.unknown_m)
        if not self.steep_m:
            return self._gentle_sentence(unknown)
        steep = round(self.steep_m)
        if self.unrated_m >= self.steep_m:
            line = (
                f"{steep} m of steep ground; no bulletin rates this day yet, "
                "so its problem terrain is not known"
            )
            if unknown:
                line += f"; {unknown} m has no terrain data"
            return line + "."
        line = (
            f"{round(self.described_m)} m of {steep} m steep ground "
            f"({round(self.described_share * 100)}%) is in the day's problem "
            "aspects and heights"
        )
        if self.peak_rating is not None:
            line += f" (peak {self.peak_rating})"
        extras = self._unplaced_parts(unknown)
        if extras:
            line += "; " + ", ".join(extras)
        return line + "."

    @staticmethod
    def _gentle_sentence(unknown: int) -> str:
        """Return the sentence for a line with no steep ground measured.

        Gentle where measured is not gentle everywhere: with ``unknown``
        metres unanswered, the rest of the line cannot be said either way.
        """
        if unknown:
            return (
                "No ground of 30° or more where the terrain is known; "
                f"{unknown} m of the line has no terrain data."
            )
        return "No ground of 30° or more on this line."

    def _unplaced_parts(self, unknown: int) -> list[str]:
        """Return the phrases for ground the day's rules cannot place.

        Args:
            unknown: The unanswered metres, rounded.

        Returns:
            Undecided, unrated and unmeasured ground, each when present.

        """
        parts = []
        if round(self.undecided_m):
            parts.append(f"{round(self.undecided_m)} m the bulletin cannot place")
        if round(self.unrated_m):
            parts.append(f"{round(self.unrated_m)} m in a region not yet rated")
        if unknown:
            parts.append(f"{unknown} m with no terrain data")
        return parts

    def as_dict(self) -> dict[str, Any]:
        """Return the figures as JSON-ready values, rounded to the metre."""
        return {
            "steep_m": round(self.steep_m),
            "described_m": round(self.described_m),
            "described_share": round(self.described_share, 2),
            "undecided_m": round(self.undecided_m),
            "undescribed_m": round(self.undescribed_m),
            "unrated_m": round(self.unrated_m),
            "unknown_m": round(self.unknown_m),
            "peak_rating": self.peak_rating,
            "steep_by_aspect_m": {
                name: round(self.steep_octant_m[index])
                for index, name in enumerate(OCTANTS)
                if round(self.steep_octant_m[index])
            },
            "sentence": self.sentence(),
        }

    def to_string(self) -> str:
        """Return the headline figures, for logs and test failures."""
        return f"{round(self.described_m)}/{round(self.steep_m)} m described"

    def __str__(self) -> str:
        """Delegate to ``to_string``."""
        return self.to_string()


def _admits(rule: TerrainRule, height_m: float | None, octant: int) -> bool | None:
    """Whether a rule admits one segment, as the map's layer tests a pixel.

    Args:
        rule: One problem's rule.
        height_m: The segment's height, or None where it is not known.
        octant: The segment's aspect octant.

    Returns:
        True or False, or None when the aspect matches but the rule's
        height bounds cannot be tested on an unknown height.

    """
    if rule["aspects"] and octant not in rule["aspects"]:
        return False
    lower, upper = rule["lower"], rule["upper"]
    if lower is None and upper is None:
        return True
    if height_m is None:
        return None
    if lower is not None and height_m < lower:
        return False
    return not (upper is not None and height_m >= upper)


def classify(
    rules: Sequence[TerrainRule], height_m: float | None, octant: int
) -> tuple[str, int | None]:
    """Classify one steep segment by the day's rules for its region.

    The precedence of ``createClassifier`` in
    ``static/js/bulletin_terrain_core.js``: the highest decided rating that
    admits it, then undecided, then undescribed.

    Args:
        rules: The region's rules for the day.
        height_m: The segment's height, or None.
        octant: Its aspect octant, N=0 … NW=7.

    Returns:
        ``(state, rating)`` — the rating only for ``DESCRIBED``.

    """
    cannot_place = False
    for rule in sorted((r for r in rules if r["decided"]), key=lambda r: -r["rating"]):
        admitted = _admits(rule, height_m, octant)
        if admitted:
            return DESCRIBED, rule["rating"]
        cannot_place = cannot_place or admitted is None
    if cannot_place:
        return UNDECIDED, None
    for rule in rules:
        if not rule["decided"] and _admits(rule, height_m, octant) is not False:
            return UNDECIDED, None
    return UNDESCRIBED, None


def _segment_height(heights: Sequence[Any], index: int) -> float | None:
    """Return a segment's height: the mean of its two ends' known heights."""
    ends = [
        heights[i]
        for i in (index, index + 1)
        if i < len(heights) and isinstance(heights[i], int | float)
    ]
    return sum(ends) / len(ends) if ends else None


def _segment_length(points: Sequence[Sequence[float]], index: int) -> float:
    """Return a segment's length in metres, from its two boundary points."""
    (lon_a, lat_a, *_), (lon_b, lat_b, *_) = points[index], points[index + 1]
    return haversine_m(lat_a, lon_a, lat_b, lon_b)


def segment_midpoints(record: Mapping[str, Any] | None) -> list[tuple[float, float]]:
    """Return each segment's middle as ``(latitude, longitude)``.

    What ``regions_for_points`` is asked, to find each segment's region.

    Args:
        record: A terrain record, or None.

    Returns:
        One pair per segment; empty without a record.

    """
    if not record:
        return []
    points = record.get("points") or []
    return [
        (
            (points[i][1] + points[i + 1][1]) / 2,
            (points[i][0] + points[i + 1][0]) / 2,
        )
        for i in range(min(len(record.get("segments") or []), len(points) - 1))
    ]


def _steep_state(
    segment: Mapping[str, Any],
    rules: Sequence[TerrainRule] | None,
    height_m: float | None,
) -> tuple[int | None, str, int | None]:
    """Return one steep segment's octant, state and described rating.

    Args:
        segment: The segment, steep and answered.
        rules: Its region's rules for the day, or None when unrated.
        height_m: Its height, or None.

    Returns:
        ``(octant, state, rating)``; the octant is None on level ground.

    """
    name = octant_for(segment.get("aspect_deg"))
    octant = OCTANTS.index(name) if name is not None else None
    if rules is None:
        return octant, UNRATED, None
    if octant is None:
        # Level ground has no aspect; the tiles never paint it.
        return None, UNDESCRIBED, None
    state, rating = classify(rules, height_m, octant)
    return octant, state, rating


def measure(
    record: Mapping[str, Any] | None,
    segment_rules: Sequence[Sequence[TerrainRule] | None],
) -> TrackExposure | NoExposure:
    """Measure a line's steep ground against the day's rules.

    Args:
        record: The line's terrain record (``slope_samples``), or None.
        segment_rules: One entry per segment: its region's rules for the
            day, or None where no bulletin rated its region.

    Returns:
        The exposure, or ``NoExposure`` when there is no record, or the
        record holds no ground the terrain model answered.

    """
    if not record:
        return NoExposure(NOT_SAMPLED)
    points = record.get("points") or []
    segments = record.get("segments") or []
    heights = record.get("heights") or []

    totals = dict.fromkeys((DESCRIBED, UNDECIDED, UNDESCRIBED, UNRATED), 0.0)
    octant_m = [0.0] * len(OCTANTS)
    steep_m = unknown_m = 0.0
    answered = False
    peak: int | None = None
    for index in range(min(len(segments), len(points) - 1)):
        length = _segment_length(points, index)
        angle = segments[index].get("angle_deg")
        if not isinstance(angle, int | float):
            unknown_m += length
            continue
        answered = True
        if angle < STEEP_DEG:
            continue
        steep_m += length
        octant, state, rating = _steep_state(
            segments[index],
            segment_rules[index] if index < len(segment_rules) else None,
            _segment_height(heights, index),
        )
        if octant is not None:
            octant_m[octant] += length
        totals[state] += length
        if rating is not None:
            peak = max(peak or 0, rating)
    if not answered:
        return NoExposure(NO_TERRAIN_DATA)
    return TrackExposure(
        steep_m=steep_m,
        described_m=totals[DESCRIBED],
        undecided_m=totals[UNDECIDED],
        undescribed_m=totals[UNDESCRIBED],
        unrated_m=totals[UNRATED],
        unknown_m=unknown_m,
        peak_rating=peak,
        steep_octant_m=tuple(octant_m),
    )


def day_rules(
    regions: Iterable[MicroRegion], day: datetime.date
) -> dict[str, list[TerrainRule]]:
    """Return the day's terrain rules for each region with a built bulletin.

    The issue each region's page shows (``select_bulletins_for_regions``),
    one query for every region. A region with no bulletin that day, or
    whose pick did not build (SNOW-1368: a failed build describes nothing),
    is absent, so its ground reads as unrated rather than undescribed.

    Args:
        regions: The regions.
        day: The day.

    Returns:
        ``{region_id: rules}``.

    """
    regions = list(regions)
    if not regions:
        return {}
    picked = select_bulletins_for_regions(regions, day)
    return {
        region.region_id: derived_of(get_render_model(picked[region.pk]))[
            "terrain_rules"
        ]
        for region in regions
        if region.pk in picked and is_built(picked[region.pk])
    }
