"""
apps/core/http.py — HTTP request utility helpers.

Shared low-level helpers for extracting information from Django HttpRequest
objects. Kept in ``core`` so any app can import without creating circular
dependencies.
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

from django.http import HttpRequest
from django.urls import Resolver404, resolve
from django.utils.http import url_has_allowed_host_and_scheme, urlencode


def client_ip(request: HttpRequest) -> str:
    """Return the best-guess client IP address from the request.

    Prefers the leftmost entry in the ``X-Forwarded-For`` header (the
    original client IP when behind Render's reverse proxy) and falls back
    to ``REMOTE_ADDR``. Returns an empty string when neither is present.

    Note: ``X-Forwarded-For`` can be spoofed by the client. Use only for
    analytics and rate-limiting; never for access control.

    Args:
        request: The current HTTP request.

    Returns:
        An IP address string, or ``""`` when no address can be determined.

    """
    forwarded_for: str = request.META.get("HTTP_X_FORWARDED_FOR", "") or ""
    if forwarded_for:
        return forwarded_for.split(",")[0].strip()
    return str(request.META.get("REMOTE_ADDR", "") or "")


# The pages whose own links would otherwise name themselves (SNOW-1587), each
# with the query parameter that carries the page the reader came from. The
# sign-in and feedback links on every page carry that page; on these pages
# they carry the origin these pages already hold instead, so a crawler that
# follows them reaches a fixed set of URLs rather than an ever longer chain
# (``/account/sign-in/?next=/feedback/?from=/account/sign-in/?next=…``).
# Matched by URL name, not by path, so a route change cannot quietly undo it.
_ORIGIN_PARAMS: dict[str, str] = {
    "accounts:sign_in": "next",
    "feedback:feedback": "from",
    "feedback:thanks": "from",
}

# How many nested sign-in or feedback URLs ``origin_path`` unwraps before it
# gives up and answers the home page. Three covers every chain a person can
# build by clicking; anything deeper is a crawler's.
_ORIGIN_MAX_DEPTH: int = 3


def _origin_param(path: str) -> str | None:
    """Return the origin parameter of the page at ``path``, if it has one.

    Args:
        path: A URL path, without its query string.

    Returns:
        ``"next"`` or ``"from"`` for a sign-in or feedback page, else None.

    """
    try:
        match = resolve(path)
    except Resolver404:
        return None
    return _ORIGIN_PARAMS.get(match.view_name)


def origin_path(request: HttpRequest) -> str:
    """Return the page a sign-in or feedback link should send the reader back to.

    On an ordinary page that is the page itself, ``get_full_path()``. On the
    sign-in page it is the page's own ``next``, and on the feedback pages
    their own ``from``; when that is itself a sign-in or feedback URL it is
    unwrapped again, up to ``_ORIGIN_MAX_DEPTH`` times. A value that is not a
    same-site relative path, or a chain deeper than the cap, answers ``/``.

    This only shapes the links a page hands out. The sign-in view's
    ``safe_next`` and the feedback view's ``safe_from_path`` remain the gates
    on what is honoured or stored.

    Args:
        request: The current HTTP request.

    Returns:
        A root-relative path with any query string, such as ``/map/?d=1``.

    """
    full = request.get_full_path()
    for _ in range(_ORIGIN_MAX_DEPTH + 1):
        parts = urlsplit(full)
        param = _origin_param(parts.path)
        if param is None:
            return full
        values = parse_qs(parts.query).get(param)
        candidate = values[0] if values else ""
        if (
            not candidate.startswith("/")
            or candidate.startswith("//")
            or not url_has_allowed_host_and_scheme(candidate, allowed_hosts=None)
        ):
            return "/"
        full = candidate
    return "/"


def nested_origin_url(request: HttpRequest) -> str | None:
    """Return the clean URL for a sign-in or feedback page reached by a chain.

    Since SNOW-1587 no page hands out a sign-in or feedback link whose
    ``next`` or ``from`` is itself a sign-in or feedback URL, but crawlers
    still replay the chains they collected before then
    (``/feedback/?from=/account/sign-in/?next=/feedback/?from=…``). Those
    pages answer a permanent redirect to this URL, the same page with the
    parameter unwrapped by ``origin_path``, so a crawler swaps the chain for
    one fixed URL and drops it. Every other query parameter is kept.

    Args:
        request: The current HTTP request.

    Returns:
        The page's path with its origin parameter unwrapped, such as
        ``/feedback/?from=%2Fmap%2F``, or None when the request is not a GET
        to a sign-in or feedback page whose parameter names one of them.

    """
    if request.method != "GET":
        return None
    param = _origin_param(request.path)
    if param is None:
        return None
    value = request.GET.get(param)
    if not value:
        return None
    try:
        value_path = urlsplit(value).path
    except ValueError:
        # A malformed value (``http://[``) is no chain; the page's own
        # validation drops it.
        return None
    if _origin_param(value_path) is None:
        return None
    query = request.GET.copy()
    query[param] = origin_path(request)
    return f"{request.path}?{urlencode(list(query.lists()), doseq=True)}"


# Sec-Purpose values that mark a request the browser made speculatively, on
# the user's behalf but without their intent. The header is structured
# ("prefetch;anonymous-client-ip"), so match on substring rather than
# equality.
_SPECULATIVE_PURPOSES: tuple[str, ...] = ("prefetch", "prerender")


def is_speculative(request: HttpRequest) -> bool:
    """Return True when the request is a prefetch, prerender, or HEAD.

    None of these represent a person choosing to visit: a browser, crawler,
    or link scanner made them ahead of (or instead of) a real navigation.
    Endpoints that record analytics on arrival use this to skip the write
    while still answering normally — counting a prefetch as a click inflates
    the metric and lets a scanner grow the table without bound.

    ``RequestLog.objects.capture()`` stores the raw ``Sec-Purpose`` header
    for the requests it does log; this reads the same header to decide
    whether to log at all.

    Args:
        request: The current HTTP request.

    Returns:
        True when the request should not be recorded as a real visit.

    """
    if (request.method or "").upper() == "HEAD":
        return True
    purpose = request.headers.get("Sec-Purpose", "").lower()
    return any(token in purpose for token in _SPECULATIVE_PURPOSES)


# The one ``Sec-Fetch-Dest`` value that means "the browser is about to put
# this in the address bar". Every other value — image, iframe, script,
# empty, style, … — is a subresource some other document asked for.
_TOP_LEVEL_DESTINATION = "document"


def is_top_level_navigation(request: HttpRequest) -> bool:
    """Return True when the request looks like a person following a link.

    Stricter than ``not is_speculative(request)``, and deliberately its own
    helper rather than a widening of that one: ``is_speculative`` answers
    "should this count as a visit" for analytics, where a passive
    subresource load is a harmless over-count. This answers "did a person
    choose to come here", which is the question an endpoint has to ask
    before it writes to the session on a bare GET.

    THE HOLE THIS CLOSES. ``Sec-Purpose`` marks a prefetch, but nothing
    marks an ``<img src="…">`` or ``<iframe src="…">`` pointed at the same
    URL — any page anywhere on the web can embed one and make every
    visitor's browser issue the GET with no interaction at all.
    ``Sec-Fetch-Dest`` is the header that tells the two apart: a browser
    sets it on every request it makes, and only a top-level navigation
    carries ``document``.

    ABSENT MEANS YES, and that is a deliberate trade-off. The header is
    forbidden to scripts, so it cannot be forged — but an older browser
    (or any client that sends no fetch metadata at all) omits it entirely,
    and treating that as a refusal would break the feature for those
    visitors rather than merely narrow it. Fetch metadata is a hardening
    signal, not an authentication one, so the fallback is permissive.

    Speculative requests are excluded too, so one call answers both
    questions for a caller that must not write on either.

    Args:
        request: The current HTTP request.

    Returns:
        True when the request may be treated as a deliberate navigation.

    """
    if is_speculative(request):
        return False
    destination = request.headers.get("Sec-Fetch-Dest", "").strip().lower()
    return destination in ("", _TOP_LEVEL_DESTINATION)
