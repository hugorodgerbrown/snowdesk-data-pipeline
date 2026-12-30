"""
apps/public/templatetags/app_tabbar.py — whether the page is the map.

``{% map_page as on_map %}`` says whether the request being rendered is
``/map/``. Two things turn on it (SNOW-1754, SNOW-1774): the tabs of
``includes/_phone_tabbar.html`` are buttons there and links to
``/map/?tab=…`` elsewhere, and from 640px the map alone has the sidebar.

A tag and not a context processor, because base.html and the bar are the only
readers and a processor would run for every template render, emails included.
"""

from __future__ import annotations

import logging
from typing import Any

from django import template

logger = logging.getLogger(__name__)

register = template.Library()


@register.simple_tag(takes_context=True)
def map_page(context: Any) -> bool:
    """Say whether the page being rendered is the map.

    Args:
        context: The template context; its ``request`` is read.

    Returns:
        True on ``/map/``. False elsewhere, and without a resolved request (a
        bare ``render_to_string``, the component library's fixtures).

    """
    match = getattr(context.get("request"), "resolver_match", None)
    return (
        getattr(match, "namespace", "") == "public"
        and getattr(match, "url_name", "") == "map"
    )
