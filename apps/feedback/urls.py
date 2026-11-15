"""
apps/feedback/urls.py — URL routes for the feedback app (SNOW-1503).

Mounted at ``/feedback/`` by ``config/urls.py``.
"""

from django.urls import path

from apps.feedback import views

app_name = "feedback"

urlpatterns = [
    path("", views.feedback, name="feedback"),
    path("thanks/", views.thanks, name="thanks"),
]
