"""
apps/suunto/urls.py — URL routing for the suunto application (SNOW-1535).

Mounted at ``/suunto/`` from ``config/urls.py`` (namespace ``suunto``),
before ``apps.public.urls`` so its generic catch-all does not swallow the
prefix.

URL structure:
  suunto/connect/                     GET  — off to Suunto's consent page
  suunto/callback/                    GET  — back from it; stores the tokens
  suunto/partials/disconnect/         POST — HTMX: disconnect, answer the row
  suunto/partials/routes/<uuid>/send/ POST — HTMX: send a route, answer a toast

The callback's absolute URL is the redirect URI registered with Suunto's
partner programme, so moving it is a change on their side too.
"""

from django.urls import path

from . import views

app_name = "suunto"

urlpatterns = [
    path("connect/", views.suunto_connect, name="connect"),
    path("callback/", views.suunto_callback, name="callback"),
    path("partials/disconnect/", views.suunto_disconnect, name="disconnect"),
    path("partials/routes/<uuid:uuid>/send/", views.suunto_send, name="send"),
]
