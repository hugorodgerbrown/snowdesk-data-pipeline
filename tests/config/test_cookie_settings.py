"""
tests/config/test_cookie_settings.py — the session and CSRF cookies' domain and names (SNOW-1541).

Production shares both cookies with every host under snowdesk.info, read
from the environment, so a reader signed in on snowdesk.info is signed in
on gpx.snowdesk.info. Development keeps Django's host-only cookie. Staging
is host-only under its own names whatever its environment says, so
production's shared cookie is never read as a staging session.

The overlays are reloaded with ``importlib`` against an empty decouple
repository, as ``test_development_settings.py`` does, so a developer's own
``.env`` cannot mask what is under test.
"""

from __future__ import annotations

import importlib
from collections.abc import Iterator
from types import ModuleType

import decouple
import pytest
from decouple import Config, RepositoryEmpty

# Shape-valid stubs for the settings the deployed overlays read with no
# default.
STUB_ENV = {
    "SECRET_KEY": "test-only-not-a-real-key",
    "ALLOWED_HOSTS": "example.com",
    "DATABASE_URL": "postgresql://user:pw@db.example:5432/snowdesk",
    "CSRF_TRUSTED_ORIGINS": "https://example.com",
    "SITE_BASE_URL": "https://example.com",
}

COOKIE_ENV = (
    "SESSION_COOKIE_DOMAIN",
    "CSRF_COOKIE_DOMAIN",
    "SESSION_COOKIE_NAME",
    "CSRF_COOKIE_NAME",
)

PRODUCTION_ENV = {
    "SESSION_COOKIE_DOMAIN": ".snowdesk.info",
    "CSRF_COOKIE_DOMAIN": ".snowdesk.info",
}


@pytest.fixture
def env() -> Iterator[pytest.MonkeyPatch]:
    """Yield a monkeypatch for one import, then reload base.py as it was.

    ``_load`` reloads ``config.settings.base`` under the stub environment,
    and ``tests/config/test_mailers.py`` reads that module directly. Once
    the patches are undone, base.py is reloaded against the real
    environment, so no later test sees the stub values.

    Yields:
        The monkeypatch the test loads its overlays through.

    """
    with pytest.MonkeyPatch.context() as patch:
        yield patch
    importlib.reload(importlib.import_module("config.settings.base"))


def _load(module: str, monkeypatch: pytest.MonkeyPatch, **extra: str) -> ModuleType:
    """Import a settings overlay with only the stub environment visible.

    Args:
        module: Dotted path of the settings module to import.
        monkeypatch: Used to swap decouple's repository and set the env.
        **extra: Additional environment variables for this import.

    Returns:
        The freshly reloaded module.

    """
    monkeypatch.setattr(decouple.config, "config", Config(RepositoryEmpty()))
    for key in COOKIE_ENV:
        monkeypatch.delenv(key, raising=False)
    for key, value in {**STUB_ENV, **extra}.items():
        monkeypatch.setenv(key, value)
    importlib.reload(importlib.import_module("config.settings.base"))
    if module == "config.settings.staging":
        importlib.reload(importlib.import_module("config.settings.production"))
    return importlib.reload(importlib.import_module(module))


def test_production_reads_the_domains_from_the_environment(
    env: pytest.MonkeyPatch,
) -> None:
    """Render's ``.snowdesk.info`` reaches both cookies."""
    module = _load("config.settings.production", env, **PRODUCTION_ENV)

    assert module.SESSION_COOKIE_DOMAIN == ".snowdesk.info"
    assert module.CSRF_COOKIE_DOMAIN == ".snowdesk.info"


def test_production_names_its_cookies_snowdesk(
    env: pytest.MonkeyPatch,
) -> None:
    """With no env value the names are Snowdesk's, not Django's defaults."""
    module = _load("config.settings.production", env, **PRODUCTION_ENV)

    assert module.SESSION_COOKIE_NAME == "snowdesk_sessionid"
    assert module.CSRF_COOKIE_NAME == "snowdesk_csrftoken"


def test_production_reads_the_names_from_the_environment(
    env: pytest.MonkeyPatch,
) -> None:
    """An env value names either cookie."""
    module = _load(
        "config.settings.production",
        env,
        SESSION_COOKIE_NAME="other_session",
        CSRF_COOKIE_NAME="other_csrf",
    )

    assert module.SESSION_COOKIE_NAME == "other_session"
    assert module.CSRF_COOKIE_NAME == "other_csrf"


def test_an_empty_domain_is_host_only(env: pytest.MonkeyPatch) -> None:
    """An explicit empty value is None, Django's host-only cookie, not ''."""
    module = _load(
        "config.settings.production",
        env,
        SESSION_COOKIE_DOMAIN="",
        CSRF_COOKIE_DOMAIN="",
    )

    assert module.SESSION_COOKIE_DOMAIN is None
    assert module.CSRF_COOKIE_DOMAIN is None


def test_development_has_no_cookie_domain(env: pytest.MonkeyPatch) -> None:
    """Development keeps host-only cookies under Snowdesk's names."""
    module = _load("config.settings.development", env)

    assert module.SESSION_COOKIE_DOMAIN is None
    assert module.CSRF_COOKIE_DOMAIN is None
    assert module.SESSION_COOKIE_NAME == "snowdesk_sessionid"
    assert module.CSRF_COOKIE_NAME == "snowdesk_csrftoken"


def test_staging_names_differ_from_production(
    env: pytest.MonkeyPatch,
) -> None:
    """Production's shared cookie is never read as a staging session."""
    production = _load("config.settings.production", env, **PRODUCTION_ENV)
    production_names = (production.SESSION_COOKIE_NAME, production.CSRF_COOKIE_NAME)

    staging = _load("config.settings.staging", env, **PRODUCTION_ENV)

    assert staging.SESSION_COOKIE_NAME == "staging_snowdesk_sessionid"
    assert staging.CSRF_COOKIE_NAME == "staging_snowdesk_csrftoken"
    assert staging.SESSION_COOKIE_NAME not in production_names
    assert staging.CSRF_COOKIE_NAME not in production_names


def test_staging_stays_host_only_whatever_its_environment(
    env: pytest.MonkeyPatch,
) -> None:
    """A domain copied into staging's env group changes nothing."""
    module = _load(
        "config.settings.staging",
        env,
        SESSION_COOKIE_DOMAIN=".snowdesk.info",
        CSRF_COOKIE_DOMAIN=".snowdesk.info",
        SESSION_COOKIE_NAME="snowdesk_sessionid",
        CSRF_COOKIE_NAME="snowdesk_csrftoken",
    )

    assert module.SESSION_COOKIE_DOMAIN is None
    assert module.CSRF_COOKIE_DOMAIN is None
    assert module.SESSION_COOKIE_NAME == "staging_snowdesk_sessionid"
