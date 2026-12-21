"""
apps/core/warm_up.py — a web process's one-time set-up, done before it serves.

A new process loads every URL conf (and so every view module and what they
import) on its first request, and compiles each template the first time a
page renders it. On Render's starter web service that first request took
about 3 s (staging request logs, 20 Dec 2026: the first /weather/ load after
each deploy 2.9–3.2 s, the next 0.25 s), and the visitor waited for it.

``warm_up()`` does that work at start-up instead. ``config/wsgi.py`` calls it
once the WSGI application exists, so each gunicorn worker does it as it
boots, before it takes a request. It touches no database: it imports URL
confs and compiles the project's own templates, nothing more. A template
that fails to compile is logged and skipped, so a bad file can never stop a
worker from starting; the page that uses it fails as it would have anyway.

Profile (local, a new process with a warm shared cache): first request
1.6 s, of which about 1.3 s was URL conf import and 0.15 s template
compiles; the second request 0.03 s.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.template import TemplateSyntaxError, engines
from django.template.backends.django import DjangoTemplates
from django.urls import get_resolver

logger = logging.getLogger(__name__)

# Every URL conf a request can be routed to: the main site's, and those the
# host-routing middleware swaps in (admin, GPX Explorer, weather page).
URLCONFS: tuple[str, ...] = (
    "config.admin_urls",
    "apps.explorer.urls",
    "apps.explorer.prefixed_urls",
    "apps.weather_site.urls",
    "apps.weather_site.prefixed_urls",
)


@dataclass(frozen=True)
class WarmUp:
    """What ``warm_up()`` did.

    Attributes:
        urlconfs: How many URL confs were loaded.
        templates: How many templates were compiled.
        failed: How many templates failed to compile (each one logged).
        seconds: How long it took.

    """

    urlconfs: int
    templates: int
    failed: int
    seconds: float


def _project_template_names(engine: DjangoTemplates) -> list[str]:
    """Return every ``.html`` template name under the project's own template dirs.

    Third-party packages' templates (Django admin and the like) are left out:
    the site's pages are what visitors wait for.
    """
    base = Path(settings.BASE_DIR).resolve()
    names: list[str] = []
    for directory in engine.template_dirs:
        root = Path(directory).resolve()
        if not root.is_relative_to(base) or "site-packages" in root.parts:
            continue
        names.extend(
            path.relative_to(root).as_posix() for path in sorted(root.rglob("*.html"))
        )
    return names


def warm_up() -> WarmUp:
    """Load every URL conf and compile the project's templates.

    Returns:
        What was done, for the log line and the tests.

    """
    started = time.perf_counter()
    get_resolver().url_patterns  # noqa: B018 -- the property import is the work
    for urlconf in URLCONFS:
        get_resolver(urlconf).url_patterns  # noqa: B018 -- as above
    compiled = 0
    failed = 0
    for engine in engines.all():
        if not isinstance(engine, DjangoTemplates):
            continue
        for name in _project_template_names(engine):
            try:
                engine.get_template(name)
            except TemplateSyntaxError:
                failed += 1
                logger.warning(
                    "Warm-up: template %s did not compile", name, exc_info=True
                )
            else:
                compiled += 1
    done = WarmUp(
        urlconfs=1 + len(URLCONFS),
        templates=compiled,
        failed=failed,
        seconds=time.perf_counter() - started,
    )
    logger.info(
        "Warm-up: %d URL confs, %d templates (%d failed) in %.2f s",
        done.urlconfs,
        done.templates,
        done.failed,
        done.seconds,
    )
    return done
