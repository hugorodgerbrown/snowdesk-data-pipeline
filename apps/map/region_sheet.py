"""
apps/map/region_sheet.py — the body of the map's phone region sheet (SNOW-1098).

Tapping a region on the map selected it and showed nothing about it. The
region popup that used to answer that tap was removed (SNOW-174, SNOW-895)
because it covered the terrain the reader had just tapped. On a phone the
tap now opens ``#region-sheet``, a sheet with the three detents SNOW-1097
gave ``includes/_overlay_sheet.html``, and it opens at PEEK, which leaves the
tapped ground in view. This view renders what goes inside it, one fragment
for all three detents:

  - PEEK — the region's name, the day's danger level and the date, and the
    "…" menu holding Save, Download and Share (SNOW-1524; Save and Download
    are proxies for the two roundels in the ribbon header, so the pin and
    the download each keep one owner, and Share hands over the region's
    evergreen page, ``share_url``);
  - HALF and FULL — the region's bulletin for the day, which is the bulletin
    page's own body (SNOW-1164). On a phone the sheet at full height covers
    the screen, so a link on to the page gave the reader nothing more; the
    sheet now IS the page, under its peek row. Then the resorts in the
    region, which are map objects and so belong to the sheet alone.

The body is ``public/partials/_region_body.html`` with its context from
``apps.public.bulletin_panels.build_bulletin_body``, and the bulletin is the page's
own pick — the latest issue forecasting the day that built — so the sheet
and the page cannot show different issues or describe them differently.
That is the issue that rated the day, ``RegionDayRating.source_bulletin``,
loaded with the rating the header already reads (SNOW-1341), since a rating
names only a built issue. One query asks whether a newer issue exists: a
newer one that failed to build is passed over and named in the body's
notice (SNOW-1368), and a newer built one, which a rating not yet
recomputed can miss, is shown. A day with no rated issue asks the page's
rule (``resolve_selected_pick``) instead.

The body is the same for every reader but staff (SNOW-1317) and the author
of a report it lists (SNOW-1480), so the copy
an area download keeps unstamped (SNOW-1312) is sound to serve to whoever
opens the sheet offline. "On the ground"'s call to report renders both its
forms — the report button and the sign-in link — and the sheet's
``data-reader``, rendered with the map page from ``user.is_authenticated``
(public/partials/_region_sheet_surface.html), shows the reader's own by one
CSS rule. Accepted limit: offline, a signed-in user with no ``Account``
(``pwa-user-id`` is ``""``; an operator made with ``createsuperuser``) shares
the worker's anonymous partition, so may get the signed-out map page and see
"Sign in to add an observation". The exceptions are the staff callout and a report
marked "You", both sent ``no-store``; see ``_renders_staff_callout`` and
``_renders_mine``.

The sheet opens on every width since SNOW-1173: a bottom sheet on a phone,
the inset panel on a desktop. That ticket retired the chip's region panel,
which had kept a smaller copy of the region's summary for the desktop
while the sheet was phone-only; the chip now reopens this sheet.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.utils.cache import patch_cache_control

from apps.bulletins.models import Bulletin, RegionDayRating
from apps.bulletins.services.coverage import covered_region_ids
from apps.bulletins.services.selection import issues_for_date, select_default_pick
from apps.core.decorators import require_htmx
from apps.map.problem_terrain import (
    TERRAIN_COUNTRIES,
    bulletin_core_zone,
    bulletin_terrain_rules,
    problem_terrain_key,
)
from apps.observations.services.ground import Ground
from apps.public.bulletin_panels import (
    COUNTRY_NAMES,
    DANGER_PANEL_META,
    PROVIDER_BY_COUNTRY,
    build_bulletin_body,
    resolve_selected_pick,
)
from apps.public.decorators import lowercase_region_id
from apps.regions.models import MicroRegion, Resort

logger = logging.getLogger(__name__)

# How long the browser may reuse a body without asking again (2026-10-19).
# A past day's bulletin is settled, so its body keeps for a day; today's and
# a forecast day's are amended during the day, so ten minutes, which is also
# how long map_region_sheet.js keeps a body in memory. Private: the body is
# rendered in the reader's language, and must never sit in a shared cache.
PAST_DAY_MAX_AGE_S = 24 * 60 * 60
CURRENT_DAY_MAX_AGE_S = 10 * 60


def _problem_terrain_key(
    country: str, selected: Bulletin | None
) -> dict[str, Any] | None:
    """Return the sheet's problem-terrain key (SNOW-979).

    Since SNOW-1194 the switch turns on the problem-terrain layer (the
    layers menu's "Highlight problem terrain" row), which paints every
    region from ``/api/problem-terrain/``; the sheet keeps the switch, and
    this is its key — the levels this region's bulletin paints today, or
    the SLABS model's two classes where the model rates it (SNOW-1720).

    ``None`` — so the sheet draws no switch — unless the terrain-class
    tiles are configured (the terrain filter's own gate), the region is
    inside their coverage, and the day has a bulletin. A bulletin that
    describes no ground still gets the switch: its steep ground is
    undescribed, and left clear.

    Args:
        country: The region's ISO-2 country code.
        selected: The bulletin the body under the switch describes — the
            one that rated the day; ``None`` on a day with none.

    Returns:
        The key ``problem_terrain_key`` builds, or None.

    """
    if selected is None:
        return None
    if not settings.TERRAIN_CLASS_TILE_URL or country not in TERRAIN_COUNTRIES:
        return None
    return problem_terrain_key(
        bulletin_terrain_rules(selected), bulletin_core_zone(selected)
    )


def _sheet_pick(
    region: MicroRegion, target_date: date, day_rating: RegionDayRating | None
) -> tuple[Bulletin | None, Bulletin | None]:
    """Return the issue the sheet shows for a region's day, and any skipped.

    The issue that rated the day came with the rating (SNOW-1341), and is
    the page's pick: a rating names only a built issue, and the page now
    prefers the latest built one too (SNOW-1368). Any newer issues are
    run through the page's own rule with it: the latest of them that built
    is shown (a rating not yet recomputed), and the newest one after that
    which did not build is named in the body's notice. A day with no rated
    issue may still have one the page shows, so the page's rule picks.

    Shared by the sheet and the slopes notice's key (SNOW-1378), so the two
    describe the same issue.

    Args:
        region: The region.
        target_date: The day the map is showing.
        day_rating: The region's rating for the day, with its
            ``source_bulletin`` loaded, or None.

    Returns:
        ``(selected, skipped)`` — the issue shown (None on a day with none)
        and a newer issue that failed to build (or None).

    """
    selected: Bulletin | None = day_rating.source_bulletin if day_rating else None
    skipped: Bulletin | None = None
    if selected is not None:
        newer = list(
            Bulletin.objects.for_target_date(target_date).filter(
                regions=region, valid_from__gt=selected.valid_from
            )
        )
        if newer:
            selected, skipped = select_default_pick([selected, *newer], target_date)
    else:
        selected, skipped = resolve_selected_pick(
            issues_for_date(region, target_date), target_date, None
        )
    return selected, skipped


def _share_url(region: MicroRegion) -> str:
    """Return the link the region sheet's Share hands over (SNOW-1524).

    The region's evergreen page (``MicroRegion.get_absolute_url`` with no
    date), which always shows the latest bulletin, made absolute on the
    site's own base so a pasted link opens the site rather than a path.

    Args:
        region: The region the sheet shows.

    Returns:
        The absolute URL of the region's undated bulletin page.

    """
    return f"{settings.SITE_BASE_URL.rstrip('/')}{region.get_absolute_url()}"


@lowercase_region_id
@require_htmx
def region_sheet_partial(request: HttpRequest, region_id: str) -> HttpResponse:
    """Render the phone region sheet's body for one region and day.

    Query parameters:
        d (optional): ISO date ``YYYY-MM-DD`` — the day the map is showing.
            Defaults to today. A malformed value is a 400, matching
            ``api.region_summary``.

    Args:
        request: The incoming HTMX GET request.
        region_id: EAWS micro-region identifier (e.g. ``"CH-4115"``).

    Returns:
        The rendered ``public/partials/_region_sheet_body.html`` fragment,
        privately cacheable for a day when ``d`` is a past day and for ten
        minutes otherwise; 404 for an unknown region, 400 for a malformed
        date.

    """
    raw_date = request.GET.get("d")
    if raw_date:
        try:
            target_date = date.fromisoformat(raw_date)
        except ValueError:
            return JsonResponse({"error": "bad_date"}, status=400)
    else:
        target_date = timezone.localdate()

    region = get_object_or_404(
        MicroRegion.objects.select_related("subregion__major"),
        region_id__iexact=region_id,
    )
    country = region.subregion.major.country
    day_rating = (
        RegionDayRating.objects.filter(region=region, date=target_date)
        .select_related("source_bulletin")
        .first()
    )

    selected, skipped = _sheet_pick(region, target_date, day_rating)

    level_meta = DANGER_PANEL_META.get(day_rating.max_rating) if day_rating else None

    # SNOW-1480: the reader's own reports read "You" — a body that marks
    # one is theirs alone, and is never kept (below).
    body = build_bulletin_body(
        request, region, target_date, selected, skipped, viewer=request.user
    )
    # SNOW-1377: every reader gets the switch wherever the tiles cover the
    # region (SNOW-1374's flag is gone).
    terrain_key = _problem_terrain_key(country, selected)
    covered = region.region_id in covered_region_ids()
    context = {
        # The bulletin page's body (SNOW-1164), from the page's own builder.
        **body,
        "in_map": True,
        "region": region,
        "day_rating": day_rating,
        "level_label": level_meta["label"] if level_meta else "",
        "target_date": target_date,
        # The day the body's dated section headers name, and whether it is
        # another day (includes/_dated_eyebrow.html; Hugo, 29 Oct 2026) —
        # the sheet's only, since the bulletin page's title card names it.
        "section_day": target_date,
        "another_day": target_date != timezone.localdate(),
        "country_name": COUNTRY_NAMES.get(country, country),
        "covered": covered,
        # SNOW-1524: the header menu's Share hands over the region's
        # evergreen page, which always shows its latest bulletin (Hugo,
        # 16 Nov 2026) — never a dated one, so the map's day cannot change it.
        "share_url": _share_url(region),
        "provider_name": PROVIDER_BY_COUNTRY.get(country, ""),
        "resorts": list(Resort.objects.resorts().filter(region=region)),
        # SNOW-979: the "Highlight problem terrain" switch and its key;
        # SNOW-1194 moved the rules themselves to /api/problem-terrain/.
        "terrain_switch": terrain_key is not None,
        "terrain_key": terrain_key,
        # SNOW-1498: the sheet draws the "Alerts for this region" slot
        # above the terrain switch, so the body leaves it out; and not at
        # all where the provider publishes nothing. Only the slot, which
        # loads the reader's switch fresh, so the body stays keepable.
        "alerts_switch_in_sheet": True,
        "alert_switch": body.get("alert_switch") if selected or covered else None,
    }
    response = render(request, "public/partials/_region_sheet_body.html", context)
    if _renders_staff_callout(request, body.get("panel")) or _renders_mine(
        body.get("ground")
    ):
        # SNOW-1312: the worker keeps this sheet unstamped and serves it to
        # whoever opens the map offline on this device, so a body carrying
        # the staff-only error callout (admin link, bulletin id, the
        # processing error) must never be kept. ``no-store`` is what the
        # worker's cache write already refuses. SNOW-1480: so must a body
        # that marks a report "You", which is true for one reader only.
        patch_cache_control(response, private=True, no_store=True)
        return response
    settled = target_date < timezone.localdate()
    patch_cache_control(
        response,
        private=True,
        max_age=PAST_DAY_MAX_AGE_S if settled else CURRENT_DAY_MAX_AGE_S,
    )
    return response


def _renders_staff_callout(request: HttpRequest, panel: dict[str, Any] | None) -> bool:
    """Whether the sheet shows a staff reader the failed-bulletin callout.

    Mirrors ``_region_body.html``'s ``user.is_staff`` branch inside the
    ``render_model.version == 0`` error state — the one part of the sheet
    that differs by reader. The call to report used to be a second; since
    SNOW-1317 the body carries both its forms and the map page's
    ``data-reader`` on the sheet picks one, so it is the same for everyone.

    Args:
        request: The incoming request, whose user is checked.
        panel: The body's bulletin panel, or ``None`` when there is none.

    Returns:
        ``True`` when a staff user is shown a bulletin that failed processing.

    """
    if not panel or not getattr(request.user, "is_staff", False):
        return False
    render_model = panel.get("render_model") or {}
    return render_model.get("version") == 0


def _renders_mine(ground: Ground | None) -> bool:
    """Whether the sheet marks any of its field reports "You" (SNOW-1480).

    Mirrors ``observations/partials/_on_the_ground_row.html``'s
    ``report.mine`` branch: a report is marked when the reader wrote it.

    Args:
        ground: The body's "On the ground" reports, or ``None``.

    Returns:
        ``True`` when any report in any section is the reader's own.

    """
    if ground is None:
        return False
    return any(r.mine for r in (*ground.live, *ground.recent, *ground.day))


@lowercase_region_id
@require_htmx
def slopes_notice_key_partial(request: HttpRequest, region_id: str) -> HttpResponse:
    """Render the slopes notice's colour key for one region and day (SNOW-1378).

    The first time a device's map settles at z11 or closer over painted
    slopes, ``static/js/map_slopes_notice.js`` shows a card saying the
    region colour has given way to the bulletin's slopes, and names the
    marks with this key: the region sheet's own
    (``includes/_bulletin_terrain_key.html`` with ``problem_terrain_key``),
    built from the same issue (``_sheet_pick``) and the same gate
    (``_problem_terrain_key``), so the card and the sheet list the same
    levels.

    Query parameters:
        d (optional): ISO date ``YYYY-MM-DD`` — the day the map is showing.
            Defaults to today. A malformed value is a 400.

    Args:
        request: The incoming HTMX GET request.
        region_id: EAWS micro-region identifier (e.g. ``"ch-4115"``).

    Returns:
        The key's rows; an empty body where the layer paints nothing for
        the region — outside the terrain countries, with the tiles
        unconfigured, or on a day with no bulletin — which the card reads
        as "keep the whole-scale key". 404 for an unknown region.

    """
    raw_date = request.GET.get("d")
    if raw_date:
        try:
            target_date = date.fromisoformat(raw_date)
        except ValueError:
            return JsonResponse({"error": "bad_date"}, status=400)
    else:
        target_date = timezone.localdate()

    region = get_object_or_404(
        MicroRegion.objects.select_related("subregion__major"),
        region_id__iexact=region_id,
    )
    country = region.subregion.major.country
    # Outside the tiles the sheet's gate needs no bulletin to say no.
    if not settings.TERRAIN_CLASS_TILE_URL or country not in TERRAIN_COUNTRIES:
        response = HttpResponse("")
    else:
        day_rating = (
            RegionDayRating.objects.filter(region=region, date=target_date)
            .select_related("source_bulletin")
            .first()
        )
        selected, _skipped = _sheet_pick(region, target_date, day_rating)
        key = _problem_terrain_key(country, selected)
        if key is None:
            response = HttpResponse("")
        else:
            response = render(
                request,
                "includes/_bulletin_terrain_key.html",
                {"key": key},
            )
    settled = target_date < timezone.localdate()
    patch_cache_control(
        response,
        private=True,
        max_age=PAST_DAY_MAX_AGE_S if settled else CURRENT_DAY_MAX_AGE_S,
    )
    return response
