"""
tests/conftest.py — shared pytest fixtures.

The ``_pin_telemetry`` autouse fixture (SNOW-548) pins the telemetry
master switch to its shipped default for every test regardless of how the
process was launched: a developer with ``PWA_TELEMETRY_ENABLED=False`` in
``.env`` was previously watching 28 analytics tests fail locally that pass
in CI. (Until SNOW-1182 it also pinned PostHog's key empty; the
``_no_live_fivebar`` fixture and the Sentry re-init in ``pytest_configure``
now cover the hosts a test run could reach.)

The ``_no_live_terrain_origin`` autouse fixture (SNOW-910) is its sibling
for the other host a test run can reach on its own: since terrain sampling
is enqueued from ``create_route`` and the test task backend runs inline,
an ordinary upload test would otherwise walk the real tile origin.

Email tests no longer need a sync-force fixture — the test settings module
inherits ``ImmediateBackend`` from ``development.py``, which runs tasks inline
and populates ``mail.outbox`` synchronously.

The ``_no_live_lift_tiles`` autouse fixture (SNOW-994) does the same for
the vector tiles a lift ride's kind is read from.

The ``_fresh_latest_run`` autouse fixture (SNOW-1431) drops the map's
cached ``latest_run`` before each test, so a test that writes ratings never
reads the track a previous test cached.

``pytest_configure`` swaps the production password hasher for MD5 for the
duration of the run. ``PBKDF2PasswordHasher`` runs 1,500,000 iterations by
design — 0.11s per hash on CI hardware — and every factory that builds a
``User`` pays it (``UserFactory`` sets ``factory.django.Password``), as does
every ``check_password`` assertion. Across the suite that was the single
largest cost in test *setup*. The swap is confined to the test process; it
changes no stored hash and no application code, and the hashing *contract*
stays covered because ``check_password`` still round-trips against whatever
hasher is configured. Tests asserting on a specific algorithm must set
``PASSWORD_HASHERS`` themselves via the ``settings`` fixture.

``pytest_configure`` also prepares a ``--testmon`` run (SNOW-1221): it
refuses to start unless ``COVERAGE_CORE=ctrace`` (see
``_require_ctrace_under_testmon``), and it lets testmon read the
extensionless ``bin/`` scripts that ``tests/bin/`` imports (see
``_let_testmon_read_extensionless_scripts``).
"""

from __future__ import annotations

import importlib
import os
from collections.abc import Iterator
from pathlib import PurePosixPath
from typing import Any, SupportsIndex

import pytest
import sentry_sdk
from django.test import override_settings
from django.urls import clear_url_caches
from pytest_django.fixtures import Settings

from tests.seeding import LIVE_HOST_STUBS
from track.terrain_grid import clear_grid_cache

# Test-only password hashing. MD5 is unusable for storing a real credential;
# it is used here because the suite never stores one — every password in the
# test process is a literal written a few lines above the assertion that
# reads it back. See the module docstring for why this is worth doing.
_FAST_PASSWORD_HASHER = "django.contrib.auth.hashers.MD5PasswordHasher"


class _PythonFilename(str):
    """A path whose extension reads as ``py`` — see the function below."""

    __slots__ = ()

    def rsplit(self, sep: str | None = None, maxsplit: SupportsIndex = -1) -> list[str]:
        """Answer testmon's ``rsplit(".", 1)`` as if the file ended ``.py``."""
        if sep == "." and int(maxsplit) == 1:
            return [str(self), "py"]
        return str(self).rsplit(sep, maxsplit)


def _let_testmon_read_extensionless_scripts() -> None:
    """
    Stop pytest-testmon 2.2 crashing on an extensionless Python file.

    ``tests/bin/`` imports scripts such as ``bin/migrations-lint`` and
    ``bin/select-tests`` by path, so coverage records lines in files with no
    extension. testmon's ``SourceTree.get_file`` derives the language from
    ``filename.rsplit(".", 1)[1]`` and raises ``IndexError`` on such a file,
    which ends the whole ``--testmon`` run with INTERNALERROR (exit 3). The
    files are Python, so the shim hands testmon a filename that answers
    that one call with ``py``; every other use of the name is unchanged.

    A no-op when testmon is not installed. Remove it once testmon handles
    extensionless files itself.
    """
    try:
        from testmon.testmon_core import SourceTree
    except ImportError:
        return
    original = SourceTree.get_file
    if getattr(original, "snowdesk_shim", False):
        return

    def get_file(self: Any, filename: str) -> Any:
        """Read an extensionless file as Python; defer to testmon otherwise."""
        if "." not in PurePosixPath(filename).name:
            filename = _PythonFilename(filename)
        return original(self, filename)

    get_file.snowdesk_shim = True  # type: ignore[attr-defined]
    SourceTree.get_file = get_file


TESTMON_OPTIONS = ("testmon", "testmon_noselect", "testmon_forceselect")


def _require_ctrace_under_testmon(config: pytest.Config) -> None:
    """
    Refuse a ``--testmon`` run on coverage's default core.

    On Python 3.12+ coverage measures with ``sys.monitoring``, which stops
    reporting a line once it has fired. testmon switches coverage context
    per test, so every test after the first to run a line is recorded as
    not depending on it. Measured here: a change to ``upsert_weather``
    selected 3 of the tests that call it on the default core and all 39 on
    ``ctrace``. A map built that way silently skips tests, so it is an
    error rather than a warning. CI and tox set ``COVERAGE_CORE=ctrace``.
    """
    if not any(config.getoption(name, default=False) for name in TESTMON_OPTIONS):
        return
    if os.environ.get("COVERAGE_CORE") != "ctrace":
        raise pytest.UsageError(
            "pytest-testmon needs COVERAGE_CORE=ctrace on this Python: the "
            "default sys.monitoring core records each line for one test only, "
            "so the selection would miss tests (SNOW-1221)."
        )


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Make ``--dist=loadgroup`` keep each ``xdist_group`` on one worker.

    pytest-xdist 3.8 marks a grouped test by writing ``name@group`` to
    ``item._nodeid``, but pytest 9.2 reads the node id from ``item._id``, so
    the mark was lost and every group was dealt across workers like any
    other test. Each worker then built the group's class- or module-scoped
    seed for itself: the golden week loaded twice, at 15 s a time. This
    copies xdist's id across, after its own hook has run, until a release
    of xdist writes it where pytest reads it.

    Args:
        items: The collected tests, in run order.

    """
    from _pytest.nodeid import coerce_node_id  # noqa: PLC0415 -- private, and only needed here

    for item in items:
        grouped = item.__dict__.get("_nodeid")
        if isinstance(grouped, str) and grouped != item.nodeid:
            item._id = coerce_node_id(grouped)


def pytest_configure(config: pytest.Config) -> None:
    """Install the cheap password hasher before any fixture builds a user.

    Set here rather than in an autouse fixture so that it also covers
    session- and class-scoped fixtures, which build their users outside
    any individual test's ``settings`` override.
    """
    from django.conf import settings as django_settings

    django_settings.PASSWORD_HASHERS = [_FAST_PASSWORD_HASHER]
    _require_ctrace_under_testmon(config)
    _let_testmon_read_extensionless_scripts()

    # SNOW-1181: settings initialise Sentry when SENTRY_DSN is set, and a
    # bare ``pytest`` run picks that up from a developer's ``.env``.
    # Re-initialising with an explicit empty DSN (``None`` would fall back
    # to the environment variable) leaves a client that sends nothing.
    # ``tox.ini`` also blanks SENTRY_DSN for the test env. With no
    # integrations either: SDK 3 runs them without a DSN, and its Django
    # integration would set each signed-in test request's user on the
    # thread's scope, where a later test's event picks it up.
    sentry_sdk.init(
        dsn="", default_integrations=False, auto_enabling_integrations=False
    )


@pytest.fixture(autouse=True)
def _pin_telemetry(settings: Settings) -> None:
    """Pin ``PWA_TELEMETRY_ENABLED`` to its shipped default (SNOW-548).

    It gates the telemetry pipeline's behaviour, not its network access, so
    tests must see the shipped default rather than whatever a developer
    happens to have in ``.env``.
    """
    settings.PWA_TELEMETRY_ENABLED = True


@pytest.fixture(autouse=True)
def _no_live_fivebar(settings: Settings) -> None:
    """Guarantee no test run sends to fivebar or renders its tag (SNOW-1180).

    The sibling of ``_pin_telemetry``: ``apps/analytics/fivebar.py`` sends
    whenever ``FIVEBAR_TOKEN`` is set, and a bare ``pytest`` run would
    otherwise pick it up from a developer's ``.env``. ``FIVEBAR_DOMAIN`` is
    pinned empty too, so pages render as a deploy without fivebar does.
    Tests of the enabled path re-override both and mock the send.
    """
    settings.FIVEBAR_TOKEN = LIVE_HOST_STUBS["FIVEBAR_TOKEN"]
    settings.FIVEBAR_DOMAIN = LIVE_HOST_STUBS["FIVEBAR_DOMAIN"]


@pytest.fixture(autouse=True)
def _no_live_suunto(settings: Settings) -> None:
    """Pin Suunto's settings to test values (SNOW-1535).

    The hosts point at the closed discard port, so an unmocked call fails
    at once rather than reaching Suunto, and the credentials are fixed test
    strings rather than whatever a developer's ``.env`` holds. The
    encryption key is set so ``SuuntoConnectionFactory`` can store tokens;
    a test of the missing-key path overrides it. SNOW-1652 adds the webhook
    secret and two stand-in activity ids.
    """
    settings.SUUNTO_API_BASE_URL = LIVE_HOST_STUBS["SUUNTO_API_BASE_URL"]
    settings.SUUNTO_AUTH_BASE_URL = LIVE_HOST_STUBS["SUUNTO_AUTH_BASE_URL"]
    settings.SUUNTO_CLIENT_ID = "test-client"
    settings.SUUNTO_CLIENT_SECRET = "test-secret"
    settings.SUUNTO_SUBSCRIPTION_KEY = "test-subscription-key"
    settings.SUUNTO_TOKEN_ENCRYPTION_KEY = "test-encryption-key"
    settings.SUUNTO_ROUTE_ACTIVITY_IDS = []
    # SNOW-1652: a known secret to sign test webhooks with, and two
    # stand-in snow sports, whatever the shipped default holds.
    settings.SUUNTO_NOTIFICATION_SECRET = "test-notification-secret"
    settings.SUUNTO_WEBHOOK_DEFERS_INLINE_TASKS = False
    settings.SUUNTO_WORKOUT_ACTIVITY_IDS = [901, 902]


@pytest.fixture(autouse=True)
def _no_live_terrain_origin(settings: Settings) -> None:
    """Guarantee no test run reaches the terrain tile origin (SNOW-910).

    The sibling of ``_pin_telemetry``, and it exists for the same
    reason: an unguarded default sends real requests to a real host from
    a test run. Since SNOW-910 an ordinary ``create_route`` enqueues
    terrain sampling, and the task backend in tests is ``ImmediateBackend``
    — so the sampler runs INLINE inside a plain upload test and would walk
    ``https://tiles.snowdesk-data.info`` a tile at a time.

    Pointed at a closed local port rather than patched out, because the
    behaviour under test is then the real one:
    ``track.terrain`` promises that an unreachable
    origin is a ``TerrainUnknown.UNAVAILABLE`` result and never an
    exception, and a refused connection is exactly the path that promise
    covers. A test that wants real answers mocks the transport itself
    (``tests/track/test_terrain.py``) or overrides this
    setting, and either wins over an autouse fixture.

    Port 9 is the discard port and is closed on every machine this runs
    on, so the refusal is immediate — no DNS, no timeout, no wait.
    """
    settings.TERRAIN_TILE_BASE_URL = LIVE_HOST_STUBS["TERRAIN_TILE_BASE_URL"]
    # SNOW-1728: off, as it is by default, whatever a local .env says.
    settings.TERRAIN_MSA_TILE_URL = ""
    # SNOW-1316: track.terrain_grid memoises a loaded grid in-process; one
    # test's mocked grid must not answer the next.
    clear_grid_cache()


@pytest.fixture(autouse=True)
def _no_live_lift_tiles(settings: Settings) -> None:
    """Guarantee no test run reaches the lift-kind tile hosts (SNOW-994).

    ``_no_live_terrain_origin``'s sibling: a timed upload that rode a lift
    enqueues ``resolve_lift_kinds``, which the inline task backend runs at
    once, so a plain upload test would fetch swisstopo's and OpenFreeMap's
    tiles. Pointed at the same closed port, so the task meets a refused
    connection, which it answers by leaving every kind unknown. Tests of
    the lookup stub the fetch itself.
    """
    settings.LIFT_TILES_SWISSTOPO_URL = LIVE_HOST_STUBS["LIFT_TILES_SWISSTOPO_URL"]
    settings.LIFT_TILES_OPENFREEMAP_TILEJSON = LIVE_HOST_STUBS[
        "LIFT_TILES_OPENFREEMAP_TILEJSON"
    ]


@pytest.fixture(autouse=True)
def _fresh_latest_run() -> None:
    """Drop the map's cached ``latest_run`` before each test (SNOW-1431).

    ``apps.map.views.cached_latest_run`` holds the track for five minutes
    in the process-wide cache; factories write ratings without going
    through any invalidation, so without this a test would see the run a
    previous test left behind. Imported here because Django is not set up
    when this module loads.
    """
    from django.core.cache import cache

    from apps.map.views import LATEST_RUN_CACHE_KEY

    cache.delete(LATEST_RUN_CACHE_KEY)


# SNOW-1612: the admin on its own host. ``config/urls.py`` decides at import
# whether to mount ``admin/``, so a test of the main site with the admin
# elsewhere needs the root URL conf rebuilt, and rebuilt again afterwards.
def _reload_root_urlconf() -> None:
    """Re-import ``config.urls`` and drop every cached resolver."""
    import config.urls  # Django is not set up when this module loads.

    clear_url_caches()
    importlib.reload(config.urls)
    clear_url_caches()


@pytest.fixture
def admin_on_own_host() -> Iterator[None]:
    """Set ``ADMIN_HOST`` and rebuild the root URL conf, then restore both."""
    with override_settings(
        ADMIN_HOST="admin.example.test",
        ALLOWED_HOSTS=["admin.example.test", "testserver"],
        SITE_BASE_URL="https://snowdesk.example",
    ):
        _reload_root_urlconf()
        try:
            yield
        finally:
            # Still inside the override, so the reload below is the one
            # that matters: after it, with the default restored.
            clear_url_caches()
    _reload_root_urlconf()
