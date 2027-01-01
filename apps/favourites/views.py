"""
apps/favourites/views.py — HTMX endpoints + GeoJSON layer for the favourites app.

Provides HTMX-only fragment views and one plain-JSON endpoint used by
the map page's saved-pins feature (SNOW-413) and the favourite detail card
/ account-page list (SNOW-415):

- ``favourite_create`` (POST) — validates lat/lon/name, creates a
  Favourite, returns the saved-pin partial.
- ``favourite_create_from_resort`` (POST) — SNOW-499: creates a Favourite
  from a public ``regions.Resort`` (the resort-pin popup's star), returns
  the same saved-pin partial as ``favourite_create``.
- ``favourite_save_place`` (POST) — SNOW-1608: saves a listed place (the
  place sheet's star, through the client mutation queue) as itself, by its
  ``short_id``; returns the saved-pin partial, as the two creates above.
- ``favourite_resort_toggle`` (POST) — SNOW-504: a simple, online-only
  toggle of the ``(user, resort)`` Favourite for the resort detail page's
  favourite button — creates via ``create_resort_favourite`` if absent,
  else deletes; returns the button partial in its new state. Deliberately
  a second, simpler code path from ``favourite_create_from_resort`` — no
  client mutation-queue / offline handling, since the resort page has no
  offline affordance to protect.
- ``favourite_rename`` (POST) — owner-checked rename of an existing
  Favourite, returns the updated partial.
- ``favourite_delete`` (POST) — owner-checked deletion of a Favourite.
- ``favourite_card`` (GET) — owner-checked detail card: name/coords,
  altitude, the containing region's current danger rating, and a 7-day
  point forecast panel with a near-term hourly detail (SNOW-415, SNOW-417).
- ``favourite_detail_redirect`` (GET) — SNOW-800: ``/favourites/<uuid>/``
  was the SNOW-507 full page; a favourite is a map pin, not a document,
  so the URL now 301s to the pin's own weather page
  (``/weather/<short_id>/``), which the owner can always open.
- ``favourite_region_alerts`` (GET, POST) — SNOW-1498: a region
  bulletin's "Alerts for this region" switch; GET reads it, POST switches
  the user's places in the region on or off (pinning the region when they
  have none), and both return the switch in its current state.
- ``places`` (GET) — Saved → Places: the saved regions with the resorts
  and dropped pins in each, and the pins in no region last (SNOW-1479).
  The Today panel's ``today`` view went in SNOW-1507.
- ``favourites_geojson`` (GET) — a FeatureCollection of the requesting
  user's own favourites, for the map's saved-pins layer. Not
  ``@require_htmx`` — this is consumed by a JS ``fetch()`` call, not an
  HTMX swap.

- ``device_places``, ``device_feed`` (POST) — SNOW-1760: the list and the
  feed for a guest, whose saves are on their device: it posts them, and
  nothing is stored. ``device_import`` (POST) moves one into the account at
  sign-in.

All but the first two of those are authentication-gated (403 for anonymous
users).

``favourite_card``, ``favourite_detail_redirect``, and ``favourite_rename``/
``favourite_delete`` are owner-scoped via ``Favourite.objects.for_user()``
— another user's uuid returns 404, never 403, so a probing request can't
distinguish "not yours" from "doesn't exist" (no existence oracle).

``favourite_create`` additionally applies django-ratelimit (10/m, keyed on
``user`` since these endpoints are auth-only) and returns 429 when the
limit is exceeded.

Coordinate-argument convention: every function in this module takes
latitude/longitude in that order — ``(latitude, longitude)`` — matching
``apps.favourites.services``.
"""

from __future__ import annotations

import datetime
import json
import logging
from typing import TYPE_CHECKING, Any
from uuid import UUID

import waffle
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.cache import patch_cache_control
from django.views.decorators.http import (
    require_GET,
    require_http_methods,
    require_POST,
)
from django_ratelimit.decorators import ratelimit

from apps import analytics
from apps.accounts.identity import request_identity, user_identity
from apps.bulletins.models import RegionDayRating
from apps.bulletins.services.selection import select_bulletin_for_date
from apps.core.coordinates import parse_coordinates
from apps.core.decorators import require_htmx
from apps.core.freshness import (
    DEFAULT_UNSAFE_AFTER_SECONDS,
    apply_freshness_headers,
    freshness_state as compute_freshness_state,
)
from apps.favourites.device import (
    UnknownSave,
    device_ratelimit,
    facts,
    import_save,
    parse_saves,
    posted_favourites,
)
from apps.favourites.models import Favourite
from apps.favourites.relevance import annotate_problem_relevance
from apps.favourites.services import (
    FavouriteLimitReached,
    NotAPlace,
    ResortNotGeocoded,
    create_favourite,
    create_region_favourite,
    create_resort_favourite,
    delete_favourite,
    delete_region_favourite,
    region_alert_switch,
    save_place,
    set_region_alerts,
)
from apps.favourites.today import build_places, place_states
from apps.locations.models import Location
from apps.locations.services.what3words import what3words_map_url
from apps.public.bulletin_panels import problem_cards_for_bulletin
from apps.public.templatetags.snowdesk_time import danger_level_digit
from apps.regions.models import MicroRegion, Resort, region_geometry_fields
from apps.weather.services.nearest import nearest_forecast
from apps.weather.services.weather_display import (
    build_weather_display,
)

if TYPE_CHECKING:
    from django.contrib.auth.models import User

logger = logging.getLogger(__name__)

# Must match Favourite.name's max_length. Checked here so an over-length
# submission is turned into a handled 400 instead of a DB DataError (500).
_NAME_MAX_LENGTH = 100

# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _card_freshness(
    day_rating: RegionDayRating | None,
    weather_fetched_at: datetime.datetime | None = None,
) -> tuple[datetime.datetime, int | None]:
    """Resolve the ``(generated_at, unsafe_after)`` freshness pair for a favourite.

    Collects whichever of the rating / weather timestamps is present and
    uses the OLDER one as ``generated_at`` — the card mixes both
    constituents, so it is only as fresh as its stalest one. Falls back to
    ``timezone.now()`` when neither is present (nothing to attach a real
    timestamp to, so a "no coverage, no weather" favourite is trivially
    "current"). ``unsafe_after`` governs the safety-critical rating half
    only: it is ``DEFAULT_UNSAFE_AFTER_SECONDS`` whenever a rating exists
    and ``None`` otherwise — weather is non-safety and never escalates a
    card to "unsafe".

    Args:
        day_rating: Today's RegionDayRating for the favourite's region,
            or None.
        weather_fetched_at: ``Weather.fetched_at`` for the row the card
            renders, or None when the pin has no row for today.

    Returns:
        ``(generated_at, unsafe_after)``.

    """
    present = [
        timestamp
        for timestamp in (
            day_rating.updated_at if day_rating else None,
            weather_fetched_at,
        )
        if timestamp is not None
    ]
    generated_at = min(present) if present else timezone.now()
    unsafe_after = DEFAULT_UNSAFE_AFTER_SECONDS if day_rating else None
    return generated_at, unsafe_after


def _build_favourite_cache_record(
    favourite: Favourite,
    day_rating: RegionDayRating | None,
    bulletin_url: str,
    generated_at: datetime.datetime,
    unsafe_after: int | None,
) -> dict[str, Any]:
    """Build the JSON-serialisable client-cache record for one favourite.

    Used by ``favourite_card`` (``favourite_list`` shared it until SNOW-1481
    retired that list), so ``static/js/favourites_offline.js`` caches one
    shape. Each record carries its own ``generated_at`` /
    ``unsafe_after_seconds`` so the offline client can classify every
    cached pin independently (SNOW-418).

    Args:
        favourite: The Favourite the record describes.
        day_rating: Today's RegionDayRating for favourite.region, or None.
        bulletin_url: Evergreen bulletin URL for favourite.region, or ""
            when favourite.region is None.
        generated_at: The freshness ``generated_at`` instant for this
            record (from ``_card_freshness``).
        unsafe_after: Seconds after which this record's rating is
            EXPIRED, or None when there is no rating to expire.

    Returns:
        A dict matching the SNOW-418 cache-record shape.

    """
    region_payload: dict[str, Any] | None = None
    if favourite.region is not None:
        region_payload = {
            "id": favourite.region.pk,
            "name": favourite.region.name,
            "bulletin_url": bulletin_url,
        }
    rating_payload: dict[str, Any] | None = None
    if day_rating is not None:
        rating_payload = {
            "max_rating": day_rating.max_rating,
            "max_subdivision": day_rating.max_subdivision,
            "digit": danger_level_digit(day_rating.max_rating),
        }
    location = favourite.location
    return {
        "uuid": str(favourite.uuid),
        "name": favourite.name,
        "latitude": location.latitude if location is not None else None,
        "longitude": location.longitude if location is not None else None,
        "elevation": favourite.pin_elevation,
        "region": region_payload,
        "rating": rating_payload,
        "generated_at": generated_at.isoformat(timespec="seconds"),
        "unsafe_after_seconds": unsafe_after,
        # SNOW-1404: the offline card says "No longer listed" too.
        "retired": favourite.is_retired_resort,
    }


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------


@require_htmx
@require_POST
@ratelimit(key="user", rate="10/m", block=False)
def favourite_create(request: HttpRequest) -> HttpResponse:
    """Create a Favourite and return the saved-pin partial.

    Validates the POST body:
    - ``lat`` / ``lon`` must be present and parseable (400 otherwise).
    - ``name`` is optional, but rejected with 400 if it exceeds
      ``Favourite.name``'s max_length (would otherwise raise a DB DataError).
    - Rate-limited to 10 creations per minute per user (429 on excess).

    When the user has reached ``settings.FAVOURITES_MAX_PER_USER``, renders
    ``_favourite_limit.html`` at HTTP 409 instead of creating a row. Creation
    is submitted through the client mutation queue (``static/js/favourites.js``
    → ``window.pwaMutationQueue``, SNOW-479), which classifies any non-retry
    4xx as a permanent failure; a favourites cap is permanent (only deleting a
    pin clears it), so 409 — not the transient 429 or a swap-friendly 200 — is
    what stops the queue retrying a doomed create and surfaces its
    permanent-failure toast.

    Args:
        request: The incoming HTMX POST request.

    Returns:
        Rendered saved-pin or limit-reached partial, or an error response.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    if getattr(request, "limited", False):
        return HttpResponse(
            "Rate limit exceeded — please wait before saving another pin.",
            status=429,
        )

    coords = parse_coordinates(request.POST.get("lat"), request.POST.get("lon"))
    if coords is None:
        return HttpResponse("Valid lat and lon are required.", status=400)

    latitude, longitude = coords
    name = request.POST.get("name", "")
    if len(name) > _NAME_MAX_LENGTH:
        return HttpResponse(
            f"name must be at most {_NAME_MAX_LENGTH} characters.", status=400
        )

    try:
        favourite = create_favourite(request.user, latitude, longitude, name=name)
    except FavouriteLimitReached:
        logger.info("Favourite create blocked: user=%s hit the cap", request.user.pk)
        return render(
            request, "favourites/partials/_favourite_limit.html", {}, status=409
        )

    return render(
        request,
        "favourites/partials/_favourite.html",
        {"favourite": favourite},
    )


@require_htmx
@require_POST
@ratelimit(key="user", rate="10/m", block=False)
def favourite_create_from_resort(request: HttpRequest) -> HttpResponse:
    """Create a Favourite from a public Resort and return the saved-pin partial.

    Entry point is the place sheet's resort star
    (``apps/map/templates/public/partials/_place_sheet_body.html``; the
    resort popup that also carried it went with SNOW-1161), submitted via
    ``static/js/favourites.js``'s client mutation queue — same offline-capable
    path as ``favourite_create`` (SNOW-499).

    Request body:
    - ``resort_slug`` — the Resort's slug (SNOW-796; the ``id`` the resorts
      feed emits). 400 if missing, 404 if no such Resort exists.

    Mirrors ``favourite_create``'s error-status contract so the mutation
    queue classifies each outcome the same way: 409 (not 200/429) at the
    per-user cap, since only deleting a pin clears it; 422 when the resort
    has no coordinates to favourite from — also a permanent failure, since
    no retry will make the resort geocoded.

    Errors:
        403 — anonymous request.
        400 — non-HTMX request; missing ``resort_slug``.
        404 — unknown ``resort_slug``.
        409 — the user has reached ``settings.FAVOURITES_MAX_PER_USER``.
        422 — the resort has no latitude/longitude set.
        429 — rate limit exceeded (> 10 creations/min per user).

    Args:
        request: The incoming HTMX POST request.

    Returns:
        Rendered saved-pin or limit-reached partial, or an error response.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    if getattr(request, "limited", False):
        return HttpResponse(
            "Rate limit exceeded — please wait before saving another pin.",
            status=429,
        )

    slug = request.POST.get("resort_slug", "").strip()
    if not slug:
        return HttpResponse("resort_slug is required.", status=400)

    try:
        resort = Resort.objects.select_related("region", "location").get(slug=slug)
    except Resort.DoesNotExist:
        return HttpResponse("Resort not found.", status=404)

    try:
        favourite = create_resort_favourite(request.user, resort)
    except FavouriteLimitReached:
        logger.info(
            "Resort favourite create blocked: user=%s hit the cap", request.user.pk
        )
        return render(
            request, "favourites/partials/_favourite_limit.html", {}, status=409
        )
    except ResortNotGeocoded:
        return HttpResponse("This resort has no location set yet.", status=422)

    return render(
        request,
        "favourites/partials/_favourite.html",
        {"favourite": favourite},
    )


@require_htmx
@require_POST
@ratelimit(key="user", rate="10/m", block=False)
def favourite_save_place(request: HttpRequest) -> HttpResponse:
    """Save a listed place for the user and return the saved-pin partial.

    SNOW-1608. Entry point is the place sheet's star on a place
    (``_place_sheet_body.html``, ``static/js/map_place_sheet.js``), through
    the client mutation queue, so the error contract is
    ``favourite_create_from_resort``'s: every permanent failure is a non-retry
    4xx.

    Request body:
    - ``short_id`` — the place's ``Location.short_id``.

    Errors:
        403 — anonymous request.
        400 — non-HTMX request; missing ``short_id``.
        404 — no listed place has that short id (a removed one included).
        409 — the user has reached ``settings.FAVOURITES_MAX_PER_USER``.
        429 — rate limit exceeded (> 10 creations/min per user).

    Args:
        request: The incoming HTMX POST request.

    Returns:
        Rendered saved-pin or limit-reached partial, or an error response.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)
    if getattr(request, "limited", False):
        return HttpResponse(
            "Rate limit exceeded — please wait before saving another pin.",
            status=429,
        )
    short_id = request.POST.get("short_id", "").strip()
    if not short_id:
        return HttpResponse("short_id is required.", status=400)
    location = Location.objects.filter(short_id=short_id, listed=True).first()
    if location is None:
        return HttpResponse("Place not found.", status=404)
    try:
        favourite = save_place(request.user, location)
    except NotAPlace:
        # Curated since the sheet drew: the resort's own star saves it.
        return HttpResponse("This place is now a resort.", status=404)
    except FavouriteLimitReached:
        logger.info("Place save blocked: user=%s hit the cap", request.user.pk)
        return render(
            request, "favourites/partials/_favourite_limit.html", {}, status=409
        )
    return render(
        request,
        "favourites/partials/_favourite.html",
        {"favourite": favourite},
    )


@require_htmx
@require_POST
@ratelimit(key="user", rate="10/m", block=False)
def favourite_resort_toggle(request: HttpRequest, slug: str) -> HttpResponse:
    """Toggle the requesting user's Favourite for a resort; return the button partial.

    Entry point is the resort detail page's favourite button
    (``apps/favourites/templates/favourites/partials/_resort_favourite_button.html``,
    included by ``apps/public/templates/public/resort.html``) — a simple, online
    HTMX toggle (SNOW-504), deliberately distinct from the map's offline-
    capable resort star (``favourite_create_from_resort`` / ``favourite_delete``,
    driven by ``static/js/favourites.js``'s client mutation queue): the
    resort page has no offline affordance to protect, and the map star's
    create URL is read off the map element so it can't be reused verbatim
    here.

    When the user already holds a ``(user, resort)`` Favourite it is
    deleted; otherwise one is created via ``create_resort_favourite``.
    Either way the response is the button partial rendered in its NEW
    state, which HTMX swaps in with ``hx-swap="outerHTML"``. The resort
    page's round icon button posts ``icon_only=1`` (SNOW-1627), so the
    button that comes back keeps that shape.

    Errors:
        403 — anonymous request.
        400 — non-HTMX request.
        404 — unknown ``slug``.
        409 — creating would exceed ``settings.FAVOURITES_MAX_PER_USER``.
        422 — the resort has no latitude/longitude set (can't be favourited).
        429 — rate limit exceeded (> 10 toggles/min per user).

    Args:
        request: The incoming HTMX POST request.
        slug: The Resort's slug, from the URL (SNOW-796).

    Returns:
        The rendered favourite-button partial in its new state, or an
        error response.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    if getattr(request, "limited", False):
        return HttpResponse(
            "Rate limit exceeded — please wait before toggling this favourite.",
            status=429,
        )

    try:
        resort = Resort.objects.select_related("region", "location").get(slug=slug)
    except Resort.DoesNotExist:
        return HttpResponse("Resort not found.", status=404)

    existing = Favourite.objects.filter(user=request.user, resort=resort).first()
    if existing is not None:
        existing.delete()
        logger.info(
            "Resort favourite deleted via toggle: user=%s resort=%s",
            request.user.pk,
            resort.pk,
        )
        favourited = False
    else:
        try:
            create_resort_favourite(request.user, resort)
        except FavouriteLimitReached:
            logger.info(
                "Resort favourite toggle blocked: user=%s hit the cap",
                request.user.pk,
            )
            return render(
                request, "favourites/partials/_favourite_limit.html", {}, status=409
            )
        except ResortNotGeocoded:
            return HttpResponse("This resort has no location set yet.", status=422)
        favourited = True

    return render(
        request,
        "favourites/partials/_resort_favourite_button.html",
        {
            "resort": resort,
            "favourited": favourited,
            "can_favourite": True,
            "icon_only": request.POST.get("icon_only") == "1",
        },
    )


@require_htmx
@require_POST
def favourite_rename(request: HttpRequest, uuid: UUID) -> HttpResponse:
    """Rename an existing Favourite owned by the requesting user.

    Args:
        request: The incoming HTMX POST request. Expects a ``name`` field,
            rejected with 400 if it exceeds ``Favourite.name``'s max_length.
        uuid: The Favourite's uuid, from the URL.

    Returns:
        Rendered updated saved-pin partial, or an error response.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    try:
        # ``location`` joined: the re-rendered row reads its coordinate.
        favourite = (
            Favourite.objects.for_user(request.user)
            .select_related("location")
            .get(uuid=uuid)
        )
    except Favourite.DoesNotExist:
        return HttpResponse("Favourite not found.", status=404)

    name = request.POST.get("name", "")
    if len(name) > _NAME_MAX_LENGTH:
        return HttpResponse(
            f"name must be at most {_NAME_MAX_LENGTH} characters.", status=400
        )

    favourite.name = name
    # updated_at is auto_now — it must be in update_fields or the DB column
    # is left stale, since save(update_fields=...) skips every field not
    # explicitly listed (auto_now is applied in Python, not by the DB).
    favourite.save(update_fields=["name", "updated_at"])

    return render(
        request,
        "favourites/partials/_favourite.html",
        {"favourite": favourite},
    )


@require_htmx
@require_POST
def favourite_delete(request: HttpRequest, uuid: UUID) -> HttpResponse:
    """Delete an existing Favourite owned by the requesting user.

    Args:
        request: The incoming HTMX POST request.
        uuid: The Favourite's uuid, from the URL.

    Returns:
        An empty 200 response on success, or an error response.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    try:
        delete_favourite(request.user, uuid)
    except Favourite.DoesNotExist:
        return HttpResponse("Favourite not found.", status=404)

    return HttpResponse("")


def _favourite_card_context(
    favourite: Favourite, now: datetime.datetime, today: datetime.date
) -> tuple[dict[str, Any], datetime.datetime, int | None]:
    """Build the shared template context for a favourite's detail card.

    Built for ``favourite_card`` (the HTMX fragment behind the account row's
    disclosure and the map sheet). It was shared with the SNOW-507 full page
    until SNOW-800 removed that page; the elevation-relative problem
    annotation it builds (``apps.favourites.relevance``) lives on in the
    card, which was always its other surface.

    When ``favourite.region`` is set, resolves today's ``RegionDayRating``
    for it (mirroring ``apps.map.api.region_summary``) so the card can show
    the regional danger rating and a link to the evergreen bulletin page.
    When ``region`` is ``None`` (the pin falls outside every known
    boundary), the card renders a "no bulletin coverage here" note
    instead.

    Also reads today's ``Weather`` row from the curated point nearest the
    pin (SNOW-761; borrowed since 2026-10-28, a pin buys no fetch of its
    own) and builds the day's panel from it. A pre-SNOW-704 row with no
    location, or no curated point with a row for today, yields ``None`` and
    the card's weather section is absent rather than empty.

    When a region and today's default bulletin both resolve, also builds
    the avalanche-problems section (SNOW-422): the bulletin's problem cards
    (``apps.public.bulletin_panels.problem_cards_for_bulletin``), each annotated with an
    altitude verdict relative to ``favourite.pin_elevation``
    (``apps.favourites.relevance.annotate_problem_relevance``). Every problem the
    bulletin publishes is always included — the annotation only highlights
    relevance, it never suppresses a problem.

    Args:
        favourite: The Favourite the card describes.
        now: The reference instant for the point forecast panel's
            day/night icon decisions.
        today: The reference calendar date for the region's rating and
            default-bulletin lookups.

    Returns:
        A ``(context, generated_at, unsafe_after)`` triple — the template
        context dict for ``_favourite_card.html``, and the freshness pair
        (SNOW-370 / SNOW-418) for the caller to stamp via
        ``apply_freshness_headers``. ``generated_at`` is the older of the
        rating's ``updated_at`` and the weather row's ``fetched_at``;
        ``unsafe_after`` is the 48h horizon only when a safety-critical
        rating is present.

    """
    day_rating = None
    bulletin_url = ""
    problem_cards: list[dict[str, Any]] = []
    if favourite.region is not None:
        day_rating = RegionDayRating.objects.filter(
            region=favourite.region, date=today
        ).first()
        # No date arg — the evergreen "today" bulletin URL.
        bulletin_url = favourite.region.get_absolute_url()

        # Avalanche problems — this location (SNOW-422). Rides today's
        # default bulletin; highlight-never-suppress, so every card the
        # bulletin publishes is annotated, never dropped.
        bulletin = select_bulletin_for_date(favourite.region, today)
        if bulletin is not None:
            cards = problem_cards_for_bulletin(bulletin)
            # SNOW-802: a region pin has no elevation, so there is no
            # altitude to judge a problem against — the cards render
            # unannotated rather than against a height nobody stated.
            pin_elevation = favourite.pin_elevation
            problem_cards = (
                annotate_problem_relevance(cards, pin_elevation)
                if pin_elevation is not None
                else cards
            )

    # SNOW-761: today's weather near the pin. Borrowed since 2026-10-28 — a
    # pin buys no fetch of its own, so this is the curated point nearest it
    # (``apps.weather.services.nearest``), which the card names. A row with
    # no location (pre-SNOW-704), or no curated point with a row for today,
    # yields None and the card's weather section is simply absent.
    #
    # Read before the freshness pair, not after: the row's fetched_at is one
    # of the two constituents _card_freshness takes the older of, so the card
    # reports the staleness of the weather it actually renders.
    location = favourite.location
    source = (
        nearest_forecast(location.latitude, location.longitude, today)
        if location is not None
        else None
    )
    weather = source.row if source is not None else None

    generated_at, unsafe_after = _card_freshness(
        day_rating, weather.fetched_at if weather else None
    )
    state = compute_freshness_state(generated_at, unsafe_after=unsafe_after)
    cache_payload = _build_favourite_cache_record(
        favourite, day_rating, bulletin_url, generated_at, unsafe_after
    )

    context = {
        "favourite": favourite,
        "day_rating": day_rating,
        "bulletin_url": bulletin_url,
        "problem_cards": problem_cards,
        "weather_display": build_weather_display(weather, now),
        "forecast_source": source,
        # SNOW-783: the day, then a link. The week and the hourly detail
        # live on the forecast point's own page rather than being redrawn
        # inside a card that is already a scrolling surface.
        "forecast_url": source.location.get_absolute_url() if source else "",
        "cache_payload": cache_payload,
        "freshness_state": state,
        "freshness_generated_at": generated_at,
    }
    return context, generated_at, unsafe_after


def _attach_share_text(request: HttpRequest, favourites: list[Favourite]) -> None:
    """Hang each pin's share text on the instance, for the row's menu.

    The payload is ``"<name> - <link>"`` — the pin's own name and the
    what3words short link for its square. That is the shape what3words'
    own app shares, so what a Snowdesk user sends looks like what they
    would have got from the app itself, and the name is what tells two
    shared pins apart in somebody's messages.

    **An unnamed pin shares the link alone.** ``label`` renders "Unnamed
    pin" on screen, where it reads as a placeholder among named rows;
    pasted into a message with no such context it reads as a claim about
    the place, so the name is simply omitted.

    Composed HERE rather than in JavaScript so Django's autoescaping owns
    the name on its way into the attribute, and so the format is
    assertable in a Python test.

    **THE STORED ADDRESS ONLY, NEVER A CONVERSION.** The column is filled
    out of band (SNOW-881), so this is a plain property read; a panel open
    never blocks on a five-second HTTP timeout.

    Read the flag ONCE for the whole list rather than per row: a
    percentage-scoped flag is not obliged to answer the same way twice,
    and a panel where some rows offer Share and others do not reads as
    broken rather than gated.

    Args:
        request: The current request, read for the ``what3words`` flag.
        favourites: The rows to annotate, mutated in place.

    """
    active = waffle.flag_is_active(request, "what3words")
    for favourite in favourites:
        location = favourite.location
        words = location.three_word_address if active and location else None
        url = what3words_map_url(words)
        if url and favourite.name:
            share_text = f"{favourite.name} - {url}"
        else:
            share_text = url or ""
        favourite.w3w_share_text = share_text  # type: ignore[attr-defined]


def _attach_three_word_address(request: HttpRequest, context: dict[str, Any]) -> None:
    """Add a pin's three word address and its map URL to the card context.

    **THE STORED ADDRESS ONLY, NEVER A CONVERSION.** The column is filled
    out of band — at mint time by ``apps.favourites.services``, and by the
    ``fill_what3words`` command for anything that missed — so this is a
    plain property read. A card whose pin has no address yet simply omits
    the line; it never blocks a render on a five-second HTTP timeout.

    Gated on the ``what3words`` waffle flag, read here rather than in the
    template because the flag decides whether a surface exists at all, and
    the template should not have to know that.

    A region pin (SNOW-802) has no ``location`` and therefore no address,
    which falls out of the ``None`` check rather than needing its own
    branch.

    Args:
        request: The current request, read for the flag.
        context: The card context, mutated in place.

    """
    location = context["favourite"].location
    words = (
        location.three_word_address
        if location is not None and waffle.flag_is_active(request, "what3words")
        else None
    )
    context["favourite_w3w"] = words
    context["favourite_w3w_url"] = what3words_map_url(words)


@require_htmx
@require_GET
def favourite_card(request: HttpRequest, uuid: UUID) -> HttpResponse:
    """Render the favourite detail card partial.

    Owner-scoped via ``Favourite.objects.for_user()`` — a non-owner's uuid
    returns 404 (never 403), so the endpoint gives no existence oracle.

    Stamps the ``X-Data-Generated-At`` / ``X-Data-Max-Age`` /
    ``X-Data-Unsafe-After`` freshness headers (SNOW-370 / SNOW-418).
    Threads a ``cache_payload`` JSON sidecar + freshness indicator into the
    template context so ``static/js/favourites_offline.js`` can cache this
    pin for offline reads. Context-building is ``_favourite_card_context``,
    which the SNOW-507 full page also used until SNOW-800 removed it.

    Renders the card's title as an ``<h2>`` — see the inline note below;
    the full-page caller ranks the same title differently.

    Args:
        request: The incoming HTMX GET request.
        uuid: The Favourite's uuid, from the URL.

    Returns:
        Rendered ``_favourite_card.html``, or an error response.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    try:
        favourite = (
            Favourite.objects.for_user(request.user)
            .select_related("region", "location")
            .get(uuid=uuid)
        )
    except Favourite.DoesNotExist:
        return HttpResponse("Favourite not found.", status=404)

    context, generated_at, unsafe_after = _favourite_card_context(
        favourite, timezone.now(), timezone.localdate()
    )
    # This endpoint has exactly one surface: the per-row disclosure panel on
    # /account/favourites/. The only heading above that panel is the page's
    # own <h1>, so a single favourite's title is an <h2>.
    #
    # It was an <h3> until SNOW-668, and correctly so: the panel sat inside
    # the account hub's "Favourites" <section>, whose _eyebrow heading is an
    # <h2>, and a card ranked beside its own section heading would have been
    # wrong. Moving the list to a page of its own removed that intervening
    # heading, so the rank moved with it — as did the stand-in card
    # static/js/favourites_offline.js paints into this same panel offline,
    # which has to match what this endpoint would have sent.
    #
    # The map's favourites panel never reaches here: its rows are rendered
    # with ``hide_disclosure``, so no chevron ever asks for a card. The
    # partial's default is <h2>, and since SNOW-800 removed the full page
    # (which passed <h1>) this is its only caller — it stays explicit
    # because the rank is the caller's to state. See _favourite_card.html's
    # "WHO OWNS THE TITLE'S RANK".
    context["heading_tag"] = "h2"
    _attach_three_word_address(request, context)
    response = render(request, "favourites/partials/_favourite_card.html", context)
    return apply_freshness_headers(response, generated_at, unsafe_after=unsafe_after)


@require_GET
def favourite_detail_redirect(request: HttpRequest, uuid: UUID) -> HttpResponse:
    """301 ``/favourites/<uuid>/`` to the pin's weather page (SNOW-800).

    The SNOW-507 detail page rendered the forecast plus a rating for a
    point the weather page already renders — a favourite is a map pin, not
    a document (``docs/decisions/two-documents-and-a-map.md``). The URL was
    bookmarkable, so it stays as a permanent redirect to
    ``favourite.location``'s page, which ``Location.objects.visible_to()``
    lets the owner open.

    Same gating and owner scoping as ``favourite_card``: 403 for an
    anonymous request, and 404 (never 403) for a non-owner or unknown
    uuid — no existence oracle. A favourite with no ``location`` (a
    region pin) has no page to reach, so it is
    a 404 rather than a redirect to a broken target. SNOW-810: so is one
    whose location has no ``short_id`` yet (a row from before the
    SNOW-797 column) — ``get_absolute_url``
    answers "" for it, and redirecting to "" would send the browser back to
    this same URL in a loop.

    No ``Cache-Control: private, no-store``: the old page carried it
    because the whole response was per-user, and a redirect carries only
    a ``Location`` header. The weather page's own headers are untouched.

    Args:
        request: The incoming GET request.
        uuid: The Favourite's uuid, from the URL.

    Returns:
        A 301 to the weather page, or an error response.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    try:
        favourite = (
            Favourite.objects.for_user(request.user)
            .select_related("location")
            .get(uuid=uuid)
        )
    except Favourite.DoesNotExist:
        return HttpResponse("Favourite not found.", status=404)

    if favourite.location is None:
        return HttpResponse("Favourite not found.", status=404)
    destination = favourite.location.get_absolute_url()
    if not destination:
        return HttpResponse("Favourite not found.", status=404)
    return redirect(destination, permanent=True)


@require_htmx
@require_POST
@ratelimit(key="user", rate="10/m", block=False)
def favourite_region_toggle(request: HttpRequest, region_id: str) -> HttpResponse:
    """Toggle the requesting user's region pin; return the resulting state.

    The control is the roundel in the map's ribbon header
    (``public/partials/_map_region_pin_control.html``), driven by
    ``static/js/map_region_panel.js`` as a plain, online-only fetch — the
    shape ``favourite_resort_toggle`` has on the resort page. A region pin
    has no coordinate, so nothing here touches the map's mutation queue:
    there is no pin to draw optimistically.

    When the user already holds a region pin for this region it is deleted;
    otherwise one is created via ``create_region_favourite``.

    ANSWERS JSON, not a partial. Until SNOW-814 the control was a
    server-rendered pill and the response was that pill in its new state,
    swapped in with ``outerHTML``. The roundel that replaced it is rendered
    once, in the ribbon, and reads its state from the pinned list — so what
    the caller needs back is the fact, not a control. It re-reads the list
    either way; this is what lets the roundel flip on the same frame rather
    than a request later.

    Errors:
        403 — anonymous request.
        400 — non-HTMX request.
        404 — unknown ``region_id``.
        409 — creating would exceed ``settings.FAVOURITES_MAX_PER_USER``.
        429 — rate limit exceeded (> 10 toggles/min per user).

    Args:
        request: The incoming HTMX POST request.
        region_id: The EAWS region identifier, from the URL.

    Returns:
        ``{"pinned": bool}`` — the state the region is now in, or an error.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    if getattr(request, "limited", False):
        return HttpResponse(
            "Rate limit exceeded — please wait before toggling this pin.",
            status=429,
        )

    region = MicroRegion.objects.filter(region_id__iexact=region_id).first()
    if region is None:
        return HttpResponse("Region not found.", status=404)

    if delete_region_favourite(request.user, region):
        pinned = False
        analytics.track(
            "region_removed",
            user_identity(request.user),
            {"region_id": region.region_id, "source": "map"},
            page=analytics.page_of(request),
        )
    else:
        try:
            create_region_favourite(request.user, region)
        except FavouriteLimitReached:
            logger.info(
                "Region pin toggle blocked: user=%s hit the cap", request.user.pk
            )
            return render(
                request, "favourites/partials/_favourite_limit.html", {}, status=409
            )
        pinned = True
        analytics.track(
            "region_added",
            user_identity(request.user),
            {"region_id": region.region_id, "source": "map"},
            page=analytics.page_of(request),
        )

    return JsonResponse({"pinned": pinned})


def _region_alerts_response(
    request: HttpRequest,
    user: "User",
    region: MicroRegion,
    *,
    limit_reached: bool = False,
) -> HttpResponse:
    """Render the region alerts switch in its current state, never kept.

    ``no-store``: the switch is one reader's state, and a kept copy would
    show it wrong after the next flip.

    Args:
        request: The incoming request.
        user: The signed-in reader.
        region: The region the switch is for.
        limit_reached: Show the saved-pin limit line under the switch.

    Returns:
        The rendered ``public/partials/_region_alerts_switch.html``.

    """
    response = render(
        request,
        "public/partials/_region_alerts_switch.html",
        {
            "alert_switch": region_alert_switch(user, region),
            "limit_reached": limit_reached,
        },
    )
    patch_cache_control(response, private=True, no_store=True)
    return response


@require_htmx
@require_http_methods(["GET", "POST"])
@ratelimit(key="user", rate="10/m", method="POST", block=False)
def favourite_region_alerts(request: HttpRequest, region_id: str) -> HttpResponse:
    """Read or switch a region's alerts; return the switch (SNOW-1498).

    The control is ``public/partials/_region_alerts_switch.html`` at the
    foot of a region's bulletin, on the bulletin page and in the map's
    region sheet. Both of those are cached — the page publicly, by its
    bulletin's ETag; the sheet in memory, in the browser and offline — so
    the body carries only a slot that GETs the switch on load, and the
    switch is always this reader's state now.

    The switch POSTs ``alerts=on`` when checked and nothing when not, as a
    checkbox does, through ``hx-trigger="change"``. The write is
    ``set_region_alerts``: it never touches account settings and never
    deletes a place. When it had to pin the region, the response carries
    ``HX-Trigger: region-pin-changed``, which
    ``static/js/map_region_panel.js`` answers by reloading the pinned list,
    so the map sheet's star fills.

    Errors:
        403 — anonymous request.
        400 — non-HTMX request.
        405 — any method but GET or POST.
        429 — rate limit exceeded (> 10 switches/min per user; POST only,
              so reading region after region is never limited).
        404 — the ``bulletin_alerts`` flag is off, the user has no
              ``Account``, or unknown ``region_id``.

    Pinning past ``settings.FAVOURITES_MAX_PER_USER`` answers 200 with the
    switch off and the saved-pin limit line under it: htmx swaps no 4xx by
    default, so the 409 the other pin writes answer with would leave the
    switch drawn on over a write that never happened, with no word why.

    Args:
        request: The incoming HTMX request.
        region_id: The EAWS region identifier, from the URL.

    Returns:
        The switch partial in its current state, or an error.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    if getattr(request, "limited", False):
        return HttpResponse(
            "Rate limit exceeded — please wait before switching alerts.",
            status=429,
        )

    if (
        not waffle.flag_is_active(request, "bulletin_alerts")
        or getattr(request.user, "account", None) is None
    ):
        return HttpResponse("Not found.", status=404)

    region = MicroRegion.objects.filter(region_id__iexact=region_id).first()
    if region is None:
        return HttpResponse("Region not found.", status=404)

    if request.method == "GET":
        return _region_alerts_response(request, request.user, region)

    on = request.POST.get("alerts") == "on"
    try:
        created = set_region_alerts(request.user, region, on)
    except FavouriteLimitReached:
        logger.info("Region alerts blocked: user=%s hit the cap", request.user.pk)
        return _region_alerts_response(
            request, request.user, region, limit_reached=True
        )
    analytics.track(
        "region_alerts_on" if on else "region_alerts_off",
        user_identity(request.user),
        {"region_id": region.region_id, "pinned": created},
        page=analytics.page_of(request),
    )

    response = _region_alerts_response(request, request.user, region)
    if created:
        response["HX-Trigger"] = json.dumps(
            {"region-pin-changed": {"region_id": region.region_id}}
        )
    return response


@require_htmx
@require_GET
def region_pin_list(request: HttpRequest) -> HttpResponse:
    """Render the requesting user's pinned regions (SNOW-814).

    Loaded over HTMX by ``static/js/map_region_panel.js`` into a hidden host
    in the ribbon, from which search lists the pinned regions and the pin
    roundel reads its state (SNOW-1173 retired the region + date panel that
    drew them). Until SNOW-814 these rows sat in the map's pins sheet
    beside dropped pins and saved resorts, where none of that sheet's
    affordances (the map layer, rename, the forecast card) applied to them;
    see ``favourites/partials/_region_pin_list.html`` for the full argument.

    NAMES ONLY. The rows carried today's ``RegionDayRating`` and a dated
    bulletin link for a day, which meant a batched ratings query here and a
    freshness stamp on the response. Both are gone with the meta line they
    served: a date fetched once cannot follow the scrubber the panel above
    these rows follows, and a stale date under a live one is worse than no
    date. The list is navigation now — see the template. It is also, as a
    result, one query with nothing time-sensitive in it, so it carries no
    freshness headers.

    Args:
        request: The incoming HTMX GET request.

    Returns:
        Rendered ``_region_pin_list.html``, or 403 for an anonymous request.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    region_pins = list(
        Favourite.objects.for_user(request.user)
        .region_pins()
        .select_related("region")
        .defer(*region_geometry_fields("region", area=False))
        .order_by("region__name")
    )

    return render(
        request,
        "favourites/partials/_region_pin_list.html",
        {"region_pins": region_pins},
    )


def _render_places(
    request: HttpRequest, favourites: list[Favourite], *, on_device: bool = False
) -> HttpResponse:
    """Render the Places list for these favourites.

    Args:
        request: The request being answered.
        favourites: The reader's, every relation the list reads joined.
        on_device: They are a guest's, saved on their device alone
            (SNOW-1760), so the list ends by saying so.

    """
    listed = build_places(favourites, place_states(favourites))
    pins = [pin.favourite for group in listed.regions for pin in group.pins]
    pins += [pin.favourite for pin in listed.elsewhere]
    _attach_share_text(request, pins)
    return render(
        request,
        "favourites/partials/_places.html",
        {"places": listed, "on_device": on_device},
    )


@require_htmx
@require_GET
def places(request: HttpRequest) -> HttpResponse:
    """Render the Places list: pinned regions, their resorts and pins.

    SNOW-1479. Saved opens on Places: every region the user pinned, holds
    a saved resort in or dropped a pin in; under each, the saved resorts
    and the dropped pins with their height; and the pins in no region last,
    under "Elsewhere" (``apps.favourites.today.build_places``). Since
    SNOW-1481 it is the favourites sheet's only list, on every screen.

    SNOW-1508: no danger and no weather. Places is "for managing saved
    places, not viewing today" (Hugo, 15 Nov 2026); Today shows the day.
    So it carries no freshness headers, as ``region_pin_list`` does not:
    nothing in it is time-sensitive. Two queries however many places there
    are: every favourite in one, and the ``what3words`` flag read once for
    the pins' Share.

    Args:
        request: The incoming HTMX GET request.

    Returns:
        Rendered ``_places.html``, or a 403 for a visitor.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)

    favourites = list(
        Favourite.objects.for_user(request.user)
        .select_related("region", "location", "resort", "resort__region")
        .defer(
            *region_geometry_fields("region", area=False),
            *region_geometry_fields("resort__region", area=False),
        )
    )
    return _render_places(request, favourites)


def favourites_feed(favourites: list[Favourite]) -> dict[str, Any]:
    """Build the map's FeatureCollection of saved pins, resorts and places.

    Args:
        favourites: The placed favourites to draw, none of a retired resort,
            with ``region``, ``location`` and ``resort__region`` joined.

    Returns:
        The collection ``favourites_geojson`` describes.

    """
    states = place_states(favourites)

    features: list[dict[str, Any]] = []
    for favourite in favourites:
        location = favourite.location
        if location is None:  # ``placed()`` excludes it; this is mypy's.
            continue
        properties: dict[str, Any] = {
            "uuid": str(favourite.uuid),
            "name": favourite.name,
            "created_at": favourite.created_at.isoformat(),
            "kind": "pin",
            "short_id": None,
            "resort_slug": None,
            "resort_name": None,
            "resort_region_id": None,
            "resort_region_name": None,
            "region_id": None,
            "region_name": None,
        }
        if favourite.region is not None:
            properties["region_id"] = favourite.region.region_id
            properties["region_name"] = favourite.region.name
        resort = favourite.resort
        if favourite.pk in states:
            resort = states[favourite.pk]
            if resort is None:
                properties["kind"] = "place"
                properties["short_id"] = location.short_id
        if resort is not None:
            properties["kind"] = "resort"
            properties["resort_slug"] = resort.slug
            properties["resort_name"] = resort.name
            # The resort's own region, not the favourite's snapshot: search
            # opens the resort and falls back to this region, so it must be
            # the one the resort sits in today.
            properties["resort_region_id"] = resort.region.region_id
            properties["resort_region_name"] = resort.region.name
        # GeoJSON ordering: [longitude, latitude] per RFC 7946.
        features.append(
            {
                "type": "Feature",
                "geometry": {
                    "type": "Point",
                    "coordinates": [location.longitude, location.latitude],
                },
                "properties": properties,
            }
        )
    return {"type": "FeatureCollection", "features": features}


def favourites_geojson(request: HttpRequest) -> JsonResponse:
    """Return a FeatureCollection of the requesting user's own favourites.

    Each feature is a Point with GeoJSON-ordered ``coordinates: [lon, lat]``
    (RFC 7946) and properties ``uuid``, ``name``, ``created_at`` and
    ``resort_slug`` (SNOW-499; ``null`` for a plain dropped-pin favourite),
    plus ``resort_name``, ``resort_region_id`` and ``resort_region_name``
    (``null`` likewise) — what search needs to list a favourited resort
    under "Pinned resorts" before anything is typed, named as the resort
    rather than the user's own label, and without waiting for the public
    resorts feed or the resort's country to load.
    ``region_id`` and ``region_name`` (SNOW-1264; ``null`` when the pin falls
    outside every region) are the favourite's own region, which a dropped
    pin's search row names on its second line ("in …").
    ``resort_slug`` lets the map client hide a favourited resort from the
    public resorts layer — it should render only as a favourite star, never
    as a plain dot as well. It is the slug, not the pk, because it has to
    match ``resorts.geojson``'s ``id`` (SNOW-796) and because this feed,
    though per-user, is still a feed. Not ``@require_htmx`` — consumed by the map's
    saved-pins layer via a JS ``fetch()`` call, not an HTMX swap.

    SNOW-1608: ``kind`` is ``"place"`` for a saved listed place, with its
    ``short_id`` (the map opens the place's sheet from it; ``null`` on every
    other feature), ``"resort"`` for a saved resort and ``"pin"`` for the
    rest. A saved place a resort has since been created at reads as that
    resort — ``kind`` and the resort fields — and one staff removed reads as
    a pin (``apps.favourites.today.place_states``).

    SNOW-658: ``created_at`` is an ISO-8601 timestamp, and it is on the
    feature rather than behind a per-pin fetch because the pin popup that
    renders it as a relative "saved" line must open offline, from the
    payload the map already holds.

    The response is marked ``Cache-Control: private, no-store`` — the
    inverse of the public ``resorts_geojson`` layer — since this payload is
    per-user and must never be shared across users by an intermediate
    cache.

    Args:
        request: The incoming GET request.

    Returns:
        A JsonResponse with a FeatureCollection payload, or a 403/404 error.

    """
    if not request.user.is_authenticated:
        return JsonResponse({"error": "authentication_required"}, status=403)

    # SNOW-802: ``placed()`` — a region pin has no coordinate, so it has no
    # feature and nothing for the map to draw. It lives in the pins sheet.
    #
    # SNOW-1404: ``listed()`` — a retired resort is neither drawn nor in
    # search's "Pinned resorts"; the Favourites panel lists it instead.
    favourites = list(
        Favourite.objects.for_user(request.user)
        .placed()
        .listed()
        .select_related("resort__region", "region", "location")
        .defer(
            *region_geometry_fields("region", area=False),
            *region_geometry_fields("resort__region", area=False),
        )
    )
    response = JsonResponse(favourites_feed(favourites))
    response["Cache-Control"] = "private, no-store"
    return response


# ---------------------------------------------------------------------------
# A guest's saves (SNOW-1760) — apps/favourites/device.py
# ---------------------------------------------------------------------------


@require_htmx
@require_POST
@device_ratelimit
def device_places(request: HttpRequest) -> HttpResponse:
    """Render the Places list of the saves a guest's device posts.

    Args:
        request: The HTMX POST request, its ``saves`` field the device's.

    Returns:
        ``places``'s own fragment, ``private, no-store``; 400 for saves that
        cannot be read, 429 past the rate limit.

    """
    favourites = posted_favourites(request)
    if isinstance(favourites, HttpResponse):
        return favourites
    response = _render_places(request, favourites, on_device=True)
    response["Cache-Control"] = "private, no-store"
    return response


@require_POST
@device_ratelimit
def device_feed(request: HttpRequest) -> HttpResponse:
    """Return the map feed of the saves a guest's device posts.

    Not ``@require_htmx``, as ``favourites_geojson`` is not: map.js fetches
    it.

    Args:
        request: The POST request, its ``saves`` field the device's.

    Returns:
        ``favourites_geojson``'s collection with one more member, ``facts``:
        each pin's and place's region and height, which the device keeps so
        they are looked up once. 400 and 429 as ``device_places``.

    """
    favourites = posted_favourites(request)
    if isinstance(favourites, HttpResponse):
        return favourites
    placed = [
        favourite
        for favourite in favourites
        if favourite.location is not None and not favourite.is_retired_resort
    ]
    response = JsonResponse({**favourites_feed(placed), "facts": facts(favourites)})
    response["Cache-Control"] = "private, no-store"
    return response


@require_htmx
@require_POST
@ratelimit(key="user", rate="60/m", block=False)
def device_import(request: HttpRequest) -> HttpResponse:
    """Move one save from the device into the account that signed in.

    One at a time, so one that is refused leaves the rest to go. Posting one
    twice answers with the row it already is (``import_save``).

    Errors:
        403 — anonymous request; or ``account`` is not who is signed in, for
            a tab left open by the last reader, whose saves these are.
        400 — non-HTMX request; a save that cannot be read.
        404 — it names a resort, place or region that is gone.
        409 — the account holds ``settings.FAVOURITES_MAX_PER_USER``.
        429 — over the rate limit: try again later.

    Args:
        request: The HTMX POST request, its ``saves`` field a list of one and
            ``account`` the page's ``pwa-user-id``.

    Returns:
        ``{"uuid": …}``, the account's row, or an error response.

    """
    if not request.user.is_authenticated:
        return HttpResponse("Authentication required.", status=403)
    if request.POST.get("account", "") != request_identity(request):
        return HttpResponse("Another account is signed in.", status=403)
    if getattr(request, "limited", False):
        return HttpResponse("Too many requests.", status=429)
    try:
        (save,) = parse_saves(request.POST.get("saves"))
    except ValueError:  # BadDeviceSaves is one, and so is a list of two.
        return HttpResponse("One save is required.", status=400)
    try:
        favourite = import_save(request.user, save)
    except UnknownSave:
        return HttpResponse("That place is gone.", status=404)
    except FavouriteLimitReached:
        logger.info("Device save refused: user=%s hit the cap", request.user.pk)
        return render(
            request, "favourites/partials/_favourite_limit.html", {}, status=409
        )
    return JsonResponse({"uuid": str(favourite.uuid)})
