"""
apps/feedback/templatetags/feedback_tags.py — The link to the feedback page.

``{% feedback_url as url %}`` gives ``/feedback/?from=<this page>``, so every
entry point (the footer, the map's Help menu, the account menu, /help/)
sends the reader to the form with the page they were on, without each
template rebuilding the query string (SNOW-1503).
"""

import logging
from typing import Any

from django import template
from django.urls import reverse
from django.utils.http import urlencode

logger = logging.getLogger(__name__)

register = template.Library()


@register.simple_tag(takes_context=True)
def feedback_url(context: dict[str, Any]) -> str:
    """Return the feedback page's URL, carrying the current page as ``from``.

    Args:
        context: The template context; its ``request`` names the page.

    Returns:
        ``/feedback/?from=%2Fmap%2F``, or ``/feedback/`` with no real
        request.

    """
    base = reverse("feedback:feedback")
    # The component library renders the nav against a stand-in request
    # with no get_full_path; it gets the bare page, as an email does.
    get_full_path = getattr(context.get("request"), "get_full_path", None)
    if get_full_path is None:
        return base
    return f"{base}?{urlencode({'from': get_full_path()})}"
