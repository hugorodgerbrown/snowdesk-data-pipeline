"""
apps/social/apps.py — AppConfig for the social application (SNOW-1631).

The social app owns ``SocialPost``, the day's post of the social briefing,
and the commands, API and staff page that move it from prepared to live. It
reads the briefing from ``apps.public.social_briefing`` and the bulletin day
from ``apps.bulletins``; nothing imports it back.
"""

from django.apps import AppConfig


class SocialConfig(AppConfig):
    """AppConfig for the social application."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.social"
    verbose_name = "Social"
