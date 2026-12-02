"""
apps/map/place_suggest.py — a reader's suggestion for a listed place (SNOW-1610).

The place sheet (``place_sheet.place_sheet_partial``) offers an **Add** on
each fact with no checked value, and "Not a ski village?". Its inline form
posts here, and ``map_place_sheet.js`` re-reads the sheet on success, so the
suggestion shows at once — tagged unchecked, "You · unchecked" for its
sender. The rules are ``apps.locations.services.place_suggestions.suggest``'s;
this view only maps them to answers:

* 400 — not an HTMX request (``require_htmx``), or a value or source that
  does not pass;
* 403 — signed out (the sheet shows a signed-out reader the sign-in link);
* 404 — no listed place has the short id, or it is now a resort;
* 409 — the fact is checked, or the reader already sent this one;
* 429 — more than ten a minute (``django-ratelimit``), or ten in 24 hours.

Every refusal is JSON, ``{"error": <code>, "message": <translated>}``, so
the sheet can toast the message. The mutation queue is not used: the reader
needs the answer at once.
"""

from __future__ import annotations

import logging

from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST
from django_ratelimit.decorators import ratelimit

from apps.core.decorators import require_htmx
from apps.locations.models import Location
from apps.locations.services.place_suggestions import SuggestionRefused, suggest

logger = logging.getLogger(__name__)


def _refusal(code: str, message: str, status: int) -> JsonResponse:
    """Return a refusal the sheet can toast."""
    return JsonResponse({"error": code, "message": message}, status=status)


@require_htmx
@require_POST
@ratelimit(key="user", rate="10/m", block=False)
def place_suggest_partial(request: HttpRequest, short_id: str) -> HttpResponse:
    """Save a signed-in reader's suggestion for one listed place.

    Args:
        request: The HTMX POST, with ``field``, ``value`` and ``source``.
        short_id: The place's ``Location.short_id``.

    Returns:
        201 with ``{"ok": true}`` once saved; otherwise a JSON refusal (see
        the module docstring).

    """
    if not request.user.is_authenticated:
        return _refusal("sign_in", _("Sign in to suggest a fact."), 403)
    location = get_object_or_404(
        Location.objects.filter(listed=True), short_id=short_id
    )
    if getattr(request, "limited", False):
        return _refusal(
            "limit", _("That is a lot at once. Wait a minute, then try again."), 429
        )
    try:
        suggest(
            location,
            request.user,
            request.POST.get("field", ""),
            request.POST.get("value", ""),
            request.POST.get("source", ""),
        )
    except SuggestionRefused as refused:
        return _refusal(refused.code, refused.message, refused.status)
    return JsonResponse({"ok": True}, status=201)
