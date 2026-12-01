"""
apps/favourites/models.py — Database models for the favourites application.

Defines ``Favourite``: a saved map pin created by an authenticated user.
Each row records the user's chosen place (a ``Location``, optional name)
and a best-effort ``MicroRegion`` resolution — or, since SNOW-802, a
**region pin**: a row whose subject is the ``MicroRegion`` itself, with no
coordinate, no elevation and no ``Location``. Region pins are what the
retired ``Subscription`` rows became; ``Favourite`` is the one saved-place
model (``docs/decisions/two-documents-and-a-map.md``).

Business logic (forecast-point resolution, region resolution, per-user
favourite caps) lives in ``apps/favourites/services.py``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.conf import settings
from django.db import models

from apps.core.models import BaseModel

if TYPE_CHECKING:
    from django.contrib.auth.models import User


# ---------------------------------------------------------------------------
# QuerySet / Manager
# ---------------------------------------------------------------------------


class FavouriteQuerySet(models.QuerySet["Favourite"]):
    """Custom queryset for Favourite."""

    def for_user(self, user: "User") -> "FavouriteQuerySet":
        """Return favourites owned by the given user.

        Args:
            user: The user to filter by.

        Returns:
            Filtered queryset.

        """
        return self.filter(user=user)

    def placed(self) -> "FavouriteQuerySet":
        """Return the favourites that have a coordinate — everything but a region pin.

        What the map can draw. ``favourites_geojson`` is built from this:
        a region pin has no point and no feature.

        Returns:
            Filtered queryset.

        """
        return self.filter(location__isnull=False)

    def dropped_pins(self) -> "FavouriteQuerySet":
        """Return the placed favourites that are not a resort — dropped pins.

        What the Favourites panel lists and the star layer draws (SNOW-1229).
        A favourited resort is placed too, but it is listed by search under
        "Pinned resorts" and drawn as a blue resort dot, so it is neither.
        A resort favourite whose resort was deleted has ``resort`` nulled
        (``SET_NULL``) and so becomes a dropped pin, which is what it is.

        Returns:
            Filtered queryset.

        """
        return self.placed().filter(resort__isnull=True)

    def listed(self) -> "FavouriteQuerySet":
        """Return the favourites whose resort, if any, is not retired (SNOW-1404).

        A retired resort's favourite is kept — the FK holds, nothing is
        lost — but it is not a place the map, search or the Today panel
        offers any more.

        Returns:
            Filtered queryset.

        """
        return self.exclude(resort__retired_at__isnull=False)

    def region_pins(self) -> "FavouriteQuerySet":
        """Return the region pins — rows whose subject is the region itself.

        The same predicate as ``Favourite.is_region_pin`` and the partial
        unique constraint, written once here so the three cannot drift.

        Returns:
            Filtered queryset.

        """
        return self.filter(location__isnull=True, region__isnull=False)

    def alertable(self) -> "FavouriteQuerySet":
        """Return the favourites that CAN earn bulletin alerts (SNOW-939).

        Region pins and saved resorts with a region, whatever their switch
        says. A dropped pin never alerts: it marks a spot, not a
        subscription.

        Returns:
            Filtered queryset.

        """
        return self.filter(
            models.Q(location__isnull=True, region__isnull=False)
            | models.Q(
                resort__isnull=False,
                resort__region__isnull=False,
                # SNOW-1404: a retired resort is no place to be alerted about.
                resort__retired_at__isnull=True,
            )
        )

    def alert_places(self) -> "FavouriteQuerySet":
        """Return the alertable favourites whose alerts are switched on.

        Returns:
            Filtered queryset.

        """
        return self.alertable().filter(alerts=True)

    def powder_pins(self) -> "FavouriteQuerySet":
        """Return the dropped pins that earn powder alerts (SNOW-1575).

        A dropped pin earns no bulletin alert, but forecast snow is about a
        spot, so its alert switch is read for the powder alert. It is read
        at its nearest forecast point, region or none.

        Returns:
            Filtered queryset: dropped pins with ``alerts`` on.

        """
        return self.dropped_pins().filter(alerts=True)


# ---------------------------------------------------------------------------
# Favourite
# ---------------------------------------------------------------------------


class Favourite(BaseModel):
    """A saved map pin created by an authenticated user.

    ``name`` is an optional user-supplied label — when blank, the view
    layer falls back to a coordinate-derived display string.

    ``location`` is the ``locations.Location`` this pin **is** (SNOW-704).
    A favourite reaches its coordinates and elevation through it, via
    ``location.latitude`` / ``location.longitude`` / ``location.elevation_m``.
    The row minted for a favourite carries no ``name`` and no ``kind`` —
    naming is a curation act, and a saved pin's label is the user's own
    text, which stays on the favourite.

    ``region`` is a best-effort MicroRegion resolution, mirroring
    ``apps.observations.models.FieldObservation.region`` — it may be null when
    the pin falls outside every known boundary.

    ``resort`` (SNOW-499) is set when this favourite was created from a
    public ``regions.Resort`` pin rather than a dropped map pin — in that
    case ``region`` is taken authoritatively from ``resort.region`` rather
    than the best-effort ``region_for_point`` match above.
    ``on_delete=SET_NULL`` degrades a resort favourite to a plain pin (the
    snapshotted name/coordinates/region survive) if the resort row is ever
    deleted; the partial-unique constraint below stops a user favouriting
    the same resort twice.

    A **saved place** (SNOW-1608) is a placed row whose ``location`` is a
    listed place itself (``Location.listed``), not a row minted for it: the
    favourites feed marks it ``kind: "place"`` and Saved › Places lists it
    with the Village tile. Once a resort is created at the place it reads
    as that resort; once staff remove the place it reads as an ordinary
    pin, its name and point kept.

    A **region pin** (SNOW-802) is the row where ``region`` is the subject
    rather than a resolution: ``location`` is null and ``region`` is set. It has nothing
    the map can draw and nothing a forecast can be read for — it is a
    bookmark on a bulletin — so it appears in the pins sheet and nowhere
    else. ``is_region_pin`` is the predicate; a second partial-unique
    constraint keeps one per ``(user, region)``. These rows are what the
    ``Subscription`` table's rows became.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="favourites",
        help_text="User who saved this favourite.",
    )
    name = models.CharField(
        max_length=100,
        blank=True,
        help_text="Optional user-supplied label for this favourite.",
    )
    location = models.ForeignKey(
        "locations.Location",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="favourites",
        help_text=(
            "The Location this pin is. Reaches coordinates, elevation and "
            "weather. Null only on a region pin (SNOW-802)."
        ),
    )
    region = models.ForeignKey(
        "regions.MicroRegion",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="favourites",
        help_text=(
            "Best-effort MicroRegion resolved from the pin location. "
            "Null when the point cannot be matched to a known boundary."
        ),
    )
    resort = models.ForeignKey(
        "regions.Resort",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="favourites",
        help_text=(
            "The public Resort this favourite was created from, when "
            "created via the resort-pin popup rather than a dropped pin."
        ),
    )
    alerts = models.BooleanField(
        default=True,
        help_text=(
            "Whether this place earns alerts (SNOW-939). Region pins and "
            "saved resorts earn bulletin and powder alerts; a dropped pin "
            "earns powder alerts only (SNOW-1575)."
        ),
    )

    objects = FavouriteQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        """Model metadata."""

        ordering = ["-created_at"]
        # The WGS-84 range guards live on ``Location`` (SNOW-714 dropped the
        # pin's own copies of the coordinate).
        constraints = [
            # SNOW-499: a user may favourite a given resort at most once.
            # Partial (condition=...) so multiple plain (resort=NULL) pins
            # never collide with one another.
            models.UniqueConstraint(
                fields=["user", "resort"],
                condition=models.Q(resort__isnull=False),
                name="favourite_unique_user_resort",
            ),
            # SNOW-802: one region pin per (user, region). Partial on the
            # region-pin predicate — the same one ``is_region_pin`` and
            # ``FavouriteQuerySet.region_pins`` use — so placed pins that
            # merely RESOLVED to a region never collide with one another,
            # and a placed pin never collides with a region pin.
            models.UniqueConstraint(
                fields=["user", "region"],
                condition=models.Q(location__isnull=True, region__isnull=False),
                name="favourite_unique_user_region_pin",
            ),
            # SNOW-1608: a saved place's Location IS the listed row, shared by
            # everyone who saves it, so one reader saves it once. A condition
            # cannot reach ``location.listed``, so it is stated over every
            # placed non-resort row — which is no wider in practice: a
            # dropped pin mints a Location of its own, so its pair is unique
            # already.
            models.UniqueConstraint(
                fields=["user", "location"],
                condition=models.Q(location__isnull=False, resort__isnull=True),
                name="favourite_unique_user_location",
            ),
        ]

    @property
    def is_region_pin(self) -> bool:
        """Whether this row pins a region rather than a place (SNOW-802).

        No location, a region: the row's subject IS the region. Everything a
        placed pin renders — a point on the map, a forecast, an
        altitude-relative problem verdict — is absent here.
        """
        return self.location_id is None and self.region_id is not None

    @property
    def is_retired_resort(self) -> bool:
        """Whether this row saves a resort that has been retired (SNOW-1404).

        Callers listing many rows ``select_related("resort")`` so this
        reads no query per row.
        """
        return (
            self.resort_id is not None
            and self.resort is not None
            and (self.resort.is_retired)
        )

    @property
    def pin_elevation(self) -> float | None:
        """The pin's height in metres, read from its Location (SNOW-704).

        Callers should ``select_related("location")`` so this reads no
        extra row. None on a region pin, which has no height, and on a pin
        whose Location has none yet.
        """
        location = self.location
        return location.elevation_m if location is not None else None

    def to_string(self) -> str:
        """Return a concise human-readable description of this favourite.

        Format: ``"{user} @ {name or lat,lon}"``; a region pin reads
        ``"{user} @ {region name}"``.
        """
        if self.is_region_pin:
            label = self.name or (self.region.name if self.region else "region")
        elif self.location is None:
            label = self.name or "unplaced pin"
        else:
            coordinates = f"{self.location.latitude:.5f},{self.location.longitude:.5f}"
            label = self.name or coordinates
        return f"{self.user} @ {label}"

    def __str__(self) -> str:
        """Return a human-readable representation."""
        return self.to_string()
