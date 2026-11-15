"""
apps/feedback/apps.py — AppConfig for the feedback application.

The feedback app owns ``FeedbackMessage``: one message a reader sent from
the feedback page, signed in or not. It imports nothing from the other
apps except ``apps.public`` (the release label and form styling), which
every page-owning app already does.
"""

from django.apps import AppConfig


class FeedbackConfig(AppConfig):
    """AppConfig for the feedback application."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.feedback"
    verbose_name = "Feedback"
