"""
apps/favourites/templatetags/device_saves_tags.py — a guest's saves (SNOW-1760).

``{% device_saves %}`` puts on the page what static/js/device_saves.js needs:
whether the reader saves on their device or in an account, the favourites
addresses it answers for the first, and where it posts the rows. On every page
of the site, because signing in can land on any of them and the first one moves
what is waiting.
"""

from __future__ import annotations

import uuid
from typing import Any

from django import template
from django.conf import settings
from django.template import Context
from django.urls import reverse

register = template.Library()

_ANY_UUID = uuid.UUID(int=0)


def _uuid_url(name: str) -> str:
    """Return a URL with ``__UUID__`` where the uuid goes."""
    return reverse(name, args=[_ANY_UUID]).replace(str(_ANY_UUID), "__UUID__")


@register.inclusion_tag("favourites/partials/_device_saves.html", takes_context=True)
def device_saves(context: Context) -> dict[str, Any]:
    """Render the addresses and words of a guest's saves.

    Args:
        context: The page's, read for the request's user.

    Returns:
        The partial's context; without ``urls`` when there is no request to
        say who is reading, so that nothing is saved or moved on a guess.

    """
    user = getattr(context.get("request"), "user", None)
    if user is None:
        return {}
    return {
        "on_device": not user.is_authenticated,
        "limit": settings.FAVOURITES_MAX_PER_USER,
        "urls": {
            "create": reverse("favourites:create"),
            "resort-create": reverse("favourites:resort_create"),
            "place-save": reverse("favourites:save_place"),
            "region-toggle": reverse("favourites:region_toggle", args=["XX-0000"]),
            "rename": _uuid_url("favourites:rename"),
            "remove": _uuid_url("favourites:delete"),
            "feed": reverse("favourites:geojson"),
            "places": reverse("favourites:places"),
            "region-list": reverse("favourites:region_list"),
            "weather-panel": reverse("public:weather_panel_partial"),
            "avalanche-panel": reverse("public:avalanche_panel_partial"),
            "pin-sheet": _uuid_url("public:favourite_sheet_partial"),
            "device-feed": reverse("favourites:device_feed"),
            "device-places": reverse("favourites:device_places"),
            "device-pin-sheet": reverse("public:device_pin_sheet_partial"),
            "import": reverse("favourites:device_import"),
        },
    }
