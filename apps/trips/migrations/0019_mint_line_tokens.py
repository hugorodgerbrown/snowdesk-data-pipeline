"""
apps/trips/migrations/0019_mint_line_tokens.py — carry live links onto lines (SNOW-1733).

Share line replaces Share track (``TrackShare``) and a route's Share
(``RouteShare``). So that a link already sent keeps working:

* every trip with a LIVE ``TrackShare`` gets its ``line_token``, which the
  old ``/t/<token>/`` link redirects to;
* every route with a live, non-example ``RouteShare`` gets its
  ``line_token``, so its owner sees "Stop sharing" for it, and that share
  loses its expiry (``expires_at`` nulled): the line link never expires.

Expired route shares stay dead, revoked track shares stay revoked, and the
example share is untouched. Tokens come from the one namespace trips and
routes share (``apps.trips.services.line_links``), checked against both
tables. The reverse does nothing: the tokens are harmless to keep, and an
expiry cannot be put back.
"""

import secrets

from django.db import migrations
from django.utils import timezone


def _mint(trip_model, route_model, taken: set[str]) -> str:
    """Return a token no trip or route holds yet.

    Args:
        trip_model: The historical Trip model.
        route_model: The historical Route model.
        taken: Tokens minted earlier in this run.

    Returns:
        A fresh ``secrets.token_urlsafe(16)``.

    """
    while True:
        token = secrets.token_urlsafe(16)
        if token in taken:
            continue
        if trip_model.objects.filter(line_token=token).exists():
            continue
        if route_model.objects.filter(line_token=token).exists():
            continue
        taken.add(token)
        return token


def forwards(apps, schema_editor) -> None:
    """Mint line tokens for lines with a live link, and null live expiries.

    Args:
        apps: The historical app registry.
        schema_editor: Unused.

    """
    trip_model = apps.get_model("trips", "Trip")
    route_model = apps.get_model("routes", "Route")
    track_share_model = apps.get_model("trips", "TrackShare")
    route_share_model = apps.get_model("routes", "RouteShare")
    taken: set[str] = set()

    trip_ids = set(
        track_share_model.objects.filter(revoked_at__isnull=True).values_list(
            "trip_id", flat=True
        )
    )
    for trip in trip_model.objects.filter(pk__in=trip_ids, line_token__isnull=True):
        trip.line_token = _mint(trip_model, route_model, taken)
        trip.save(update_fields=["line_token"])

    live = route_share_model.objects.filter(
        is_example=False,
        route__isnull=False,
        expires_at__gt=timezone.now(),
    )
    route_ids = set(live.values_list("route_id", flat=True))
    live.update(expires_at=None)
    for route in route_model.objects.filter(pk__in=route_ids, line_token__isnull=True):
        route.line_token = _mint(trip_model, route_model, taken)
        route.save(update_fields=["line_token"])


class Migration(migrations.Migration):
    """Mint line tokens for every line with a live link (SNOW-1733)."""

    dependencies = [
        ("trips", "0018_line_link"),
        ("routes", "0023_line_link"),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
