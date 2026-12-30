"""
apps/public/templatetags/app_tabbar.py — which tab the phone app's bar lights.

SNOW-1476. ``{% app_tabbar_state as tabbar %}`` answers, for the request
being rendered, the two facts ``includes/_app_tabbar.html`` needs:

- ``active`` — the tab lit on page load. "today" on the Today page
  (``/today/`` and ``/today/<date>/``), "help" on the pages the Help
  panel links to (Help and the three legal pages), "" (none) on an account
  page, which the header's avatar menu leads to, and "map" everywhere
  else, the map and the bulletin, weather, resort and trip pages included.
  On the map the bar's script then follows whichever tab panel is open.
- ``on_map`` — whether this is the map page. There the tabs are buttons
  that open panels in place (the Today card, Saved, Help); elsewhere they
  are links to ``/map/?panel=…``.

The bar has four tabs (Map, Today, Saved, Help). Saved is never lit on
load: it is a panel on the map, not a page. Today left the bar in
SNOW-1479 and came back as a link to the Today page (Hugo, 15 Nov 2026);
since SNOW-1507 it opens the Today card over the map
(``/map/?panel=today`` off the map), and is lit on load on the Today page,
which it still is.

``{% phone_tabs_on as phone_tabs %}`` says which bar the page carries:
this one, or the five subject tabs of ``includes/_phone_tabbar.html``
behind the ``phone_tabs`` flag (SNOW-1754), which light nothing on load.
``{% phone_tabs_browser_on %}`` says whether a phone browser draws it too
(SNOW-1768).

``{% desktop_tabs_on %}`` says whether this page has the sidebar (SNOW-1774):
the map, behind the ``desktop_tabs`` flag.

``{% panels_on as panel_screens %}`` says on which screens this reader has the five
panels, for Help's directions (SNOW-1775).

A tag and not a context processor, because the bar is the only reader and
a processor would run for every template render, emails included.
"""

from __future__ import annotations

import logging
from typing import Any

from django import template

from apps.public.map_shared import (
    desktop_tabs_enabled,
    phone_tabs_enabled,
    phone_tabs_in_browser,
    subject_panels_on,
)

logger = logging.getLogger(__name__)

register = template.Library()

# The public URL names whose pages the Help tab's "?" menu links to.
HELP_URL_NAMES: frozenset[str] = frozenset(
    {"help", "privacy", "terms_of_service", "colophon"}
)

# The public URL names of the Today page (SNOW-1497).
TODAY_URL_NAMES: frozenset[str] = frozenset({"today", "today_as_of"})

# The path prefix of every account page (config/urls.py mounts
# apps.accounts.urls there).
ACCOUNT_PATH_PREFIX = "/account/"


@register.simple_tag(takes_context=True)
def app_tabbar_state(context: Any) -> dict[str, Any]:
    """Say which tab is lit and whether the page is the map.

    Args:
        context: The template context; its ``request`` is read.

    Returns:
        A dict with ``active`` ("map", "today", "help" or "") and ``on_map`` (bool).
        Without a request (a bare ``render_to_string``, the component
        library's fixtures) the answer is Map, off the map.

    """
    request = context.get("request")
    if request is None:
        return {"active": "map", "on_map": False}
    match = getattr(request, "resolver_match", None)
    namespace = getattr(match, "namespace", "") or ""
    url_name = getattr(match, "url_name", "") or ""
    on_map = namespace == "public" and url_name == "map"
    path = getattr(request, "path", "") or ""
    if namespace == "public" and url_name in TODAY_URL_NAMES:
        active = "today"
    elif namespace == "public" and url_name in HELP_URL_NAMES:
        active = "help"
    elif path.startswith(ACCOUNT_PATH_PREFIX):
        active = ""
    else:
        active = "map"
    return {"active": active, "on_map": on_map}


@register.simple_tag(takes_context=True)
def phone_tabs_on(context: Any) -> bool:
    """Say whether the page carries the phone's bar by subject (SNOW-1754).

    Args:
        context: The template context; its ``request`` is read.

    Returns:
        ``phone_tabs_enabled``'s answer, and False without a request.

    """
    request = context.get("request")
    return request is not None and phone_tabs_enabled(request)


@register.simple_tag(takes_context=True)
def phone_tabs_browser_on(context: Any) -> bool:
    """Say whether a phone browser draws the bar by subject too (SNOW-1768).

    Args:
        context: The template context; its ``request`` is read.

    Returns:
        ``phone_tabs_in_browser``'s answer, and False without a request.

    """
    request = context.get("request")
    return request is not None and phone_tabs_in_browser(request)


@register.simple_tag(takes_context=True)
def desktop_tabs_on(context: Any) -> bool:
    """Say whether this page has the sidebar on a wide screen (SNOW-1774).

    Only the map has one; every other page keeps its header.

    Args:
        context: The template context; its ``request`` is read.

    Returns:
        ``desktop_tabs_enabled``'s answer on the map, and False elsewhere.

    """
    request = context.get("request")
    return (
        request is not None
        and app_tabbar_state(context)["on_map"]
        and desktop_tabs_enabled(request)
    )


@register.simple_tag(takes_context=True)
def panels_on(context: Any) -> str:
    """Say on which screens this reader has the five panels (SNOW-1775).

    Args:
        context: The template context; its ``request`` is read.

    Returns:
        ``subject_panels_on``'s answer, and ``""`` without a request.

    """
    request = context.get("request")
    return "" if request is None else subject_panels_on(request)
