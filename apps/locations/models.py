"""
apps/locations/models.py — Database models for the locations application.

Defines the two models that make ``Location`` the domain primitive
(``docs/decisions/location-is-the-primitive.md``):

* ``Location`` — a point on the map that we keep. A resort's village, its
  mid-station and its peak; a saved favourite; a field observation; a region
  centroid. One table, because a curated place is simply a ``Location`` that
  has a ``name`` — there is no separate curated-place model, so Mont Fort is
  one row that Verbier, Nendaz, Veysonnaz and Thyon all reference and the
  sharing falls out of the model rather than needing a table to express it.
* ``ResortLocation`` — the explicit through model joining a ``Resort`` to its
  locations, carrying the ``role`` each plays *for that resort*.
* ``PlaceCandidate`` — a village from OpenStreetMap waiting for staff to
  approve or drop it as a listed place (SNOW-1609). Operations data, never
  synced; an approved one points at the ``Location`` it became.
* ``PlaceSuggestion`` — a fact a signed-in reader suggested for a listed
  place, or their "Not a ski village?" (SNOW-1610). Shown unchecked until
  staff check or reject it; user data, never synced.

**A row exists for a place we keep.** A transient coordinate — a live GPS
fix, a GPX trackpoint — is resolved *against* locations without minting one.
``Route.points`` stays a JSONField of simplified trackpoints; those are
geometry, not places. "Everything is a location" means every *place*, not
every *coordinate*.

``elevation_m`` is nullable and populated out-of-band: resolving it needs an
Open-Meteo elevation call, which cannot ride on a model save.
``link_region_centroid_locations`` fills it for region centroids, and
``apps.favourites.services`` for a location minted from a favourite.

``what3words`` (SNOW-840) is nullable for the same reason as
``elevation_m``: it is derived from the coordinate by an HTTP call that
cannot ride on a model save, so it is resolved out of band — by the
``fill_what3words`` command, or at mint time where a service already
reaches the network — and null until that has happened. It does NOT expire — see
docs/decisions/what3words-addresses-are-stored-indefinitely.md — and
``what3words_fetched_at`` records when the conversion happened rather than
starting a clock. The pair is still read through the ``three_word_address``
property, which normalises the empty column to None so no caller has to.

Which coordinate on which model is exact, approximate or derived is written
down in ``docs/locations.md``.
"""

from __future__ import annotations

import logging
import secrets
from typing import TYPE_CHECKING

from django.conf import settings
from django.db import models
from django.urls import reverse

if TYPE_CHECKING:
    from datetime import datetime

    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser

    from apps.regions.models import MicroRegion

from apps.core.models import BaseModel

logger = logging.getLogger(__name__)


def generate_short_id() -> str:
    """Mint an eleven-character URL-safe id for a ``Location`` (SNOW-797).

    ``secrets.token_urlsafe(8)`` — 64 bits, the generator and width
    ``BulletinShare`` and ``RouteShare`` already use. It is the field's
    ``default=`` rather than a ``save()`` override or a per-call-site mint,
    following ``BaseModel.uuid``: a default is the one place a creation
    path cannot forget. Over a few hundred rows a collision is vanishingly
    unlikely, and the unique constraint is the backstop.

    Never all digits: ``/weather/<int:location_id>/`` — the legacy redirect
    — and ``/weather/<short_id>/`` share a prefix, and an all-digit token
    would be claimed by the integer route. ``ShortIdConverter`` rejects the
    same shape, so the two routes are disjoint by construction rather than
    by ordering. The re-draw fires about once in 10**9 mints.

    Returns:
        A fresh eleven-character token.

    """
    while True:
        token = secrets.token_urlsafe(8)
        if not token.isdigit():
            return token


# ---------------------------------------------------------------------------
# QuerySet / Manager
# ---------------------------------------------------------------------------


# The curated estate — "which locations matter" — written once so
# ``public()``, ``active()`` and ``visible_to()`` cannot drift apart. If it
# were spelled out separately in each method, a clause added to one would
# silently not reach the others — and the direction that fails is the
# dangerous one, since a public feed built from a stale predicate leaks
# private pins.
#
# SNOW-1144: a resort's map pin is a ``Location`` (``Resort.location``,
# reverse ``pinned_resorts``), and it is curated in the same sense a
# ``ResortLocation`` is — the resort is public, and so is where it is. Without
# this clause a resort pinned since SNOW-1144 would get no weather fetched.
#
# SNOW-1726: an SLF snow station's point (``SnowStation.location``, reverse
# ``snow_stations``) is curated too — SLF named and placed it, and it is a
# weather point anyone may see. Only an active link counts: a silent
# station's own point is kept (``location_active=False``) but is no
# weather point until the station reports again.
_CURATED = (
    models.Q(resort_locations__isnull=False)
    | models.Q(micro_regions__isnull=False)
    | models.Q(pinned_resorts__isnull=False)
    | models.Q(snow_stations__location_active=True)
)

# SNOW-1510: the rows with weather of their own — ``_CURATED`` narrowed to
# the points of a *curated* resort. A resort listed before it is curated
# (``Resort.curated`` False) is public, and so are its pin and links, but
# Snowdesk pays for no forecast at them: they borrow the nearest fetched
# point (docs/decisions/a-resort-is-listed-before-it-is-curated.md). Region
# centroids are always fetched.
#
# SNOW-1628: until a reader opens it. A listed resort's points are stamped
# ``weather_requested_at`` on its first view, and a stamped point a resort
# reaches is fetched from then on. A stamped row no resort reaches — a
# listed place — stays unfetched.
#
# SNOW-1726: an active snow station's point is always fetched, at the
# station.
_FETCHED = (
    models.Q(resort_locations__resort__curated=True)
    | models.Q(micro_regions__isnull=False)
    | models.Q(pinned_resorts__curated=True)
    | models.Q(snow_stations__location_active=True)
    | (
        models.Q(weather_requested_at__isnull=False)
        & (
            models.Q(pinned_resorts__isnull=False)
            | models.Q(resort_locations__isnull=False)
        )
    )
)


class LocationQuerySet(models.QuerySet["Location"]):
    """Custom queryset for Location."""

    def named(self) -> "LocationQuerySet":
        """Return curated locations — those carrying a name.

        Naming is a curation act: a location minted from a favourite or a
        field observation carries no name and no kind, so this is the
        boundary between the curated estate and the anonymous points that
        exist because a user put something somewhere.

        The boundary is load-bearing for the sheets. ``import_locations``
        deletes within it, ``dump_locations_sheets`` emits within it, and
        the in-map editor writes within it — so a ``ResortLocation``
        pointing at a location *outside* it cannot be written to the
        links sheet and will not survive a round trip. The admin's
        inline can still create one; ``dump_locations_sheets`` warns
        rather than dropping it in silence.

        Returns:
            Filtered queryset of locations with a non-empty name.

        """
        return self.exclude(name="")

    def reference_data(self) -> "LocationQuerySet":
        """Return the locations the reference-data service owns.

        A row is reference data when it carries the service's uuid
        (``source_uuid``, SNOW-1253): it came from, or is mirrored into,
        ingest's ``SourceLocation`` list, and its weather is applied from
        the service rather than fetched here. Everything else — a
        favourite's pin, a trip's meeting point, a field report — is this
        instance's user data.

        Not ``named()``: a user can name a favourite, so a name says nothing
        about where a row came from
        (``docs/decisions/reference-data-has-one-source-of-truth.md``).

        Returns:
            Filtered queryset of locations carrying a ``source_uuid``.

        """
        return self.filter(source_uuid__isnull=False)

    def anonymous(self) -> "LocationQuerySet":
        """Return locations carrying no name — the complement of ``named()``.

        Returns:
            Filtered queryset of locations with an empty name.

        """
        return self.filter(name="")

    def public(self) -> "LocationQuerySet":
        """Return the locations anyone may see — the curated estate and the places.

        A location is public when a ``ResortLocation``, a resort's pin
        (``Resort.location``, SNOW-1144) or a
        ``MicroRegion.centroid_location`` reaches it: someone curated it as
        a place, and it is already visible on a resort page or a bulletin.
        **A ``Favourite`` does not make a location public**, and neither
        does a ``FieldObservation``.

        This is the set the map's weather feed renders (SNOW-761). It is
        deliberately narrower than ``active()``: a favourite is one
        person's private pin, and putting it on a public feed would show a
        stranger's saved place — and its coordinates — to everyone. The
        pre-SNOW-762 ``/api/forecast-weather.geojson`` excluded
        favourite-only points for exactly this reason, and that contract
        survives here.

        SNOW-1608: **a listed place is public too** (``listed``). A place
        is a named point — a village search finds — that staff added
        without curating it into a resort, so it is reference data anyone
        may see, but it is not ``fetched()``: it borrows the nearest
        curated forecast (docs/decisions/a-place-is-listed-before-it-is-
        curated.md). So this set is now wider than ``fetched()``, and the
        two answer different questions.

        SNOW-1726: an SLF snow station's point (``SnowStation.location``)
        is public too while the link is active: a station SLF names is a
        weather point.

        ``.distinct()`` because a location reached from both sides — a
        resort's village that is also a region centroid — joins twice.

        Returns:
            Filtered queryset of locations reachable from a resort, a
            region centroid or a snow station, or listed as a place.

        """
        return self.filter(_CURATED | models.Q(listed=True)).distinct()

    def fetched(self) -> "LocationQuerySet":
        """Return the locations that have weather of their own — the curated estate.

        SNOW-1608 split this from ``public()``: a ``ResortLocation``, a
        resort's pin or a region centroid reaches the row, so Snowdesk pays
        to fetch its forecast. A listed place that nothing curates is
        public but not fetched; it borrows. Callers that start a fetch or
        choose a forecast to borrow ask this — ``fetch_weather``, the map's
        weather feed, ``nearest.forecast_candidates``.

        SNOW-1510: only a *curated* resort's pin and links count. An
        uncurated resort is public, but its points borrow too — until a
        reader first opens it (SNOW-1628, ``weather_requested_at``), after
        which they are fetched for good.

        SNOW-1726: a snow station's point is fetched, at the station's own
        coordinate and height (``Location.forecast_point``).

        Returns:
            Filtered queryset of locations reachable from a curated resort,
            a region centroid or a snow station.

        """
        return self.filter(_FETCHED).distinct()

    def places(self) -> "LocationQuerySet":
        """Return the listed places nothing has curated yet.

        SNOW-1608. A place is a named ``Location`` staff listed
        (``listed``) that no resort, resort link or region centroid
        reaches. Once a resort is created at it, it is ``fetched()`` and
        leaves this set — search then shows the resort, not the place —
        and ``listed`` stays True as provenance.

        SNOW-1726: nor a point a snow station references, active or not:
        it is the station's.

        Returns:
            Filtered queryset of listed, uncurated locations.

        """
        return self.filter(
            listed=True,
            resort_locations__isnull=True,
            micro_regions__isnull=True,
            pinned_resorts__isnull=True,
            snow_stations__isnull=True,
        )

    def active(self) -> "LocationQuerySet":
        """Return the locations worth spending an upstream call on.

        **The curated estate, and nothing else** (Hugo, 2026-10-28):
        Snowdesk decides where a forecast is fetched, because Snowdesk pays
        for it. This is the set ``fetch_weather`` walks — one Open-Meteo
        call per row per run, four runs a day — so its cost is fixed by
        what we curate, not by how many users there are.

        Until then it also held every ``Favourite``'s location and the
        meeting point of every trip still ahead (SNOW-1217). Neither buys a
        fetch now: a saved pin and a trip borrow the nearest curated
        forecast and say which one it is
        (``apps.weather.services.nearest``).

        **The same rows as ``public()``, asked a different question.**
        ``public()`` answers "what may anyone see"; this answers "what do
        we pay to fetch". They coincide by policy, not by definition, so
        callers keep asking the question they mean: if a paid
        "Fetch forecast" for a private pin ever lands, it widens this and
        must never widen ``public()``.

        **A location reached only by a ``FieldObservation`` is excluded.**
        A field report is a user saying "this happened here"; it is not a
        request for a forecast. The exclusion is asserted in
        ``tests/locations/test_models.py`` rather than left to this
        docstring.

        SNOW-1608: since a listed place joined ``public()`` the two sets
        differ, and this is ``fetched()``: a place buys no fetch.

        Returns:
            Filtered queryset of locations reachable from a resort or a
            region centroid.

        """
        return self.fetched()

    def visible_to(
        self, user: "AbstractBaseUser | AnonymousUser"
    ) -> "LocationQuerySet":
        """Return the locations this user may open a page for.

        Every ``public()`` location, plus the ones this user's own
        ``Favourite`` rows reach — and nobody else's (SNOW-783).

        The forecast page is reached from two places with different
        audiences. The map's weather symbol only ever points at
        ``public()``, so that path is unchanged. The favourite card points
        at the pin it is describing, which is private by construction:
        ``public()`` excludes favourite locations precisely so a public
        feed cannot leak one. Refusing the owner their own pin's forecast
        would be reading that contract backwards — the rule is that a
        *stranger* may not see it.

        Anonymous users get ``public()`` exactly, with no favourite branch
        to widen it.

        Args:
            user: The requesting user, authenticated or not.

        Returns:
            Filtered queryset of locations this user may view.

        """
        if not user.is_authenticated:
            return self.public()
        return self.filter(
            _CURATED | models.Q(listed=True) | models.Q(favourites__user=user)
        ).distinct()

    def unresolved(self) -> "LocationQuerySet":
        """Return locations still missing their elevation.

        A row lands here when it was minted without an elevation, or when
        the location editor cleared one because the pin moved. Excluding
        rows that already carry an elevation is what makes a second
        resolution pass a no-op.

        Returns:
            Filtered queryset of locations with a null elevation.

        """
        return self.filter(elevation_m__isnull=True)

    def unaddressed(self) -> "LocationQuerySet":
        """Return locations still missing their three word address.

        The sibling of ``unresolved()`` above, and the candidate set
        ``fill_what3words`` walks. A row lands here when it was minted
        without an address, or when the location editor cleared one because
        the pin moved to a different square.

        Matches the empty string as well as NULL. The column is nullable
        AND blankable, so both states occur — the service writes NULL, a
        form or a fixture can write ``""`` — and a candidate set that saw
        only one of them would leave rows unfillable forever without
        anything looking wrong.

        Returns:
            Filtered queryset of locations with no three word address.

        """
        return self.filter(models.Q(what3words__isnull=True) | models.Q(what3words=""))

    def orphaned(self) -> "LocationQuerySet":
        """Return the anonymous locations nothing references.

        The set ``prune_orphan_locations`` deletes and the ops MCP's
        ``location_estate_health`` counts (SNOW-1191). Every reverse
        relation that can hold a location must be excluded here: the PROTECT
        ones (a resort's pin, a trip's meeting point) would otherwise raise
        mid-sweep, and the rest would lose a live row's coordinate. The
        guard in ``tests/locations/management/commands/
        test_prune_orphan_locations.py`` fails a new accessor left out.

        Returns:
            Filtered queryset of orphaned anonymous locations.

        """
        return self.anonymous().filter(
            # SNOW-1608: a listed place is reference data, never an orphan,
            # even if a hand edit ever left it unnamed.
            listed=False,
            resort_locations__isnull=True,
            micro_regions__isnull=True,
            # SNOW-1144: a resort's pin. Its FK is PROTECT, so leaving this
            # out would not delete a pin — it would raise mid-sweep.
            pinned_resorts__isnull=True,
            favourites__isnull=True,
            field_observations__isnull=True,
            # SNOW-1171: a trip's meeting point. Trip.meeting_point is
            # PROTECT too, so a live trip's pin counted as an orphan raised
            # ProtectedError and rolled the whole sweep back.
            trips__isnull=True,
            # SNOW-1726: a snow station's point, active or not: a silent
            # station takes it up again when it reports.
            snow_stations__isnull=True,
        )


# ---------------------------------------------------------------------------
# Location
# ---------------------------------------------------------------------------


class Location(BaseModel):
    """A point on the map that Snowdesk keeps.

    The locus of the model: everything that is *somewhere* reaches one of
    these. Coordinates are exact WGS-84 and, in normal operation,
    immovable — a location does not drift, nothing in the request path
    moves one, and a place at a different coordinate is a different
    location rather than the same one relocated.

    **Correction is the exception, and it is deliberate.** A mis-placed
    pin is fixed either in the admin, which has always allowed it, or in
    the in-map curation editor (``?edit=locations``, SNOW-755). Both are
    a re-placement of the same row — the place was always where it now
    says it is, and the old coordinate was simply wrong — not a new
    place, so the links pointing at it are still correct and stay.
    Every move goes through :meth:`move_to` (SNOW-845), which clears the
    values derived from the old coordinate — ``elevation_m``,
    ``what3words`` and ``what3words_fetched_at`` — because they were
    resolved from where the row used to claim to be.

    A curated place has a ``name`` and usually a ``kind``; a location minted
    from a favourite or an observation has neither, and is an anonymous
    point like any other. Both live in this table.

    """

    class KIND(models.TextChoices):
        """What sort of place this is, independent of any resort.

        Values are UPPER_CASE identifiers; labels are in British English.
        ``VILLAGE`` — the settlement, where someone arrives and sleeps.
        ``MID``     — a mid-mountain point, typically a lift station.
        ``PEAK``    — the top: a summit or the highest lift-served point.

        Describes the *place*, not its relationship to any resort — Mont
        Fort is a peak whoever is looking at it. The per-resort relationship
        is ``ResortLocation.role``, and the two genuinely differ: a point
        can be the top of one linked area and the mid-station of another.
        """

        VILLAGE = "VILLAGE", "Village"
        MID = "MID", "Mid-mountain"
        PEAK = "PEAK", "Peak"

    short_id = models.CharField(
        max_length=16,
        unique=True,
        editable=False,
        default=generate_short_id,
        help_text=(
            "Eleven-character opaque URL identifier — /weather/<short_id>/ and "
            "the id weather.geojson emits (SNOW-797). Opaque rather than a slug "
            "because most public locations are unnamed region centroids."
        ),
    )
    source_uuid = models.UUIDField(
        null=True,
        blank=True,
        unique=True,
        help_text=(
            "The reference-data service's id for this place "
            "(SourceLocation.uuid, SNOW-1253). Set on a reference location, "
            "whose weather is applied from the service; null on a user's own "
            "point. See LocationQuerySet.reference_data()."
        ),
    )
    name = models.CharField(
        max_length=120,
        blank=True,
        default="",
        help_text=(
            "Curated name, e.g. 'Mont Fort'. Empty for a location minted "
            "from a favourite or an observation — naming is a curation act."
        ),
    )
    kind = models.CharField(
        max_length=16,
        choices=KIND.choices,
        blank=True,
        default="",
        help_text="What sort of place this is. Empty alongside an empty name.",
    )
    listed = models.BooleanField(
        default=False,
        help_text=(
            "Listed as a place (SNOW-1608): a named point search finds and "
            "anyone may see, added by staff without curating it into a "
            "resort. Public, but buys no weather fetch until a resort is "
            "created at it; stays True after that as provenance."
        ),
    )
    latitude = models.FloatField(
        help_text=(
            "Exact WGS-84 latitude. Corrected only here or in the location "
            "editor — a correction re-places the same row, it does not "
            "make a new place."
        ),
    )
    longitude = models.FloatField(
        help_text=(
            "Exact WGS-84 longitude. Corrected only here or in the location "
            "editor — a correction re-places the same row, it does not "
            "make a new place."
        ),
    )
    elevation_m = models.FloatField(
        null=True,
        blank=True,
        help_text=(
            "Elevation in metres, resolved once via fetch_elevation. Null "
            "until an out-of-band resolution pass has run."
        ),
    )
    what3words = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        help_text=(
            "Three word address, stored WITHOUT the /// prefix — "
            "'filled.count.soap'. Derived from the coordinate and resolved "
            "out of band by fill_what3words; null until that has run. Read "
            "it through three_word_address rather than directly."
        ),
    )
    what3words_fetched_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "When what3words above was converted. Provenance, not an "
            "expiry clock — the address does not go stale, because the "
            "square it names cannot move."
        ),
    )
    osm_id = models.CharField(
        max_length=32,
        null=True,
        blank=True,
        unique=True,
        help_text=(
            "The OpenStreetMap element this place was imported from, e.g. "
            "'node/123' (SNOW-1609). Set on a place approved from the "
            "candidate list, so a refresh updates it rather than listing it "
            "twice; null on every other row."
        ),
    )
    alt_names = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            "Other names search finds this place by — 'Sankt Anton am "
            "Arlberg' for St. Anton — from OpenStreetMap and GeoNames "
            "(SNOW-1609). A list of strings; empty for most rows."
        ),
    )
    weather_requested_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "When a reader first opened the listed resort this point serves "
            "(SNOW-1628). Set once, never cleared: from then on the point "
            "is fetched like a curated resort's, whether or not anyone "
            "opens it again. Null on every point nobody has asked for."
        ),
    )
    objects = LocationQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["-created_at"]
        # WGS-84 range guards. A range check also rejects NaN/±Inf, so a bad
        # value cannot land through a path that skips the view-layer
        # validators (admin, shell). SNOW-714 moved them here from Favourite
        # and FieldObservation, whose own coordinate columns it dropped.
        constraints = [
            models.CheckConstraint(
                condition=models.Q(latitude__gte=-90, latitude__lte=90),
                name="location_latitude_within_wgs84",
            ),
            models.CheckConstraint(
                condition=models.Q(longitude__gte=-180, longitude__lte=180),
                name="location_longitude_within_wgs84",
            ),
        ]

    @property
    def three_word_address(self) -> str | None:
        """Return the three word address, or None if there is not one yet.

        A THIN READER, and deliberately still the only one. It enforced a
        30-day licence ceiling until SNOW-861 established that the ceiling
        governs ``convert-to-coordinates`` and never applied to an address
        we derived from our own pin — see
        docs/decisions/what3words-addresses-are-stored-indefinitely.md.
        What is left is the normalisation: the column is nullable AND
        blankable, so ``""`` and ``None`` both mean "not resolved yet", and
        one place turning both into None is worth more than the two
        characters it saves each caller.

        It stays the single sanctioned reader even though it now enforces
        nothing, because the alternative is thirty call sites reading a
        column whose empty states they each have to remember — and because
        if a policy ever does return, this is where it lands.

        THE ADDRESS DOES NOT GO STALE. It is a deterministic encoding of a
        3m square, so the only thing that can invalidate it is the pin
        moving to a different square, which :meth:`move_to` handles by
        clearing the column outright on every move path (SNOW-845).

        Returned WITHOUT the ``///`` prefix, which is presentation and
        belongs to the template.

        Returns:
            The address, e.g. ``"filled.count.soap"``, or None when it has
            not been resolved.

        """
        return self.what3words or None

    def move_to(
        self,
        latitude: float,
        longitude: float,
        *,
        moved: bool | None = None,
        keep_elevation: bool = False,
    ) -> list[str]:
        """Re-place this location, clearing what its old coordinate derived.

        The one copy of the rule (SNOW-845): a value derived from a
        coordinate does not survive that coordinate changing. A height or a
        three word address resolved at the old pin would make a mis-pinned
        place look right, so a move clears ``elevation_m``, ``what3words``
        and ``what3words_fetched_at``, and the out-of-band fillers resolve
        them again for the new square. Every move path calls this: the
        admin, the in-map editor, a trip's meeting pin, a resort pin and
        the curated sheet import.

        Nothing is saved. The caller adds the returned fields to its own
        ``save(update_fields=…)`` (plus ``updated_at``), or saves the full
        row.

        Args:
            latitude: The new latitude.
            longitude: The new longitude.
            moved: Whether the pin moved, when the caller has already
                decided. The admin passes it because its form has already
                written the new coordinate onto ``self``; the in-map editor
                passes its 5-decimal rounded comparison, so a rename never
                truncates a full-precision coordinate. None compares the new
                coordinate with ``self``'s current one.
            keep_elevation: Keep ``elevation_m`` — the admin passes True when
                the same submission sets a height by hand. The address is
                always cleared on a move.

        Returns:
            The fields this call assigned, or ``[]`` when the pin did not
            move (and nothing was touched).

        """
        if moved is None:
            moved = (latitude, longitude) != (self.latitude, self.longitude)
        if not moved:
            return []
        self.latitude = latitude
        self.longitude = longitude
        self.what3words = None
        self.what3words_fetched_at = None
        fields = ["latitude", "longitude", "what3words", "what3words_fetched_at"]
        if not keep_elevation:
            self.elevation_m = None
            fields.append("elevation_m")
        return fields

    def forecast_point(self) -> tuple[float, float, float | None]:
        """Return where this location's forecast is fetched (SNOW-1726).

        The coordinate and height of the SLF snow station actively linked
        to it (``SnowStation.location`` with ``location_active``), the
        first by id when there are several,
        so a resort point within 1 km and 100 m of a station is forecast at
        the station. Otherwise its own. The row's own coordinate, name and
        pin are never changed: only the forecast moves.

        Reads ``snow_stations.all()``, so a caller walking many rows
        prefetches ``snow_stations`` and pays no query per row; without
        the prefetch it costs one.

        Returns:
            ``(latitude, longitude, elevation_m)``.

        """
        stations = sorted(
            (s for s in self.snow_stations.all() if s.location_active),
            key=lambda station: station.pk,
        )
        if stations:
            station = stations[0]
            return station.latitude, station.longitude, station.elevation_m
        return self.latitude, self.longitude, self.elevation_m

    @property
    def is_place(self) -> bool:
        """Whether this row is a listed place nothing has curated (SNOW-1608).

        The row-level twin of ``LocationQuerySet.places()``. Reads the three
        curating relations, so a caller testing many rows filters with the
        queryset instead.
        """
        return (
            self.listed
            and self.pk is not None
            and Location.objects.places().filter(pk=self.pk).exists()
        )

    def place_region(self) -> "MicroRegion | None":
        """Return the avalanche region this point lies in, or None outside coverage.

        A place stores no region and no country (SNOW-1608): both are read
        from the point, through ``region_for_point``.

        Returns:
            The containing MicroRegion, with its major region joined, or None.

        """
        from apps.regions.services.point_match import (  # noqa: PLC0415 — regions imports locations
            region_for_point,
        )

        region = region_for_point(self.latitude, self.longitude)
        if region is None:
            return None
        return (
            type(region)
            .objects.select_related("subregion__major")
            .filter(pk=region.pk)
            .first()
        )

    @property
    def place_country(self) -> str:
        """Return the ISO country code of the region this point lies in, or "".

        A place's country is its region's — ``MicroRegion → SubRegion →
        MajorRegion.country``, as ``Resort.country`` reads it — so it is
        never stored (SNOW-1608).
        """
        region = self.place_region()
        if region is None:
            return ""
        return str(region.subregion.major.country).upper()

    def get_absolute_url(self) -> str:
        """Return the location's weather page — ``/weather/<short_id>/``.

        Document two of the two-document IA (SNOW-795): one location, one
        day. Keyed on the opaque short id, never the primary key.

        Returns ``""`` when ``short_id`` is null — a row from
        before the SNOW-797 column has no page, and
        saying so is the only answer a caller can use. SNOW-810: reversing
        with ``short_id=None`` raises ``NoReverseMatch``, which is a 500 on
        every surface that renders a link to a location, so an environment
        between the SNOW-797 migration and its backfill served a 500 from
        the favourites list partial and from ``/sitemap.xml``. The window is
        a real state — the field is nullable on purpose until a later
        migration tightens it — so it has to degrade rather than raise.

        Callers that render a LINK need nothing further: the row partials
        already drop an ``href`` they were handed empty (SNOW-800 built that
        path for a favourite whose pin has no location at all). Callers that
        treat the return as a DESTINATION — a redirect target, a sitemap
        entry — must check it, because "" is not one.

        SNOW-1612: reversed against ``ROOT_URLCONF``, so the admin, served on
        its own host's URL conf, can still name the public page.
        """
        if not self.short_id:
            return ""
        return reverse(
            "public:location_weather",
            kwargs={"short_id": self.short_id},
            urlconf=settings.ROOT_URLCONF,
        )

    def to_string(self) -> str:
        """Return a concise human-readable description of this location.

        Named:     ``Mont Fort (Peak) 46.10361,7.29889 @3328m``
        Anonymous: ``46.09610,7.22860``

        The coordinate is always present because it is the only thing every
        location has — a name, a kind and an elevation are all optional.

        Returns:
            The description.

        """
        coordinates = f"{self.latitude:.5f},{self.longitude:.5f}"
        parts = []
        if self.name:
            parts.append(self.name)
        if self.kind:
            parts.append(f"({self.get_kind_display()})")
        parts.append(coordinates)
        if self.elevation_m is not None:
            parts.append(f"@{self.elevation_m:.0f}m")
        return " ".join(parts)

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()


# ---------------------------------------------------------------------------
# ResortLocation
# ---------------------------------------------------------------------------


class ResortLocationQuerySet(models.QuerySet["ResortLocation"]):
    """Custom queryset for ResortLocation."""

    def primary(self) -> "ResortLocationQuerySet":
        """Return the links a resort leads with.

        The resort page's forecast strip sorts on this flag (``-is_primary``
        in ``apps.public.bulletin_panels._resort_forecast_points``) so the primary link
        leads within its role; nothing reads this queryset method directly
        yet. It
        defaults to the ``BASE`` role, and that remains the right thing to
        lead with — it is where someone arrives.

        Returns:
            Filtered queryset of primary links.

        """
        return self.filter(is_primary=True)


class ResortLocation(BaseModel):
    """One resort's link to one location, and the role it plays there.

    An explicit through model rather than a bare M2M because the
    relationship carries data: which role the location plays *for this
    resort*, and whether it is the one the resort leads with.

    ``role`` is not a duplicate of ``Location.kind``. ``kind`` describes the
    place itself; ``role`` describes this relationship. Attelas is plausibly
    the top of a small linked area and the mid-station of Verbier, and the
    same physical point must be able to be both — which is the whole reason
    this is a many-to-many rather than a repeated foreign key.

    ``PROTECT`` on ``location`` and ``CASCADE`` on ``resort``: deleting
    Verbier must not take Mont Fort with it while Nendaz, Veysonnaz and
    Thyon still reference it, but deleting a resort should clear its own
    links.
    """

    class ROLE(models.TextChoices):
        """What this location is to this resort.

        Values are UPPER_CASE identifiers; labels are in British English.
        ``BASE`` — where the resort starts, normally the village.
        ``MID``  — a mid-mountain point on this resort's terrain.
        ``TOP``  — the high point of this resort's terrain.
        """

        BASE = "BASE", "Base"
        MID = "MID", "Mid-mountain"
        TOP = "TOP", "Top"

    resort = models.ForeignKey(
        "regions.Resort",
        on_delete=models.CASCADE,
        related_name="resort_locations",
        help_text="The resort this link belongs to.",
    )
    location = models.ForeignKey(
        Location,
        on_delete=models.PROTECT,
        related_name="resort_locations",
        help_text="The location, which other resorts may also reference.",
    )
    role = models.CharField(
        max_length=8,
        choices=ROLE.choices,
        help_text="What this location is to this resort.",
    )
    is_primary = models.BooleanField(
        default=False,
        help_text=(
            "Whether the resort page leads with this location. Normally the "
            "BASE link — the village is where someone arrives."
        ),
    )

    objects = ResortLocationQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["-created_at"]
        unique_together = [("resort", "location")]

    def to_string(self) -> str:
        """Return a concise human-readable description of this link.

        Format: ``Verbier (CH-1000) -> Mont Fort (Peak) 46.10361,7.29889 @3328m [TOP]``

        Both ends render through their own ``__str__``, so the resort half
        carries its region id.

        Returns:
            The description.

        """
        return f"{self.resort} -> {self.location} [{self.role}]"

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()


# ---------------------------------------------------------------------------
# PlaceCandidate
# ---------------------------------------------------------------------------


class PlaceCandidateQuerySet(models.QuerySet["PlaceCandidate"]):
    """Custom queryset for PlaceCandidate."""

    def pending(self) -> "PlaceCandidateQuerySet":
        """Return the candidates waiting for a decision."""
        return self.filter(status=PlaceCandidate.STATUS.PENDING)

    def excluded(self) -> "PlaceCandidateQuerySet":
        """Return the candidates left out because they match a resort (90+)."""
        return self.filter(status=PlaceCandidate.STATUS.MATCHED)

    def in_region(self, region_id: str) -> "PlaceCandidateQuerySet":
        """Return the candidates in a micro-, sub- or major region.

        Args:
            region_id: A micro-region id (``CH-4115``), a sub-region prefix
                (``CH-41``) or a major-region prefix (``CH-4``).

        Returns:
            The candidates whose ``micro_region`` lies in it.

        """
        return self.filter(
            models.Q(micro_region__region_id__iexact=region_id)
            | models.Q(micro_region__subregion__prefix__iexact=region_id)
            | models.Q(micro_region__subregion__major__prefix__iexact=region_id)
        )


class PlaceCandidate(BaseModel):
    """A village from OpenStreetMap, waiting to be listed as a place (SNOW-1609).

    The review queue behind the bulk import of ski villages. Each row is one
    OpenStreetMap settlement from ``apps/locations/data/place_candidates.tsv``
    (built offline by ``build_place_candidates``, loaded by
    ``import_place_candidates``), with its avalanche region, the nearest
    lift and how sure we are that it is already one of our resorts. Staff
    approve, rename or drop it on the map (``/map/?edit=places``, SNOW-1616)
    or from chat with the ops tools in ``apps.mcp_server.place_tools``, both
    through ``apps.locations.services.place_review``; an approved one becomes
    a listed ``Location`` and keeps a link to it.

    **Operations data, never synced.** The queue is this instance's own; the
    places it produces travel in the feeds as any listed ``Location`` does.

    The country is the region's (``micro_region → subregion → major``), as
    ``Location.place_country`` reads it, so it is not stored.

    See docs/decisions/place-candidates-are-a-committed-file-reviewed-in-batches.md.
    """

    class SETTLEMENT(models.TextChoices):
        """The OpenStreetMap ``place`` value the candidate carries."""

        TOWN = "TOWN", "Town"
        VILLAGE = "VILLAGE", "Village"
        HAMLET = "HAMLET", "Hamlet"

    class STATUS(models.TextChoices):
        """Where the candidate is in review.

        ``PENDING``  — waiting for staff; shown in a batch.
        ``APPROVED`` — listed as a place; ``location`` is the row it became.
        ``DROPPED``  — staff said no. Never listed, and a refresh keeps it so.
        ``MATCHED``  — scored 90 or above against a resort, so left out of
        the batches; staff can still approve it with an override.
        """

        PENDING = "PENDING", "Pending"
        APPROVED = "APPROVED", "Approved"
        DROPPED = "DROPPED", "Dropped"
        MATCHED = "MATCHED", "Matched resort"

    osm_id = models.CharField(
        max_length=32,
        unique=True,
        help_text="The OpenStreetMap element, e.g. 'node/123'. The upsert key.",
    )
    name = models.CharField(
        max_length=120,
        help_text="The OpenStreetMap name, as the file carries it.",
    )
    alt_names = models.JSONField(
        default=list,
        blank=True,
        help_text="Alternate names from OpenStreetMap and GeoNames.",
    )
    latitude = models.FloatField(help_text="WGS-84 latitude of the OSM point.")
    longitude = models.FloatField(help_text="WGS-84 longitude of the OSM point.")
    settlement = models.CharField(
        max_length=8,
        choices=SETTLEMENT.choices,
        help_text="Town, village or hamlet, from the OSM place tag.",
    )
    qualified_by = models.CharField(
        max_length=120,
        blank=True,
        help_text="Why it is a candidate, e.g. 'lift within 340 m'.",
    )
    nearest_lift_name = models.CharField(
        max_length=120,
        blank=True,
        help_text="The nearest aerialway station within 10 km; blank for none.",
    )
    nearest_lift_m = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="How far that station is, in metres; null for none.",
    )
    micro_region = models.ForeignKey(
        "regions.MicroRegion",
        on_delete=models.PROTECT,
        related_name="place_candidates",
        help_text="The avalanche region the point lies in, set at import.",
    )
    status = models.CharField(
        max_length=8,
        choices=STATUS.choices,
        default=STATUS.PENDING,
        help_text="Where the candidate is in review.",
    )
    match_score = models.PositiveSmallIntegerField(
        default=0,
        help_text=(
            "0–100: how sure we are it is already one of our resorts. 90+ is "
            "left out; 60–89 is Likely; 25–59 Possible; below 25 new."
        ),
    )
    matched_resort = models.ForeignKey(
        "regions.Resort",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="place_candidates",
        help_text="The resort the score is against; null below any match.",
    )
    match_reason = models.CharField(
        max_length=255,
        blank=True,
        help_text="The score's reason in words, e.g. \"Shares 'Saas', 2.9 km …\".",
    )
    location = models.ForeignKey(
        Location,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="place_candidates",
        help_text="The listed place an approved candidate became.",
    )

    objects = PlaceCandidateQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["-created_at"]

    def to_string(self) -> str:
        """Return a concise human-readable description of this candidate.

        Format: ``Bruson node/123 (Village) [PENDING 12]``

        Returns:
            The description.

        """
        return (
            f"{self.name} {self.osm_id} ({self.get_settlement_display()}) "
            f"[{self.status} {self.match_score}]"
        )

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()


# ---------------------------------------------------------------------------
# PlaceSuggestion
# ---------------------------------------------------------------------------


class PlaceSuggestionQuerySet(models.QuerySet["PlaceSuggestion"]):
    """Custom queryset for PlaceSuggestion."""

    def open(self) -> "PlaceSuggestionQuerySet":
        """Return the suggestions waiting for staff."""
        return self.filter(status=PlaceSuggestion.STATUS.OPEN)

    def checked(self) -> "PlaceSuggestionQuerySet":
        """Return the suggestions staff checked."""
        return self.filter(status=PlaceSuggestion.STATUS.CHECKED)

    def since(self, when: "datetime") -> "PlaceSuggestionQuerySet":
        """Return the suggestions made at or after ``when``.

        Args:
            when: An aware datetime.

        Returns:
            The suggestions created at or after it.

        """
        return self.filter(created_at__gte=when)

    def for_place(self, location: Location) -> "PlaceSuggestionQuerySet":
        """Return the suggestions made for one place.

        Args:
            location: The listed place.

        Returns:
            Its suggestions, of every status and field.

        """
        return self.filter(location=location)


class PlaceSuggestion(BaseModel):
    """A fact a reader suggested for a listed place (SNOW-1610).

    A place starts with a name and a point (SNOW-1608). A signed-in reader
    who skis there can suggest a fact — how many lifts, the base and top
    lift heights, the website, one sentence on why it matters — each with
    its source, or say it is not a ski village at all (``REMOVAL``). Every
    reader sees an open suggestion at once, marked unchecked; staff check
    or reject every one through ``apps.locations.services.place_suggestions``,
    the only writer of ``status``.

    Three partial unique constraints hold the rules the service also checks,
    so a race cannot break them: one OPEN suggestion per reader, place and
    field; one CHECKED value per place and field; one REMOVAL per reader and
    place, whatever became of it.

    **User data, never synced.** Like a ``FieldObservation``, a suggestion
    stays on the instance it was made on; see
    docs/decisions/place-suggestions-are-unchecked-until-staff-check-them.md.
    """

    class FIELD(models.TextChoices):
        """Which fact a suggestion is for.

        ``REMOVAL`` is "Not a ski village?": no value, and checking it takes
        the place off the list as ``remove_place`` does.
        """

        LIFTS = "LIFTS", "Lifts"
        BASE_HEIGHT = "BASE_HEIGHT", "Base lift height"
        TOP_HEIGHT = "TOP_HEIGHT", "Top lift height"
        WEBSITE = "WEBSITE", "Website"
        WHY_IT_MATTERS = "WHY_IT_MATTERS", "Why it matters"
        REMOVAL = "REMOVAL", "Not a ski village"

    class STATUS(models.TextChoices):
        """Where a suggestion is in review.

        ``OPEN``     — shown unchecked, waiting for staff.
        ``CHECKED``  — staff accepted it; the fact's value.
        ``REJECTED`` — staff turned it down; gone from the sheet.
        """

        OPEN = "OPEN", "Open"
        CHECKED = "CHECKED", "Checked"
        REJECTED = "REJECTED", "Rejected"

    location = models.ForeignKey(
        Location,
        on_delete=models.CASCADE,
        related_name="suggestions",
        help_text="The listed place the suggestion is for.",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="place_suggestions",
        help_text=(
            "Who sent it. Shown to staff only; null once the account is "
            "deleted, when a checked fact stays."
        ),
    )
    field = models.CharField(
        max_length=16,
        choices=FIELD.choices,
        help_text="Which fact it is for.",
    )
    value = models.CharField(
        max_length=255,
        blank=True,
        help_text=(
            "The suggested value, as text: a whole number for lifts and "
            "heights, a web address, or a sentence. Blank for REMOVAL."
        ),
    )
    source = models.CharField(
        max_length=255,
        help_text="Where the reader says the value comes from.",
    )
    status = models.CharField(
        max_length=8,
        choices=STATUS.choices,
        default=STATUS.OPEN,
        help_text="Where it is in review. Written only by the service.",
    )
    checked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="place_suggestions_checked",
        help_text="The staff account that checked or rejected it.",
    )
    checked_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When it was checked or rejected.",
    )

    objects = PlaceSuggestionQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "location", "field"],
                condition=models.Q(status="OPEN"),
                name="placesuggestion_one_open_per_reader_field",
            ),
            models.UniqueConstraint(
                fields=["location", "field"],
                condition=models.Q(status="CHECKED"),
                name="placesuggestion_one_checked_per_field",
            ),
            models.UniqueConstraint(
                fields=["user", "location"],
                condition=models.Q(field="REMOVAL"),
                name="placesuggestion_one_removal_per_reader",
            ),
        ]

    def to_string(self) -> str:
        """Return a concise human-readable description of this suggestion.

        Format: ``Bruson: Lifts = 12 [OPEN]``; a removal reads
        ``Bruson: Not a ski village [OPEN]``.

        Returns:
            The description.

        """
        label = self.get_field_display()
        shown = f"{label} = {self.value}" if self.value else label
        return f"{self.location.name}: {shown} [{self.status}]"

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()
