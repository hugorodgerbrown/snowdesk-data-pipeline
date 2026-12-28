"""
apps/routes/templatetags/device_routes_tags.py — a guest's routes (SNOW-1761).

``{% device_routes %}`` puts on the page what static/js/device_routes.js needs:
whether the reader keeps routes on their device or in an account, the addresses
a rename and a delete are answered for, where the server describes a route, and
where a sign-in moves them. On every page of the site, as ``{% device_saves %}``
is and for its reason: signing in can land on any of them.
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


@register.inclusion_tag("routes/partials/_device_routes.html", takes_context=True)
def device_routes(context: Context) -> dict[str, Any]:
    """Render the addresses and words of a guest's routes.

    Args:
        context: The page's, read for the request's user.

    Returns:
        The partial's context; without ``urls`` when there is no request to
        say who is reading, so that nothing is kept or moved on a guess.

    """
    user = getattr(context.get("request"), "user", None)
    if user is None:
        return {}
    return {
        "on_device": not user.is_authenticated,
        "limit": settings.ROUTES_MAX_PER_USER,
        "urls": {
            "rename": _uuid_url("routes:rename"),
            "remove": _uuid_url("routes:delete"),
            "preview": reverse("routes:draw_preview"),
            "tour": _uuid_url("routes:ski_tour_feature"),
            "tour_terrain": _uuid_url("routes:ski_tour_terrain"),
            "file": reverse("routes:device_file"),
            "import": reverse("routes:device_import"),
        },
    }
