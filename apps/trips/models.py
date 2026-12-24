"""
apps/trips/models.py — Database models for the trips application (SNOW-819).

Three models:

- ``Trip``: a route the organiser already owns, on a named day, meeting
  somewhere at a stated time. The geometry is a SNAPSHOT copied from the
  route at creation and never re-read, so renaming, editing or deleting the
  source route cannot change what a trip page shows the people going on it.
- ``TripParticipant``: one account on one trip. The organiser gets a row of
  their own at creation, so "everyone on this trip" is one relation with no
  union and no special case at the top of every roster query.
- ``TrackShare`` (SNOW-1572): one link to a trip's recorded track on the
  GPX Explorer. Read-only since SNOW-1733: nothing mints one, and an old
  ``/t/<token>/`` link redirects to the trip's line link (``line_token``).

**A line has one permanent link** (SNOW-1733). ``line_token`` is minted by
the first Share line and never changes, so a plan that later gets its
recording keeps its link; ``line_off_at`` is Stop sharing. See
``docs/decisions/a-line-has-one-permanent-link.md``.

**A trip is one object with a roster, not a thing that gets copied.** A
route can be handed out hundreds of times and each recipient sensibly gets
their own copy (``RouteShare``); a trip is the opposite — everyone on it is
meeting each other, at one place, at one time, so they belong on the same
row. See ``docs/decisions/a-trip-is-one-object-with-a-roster.md``.

**A plan and a trip are one object** (SNOW-1569). ``has_happened`` says
whether it holds something that shows the day happened: trip notes, an
observation filed for it, or a GPX with times. It is derived by
``apps.trips.services.happened.recompute_has_happened``, which every
service that changes one of those inputs calls inline, and stored only so
lists can filter on it. A trip made from an uploaded GPX with times carries
the recording on its own row (``timing``, ``started_at``,
``finished_at``, ``gpx_creator``, ``gpx_element``, ``source_point_count``
and ``original``, named and typed as ``Route``'s are), so it is no Route
at all. See ``docs/decisions/a-trip-is-a-day-a-route-is-a-line.md``.

**A plan keeps an estimate** (SNOW-1570): ``planned_duration`` and
``planned_moving``, copied from the source's recording when the plan is
made and never touched by Upload GPX, so the trip's page can say
"~4h30m, 3h00m moving" while the line itself carries no times.

The mutating entry points live in ``apps/trips/services/trips.py``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.durations import split_hours_minutes
from apps.core.models import BaseModel
from apps.routes.models import Route

if TYPE_CHECKING:
    import datetime

    from django.contrib.auth.models import User

    from track.terrain_heights import ClimbFigures


# ---------------------------------------------------------------------------
# QuerySet / Manager
# ---------------------------------------------------------------------------


class TripQuerySet(models.QuerySet["Trip"]):
    """Custom queryset for Trip."""

    def for_user(self, user: "User") -> "TripQuerySet":
        """Return every trip the user is ON, organised or joined.

        Scoped by PARTICIPATION and not by ``created_by``: the organiser
        holds a participant row of their own from the moment the trip is
        created (see ``TripParticipant``), so one filter answers both
        halves and no caller has to remember to union them.

        **A subquery, not ``filter(participants__user=user)``**, and the
        difference is not stylistic. That filter JOINS the participant
        table, and a later ``.annotate(Count("participants"))`` on the
        result reuses the same join — so the count sees only the rows the
        filter left standing, which is always exactly one: the viewer's
        own. A trip with eight people on it renders "1 person going" to
        every one of them, and nothing about the query looks wrong.
        Restricting by ``pk__in`` leaves the annotation a join of its own
        to count across. It also removes the duplicate-row hazard any
        multi-valued join carries.

        Args:
            user: The user to filter by.

        Returns:
            Filtered queryset.

        """
        return self.filter(
            pk__in=TripParticipant.objects.filter(user=user).values("trip_id")
        )

    def upcoming(self, on: "datetime.date") -> "TripQuerySet":
        """Return trips dated on or after ``on``, soonest first.

        A trip dated ``on`` counts as upcoming: the day it exists for has
        not finished, and a group still meeting this afternoon must not
        find their trip filed under "past" over breakfast.

        Args:
            on: The date to split against — normally today at the
                reader's own date, passed in rather than read here so the
                split is testable against a frozen clock.

        Returns:
            Filtered queryset, ordered soonest first.

        """
        return self.filter(date__gte=on).order_by("date", "start_time")

    def past(self, on: "datetime.date") -> "TripQuerySet":
        """Return trips dated strictly before ``on``, most recent first.

        Args:
            on: The date to split against. The boundary belongs to
                ``upcoming`` — see its docstring.

        Returns:
            Filtered queryset, ordered most recent first.

        """
        return self.filter(date__lt=on).order_by("-date", "-start_time")

    def not_happened(self) -> "TripQuerySet":
        """Return the plans: trips holding nothing that shows they happened.

        SNOW-1569: no notes, no observation and no GPX with times, whatever
        the date.

        Returns:
            Filtered queryset, in the caller's order.

        """
        return self.filter(has_happened=False)

    def happened(self) -> "TripQuerySet":
        """Return the trips that happened, latest first (SNOW-1569).

        A trip has happened once it holds trip notes, an observation or a
        GPX with times; it is read as a history, so the most recent day
        comes first.

        Returns:
            Filtered queryset, ordered most recent first.

        """
        return self.filter(has_happened=True).order_by("-date", "-start_time")

    def shared(self) -> "TripQuerySet":
        """Return trips whose share link works right now.

        The SQL twin of ``Trip.share_is_live``. Every read of a tokenised
        trip goes through here, so "unknown token", "revoked" and "expired"
        are decided in one place and answered identically — a holder of a
        real link and a guesser walking the token space must not be able to
        tell them apart.

        SNOW-1604: the example trip is live whatever its
        ``share_expires_at``, as ``RouteShareQuerySet.active()`` treats the
        example route. It still needs a token; nulling it stops the link.

        Returns:
            Filtered queryset of live-linked trips.

        """
        return self.filter(share_token__isnull=False).filter(
            models.Q(share_expires_at__gt=timezone.now()) | models.Q(is_example=True)
        )

    def example(self) -> "TripQuerySet":
        """Return the example trip (SNOW-1604), if one is set and live.

        At most one row is ever marked — the ``trips_trip_one_example``
        partial unique constraint holds it — and ``set_example_trip`` is
        the only writer.

        Returns:
            The live example trip, or an empty queryset.

        """
        return self.shared().filter(is_example=True)


# ---------------------------------------------------------------------------
# Trip
# ---------------------------------------------------------------------------


class Trip(BaseModel):
    """A planned outing: one route, one day, one meeting point, one roster.

    **The snapshot is the trip.** ``points``, ``bounds``, ``distance_m``,
    ``ascent_m``, ``descent_m``, ``duration``, ``point_count``,
    ``route_name`` and ``slope_samples`` are copied from the source
    ``Route`` when the trip is created and are never re-read from it.
    Everything a trip page draws comes from these fields, so a trip stays
    exactly what its organiser shared even after they rename, re-upload
    or delete the route it came from — and a participant
    who saved the route (SNOW-824) got the geometry they were shown rather
    than whatever the organiser's row happens to hold today.

    ``ascent_m`` and ``descent_m`` are nullable and the null is copied AS
    NULL, never as zero. ``Route``'s own docstring is explicit that "we
    don't know" and "flat" are different facts, and flattening one into the
    other is a safety-relevant lie about terrain somebody is about to ski.

    ``duration`` (SNOW-995) is the same rule applied to the length of the
    day, and it is the ONE thing a trip takes from the source route's
    timing. The ``started_at``/``finished_at`` pair stays off the snapshot
    because those are timestamps and the recording happened on some other
    day; a duration is a length, and a six-hour track describes a six-hour
    day whenever it is skied. That the recorder may have been faster than
    this group, or stopped an hour for lunch, does not change a long day
    into a short one — and the organiser has ``description`` to say so.

    ``date`` and ``start_time`` are **wall-clock at the meeting point**,
    stored as a plain ``DateField`` and ``TimeField`` and never combined
    into an aware datetime. This looks like a breach of the project's
    "every datetime carries tzinfo" convention and is not one: neither
    field is a datetime. Converting would be the bug — "07:30" is what the
    organiser typed and what everyone standing at the lift station will
    read off their own watch, and rendering it through a friend's phone
    timezone would show a group member in another country a different
    meeting time for the same meeting.

    ``route`` is **provenance only**. It records which route this trip was
    planned from, for the organiser's own benefit and for a later "trips on
    this route" read; NO rendering path follows it, and none should. It is
    nullable (``SET_NULL``) because the organiser may delete their route
    and the trip must survive intact — which it does, because the snapshot
    above is what the page reads.

    ``meeting_point`` is ``PROTECT``, and that is not negotiable.
    ``apps.locations.services.orphans.delete_location_if_orphaned`` asks the
    database "is anything still referencing this location?" by catching
    ``ProtectedError``; a ``SET_NULL`` or ``CASCADE`` referent would answer
    "no" while still pointing at the row, and would silently break that
    sweep for every app that mints anonymous locations.

    ``share_token`` and ``share_expires_at`` are the ONE link a trip has
    (SNOW-821), and there is no ``TripShare`` table — see the fields' own
    comment. The expiry derives from ``date``, not from the mint time: a
    trip planned three months out must not have its link die two months
    before the day it exists for.
    """

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="trips_created",
        help_text=(
            "The organiser — the account that created this trip. "
            "Organiser-ness is derived from this column, never stored a "
            "second time on the participant row."
        ),
    )
    route = models.ForeignKey(
        "routes.Route",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="trips",
        help_text=(
            "The route this trip was planned from. PROVENANCE ONLY — no "
            "rendering path follows it; the snapshot fields below are what "
            "every surface reads. Nulled when the organiser deletes the "
            "route, which leaves the trip intact."
        ),
    )
    meeting_point = models.ForeignKey(
        "locations.Location",
        on_delete=models.PROTECT,
        related_name="trips",
        help_text=(
            "Where the group meets. A Location minted for this trip alone, "
            "carrying no name and no kind. PROTECT — see the class "
            "docstring for why the orphan sweep depends on it."
        ),
    )
    date = models.DateField(
        help_text=(
            "The day of the trip, as a wall-clock date at the meeting "
            "point. Never converted between timezones."
        ),
    )
    start_time = models.TimeField(
        help_text=(
            "The meeting time, as wall-clock at the meeting point. Never "
            "converted between timezones — see the class docstring."
        ),
    )
    name = models.CharField(
        max_length=100,
        blank=True,
        help_text=(
            "The organiser's label for the trip. May be blank, in which "
            "case surfaces fall back to route_name."
        ),
    )
    description = models.TextField(
        blank=True,
        help_text=(
            "The organiser's note to the group — what to bring, where to "
            "park, who has the rope. Plain text, auto-escaped on render."
        ),
    )
    # SNOW-1563: the after-the-day write-up, kept apart from ``description``,
    # which is the organiser's note to the group before it.
    notes = models.TextField(
        blank=True,
        help_text=(
            "Trip notes: the organiser's write-up of how the day went, added "
            "on any day. Saved like any other field; notes make the plan a "
            "trip. Plain text, auto-escaped on render."
        ),
    )
    points = models.JSONField(
        help_text=(
            "Snapshot of the route's simplified track as [[lon, lat, ele], "
            "…] in GeoJSON axis order, copied at creation and never "
            "re-read from the route."
        ),
    )
    # SNOW-1732: where the kept line has a gap. Default [] is a line with
    # none, which every trip is until an edit keeps more than one window.
    breaks = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            "Where the kept line has a gap (SNOW-1732): the index in points "
            "of the first kept point after each gap, ascending. A gap is not "
            "ground: it has no length, climb, time, slope segment or drawn "
            "line, and every reader works the line stretch by stretch "
            "(track/stretches.py). [] means a line with no gap."
        ),
    )
    crossed_regions = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            "The MicroRegion.region_ids the track crosses, in the order it "
            "first enters each (SNOW-945). Null until resolved; [] when the "
            "track is outside coverage."
        ),
    )
    bounds = models.JSONField(
        help_text=(
            "Snapshot of the route's GeoJSON bbox: "
            "[min_lon, min_lat, max_lon, max_lat]."
        ),
    )
    distance_m = models.FloatField(
        help_text="Snapshot of the route's length in metres.",
    )
    ascent_m = models.FloatField(
        null=True,
        blank=True,
        help_text=(
            "Snapshot of the route's total climb in metres. Null — not "
            "zero — when the source route had no elevation data at all."
        ),
    )
    descent_m = models.FloatField(
        null=True,
        blank=True,
        help_text=(
            "Snapshot of the route's total drop in metres, as a positive "
            "magnitude. Null on the same condition as ascent_m."
        ),
    )
    duration = models.DurationField(
        null=True,
        blank=True,
        help_text=(
            "Snapshot of how long the source route's recording took — the "
            "length of the day, not a time of day. A LENGTH rather than a "
            "pair of timestamps, which is why a trip may carry it while "
            "started_at/finished_at stay off the snapshot: the route was "
            "recorded on some other day, but a six-hour track describes a "
            "six-hour day whenever it is skied. Elapsed, so it counts every "
            "stop the recording sat through. Null — not zero — when the "
            "source route was untimed, which is the common case: only an "
            "activity or workout export carries per-point times, and a "
            "route or course export carries none."
        ),
    )
    # SNOW-1570: the estimate a plan carries from the recording it was
    # planned from, kept apart from ``duration`` because Upload GPX
    # (``replace_trip_line``) overwrites that field with the day's own
    # recording, and the plan's estimate must survive it.
    planned_duration = models.DurationField(
        null=True,
        blank=True,
        help_text=(
            "The planned estimate's total time, copied at creation from the "
            "source's recording (total time, stops included). Never "
            "touched by Upload GPX. Null when the source was untimed or the "
            "trip was made from an upload."
        ),
    )
    planned_moving = models.DurationField(
        null=True,
        blank=True,
        help_text=(
            "The planned estimate's moving time: the source recording's "
            "total less its pauses and lift rides. Null on the same "
            "conditions as planned_duration, and when the source had no "
            "timing record."
        ),
    )
    point_count = models.PositiveIntegerField(
        help_text="Number of coordinates stored in points.",
    )
    route_name = models.CharField(
        max_length=100,
        blank=True,
        help_text=(
            "The source route's label at the moment the trip was created. "
            "The fallback for a trip with no name of its own, and the seed "
            "for a saved copy's name (SNOW-824)."
        ),
    )
    slope_samples = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            "Snapshot of the source route's terrain record, in the shape "
            "Route.slope_samples stores (see "
            "apps/routes/services/slope_segments.py). Copied at creation "
            "and never re-read, like the geometry beside it — the ground "
            "under a track is as static as the track. Null means NEVER "
            "SAMPLED, which is not the same fact as a segment carrying an "
            "unknown reason."
        ),
    )
    track_render = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            "The snapshot drawn as the map draws a route, in "
            "Route.track_render's shape (SNOW-1309): built from points and "
            "slope_samples whenever either is written, and only read "
            "after. Null or an old 'v' means not built yet."
        ),
    )

    # --- The recording (SNOW-1562) -----------------------------------------
    #
    # A trip given an uploaded GPX with times keeps the recording here, in
    # the fields a recorded Route keeps it in and under the same names, so
    # the route services that read a recording (the GPX export, the edit,
    # the lift naming) read a trip as they read a route. A plan leaves all
    # of them null or blank: a plan is never a recording (``_snapshot_of``
    # strips the times).
    #
    # SNOW-1569: ``has_happened`` is derived from notes, observations and
    # ``started_at`` by ``recompute_has_happened`` and never set by hand.
    has_happened = models.BooleanField(
        default=False,
        db_index=True,
        help_text=(
            "Whether the trip holds something that shows it happened: trip "
            "notes, an observation or a GPX with times. Derived by "
            "recompute_has_happened, never set by hand. False means a plan."
        ),
    )
    timing = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            "A tour's recording: pauses, signal gaps and lift rides as "
            "offsets on the points' t, in Route.timing's shape "
            "(track/timing.py). A plan copied from a recorded day holds "
            'only its lift rides, as {"lift_ranges": [{from_m, to_m, '
            "kind, duration_s}]} in metres along the points (SNOW-1736). "
            "Null for any other plan and for an untimed tour."
        ),
    )
    started_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "A tour's first recorded point's own <time>, as on a Route. "
            "Null for a plan."
        ),
    )
    finished_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "A tour's last recorded point's own <time>. Null on the same "
            "condition as started_at; the pair is read together."
        ),
    )
    # SNOW-1650: the day's pace record (track/pace.py), rebuilt by
    # apps.trips.services.pace.refresh_trip_pace whenever the recording,
    # its terrain or its render changes. Null for a plan and an untimed
    # tour; personal_pace reads the organiser's records.
    pace = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            "The recorded day's pace record: lift rides, and Munter units, "
            "leg time and height for its climbs and descents (track/pace.py). "
            "Null for a plan or an untimed tour."
        ),
    )
    gpx_creator = models.CharField(
        max_length=64,
        blank=True,
        default="",
        help_text=(
            "The uploaded GPX root's creator attribute, the device or app "
            "that recorded the tour, as Route.gpx_creator. Blank for a plan."
        ),
    )
    gpx_element = models.CharField(
        max_length=3,
        choices=Route.GpxElement.choices,
        blank=True,
        default="",
        help_text=(
            "Which GPX element a tour's points came from, as "
            "Route.gpx_element; kept too for an untimed GPX uploaded into "
            "a trip (SNOW-1732). Blank for any other plan."
        ),
    )
    source_point_count = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text=(
            "How many coordinates the tour's uploaded file carried before "
            "simplification, as Route.source_point_count. Null for a plan."
        ),
    )
    original = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            "The tour before its organiser first removed its start or its "
            "end, in Route.original's shape (apps/routes/services/edits.py), "
            "kept windows and all (SNOW-1732). Null means never edited."
        ),
    )

    # --- Sharing (SNOW-821) ------------------------------------------------
    #
    # ONE LINK PER TRIP, and the token lives here rather than on a TripShare
    # table. ``RouteShare`` is a separate model because a route is handed out
    # in many independent grants, each with its own claim counters worth
    # auditing; a trip is one object with one roster, so a second grant would
    # be a second name for the same thing. The cost is stated so it is a
    # choice: no per-link audit trail, and no way to hand two groups
    # different links. Neither is a thing a trip needs — the roster is the
    # record of who came.
    share_token = models.CharField(
        max_length=32,
        null=True,
        blank=True,
        unique=True,
        db_index=True,
        help_text=(
            "URL-safe random token used in the /trips/s/<token>/ short URL. "
            "Null until the organiser shares the trip; sharing again "
            "replaces it."
        ),
    )
    share_expires_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "When the link stops working: the end of the day after the "
            "trip when shared before it, or 24 hours after a share made on "
            "the day or later — see share_is_live."
        ),
    )

    # --- The line's own link (SNOW-1733) -----------------------------------
    #
    # Share line hands out ``/l/<line_token>/``: the line alone, with none
    # of the trip's notes, people or meeting point. Minted on the first
    # Share line, from one namespace shared with ``Route.line_token``
    # (apps/trips/services/line_links.py), and NEVER replaced: a plan that
    # later gets its recording keeps the same link. Stop sharing stamps
    # ``line_off_at``; sharing again clears it, so the same link works again.
    line_token = models.CharField(
        max_length=32,
        null=True,
        blank=True,
        unique=True,
        help_text=(
            "URL-safe random token in the line's /l/<token>/ link (SNOW-1733). "
            "Null until someone on the trip first shares the line; never "
            "changes after."
        ),
    )
    line_off_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "When Stop sharing turned the line's link off; null while it "
            "works. Sharing again clears it."
        ),
    )

    # --- The example trip (SNOW-1604) --------------------------------------
    #
    # The sample shared trip the homepage's Trips card opens. An ordinary
    # shared trip with one flag, as the example route is an ordinary
    # RouteShare with one (docs/decisions/the-example-route-is-a-flagged-share.md):
    # its link never expires, nobody can join it, and its page always shows
    # it as today's (``apps.trips.views._present_example``).
    is_example = models.BooleanField(
        default=False,
        db_index=True,
        help_text=(
            "The sample shared trip the homepage opens (SNOW-1604). Its link "
            "never expires, nobody can join it, and its page always shows "
            "today. At most one; set only by set_example_trip."
        ),
    )

    objects = TripQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        # A trip is read as an agenda, so the default order is the one an
        # agenda has: the day it happens, then the time it starts. Every
        # other model in this project orders by ``-created_at``, which for a
        # trip would sort by when it was planned — a fact nobody reads.
        ordering = ["date", "start_time"]
        constraints = [
            # One example, ever (SNOW-1604): ``trips:example`` reads a
            # single row, and two marked rows would make which one a
            # visitor sees depend on query order.
            models.UniqueConstraint(
                fields=["is_example"],
                condition=models.Q(is_example=True),
                name="trips_trip_one_example",
            ),
        ]

    @property
    def share_is_live(self) -> bool:
        """Whether this trip's share link works right now.

        The row-level twin of ``TripQuerySet.shared()``, for a trip already
        in hand. Both state the same two conditions — a token exists, and
        the window is still open — because Django has no way to share a
        predicate between Python and SQL; the pair is asserted equivalent
        by ``tests/trips/test_models.py``, exactly as ``RouteShare``'s is.

        Returns:
            True when the token is set and has not expired, or the trip is
            the example (SNOW-1604), which never expires.

        """
        return self.share_token is not None and (
            self.is_example
            or (
                self.share_expires_at is not None
                and self.share_expires_at > timezone.now()
            )
        )

    @property
    def line_is_live(self) -> bool:
        """Whether the line's own link opens right now (SNOW-1733).

        Returns:
            True when a token was minted and Stop sharing has not turned it
            off.

        """
        return self.line_token is not None and self.line_off_at is None

    @property
    def distance_km(self) -> float:
        """Return ``distance_m`` in kilometres.

        A display helper, matching ``Route.distance_km``: metres is what
        the maths produces, kilometres is what a route is read in.
        """
        return self.distance_m / 1000

    @property
    def duration_hm(self) -> dict[str, str] | None:
        """Return the day's length split for display, or ``None`` if unknown.

        A display helper matching ``Route.duration_hm``, and deliberately
        the SAME helper underneath
        (``apps.core.durations.split_hours_minutes``): a reader meeting
        "4h05m" on a route and on the trip planned from it is meeting one
        measurement, and two spellings would read as two.

        Returns:
            ``{"hours": "4", "minutes": "05"}``, ``{"hours": "",
            "minutes": "41"}``, or ``None`` when the source route was
            untimed — in which case the caller omits the figure entirely
            rather than dashing it, the same contract ``ascent_m``'s null
            carries in ``_trip_stats.html``.

        """
        return split_hours_minutes(self.duration)

    @property
    def display_name(self) -> str:
        """Return the trip's label, falling back to the source route's.

        A trip may be created with no name — the ordinary case is a group
        going up a route that already has one — and every surface should
        then read the route's own label rather than a blank line or an
        invented "Untitled".
        """
        return self.name or self.route_name

    @property
    def climb(self) -> ClimbFigures:
        """Return the ascent and descent to show for this trip (SNOW-1043).

        The terrain model's figures when the slope record carries heights,
        the stored ``ascent_m`` / ``descent_m`` otherwise — the rule is
        ``terrain_heights.climb_figures``, and every surface that quotes a
        figure reads it through here or through that function, so the map
        feed and the templates cannot disagree. Read from the row's own
        ``points`` and ``slope_samples``: no query. A plain property rather
        than a cached one, because the sampler writes ``slope_samples`` to
        a row a caller may already hold; a template that reads it more than
        once binds it once with ``with``.

        Returns:
            ``ClimbFigures(ascent_m, descent_m)``, either possibly None.

        """
        # Imported here rather than at module scope: the service imports
        # the slope sampler, which imports ``apps.routes.models``.
        from track.render import is_current  # noqa: PLC0415
        from track.terrain_heights import (  # noqa: PLC0415
            ClimbFigures,
            climb_figures,
        )

        # SNOW-1309: the stored render's figures, which the map reads too.
        if is_current(self.track_render):
            return ClimbFigures(
                self.track_render["ascent_m"], self.track_render["descent_m"]
            )
        from apps.routes.services.track_render import (  # noqa: PLC0415
            lift_ranges_of,
        )

        # SNOW-1736: the climb ridden on a lift is left out, as the render's
        # is: a tour's rides by time, a copy's in metres.
        # SNOW-1732: and no pair across a gap counts.
        return climb_figures(
            self.points,
            self.slope_samples,
            self.ascent_m,
            self.descent_m,
            lift_ranges_of(self.points, self.timing, self.breaks),
            self.breaks,
        )

    def to_string(self) -> str:
        """Return a concise human-readable description of this trip.

        Format: ``"{label} — {date} {start_time}"``
        """
        label = self.display_name or "Untitled trip"
        return f"{label} — {self.date:%Y-%m-%d} {self.start_time:%H:%M}"

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()


# ---------------------------------------------------------------------------
# TripParticipant
# ---------------------------------------------------------------------------


class TripParticipantQuerySet(models.QuerySet["TripParticipant"]):
    """Custom queryset for TripParticipant."""

    def for_trip(self, trip: Trip) -> "TripParticipantQuerySet":
        """Return the roster for one trip, in join order.

        Args:
            trip: The trip whose roster is wanted.

        Returns:
            Filtered queryset.

        """
        return self.filter(trip=trip)


class TripParticipant(BaseModel):
    """One account on one trip.

    **The organiser gets a row here at creation.** It would be smaller not
    to — ``Trip.created_by`` already names them — but then "everyone on
    this trip" would be a union of a foreign key and a relation, written
    out at the top of every roster query, count and template loop, and
    eventually written out wrongly in one of them. Organiser-ness stays
    DERIVED (``trip.created_by_id == user.id``) rather than becoming a
    second column that can disagree with the first.

    ``(trip, user)`` is unique, so joining is naturally idempotent at the
    database level; ``apps.trips.services.participants.join_trip`` makes it
    idempotent at the service level too, so a double-tapped Join never
    surfaces an ``IntegrityError`` on a request path.

    ``joined_at`` is a real field rather than a read of ``created_at``: the
    roster is ordered by it, and ordering a user-facing list by a BaseModel
    audit column would make the display depend on a column nothing else
    treats as meaningful.
    """

    trip = models.ForeignKey(
        Trip,
        on_delete=models.CASCADE,
        related_name="participants",
        help_text=(
            "The trip this participation is on. CASCADE — deleting a trip "
            "removes it for everyone, which is what the delete confirmation "
            "says it does."
        ),
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="trip_participations",
        help_text="The account going on the trip.",
    )
    joined_at = models.DateTimeField(
        default=timezone.now,
        help_text=(
            "When this account joined. The organiser's row carries the "
            "moment the trip was created."
        ),
    )

    objects = TripParticipantQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        # Join order, so the roster reads as the group filled up — and the
        # organiser, whose row is written first, is always at the top.
        ordering = ["joined_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["trip", "user"],
                name="unique_trip_participant",
            ),
        ]

    @property
    def display_label(self) -> str:
        """Return how this person is NAMED on a roster.

        Their ``Account.display_name`` when they set one, and otherwise the
        LOCAL PART of their email address — never the whole address.

        The full address is what an account signs in with and what a
        stranger would need to attempt one, and a trip roster is read by
        every other person on the trip, several of whom the organiser may
        have added and one of whom may have forwarded the link before it
        was joined. The local part identifies somebody to people who
        already know them, which is exactly the audience, and is not a
        deliverable address.

        Reading through ``user.account`` costs no query when the caller
        used ``roster_for``, which selects it; ``Account`` is a OneToOne
        that a plain staff superuser may not have, so its absence is
        handled rather than raised.

        THE RULE ITSELF LIVES IN THE SERVICE LAYER since SNOW-848 —
        ``apps.trips.services.participants.display_label_for`` — because
        the organiser attribution on a trip page needs the same answer for
        ``trip.created_by``, who is reached without a roster row. Two
        copies of "never show the whole address" is one copy too many.

        Returns:
            A short label for this person.

        """
        # Imported here rather than at module scope: the service imports
        # this module, so a top-level import back would close the loop.
        from apps.trips.services.participants import (  # noqa: PLC0415
            display_label_for,
        )

        return display_label_for(self.user)

    def to_string(self) -> str:
        """Return a concise human-readable description of this row.

        Format: ``"{user} on {trip}"``
        """
        return f"{self.user} on {self.trip.to_string()}"

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()


# ---------------------------------------------------------------------------
# TrackShare
# ---------------------------------------------------------------------------


class TrackShareQuerySet(models.QuerySet["TrackShare"]):
    """Custom queryset for TrackShare."""

    def live(self) -> "TrackShareQuerySet":
        """Return the shares that still open, the ones never revoked.

        Returns:
            Filtered queryset.

        """
        return self.filter(revoked_at__isnull=True)


class TrackShare(BaseModel):
    """One link to a trip's track on the GPX Explorer (SNOW-1572).

    READ-ONLY SINCE SNOW-1733. Nothing mints one any more: Share line hands
    out the trip's own line link (``Trip.line_token``). The rows stay so an
    old ``/t/<token>/`` link still resolves: a live row redirects to the
    line's link, a revoked one still answers 410.

    Share track hands out ``/t/<token>/`` on gpx.snowdesk.info: the line and
    its times, with the trip's name, date and "Shared by", and nothing else
    of the trip. It is its own row rather than a second token on ``Trip``
    for two reasons, both the user scope's:

    * **Stop sharing the track must not touch the trip's own link.**
      ``Trip.share_token`` is the trip page's; this row is the track's.
    * **An old link must say it is no longer shared.** A nulled token is
      indistinguishable from one that never existed, so Stop sharing
      stamps ``revoked_at`` and keeps the row: the page answers 410 with
      "This track is no longer shared." for it, and 404 only for a token
      that matches no row.

    One live share per trip, enforced by the partial unique constraint
    below. Minting while one is live answers it; minting after a revoke
    writes a new row with a new token, so the revoked link stays dead.
    There is no expiry: the user scope names none. A deleted trip takes
    its rows with it (CASCADE), so its link is a plain 404.

    See ``docs/decisions/a-track-share-is-its-own-revocable-row.md``.
    """

    trip = models.ForeignKey(
        Trip,
        on_delete=models.CASCADE,
        related_name="track_shares",
        help_text=(
            "The trip whose recorded track this link shows. CASCADE: a "
            "deleted trip's track link answers not found."
        ),
    )
    token = models.CharField(
        max_length=32,
        unique=True,
        help_text=(
            "URL-safe random token in the Explorer's /t/<token>/ address, "
            "from secrets.token_urlsafe(8). Kept after a revoke, so the "
            "old link can say it is no longer shared."
        ),
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="track_shares",
        help_text=(
            "The organiser who shared the track; the page's 'Shared by' is "
            "their display name, when they set one."
        ),
    )
    revoked_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When Stop sharing the track turned the link off; null while live.",
    )

    objects = TrackShareQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["trip"],
                condition=models.Q(revoked_at__isnull=True),
                name="unique_live_track_share",
            ),
        ]

    @property
    def is_live(self) -> bool:
        """Whether this link still opens: the row-level twin of ``live()``.

        Returns:
            True while ``revoked_at`` is unset.

        """
        return self.revoked_at is None

    def to_string(self) -> str:
        """Return a concise human-readable description of this share.

        Format: ``"Track of {trip} ({live|revoked})"``
        """
        state = "live" if self.is_live else "revoked"
        return f"Track of {self.trip.to_string()} ({state})"

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()
