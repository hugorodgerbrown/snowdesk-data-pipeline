"""
apps/core/apps.py — AppConfig for the core application.

Holds shared abstractions used across other apps (notably ``BaseModel``).
Ships no concrete tables — registered as an installed app so Django
discovers it cleanly and so future shared queryset / manager utilities
have an obvious home. Its ``ready()`` hook registers the project-wide
system checks in ``core/checks.py`` and sets the admin's "View site"
link to ``SITE_BASE_URL`` (SNOW-1612).

Also defines ``BootstrapTolerantCSPTrackerConfig`` — a thin subclass of
the upstream ``csp.apps.CSPTrackerConfig`` that swallows database errors
during its eager ``reset()`` hook. ``django-csp-plus`` calls
``cache.delete("csp::rules")`` in its ``AppConfig.ready()`` on every
Django startup. When the ``DatabaseCache`` backend is configured
(production) but the ``django_cache`` table does not yet exist (first
``migrate`` against a fresh database), that delete raises
``ProgrammingError`` / ``OperationalError`` and aborts the migration
before the ``createcachetable`` data migration can run. The override
turns that one boot-time call into a logged no-op; subsequent boots
(after the cache table exists) run the upstream reset normally.

That delete is a query during app loading, which Django 6 warns about
("Accessing the database during app initialization is discouraged"). Every
scheduler child printed the warning to stderr, so it rode along on every
failed command's Sentry event. The query is the reset's whole job, so the
warning is silenced for that one call rather than the reset moved.
"""

import logging
import warnings

from csp.apps import CSPTrackerConfig
from django.apps import AppConfig
from django.db import DatabaseError

logger = logging.getLogger(__name__)


class CoreConfig(AppConfig):
    """Django application configuration for the core app.

    ``default = True`` is load-bearing, not decoration. Resolving the
    bare ``"core"`` entry in ``INSTALLED_APPS``, Django scans this module
    for ``AppConfig`` subclasses — and ``inspect.getmembers`` sees
    *imported* names too, so ``csp.apps.CSPTrackerConfig`` counts as a
    candidate alongside the two classes defined here. Faced with more
    than one and no default, Django silently falls back to a plain
    ``AppConfig``, and ``ready()`` below never runs. That was the state
    of things until SNOW-554, when the system check it registers turned
    out to be dead on arrival.
    """

    default = True
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.core"

    def ready(self) -> None:
        """Register system checks and point the admin's "View site" link.

        SNOW-1612: ``admin.site.site_url`` is ``SITE_BASE_URL``, not the
        stock "/", because on ``ADMIN_HOST`` "/" is the admin index itself.
        Set here, not in a URL conf, so it holds whichever URL conf a
        process happens to load first.
        """
        from django.conf import settings
        from django.contrib import admin

        from . import checks  # noqa: F401 — import side-effect: registers checks

        admin.site.site_url = settings.SITE_BASE_URL


class BootstrapTolerantCSPTrackerConfig(CSPTrackerConfig):
    """``csp.apps.CSPTrackerConfig`` that tolerates a missing cache table.

    Drop-in replacement for ``"csp"`` in ``INSTALLED_APPS``. The only
    behavioural change is in ``reset()``: any database error raised by
    the inner ``cache.delete()`` call is caught and logged at WARNING
    level instead of propagating. This unblocks the very first
    ``migrate`` against an empty database when the project uses the
    ``DatabaseCache`` backend.

    ``default = False`` keeps this class out of the candidate pool when
    Django resolves the bare ``"core"`` entry in ``INSTALLED_APPS`` — it
    configures ``csp``, not ``core``, and is only ever referenced by its
    explicit dotted path. See ``CoreConfig.default`` for why that
    resolution needs the help.
    """

    default = False

    def reset(self) -> None:
        """Clear the CSP cache, tolerating a missing ``django_cache`` table."""
        try:
            with warnings.catch_warnings():
                warnings.filterwarnings(
                    "ignore",
                    message="Accessing the database during app initialization",
                    category=RuntimeWarning,
                )
                super().reset()
        except DatabaseError as exc:
            logger.exception(
                "Skipping CSP cache reset on startup — cache backend errored "
                "(likely the django_cache table doesn't exist yet on a fresh "
                "deploy). The createcachetable migration will create it; "
                "subsequent boots will reset cleanly. Underlying error: %s",
                exc,
            )
