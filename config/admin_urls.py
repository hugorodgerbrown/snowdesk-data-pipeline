"""
config/admin_urls.py — the admin host's whole URL conf (SNOW-1612).

Not included from ``config/urls.py``: it is the ROOT URL conf of a request to
``ADMIN_HOST``, swapped in by ``apps.core.admin_host.AdminHostMiddleware``.
The Django admin is mounted at the root, so admin.snowdesk.info/ is the
admin index.

Two other routes live here:

* ``csp/`` — django-csp-plus reverses ``csp:report_uri`` on every response,
  so its report endpoint has to exist under this URL conf too, at the path
  it has on the main site (the explorer's URL conf does the same).
* ``robots.txt`` — ``Disallow: /``: nothing on this host is for a crawler.

The error handlers are the main site's (``apps.public.errors``), as in the
explorer's URL conf.
"""

from __future__ import annotations

import logging

from django.contrib import admin
from django.http import HttpRequest, HttpResponse
from django.urls import URLPattern, URLResolver, include, path

logger = logging.getLogger(__name__)


def robots(request: HttpRequest) -> HttpResponse:
    """Serve the admin host's ``/robots.txt``: every path is disallowed.

    Args:
        request: The incoming request (unused).

    Returns:
        The ``text/plain`` robots body.

    """
    body = "User-agent: *\nDisallow: /\n"
    response = HttpResponse(body, content_type="text/plain; charset=utf-8")
    response["Cache-Control"] = "public, max-age=300"
    return response


urlpatterns: list[URLPattern | URLResolver] = [
    path("robots.txt", robots, name="robots"),
    path("csp/", include("csp.urls")),
    path("", admin.site.urls),
]

handler400 = "apps.public.errors.bad_request"
handler403 = "apps.public.errors.permission_denied"
handler404 = "apps.public.errors.page_not_found"
handler500 = "apps.public.errors.server_error"
