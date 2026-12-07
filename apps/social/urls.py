"""
apps/social/urls.py — URL routes for the social app (SNOW-1631).

Mounted at the root by ``config/urls.py``, ahead of the ``api/`` include:

- ``/_social/`` — the staff page (``views.dashboard``);
- ``/partials/_social/<id>/<action>/`` — its htmx row actions;
- ``/api/social/briefing/…`` — the render job's token-guarded JSON
  endpoints (``api.py``).
"""

from django.urls import path

from apps.social import api, views

app_name = "social"

urlpatterns = [
    path("_social/", views.dashboard, name="dashboard"),
    path(
        "partials/_social/<int:pk>/<slug:action>/",
        views.post_action,
        name="post_action",
    ),
    path(
        "api/social/briefing/<int:pk>/ready/",
        api.briefing_ready,
        name="api_briefing_ready",
    ),
    path(
        "api/social/briefing/<int:pk>/failed/",
        api.briefing_failed,
        name="api_briefing_failed",
    ),
    path(
        "api/social/briefing/<str:day>/",
        api.briefing_day,
        name="api_briefing_day",
    ),
]
