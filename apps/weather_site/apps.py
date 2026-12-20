"""
apps/weather_site/apps.py — AppConfig for the weather page (SNOW-1655).

The app owns no models. It reads the storm grid's records and storm
candidates from ``apps.weather`` and region outlines from ``apps.regions``.
``ready()`` declares the weather map's Layers defaults as tunables
(``apps/weather_site/tunables.py``, SNOW-1713).
"""

from django.apps import AppConfig


class WeatherSiteConfig(AppConfig):
    """AppConfig for the weather page."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.weather_site"
    verbose_name = "Weather (staff page)"

    def ready(self) -> None:
        """Declare the weather map's tunables on the admin's Defaults page."""
        from apps.weather_site import tunables  # noqa: F401 -- imported to register its declarations
