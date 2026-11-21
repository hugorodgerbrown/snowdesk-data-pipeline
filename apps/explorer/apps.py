"""
apps/explorer/apps.py — AppConfig for the GPX Explorer (SNOW-1540).

The explorer owns no models. It reads ``apps.routes`` for the GPX parser
and the terrain walk, and ``apps.regions`` for the supported area.
"""

from django.apps import AppConfig


class ExplorerConfig(AppConfig):
    """AppConfig for the GPX Explorer application."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.explorer"
    verbose_name = "GPX Explorer"
