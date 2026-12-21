"""
tests/core/test_warm_up.py — Tests for apps.core.warm_up and its call in config/wsgi.py.

Covers: warm_up() loads every URL conf and compiles every project template
(none fails today), skips third-party template dirs, logs and counts a
template that does not compile without raising, and config/wsgi.py runs it
once the application exists.
"""

from __future__ import annotations

import importlib
import logging
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from django.template import engines
from django.template.backends.django import DjangoTemplates
from django.urls import get_resolver

from apps.core import warm_up as module
from apps.core.warm_up import URLCONFS, warm_up


def _engine() -> DjangoTemplates:
    """Return the project's Django template engine."""
    engine = engines["django"]
    assert isinstance(engine, DjangoTemplates)
    return engine


def test_loads_every_urlconf_and_compiles_every_template() -> None:
    """Every URL conf is loaded; every project template compiles."""
    done = warm_up()
    assert done.urlconfs == 1 + len(URLCONFS)
    assert done.failed == 0
    assert done.templates == len(module._project_template_names(_engine()))
    assert done.templates > 400
    for urlconf in (None, *URLCONFS):
        assert "url_patterns" in get_resolver(urlconf).__dict__


def test_project_template_names_leave_out_third_party_dirs() -> None:
    """Only the repository's own template dirs are walked."""
    names = module._project_template_names(_engine())
    assert "weather_site/weather_page.html" in names
    assert "public/base.html" in names
    assert "admin/index.html" not in names


def test_a_template_that_does_not_compile_is_logged_and_skipped(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A bad template is counted and logged; warm-up carries on."""
    (tmp_path / "broken.html").write_text("{% if %}")
    (tmp_path / "fine.html").write_text("<p>{{ x }}</p>")
    engine = DjangoTemplates(
        {
            "NAME": "warm-up-test",
            "DIRS": [str(tmp_path)],
            "APP_DIRS": False,
            "OPTIONS": {},
        }
    )
    with (
        patch.object(module.engines, "all", return_value=[engine]),
        patch.object(
            module, "_project_template_names", return_value=["broken.html", "fine.html"]
        ),
        caplog.at_level(logging.WARNING, logger="apps.core.warm_up"),
    ):
        done = warm_up()
    assert (done.templates, done.failed) == (1, 1)
    assert "broken.html did not compile" in caplog.text


def test_wsgi_warms_the_process_once_the_application_exists() -> None:
    """config/wsgi.py calls warm_up() after building the application."""
    sys.modules.pop("config.wsgi", None)
    with patch("apps.core.warm_up.warm_up") as called:
        wsgi = importlib.import_module("config.wsgi")
    called.assert_called_once_with()
    assert callable(wsgi.application)
