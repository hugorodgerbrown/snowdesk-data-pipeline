"""
apps/weather_site/apps.py — AppConfig for the staff storm page (SNOW-1655).

The app owns no models. It reads the storm grid's records and storm
candidates from ``apps.weather`` and region outlines from ``apps.regions``.
"""

from django.apps import AppConfig


class WeatherSiteConfig(AppConfig):
    """AppConfig for the staff storm page."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.weather_site"
    verbose_name = "Weather (staff storm page)"
