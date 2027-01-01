"""
config/settings/base.py — Shared Django settings for all environments.

Contains everything that is environment-agnostic: installed apps, middleware,
template configuration, logging, static files, and i18n. Sensitive or
environment-specific values live in development.py / production.py and are
read from the environment via python-decouple.
"""

import logging
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import urlsplit

from decouple import Csv, config
from django.core.exceptions import ImproperlyConfigured
from mcp_auth.conf import (
    CHATGPT_REDIRECT_URI_PATTERNS,
    DEFAULT_CONSENT_FORM_ACTION,
    DEFAULT_REDIRECT_URI_PATTERNS,
    oauth2_settings,
)

# SNOW-1181: Sentry is initialised from settings, as its Django integration
# expects, so it is active before the first request and in every management
# command. The module imports nothing from Django.
from apps.core.sentry import init_sentry
from apps.suunto.activities import SNOW_ACTIVITY_IDS

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent.parent.parent

# ---------------------------------------------------------------------------
# Security
# ---------------------------------------------------------------------------

SECRET_KEY = config("SECRET_KEY")

# ---------------------------------------------------------------------------
# Session and CSRF cookies (SNOW-1541)
# ---------------------------------------------------------------------------
# Production shares both cookies with every host under snowdesk.info, so a
# reader signed in on snowdesk.info is signed in on gpx.snowdesk.info too:
# Render sets SESSION_COOKIE_DOMAIN and CSRF_COOKIE_DOMAIN to
# ``.snowdesk.info``. Empty — the default, and every dev and test run — is
# Django's host-only cookie. See
# docs/decisions/the-session-cookie-is-shared-across-snowdesk-info.md.
#
# The names are Snowdesk's own rather than Django's ``sessionid`` and
# ``csrftoken``. A browser holding the old host-only cookie would otherwise
# send two cookies of one name once the shared one is set, and Django reads
# whichever comes first. A new name leaves the old one unread: everyone is
# signed out once, on the release that ships this. staging.py sets its own
# names, so production's shared cookie never reaches staging's session.
SESSION_COOKIE_DOMAIN = config(
    "SESSION_COOKIE_DOMAIN", default=None, cast=lambda v: v or None
)
CSRF_COOKIE_DOMAIN = config(
    "CSRF_COOKIE_DOMAIN", default=None, cast=lambda v: v or None
)
SESSION_COOKIE_NAME = config("SESSION_COOKIE_NAME", default="snowdesk_sessionid")
CSRF_COOKIE_NAME = config("CSRF_COOKIE_NAME", default="snowdesk_csrftoken")

# ---------------------------------------------------------------------------
# Release identifier
# ---------------------------------------------------------------------------
# Baked into ETags on cacheable pages so every deploy invalidates stale
# browser / CDN entries when template HTML, CSS, or view logic changes —
# not just when the underlying bulletin data changes. On Render.com the
# RENDER_GIT_COMMIT env var is auto-populated with the build commit SHA;
# locally it falls back to "dev" so the ETag is still stable across a
# development session.

RELEASE_VERSION = config(
    "RELEASE_VERSION",
    default=config("RENDER_GIT_COMMIT", default="dev"),
)

# ---------------------------------------------------------------------------
# PWA version + kill-switch contract (SNOW-369, SNOW-372, SNOW-609)
# ---------------------------------------------------------------------------
# Server-authoritative version + kill-switch state consumed by the PWA:
#
#   ``APP_VERSION``          — current build the server is serving. Reuses
#                              ``RELEASE_VERSION`` so an existing deploy
#                              pipeline only has to set one env var.
#   ``APP_BLOCKED_VERSIONS`` — comma-separated set of build identifiers the
#                              server refuses to serve. A client whose
#                              ``X-Client-Version`` is a member is told to
#                              force-update via ``/api/version``'s
#                              ``update_required``. Empty (the default) blocks
#                              nobody. SNOW-609 replaced the previous
#                              ``APP_MIN_VERSION`` floor: ``APP_VERSION``
#                              resolves to a git SHA, and SHAs have no
#                              ordering, so a minimum version was not
#                              expressible on either side of the wire — see
#                              docs/decisions/blocked-builds-not-a-version-floor.md.
#   ``APP_RELEASED_AT``      — ISO-8601 timestamp of when the current build was
#                              released: the ``BUILT_AT`` file ``bin/build.sh``
#                              writes, else process boot time (a local run); an
#                              explicit env var can override for deterministic
#                              tests.
#   ``SW_URL``               — path the client registers as its service worker.
#                              Flipping to ``/sw-kill.js`` swaps every client
#                              onto the kill-switch SW without a deploy
#                              (spec §6.4 Mechanism A escalation).
#   ``SW_KILL``              — when true, ``/api/sw-config`` returns kill=true
#                              and the client unregisters its SW without
#                              registering a new one.


def comma_separated_frozenset(raw: str) -> frozenset[str]:
    """Parse a comma-separated env value into a frozenset of trimmed entries.

    Empty entries (from a trailing comma, or an entirely empty value) are
    dropped, so ``""`` yields an empty frozenset rather than ``{""}`` —
    which matters for ``APP_BLOCKED_VERSIONS``, where a stray empty-string
    member would match a client that sent no version at all.

    Args:
        raw: The raw env value, e.g. ``"abc123, def456"``.

    Returns:
        The trimmed, de-duplicated entries.

    """
    return frozenset(part.strip() for part in raw.split(",") if part.strip())


APP_VERSION: str = RELEASE_VERSION

# ---------------------------------------------------------------------------
# Human-readable release number
# ---------------------------------------------------------------------------
# ``APP_VERSION`` above is a git SHA. It is the right identity for a machine —
# it changes on every deploy and names one build exactly, which is what the
# update check, the blocked-builds list and the ETags all need — and the
# wrong one for a person: "which version are you on?" cannot be answered with
# forty hex characters.
#
# ``APP_RELEASE`` is that second, human identity: the ordinal of the
# production release, shown in the account menu as ``v24``. The two are
# deliberately separate. Collapsing them would mean either a machine identity
# too coarse to tell two builds of one release apart, or a human identity
# nobody can read.
#
# It is read from the tracked ``VERSION`` file rather than from a tag or the
# environment, and that is the whole point of the design. Render's build gets
# ``RENDER_GIT_COMMIT`` and no tags; ``release.yml`` creates the CalVer tag
# AFTER the deploy has already started; and a redeployed commit would count
# tags differently from its first deploy. A file in the tree has none of
# those problems — it is present, identical and unambiguous at build time on
# every tier. ``bin/cut-release`` refuses to ship a release whose number has
# not moved, which is what keeps it honest.
#
# The env var wins when set, so a test or a one-off container can pin a value
# without editing the file.


def _release_from_file() -> str:
    """Read the release number from the tracked ``VERSION`` file.

    Returns:
        The stripped contents, or ``""`` when the file is missing or
        unreadable — an unnumbered build simply shows no version rather
        than failing to boot over a cosmetic string.

    """
    try:
        return (BASE_DIR / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


APP_RELEASE: str = config("APP_RELEASE", default=_release_from_file())
APP_BLOCKED_VERSIONS: frozenset[str] = config(
    "APP_BLOCKED_VERSIONS",
    default="",
    cast=comma_separated_frozenset,
)


def _built_at_from_file() -> str:
    """Read the build timestamp ``bin/build.sh`` writes to ``BUILT_AT``.

    Boot time is a poor stand-in for a release time: every dyno restart and
    every one-off shell moves it. The build writes the moment it ran
    (SNOW-1191), which is the moment this code went live on the host.

    Returns:
        The stripped ISO-8601 timestamp, or ``""`` when no build wrote one
        (a local checkout, a test run).

    """
    try:
        return (BASE_DIR / "BUILT_AT").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


# When this process started. Kept apart from APP_RELEASED_AT so the ops MCP's
# build_info can report both: a recent boot on an old build is a restart.
APP_BOOTED_AT: str = datetime.now(UTC).isoformat(timespec="seconds")
APP_RELEASED_AT: str = config(
    "APP_RELEASED_AT",
    default=_built_at_from_file() or APP_BOOTED_AT,
)
SW_URL: str = config("SW_URL", default="/sw.js")
SW_KILL: bool = config("SW_KILL", default=False, cast=bool)

# ---------------------------------------------------------------------------
# Dev-only shell-cache bypass (SNOW-585)
# ---------------------------------------------------------------------------
# After a ``git pull`, the previous service worker stays in control (it
# deliberately never calls ``skipWaiting()`` — see the "Update contract" in
# ``static/js/sw.js``) and keeps serving the old shell out of its
# ``CACHE_VERSION`` cache, even though the page looks up to date. Turning
# this on makes ``_staleWhileRevalidate`` skip the cache entirely — no read,
# no write — so the very next reload always serves the current bytes off
# disk, including from a worker that hasn't picked up the new one yet.
#
# ``DEBUG`` alone is the wrong key: ``tox -e e2e`` runs under
# ``config.settings.development`` (``DEBUG = True``) and asserts the update
# banner + ``pwa.sw.update_available`` fire, both of which this bypass
# suppresses (see ``static/js/sw_register.js::showUpdateBanner`` and
# ``static/js/pwa_version_check.js::showSoftBanner``). So this is a named
# setting: defaults False here, development.py flips the default to True,
# and the e2e tox env pins it back to False so that suite keeps testing
# production semantics. ``apps.core.checks`` errors if this is ever True
# with ``DEBUG`` off — see that module for the release gate.
SW_DEV_SHELL_BYPASS: bool = config("SW_DEV_SHELL_BYPASS", default=False, cast=bool)

# ---------------------------------------------------------------------------
# Application definition
# ---------------------------------------------------------------------------

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Provides the ``naturaltime`` filter — the relative "2 hours ago" form
    # the map's field-observation rows report their age in.
    "django.contrib.humanize",
    # Required by django.contrib.sitemaps (SNOW-218).
    "django.contrib.sites",
    "django.contrib.sitemaps",
    # Third-party
    "django_htmx",
    # Provides the ORM-backed task queue (DatabaseBackend) and the db_worker /
    # prune_db_task_results management commands. django_tasks (the decorator
    # package) does not need to be in INSTALLED_APPS per its README.
    "django_tasks_db",
    # ``apps.core.apps.BootstrapTolerantCSPTrackerConfig`` is a thin subclass of
    # ``csp.apps.CSPTrackerConfig`` that tolerates a missing ``django_cache``
    # table on first boot — see apps/core/apps.py for the why.
    "apps.core.apps.BootstrapTolerantCSPTrackerConfig",
    "waffle",
    # Admin-managed site banners (django-persistent-messages).
    # Ships its own migrations, so ``migrate`` creates the two tables; the
    # rendering side is ours — see apps/public/banners.py and
    # templates/includes/_persistent_banners.html.
    "persistent_messages",
    # Local
    "apps.core",
    "apps.ingest",
    "apps.locations",
    "apps.regions",
    "apps.weather",
    "apps.bulletins",
    "apps.public",
    "apps.design_system",
    "apps.map",
    "apps.accounts",
    "apps.analytics",
    "apps.observations",
    "apps.favourites",
    "apps.routes",
    "apps.trips",
    "apps.downloads",
    "apps.feedback",
    "apps.social",
    "apps.mcp_server",
    "apps.data_feed",
    # SNOW-1540: the GPX Explorer, served on its own host (EXPLORER_HOST).
    "apps.explorer",
    # SNOW-1655: the weather page, at /weather/ since SNOW-1707 (WEATHER_SITE_AT_PATH).
    "apps.weather_site",
    # SNOW-1535: sending a route to a Suunto watch.
    "apps.suunto",
    # SNOW-1193: OAuth 2.1 for the MCP endpoints is mcp-auth, on
    # django-oauth-toolkit. apps.oauth is Snowdesk's glue — the connect
    # rule, the consent page's look, the settings-page disconnect — and sits
    # before mcp_auth so its templates override the package's.
    "apps.oauth",
    "mcp_auth",
    "oauth2_provider",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    # SNOW-1540: swaps in apps.explorer.urls on EXPLORER_HOST. Before
    # CommonMiddleware, the first middleware whose work depends on the URL
    # conf (its APPEND_SLASH check reads request.urlconf).
    "apps.explorer.middleware.ExplorerHostMiddleware",
    # SNOW-1612: swaps in config.admin_urls on ADMIN_HOST, before
    # CommonMiddleware for the same reason.
    "apps.core.admin_host.AdminHostMiddleware",
    # SNOW-1655: swaps in apps.weather_site.urls on WEATHER_HOST, or under
    # /weather/ with WEATHER_SITE_AT_PATH (SNOW-1705), where the host then
    # redirects (SNOW-1707); before CommonMiddleware likewise.
    "apps.weather_site.middleware.WeatherHostMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # Idempotency-Key deduplication for state-changing requests (SNOW-371,
    # fingerprint hardening SNOW-463). Runs after AuthenticationMiddleware
    # so the principal fingerprint (request.user.pk) is available — the
    # cached record is only replayed when method, path, principal, and
    # body hash all match the original request. Still after
    # CsrfViewMiddleware, so a cached response is not served to a request
    # that would have failed CSRF on first execution — the original
    # request already passed CSRF when the row was cached, so a replay of
    # an already-successful mutation is safe to serve without a second
    # CSRF check.
    "apps.core.idempotency.IdempotencyMiddleware",
    # django-waffle. Reads request.user (populated by AuthenticationMiddleware
    # above) so per-user / superuser / staff flag targeting works.
    # Adds ``request.waffles`` for view-side flag checks; mounts no URL conf
    # because we don't expose a wafflejs endpoint (no JS-side flag checks
    # yet). See ``docs/feature-flags.md``.
    "waffle.middleware.WaffleMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
    # Exposes X-DB-Query-Count on responses when QUERY_COUNT_HEADER_ENABLED
    # is True (dev + perf). No-op otherwise, so it is safe to leave mounted
    # in production.
    "apps.core.middleware.QueryCountMiddleware",
    # Sets Referrer-Policy and Permissions-Policy on every response.
    # Per-view overrides (e.g. no-referrer on token-bearing views) are
    # applied by the view itself before this middleware runs.
    "apps.core.middleware.SecurityHeadersMiddleware",
    # Stamps X-App-Version on every response so the PWA client can notice a
    # new build on any response, not just a poll of /api/version (SNOW-369,
    # spec §5.3). SNOW-609 dropped the companion X-App-Min-Version header —
    # the forced-update verdict is now a server decision returned by
    # /api/version, never a client-side version comparison.
    "apps.core.middleware.AppVersionHeaderMiddleware",
    # SNOW-791: honours ?icons=<name> in DEBUG so the candidate weather icon
    # sets can be compared against real data without a restart. Inert when
    # DEBUG is off.
    "apps.core.middleware.WeatherIconSetMiddleware",
    # django-csp-plus. NonceMiddleware populates request.csp_nonce (used by
    # inline <script nonce="…"> tags in templates); HeaderMiddleware emits
    # the Content-Security-Policy(-Report-Only) header. The nonce middleware
    # must run before any view that reads request.csp_nonce.
    "csp.middleware.CspNonceMiddleware",
    "csp.middleware.CspHeaderMiddleware",
]

ROOT_URLCONF = "config.urls"

# SNOW-1151: Django's default CSRF failure view renders 403_csrf.html with no
# request, so it could not use the site template. Ours negotiates JSON / text /
# HTML like the other error handlers (docs/error-pages.md).
CSRF_FAILURE_VIEW = "apps.public.errors.csrf_failure"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "django.template.context_processors.i18n",
                # SNOW-549: injects PWA_USER_ID (Account.uuid) so base.html can
                # bake the signed-in user's public identifier into the
                # pwa-user-id meta tag the mutation queue reads as its
                # principal — never the sequential auth.User PK.
                "apps.accounts.context_processors.pwa_user_identity",
                # SNOW-1551: injects ACCOUNT_TIME_ZONE, the once-per-sign-in
                # time-zone notice's context. Lazy; reading it marks the
                # session, so only base.html's include uses it up.
                "apps.accounts.context_processors.account_time_zone",
                # Exposes SITE_BASE_URL for absolute-URL construction in OG tags.
                # SNOW-791: injects WEATHER_ICON_DIR so the weather partials and
                # the map layer resolve icon paths against the active set.
                "apps.public.context_processors.site_base_url",
                # SNOW-1541: injects csrf_cookie_name, the CSRF cookie's
                # name, which both shells render as a <meta> tag for
                # static/js/csrf_cookie.js.
                "apps.public.context_processors.csrf_cookie_name",
                # Injects APP_VERSION into every template so base.html can
                # bake it into a <meta> tag for the client-side version
                # check (SNOW-374; SNOW-609 removed APP_MIN_VERSION).
                "apps.public.context_processors.pwa_version",
                # Injects PWA_TELEMETRY_ENABLED so base.html can bake the
                # telemetry master switch into a <meta> tag read by
                # static/js/telemetry.js (docs/telemetry-pipeline.md).
                "apps.public.context_processors.pwa_telemetry",
                # SNOW-1180: injects FIVEBAR_DOMAIN so base.html renders the
                # fivebar tag only where it is configured.
                "apps.public.context_processors.fivebar",
                # SNOW-812: injects debug_log_visible (the debug_log waffle
                # flag, scoped to GRP_DEBUG) so base.html can decide whether
                # to render the on-device debug-trace panel and load its
                # recorder at all. A context processor because the panel is a
                # universal surface, not one view's.
                "apps.public.context_processors.debug_log_visible",
                # SNOW-585: injects SW_DEV_SHELL_BYPASS so base.html can bake
                # the dev-only shell-cache bypass flag into a <meta> tag read
                # synchronously at startup by sw_register.js and
                # pwa_version_check.js (docs/decisions/dev-bypasses-the-shell-cache.md).
                "apps.public.context_processors.pwa_dev_shell_bypass",
                # SNOW-399: injects SITE_ENVIRONMENT and the derived
                # SITE_NAME_DISPLAY / icon URLs / PWA_THEME_COLOR so
                # base.html renders the same identity the manifest serves.
                "apps.public.context_processors.site_environment",
                # Injects ``persistent_banners`` — the admin-managed
                # banners targeted at this request's user. A context processor
                # because a site notice is a universal surface rather than one
                # view's, the same reasoning debug_log_visible above carries.
                # Lazy, so a page that never renders the strip costs no query.
                "apps.public.context_processors.persistent_banners",
                # SNOW-1513: injects PWA_FIRST_LAUNCH, the installed app's
                # "Turn on alerts?" card context, for a signed-in reader with
                # the bulletin_alerts flag on. Lazy, and anonymous-first.
                "apps.public.context_processors.pwa_first_launch",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# ---------------------------------------------------------------------------
# Password validation
# ---------------------------------------------------------------------------

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation."
        "UserAttributeSimilarityValidator"
    },
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# ---------------------------------------------------------------------------
# Internationalisation
# ---------------------------------------------------------------------------

LANGUAGE_CODE = "en-gb"
LANGUAGES = [("en", "English")]
LOCALE_PATHS = [BASE_DIR / "locale"]
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

# ---------------------------------------------------------------------------
# Static files
# ---------------------------------------------------------------------------

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

# SNOW-1412: serve the map page's scripts as built bundles
# (``{% js_bundle %}``, ``bin/bundle-js``). Off here, so development and tests
# load each source file on its own; production (and so staging) and perf turn
# it on, and their builds run ``bin/bundle-js`` before ``collectstatic``.
JS_BUNDLES = False

# ---------------------------------------------------------------------------
# Default primary key
# ---------------------------------------------------------------------------

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------
# Django's default auth.User is the user model.  Public-user accounts are
# linked via a OneToOneField on accounts.Account (related_name="account").

AUTHENTICATION_BACKENDS = [
    # Verifies signed magic-link tokens; used by account_view and passkey auth.
    "apps.accounts.backends.TokenBackend",
    # Standard Django password backend; used by the admin login form for staff.
    "django.contrib.auth.backends.ModelBackend",
]

# ---------------------------------------------------------------------------
# Analytics (fivebar) — SNOW-1180
# ---------------------------------------------------------------------------
# FIVEBAR_DOMAIN is the site as fivebar names it (``snowdesk.info``). Set, it
# renders the fivebar tag in public/base.html and admits FIVEBAR_ORIGIN to
# the CSP; empty — the default, and every dev/test run — means no tag and
# no CSP entry. FIVEBAR_TOKEN is a send-only server-events token, used by
# ``apps/analytics/fivebar.py`` for the goal events; empty means none are
# sent. The two are separate because the tag needs no token.
FIVEBAR_DOMAIN = config("FIVEBAR_DOMAIN", default="")
FIVEBAR_TOKEN = config("FIVEBAR_TOKEN", default="")
FIVEBAR_ORIGIN = "https://fiveb.ar"
# SNOW-1540: the GPX Explorer's own fivebar site (``gpx.snowdesk.info``),
# kept apart from FIVEBAR_DOMAIN's so its visits and goals do not blend
# into Snowdesk's. It renders the explorer's tag and is the site its two
# server-side goals are sent to (apps.analytics.fivebar.send's ``domain``).
# Empty renders no tag and sends nothing.
EXPLORER_FIVEBAR_DOMAIN = config("EXPLORER_FIVEBAR_DOMAIN", default="")

# ---------------------------------------------------------------------------
# PWA telemetry master switch
# ---------------------------------------------------------------------------
# Single authoritative kill switch for the first-party PWA telemetry
# pipeline (spec §16, docs/telemetry-pipeline.md). When False:
#
#   * ``static/js/telemetry.js`` becomes an inert no-op — no event
#     buffering, no ``navigator.sendBeacon``, no ``/api/telemetry`` POSTs
#     (the ``pwa-telemetry-enabled`` meta tag in base.html carries the
#     value to the client via ``apps.public.context_processors.pwa_telemetry``).
#   * The ``/api/telemetry`` receiver accepts and drops (still 204 so a
#     stale shell drains its local queue cleanly).
#   * The server-emitted §16.2 signals (``emit_server_signal``) no-op.
#
# This is distinct from ``FIVEBAR_TOKEN`` (which only stops *forwarding*
# goal events to fivebar) and from the per-user opt-in (spec §16.6): this switch is an
# operator/deploy-level off switch that silences the whole pipeline,
# including the operational-safety "critical" events. Default True; set
# ``PWA_TELEMETRY_ENABLED=False`` in ``.env`` to silence telemetry when
# running locally.
PWA_TELEMETRY_ENABLED: bool = config("PWA_TELEMETRY_ENABLED", default=True, cast=bool)

# Health-check probe paths (SNOW-565), named once because three places have
# to agree on them: the URLconf, ``SECURE_REDIRECT_EXEMPT`` in production.py,
# and ``healthCheckPath`` in render.yaml. The first two derive from this
# tuple; render.yaml is outside Python and is covered by a test instead.
# (SNOW-1182 removed the fourth, PostHog's middleware exemption list.)
HEALTH_CHECK_PATHS: tuple[str, ...] = ("/livez", "/healthz")

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

LOGS_DIR = BASE_DIR / "logs"
LOGS_DIR.mkdir(exist_ok=True)

# ---------------------------------------------------------------------------
# Pipeline / data fetching
# ---------------------------------------------------------------------------
# Default --start-date for the fetch_bulletins management command. Set to
# the start of the avalanche season so a bare invocation captures the full
# snowpack build-up. Override via env when backfilling earlier seasons.

SEASON_START_DATE = config(
    "SEASON_START_DATE",
    default="2025-11-01",
    cast=date.fromisoformat,
)

# Base URL for the SLF CAAML bulletin-list endpoint. Promoted from a
# module constant so the ``fetch_bulletins`` command can flip between
# the live API and a local mirror that replays a stored archive.
SLF_API_BASE_URL = config(
    "SLF_API_BASE_URL",
    default="https://aws.slf.ch/api/bulletin-list/caaml",
)

# SNOW-900: the 2026/27 CAAML export is served at the URL above; the format
# we ingest today moves to a legacy path. Setting this to a non-empty value
# makes every SLF fetch read it INSTEAD of SLF_API_BASE_URL — applied in
# ``slf_fetcher._resolve_base_url`` rather than in the fetch_bulletins
# command, so the admin backfill (the other caller of run_slf_pipeline, and
# one that passes no base_url) cannot fetch straight past it — an
# environment-variable lever, pullable on a live dyno without a deploy, for
# the day SLF flip the unversioned endpoint before we are ready for the new
# shape. Empty by default and deliberately NOT guessed: SLF named
# ``/api/bulletin/caaml/v3/{lang}/{type}`` for the single-bulletin endpoint,
# but whether the paginated ``bulletin-list`` endpoint this pipeline reads
# gets the same v3/v5 split is a question they have not answered. A wrong
# URL shipped as a default would be worse than a blank one, because it would
# read as confirmed. Note it defers the SCHEMA change only — SLF confirmed on
# 2026-09-10 that the legacy path preserves the response format but not
# necessarily the old aggregation, so the ~150-entries-per-issue volume
# arrives either way. That is what the shape detection in
# ``slf_fetcher.detect_caaml_shape`` is for.
SLF_API_LEGACY_URL = config("SLF_API_LEGACY_URL", default="")

# SNOW-999: SLF's single-bulletin endpoint, ``{url}/{lang}/json?activeAt=…``.
# It answers with the bulletins in force at one instant, which is the only
# place SLF's evening tendency bulletin (valid 16:00 the next day → 16:00
# the day after) can be read: the list API above never serves it. Read by
# ``apps.ingest.sources.slf.fetch_active_bulletins``; the legacy pin above
# turns the tendency fetch off, as that export has no tendencies.
SLF_API_BULLETIN_URL = config(
    "SLF_API_BULLETIN_URL",
    default="https://aws.slf.ch/api/bulletin/caaml",
)

# SNOW-1725: SLF's public station measurements (snow depth at its IMIS
# stations and observer study plots). No credentials; CC BY 4.0.
SLF_MEASUREMENT_API_BASE_URL = config(
    "SLF_MEASUREMENT_API_BASE_URL",
    default="https://measurement-api.slf.ch/public/api",
)

# On-disk archive of every bulletin captured by ``fetch_bulletins
# --stash`` runs. NDJSON: one un-wrapped CAAML record per line, sorted
# ascending by ``validTime.startTime``, deduped by ``bulletinID``. Both
# the stash writer and the local mirror view read from this path.
SLF_ARCHIVE_PATH = (
    BASE_DIR / "apps" / "bulletins" / "local_mirrors" / "slf_archive.ndjson"
)

# ALBINA bulletin API: the EAWS feed on the avalanche.report CDN (SNOW-1458).
# One file per date and region at ``{base}/{date}/{date}-{region}.json``,
# a ``{"bulletins": [...]}`` envelope of CAAML v6 bulletins. The file for
# a date holds the bulletins valid on that date, so tomorrow's evening
# bulletin sits in tomorrow's file. Every Austrian and northern-Italian
# warning service publishes into it, not only the EUREGIO three.
ALBINA_API_BASE_URL = config(
    "ALBINA_API_BASE_URL",
    default="https://static.avalanche.report/eaws_bulletins",
)

# On-disk archive of ALBINA bulletins captured from the avalanche.report CDN.
# NDJSON: one unwrapped CAAML record per line; deduped by ``bulletinID``.
ALBINA_ARCHIVE_PATH = (
    BASE_DIR / "apps" / "bulletins" / "local_mirrors" / "albina_archive.ndjson"
)

# ALBINA region identifiers covered by the fetcher, one EAWS feed file each:
# the EUREGIO three (Tyrol AT-07, South Tyrol IT-32-BZ, Trentino IT-32-TN),
# the rest of Austria (Carinthia AT-02, Lower Austria AT-03, Upper Austria
# AT-04, Salzburg AT-05, Styria AT-06, Vorarlberg AT-08) and the AINEVA
# regions of northern Italy (Piedmont IT-21, Aosta Valley IT-23, Lombardy
# IT-25, Veneto IT-34, Friuli Venezia Giulia IT-36).
ALBINA_REGIONS: tuple[str, ...] = (
    "AT-07",
    "IT-32-BZ",
    "IT-32-TN",
    "AT-02",
    "AT-03",
    "AT-04",
    "AT-05",
    "AT-06",
    "AT-08",
    "IT-21",
    "IT-23",
    "IT-25",
    "IT-34",
    "IT-36",
)

# MeteoFrance / DPBRA bulletin API.
# Live endpoint:
#   GET {METEOFRANCE_API_BASE_URL}/massif/BRA?id-massif={id}&format=xml
#   apikey: {METEOFRANCE_API_KEY}
# For local-mirror / integration testing set METEOFRANCE_API_LOCAL_MIRROR_URL
# to a ``file://`` directory URI; the fetcher then reads
# ``massif-{NN:03d}.xml`` files from that directory instead of calling the
# live APIM, so no API key is required.
METEOFRANCE_API_BASE_URL = config(
    "METEOFRANCE_API_BASE_URL",
    default="https://public-api.meteofrance.fr/public/DPBRA/v1",
)

METEOFRANCE_API_KEY = config("METEOFRANCE_API_KEY", default="")

# Météo-France's open-data BRA archive on data.gouv.fr (SNOW-1538): every
# issue's XML and PDF under ``data/BULLETIN/BRA/YYYY/MM/DD/{xml,pdf}/``,
# filed by the day it was published. Listed through the bucket's S3
# ListObjectsV2 endpoint; each file is read through files.data.gouv.fr.
# No key. The listing replaced the donneespubliques ``bra.YYYYMMDD.json``
# index, which ended on 3 November 2026.
METEOFRANCE_ARCHIVE_LIST_URL = config(
    "METEOFRANCE_ARCHIVE_LIST_URL",
    default="https://meteofrance.s3.sbg.io.cloud.ovh.net/",
)
METEOFRANCE_ARCHIVE_FILE_URL = config(
    "METEOFRANCE_ARCHIVE_FILE_URL",
    default="https://files.data.gouv.fr/meteofrance/data/BULLETIN/BRA",
)

# When non-empty, overrides METEOFRANCE_API_BASE_URL with a file:// URI so
# the fetcher reads from a local directory instead of calling the live API.
# Populated in development.py and by tests; empty in production.
METEOFRANCE_API_LOCAL_MIRROR_URL = config(
    "METEOFRANCE_API_LOCAL_MIRROR_URL",
    default="",
)

# On-disk archive of MeteoFrance bulletins captured by ``fetch_bulletins
# --stash`` runs. NDJSON: one translated CAAML record per line, sorted
# ascending by ``validTime.startTime``, deduped by ``bulletinID``.
METEOFRANCE_ARCHIVE_PATH = (
    BASE_DIR / "apps" / "bulletins" / "local_mirrors" / "meteofrance_archive.ndjson"
)

# MeteoFrance DPBRA massif IDs covered by the fetcher.
# Alps: 1–23. Corse: 40–41. Pyrenees: 64–70, 72–74.
# Massif 71 (Andorre / Andorra) is delegated to the Spanish agency and raises
# MeteoFranceDelegatedRegionError — excluded here to keep the loop clean.
METEOFRANCE_MASSIF_IDS: tuple[int, ...] = (
    *range(1, 24),  # Alps (1–23)
    40,
    41,  # Corse
    *range(64, 71),  # Pyrenees first group (64–70)
    *range(72, 75),  # Pyrenees second group (72–74)
)

# ---------------------------------------------------------------------------
# Open-Meteo elevation API — apps/locations
# ---------------------------------------------------------------------------
# SNOW-762 stripped the weather app; what survives is the elevation
# lookup, which is location domain (how high a Location is) rather than
# weather. The env var names are unchanged — nothing on Render needs
# editing, though the archive host and history flag are no longer read.
#
# Live endpoint:
#   GET {OPEN_METEO_API_BASE_URL}/elevation
#
# The default is the free public host, which needs no key and enforces a
# shared per-IP quota (600/min, 5,000/hour, 10,000/day). A paid
# subscription is served from its own hostname and authenticates with an
# ``apikey`` query parameter, so cutting over is an environment change on
# Render — no deploy required. The documented customer host is
# https://customer-api.open-meteo.com/v1; confirm it against the
# subscription confirmation before setting it. The key is sent only to a
# host that has been moved off its free default (SNOW-579).
OPEN_METEO_API_BASE_URL = config(
    "OPEN_METEO_API_BASE_URL",
    default="https://api.open-meteo.com/v1",
)

# Empty means the free tier: no ``apikey`` parameter is sent at all.
OPEN_METEO_API_KEY = config("OPEN_METEO_API_KEY", default="")

# ---------------------------------------------------------------------------
# Open-Meteo historical forecast API — apps/weather backfill (SNOW-731)
# ---------------------------------------------------------------------------
# Live endpoint:
#   GET {OPEN_METEO_HISTORY_BASE_URL}/forecast?start_date=…&end_date=…
#
# Named *history*, not *archive*, on purpose. This is the historical
# **forecast** API — the model's own past runs, stitched into a continuous
# timeline. It is not ERA5 (``archive-api.open-meteo.com``), which was
# probed on 2026-09-01 and returns ``freezing_level_height`` as a key whose
# values are null throughout. Freezing level is the figure that decides
# rain against snow, so ERA5 is ruled out; pointing a variable called
# "archive" at a non-archive host would be the quiet lie.
#
# The default is the free public host, which takes no key. As with the
# forecast host above, the key is sent only to a host that has been moved
# off its free default (SNOW-579), so cutting over to
# ``customer-historical-forecast-api.open-meteo.com`` is an environment
# change on Render rather than a deploy.
OPEN_METEO_HISTORY_BASE_URL = config(
    "OPEN_METEO_HISTORY_BASE_URL",
    default="https://historical-forecast-api.open-meteo.com/v1",
)

# ---------------------------------------------------------------------------
# Open-Meteo Previous Runs API — the forecast history backfill (SNOW-1646)
# ---------------------------------------------------------------------------
# Live endpoint:
#   GET {OPEN_METEO_PREVIOUS_RUNS_BASE_URL}/forecast?start_date=…&end_date=…
#
# Each ``_previous_dayN`` variable is the run N days earlier, stitched hour
# by hour: ``backfill_forecast_history`` reads leads 1 to 6 from it. The
# default is the free public host. On the paid plan, set it to
# ``https://customer-previous-runs-api.open-meteo.com/v1``; as for the hosts
# above, the key is sent only to a host moved off its free default.
OPEN_METEO_PREVIOUS_RUNS_BASE_URL = config(
    "OPEN_METEO_PREVIOUS_RUNS_BASE_URL",
    default="https://previous-runs-api.open-meteo.com/v1",
)

# The weighted Open-Meteo calls a day the weather jobs pace to (SNOW-1646):
# backfill_weather's hourly budget and backfill_forecast_history's default
# budget are what the live fetches leave of 90% of it. The free tier's
# quota by default; on a paid plan it is our own pacing, not a provider cap.
# Read through ``apps.ingest.conf.positive_int`` rather than cast here, so a
# mistyped value falls back to the default with a warning instead of
# stopping the boot.
OPEN_METEO_DAILY_CALLS = config("OPEN_METEO_DAILY_CALLS", default=10_000)

# SNOW-1642: storm detection on the grid (detect_storms). A day is stormy
# when at least one connected area of STORM_AREA_POINTS neighbouring grid
# points (SNOW-1694: 40 points, about 4,000 km², a starting value to tune)
# is forecast STORM_POINT_SNOW_CM of new snow or more; a resort counts
# towards a storm at STORM_RESORT_SNOW_CM on a day of it. Proposals for the
# shadow run, changed here or in the environment without a code change;
# the command's flags override them for one run.
STORM_AREA_POINTS = config("STORM_AREA_POINTS", default=40, cast=int)
STORM_POINT_SNOW_CM = config("STORM_POINT_SNOW_CM", default=10.0, cast=float)
STORM_RESORT_SNOW_CM = config("STORM_RESORT_SNOW_CM", default=20.0, cast=float)

# SNOW-1676: front detection on the grid (detect_fronts). A grid point is on
# a front when its 850 hPa temperature, smoothed FRONT_SMOOTHING times over
# its neighbours, changes by FRONT_DELTA_C or more over FRONT_STEP_HOURS:
# warm when it rises, cold when it falls. A front is a connected area of
# FRONT_AREA_POINTS leading-edge points or more. The mock-up's values, for
# SNOW-1675 to tune; changed here or in the environment without a code
# change, and --delta / --area-points override them for one run. Occluded
# fronts stay off until the study gives a rule.
FRONT_DELTA_C = config("FRONT_DELTA_C", default=1.6, cast=float)
FRONT_SMOOTHING = config("FRONT_SMOOTHING", default=1, cast=int)
FRONT_AREA_POINTS = config("FRONT_AREA_POINTS", default=4, cast=int)
FRONT_STEP_HOURS = config("FRONT_STEP_HOURS", default=6, cast=int)
FRONT_OCCLUDED_ENABLED = config("FRONT_OCCLUDED_ENABLED", default=False, cast=bool)

# SNOW-1276: swisstopo's STAC API, where the ski-touring GeoPackage the
# service imports weekly (import_ski_tours) is published. Public, no key.
SWISSTOPO_STAC_URL = config(
    "SWISSTOPO_STAC_URL",
    default="https://data.geo.admin.ch/api/stac/v1",
)

# The most rows one page of a /api/data/v2/ feed holds (apps/ingest/api/
# paging.py). A page is built whole in a web worker's memory and a client
# follows next_cursor, so these are kept small; raise or lower them here
# (or in the environment) if a feed's rows grow. 500 rendered SAC tours
# on one page killed production's 512 MB worker on every staging pull
# from 1 November 2026, which is why the tours have a ceiling of their own.
FEED_MAX_LIMIT = config("FEED_MAX_LIMIT", default=100, cast=int)
FEED_SKI_TOURS_MAX_LIMIT = config("FEED_SKI_TOURS_MAX_LIMIT", default=25, cast=int)
# SNOW-1702: a GridHourly row is a week of hours, so the grid-hourly feed
# has a ceiling of its own too (apps/data_feed/feeds.py).
FEED_GRID_HOURLY_MAX_LIMIT = config("FEED_GRID_HOURLY_MAX_LIMIT", default=50, cast=int)

# SNOW-1263: geo.admin's MapServer API, where FOEN's wildlife rest zones
# (ch.bafu.wrz-wildruhezonen_portal) are read, one canton at a time, by
# import_rest_zones. Public, no key; the data is OGD, credited to FOEN.
GEO_ADMIN_API_URL = config(
    "GEO_ADMIN_API_URL",
    default="https://api3.geo.admin.ch/rest/services/api/MapServer",
)

# The earliest day ``backfill_weather`` and the LocationAdmin action will
# ask the upstream for. The API reaches back to roughly 2021 (probed), but
# one full season across the estate is already ~95,000 rows against the
# ~1,000 held today, so the floor is a season start rather than "everything
# there is".
#
# Deliberately NOT ``SEASON_START_DATE``, despite sharing today's value:
# that setting is ``fetch_bulletins``' start date, and folding the two
# together would mean moving the bulletin window silently moved the weather
# one too.
WEATHER_BACKFILL_FLOOR = config(
    "WEATHER_BACKFILL_FLOOR",
    default="2025-11-01",
    cast=date.fromisoformat,
)

# ---------------------------------------------------------------------------
# what3words — a trip's meeting point as a three word address (SNOW-840)
# ---------------------------------------------------------------------------
# Live endpoint:
#   GET {WHAT3WORDS_API_BASE_URL}/convert-to-3wa?coordinates=<lat>,<lon>
#
# The key travels in an ``X-Api-Key`` HEADER rather than a query parameter,
# so it cannot end up in a logged or proxied URL. See
# ``apps.locations.services.what3words``.
#
# NOT FREE. ``convert-to-3wa`` left the free plan in November 2024, which
# now covers AutoSuggest alone, so this needs the Basic plan (£7.99/mo).
# Conversions themselves are UNMETERED on every paid plan — the 1,000-a-
# month allowance is for ``convert-to-coordinates``, which Snowdesk does
# not call. An empty key is therefore the default and the
# service makes no request at all when it sees one — an environment with
# no subscription costs nothing and cannot 401 in a loop. The ``what3words``
# waffle flag is the other half of that: the feature deploys dark.
WHAT3WORDS_API_BASE_URL = config(
    "WHAT3WORDS_API_BASE_URL",
    default="https://api.what3words.com/v3",
)

# Empty means the feature is inert: no request, no address, and the trip
# page falls back to the coordinate pair it renders today.
WHAT3WORDS_API_KEY = config("WHAT3WORDS_API_KEY", default="")

# Where a rendered address LINKS to — what3words' own map, which is the
# only place the square can actually be seen. A setting rather than a
# literal in the template for the usual reason: the host is theirs to
# change, and a hardcoded one would make that a code change and a deploy.
# Not the API host above — that one answers JSON to us, this one is a page
# we send a person to, and they move independently.
#
# ``w3w.co`` rather than ``what3words.com`` (SNOW-887): it is the short
# host what3words' OWN app puts in its share text, so a link Snowdesk
# hands somebody looks like the one they would have got from the app
# itself. Same destination, ~14 fewer characters — which matters when the
# thing being pasted is going into a message.
WHAT3WORDS_MAP_BASE_URL = config(
    "WHAT3WORDS_MAP_BASE_URL",
    default="https://w3w.co",
)

# Return a made-up address instead of calling the API. FOR LOCAL UX WORK
# AND DEMOS ONLY — the words are invented and name nowhere.
#
# It exists because the paid plan above is the only way to see this feature
# at all: without it, nobody can review the trip page, exercise the flag or
# judge the layout without first spending £7.99. That is too high a price
# for looking at a <dd>, and a reviewer who cannot see the change is the
# more expensive problem. The fake is deterministic, so the same square
# always reads the same way and a reload never shuffles the words.
#
# Off by default and never set in production, where a fabricated meeting
# point would send a group to a square that does not exist. Guarded again
# in the service, which refuses to fake anything while DEBUG is off.
WHAT3WORDS_FAKE: bool = config("WHAT3WORDS_FAKE", default=False, cast=bool)

# ---------------------------------------------------------------------------
# Suunto (SNOW-1535)
# ---------------------------------------------------------------------------
# Sending a saved route to a reader's Suunto watch through Suunto's partner
# API (apps/suunto). Every value defaults to empty so tests and a dev
# environment run without keys; the ``suunto_route_sync`` waffle flag keeps
# the feature dark wherever they are missing.
#
# The OAuth client and the API Management subscription key come from the
# Suunto partner programme. ``SUUNTO_TOKEN_ENCRYPTION_KEY`` is ours: any
# long random string, from which apps/suunto/crypto.py derives the Fernet
# key that encrypts each reader's stored tokens. Rotating it orphans every
# stored token, so readers would have to connect again.
SUUNTO_CLIENT_ID = config("SUUNTO_CLIENT_ID", default="")
SUUNTO_CLIENT_SECRET = config("SUUNTO_CLIENT_SECRET", default="")
SUUNTO_SUBSCRIPTION_KEY = config("SUUNTO_SUBSCRIPTION_KEY", default="")
SUUNTO_TOKEN_ENCRYPTION_KEY = config("SUUNTO_TOKEN_ENCRYPTION_KEY", default="")

# Suunto activity ids sent as ``?activities=`` on a route import, comma
# separated. Empty omits the parameter and Suunto applies its own default.
SUUNTO_ROUTE_ACTIVITY_IDS: list[str] = config(
    "SUUNTO_ROUTE_ACTIVITY_IDS",
    default="",
    cast=Csv(),
)

# SNOW-1652: Suunto workouts arrive as trips. Suunto signs each workout
# webhook with this secret (HMAC-SHA256 of the body), which is also set in
# the Suunto partner profile beside the notification URL. Empty refuses
# every webhook, so nothing arrives until it is set.
SUUNTO_NOTIFICATION_SECRET = config("SUUNTO_NOTIFICATION_SECRET", default="")
# Where tasks run inline (staging's ImmediateBackend), the webhook runs the
# import on a daemon thread so it still answers inside Suunto's 2 s budget.
# Not an environment key: the test suite turns it off to see the enqueue.
SUUNTO_WEBHOOK_DEFERS_INLINE_TASKS = True

# The Suunto activity ids that arrive as trips, comma separated. The
# default is the five snow sports (apps/suunto/activities.py).
SUUNTO_WORKOUT_ACTIVITY_IDS: list[int] = config(
    "SUUNTO_WORKOUT_ACTIVITY_IDS",
    default=",".join(str(activity) for activity in SNOW_ACTIVITY_IDS),
    cast=Csv(cast=int),
)

# The API host (route import) and the OAuth host are different machines.
SUUNTO_API_BASE_URL = config(
    "SUUNTO_API_BASE_URL", default="https://cloudapi.suunto.com"
)
SUUNTO_AUTH_BASE_URL = config(
    "SUUNTO_AUTH_BASE_URL", default="https://cloudapi-oauth.suunto.com"
)

# ---------------------------------------------------------------------------
# GeoIP
# ---------------------------------------------------------------------------
# Path to the MaxMind GeoLite2-City mmdb database file. Used by
# ``apps.bulletins.services.geoip.geo_lookup`` to resolve a client IP to country,
# subdivision, city, and coordinates at each request inflection point.
# Downloaded by ``bin/fetch-geoip-data`` on deploy and locally (see
# reference_data/geoip/README.md). Set to None to disable GeoIP lookups
# (geo_lookup will return None for every IP).
#
# Credentials for downloading the GeoLite2-City database from MaxMind.
# Obtain a free account at https://www.maxmind.com/en/geolite2/signup.
# Leave empty to skip the download (local dev without a MaxMind account
# will still boot — geo fields will simply be empty).

GEOIP_PATH = BASE_DIR / "reference_data" / "geoip" / "GeoLite2-City.mmdb"

MAXMIND_ACCOUNT_ID = config("MAXMIND_ACCOUNT_ID", default="")
MAXMIND_LICENSE_KEY = config("MAXMIND_LICENSE_KEY", default="")

# ---------------------------------------------------------------------------
# Observability
# ---------------------------------------------------------------------------
# When True, ``apps.core.middleware.QueryCountMiddleware`` forces the debug
# cursor and writes an ``X-DB-Query-Count`` header on every response. Off
# by default so production pays no cost; development.py and perf.py turn
# it on so local pages and the ``monitor_query_counts`` command can see
# the numbers.

QUERY_COUNT_HEADER_ENABLED = config(
    "QUERY_COUNT_HEADER_ENABLED",
    default=False,
    cast=bool,
)

# ---------------------------------------------------------------------------
# Content Security Policy (django-csp-plus)
# ---------------------------------------------------------------------------
# Off by default — production.py flips CSP_ENABLED=True and initially runs
# in report-only mode so violations surface via the CspRule admin without
# breaking the page. Flip CSP_REPORT_ONLY=False once reports stabilise.
#
# The /admin/ surface is exempted: Django admin relies on many inline
# scripts and styles that would need per-tag nonces, and hardening admin
# is outside the scope of this change. Staff-only URL — low blast radius.
# On production the admin is its own host, ADMIN_HOST (SNOW-1612), and
# every request to that host is exempted the same way.
#
# The {report_uri} placeholder is replaced at request time with the local
# CSP report endpoint mounted under /csp/ in config/urls.py.

# Basemap origin (SNOW-242) — env-configurable so production can flip the
# OpenFreeMap origin onto a self-hosted one (SNOW-485) without a code
# deploy. OpenFreeMap is no longer a map choice (SNOW-1615): it is the
# OpenStreetMap data source the winter map draws past the border. Defaults
# to the public volunteer tier. The CSP connect-src origin below is derived
# from this same value so the two never drift.
#
# The derivation and the policy are both callables (SNOW-626) rather than
# inline module-level code: everything here is evaluated once at import, so a
# test that wants to exercise a different basemap origin cannot re-run the
# derivation by overriding OPENFREEMAP_STYLE_URL. Driving the same two
# functions the module itself calls keeps the test's overrides from drifting
# away from what production computes. Lower-case names — Django's settings
# object only exposes UPPER_CASE attributes, so these stay off
# ``django.conf.settings``.


def basemap_origin(style_url: str) -> str:
    """Return the ``scheme://host[:port]`` origin of a basemap style URL.

    Raises ``ImproperlyConfigured`` when ``style_url`` is not absolute — a
    scheme-less value yields empty ``scheme``/``netloc`` from ``urlsplit``,
    which would otherwise reach the CSP as a meaningless ``://`` entry and
    silently break tile loading rather than failing at startup.
    """
    parts = urlsplit(style_url)
    if not parts.scheme or not parts.netloc:
        # SNOW-691: the message names the VALUE rather than one setting —
        # TERRAIN_CLASS_TILE_URL is a second caller (through
        # optional_basemap_origin), and naming OPENFREEMAP_STYLE_URL for a
        # bad class-tile template would send whoever hits this to the wrong
        # line of the wrong .env.
        raise ImproperlyConfigured(
            f"Tile/style URL {style_url!r} must be an absolute URL "
            f"(e.g. https://tiles.openfreemap.org/styles/liberty) — the CSP "
            f"origin is derived from it."
        )
    return f"{parts.scheme}://{parts.netloc}"


def optional_basemap_origin(tile_url: str) -> str | None:
    """Return ``basemap_origin(tile_url)``, or None when ``tile_url`` is empty.

    For a tile setting whose empty value means "feature off" (SNOW-978's
    ``TERRAIN_CLASS_TILE_URL``): ``basemap_origin("")`` raises, and an
    unset optional feature must not stop the settings module importing.
    A non-empty value is still held to ``basemap_origin``'s absolute-URL
    guard.
    """
    return basemap_origin(tile_url) if tile_url else None


# swisstopo serves its vector tiles from five numbered shards. The style
# JSON names only ``vectortiles.geo.admin.ch``; the ``tiles`` array inside
# each source's TileJSON is what fans out across these hosts, so nothing in
# the style URL or the catalogue above reveals them.
SWISSTOPO_TILE_SHARDS = [f"https://vectortiles{n}.geo.admin.ch" for n in range(5)]

# SNOW-1260: swisstopo's WMTS host, which serves the ski-touring routes
# raster (``ch.swisstopo-karto.skitouren``) the route draw mode overlays.
# Open government data under swisstopo's OGD terms: free, attribution
# required, and the map names swisstopo while the layer is shown.
SWISSTOPO_WMTS_ORIGIN = "https://wmts.geo.admin.ch"


def csp_defaults(
    tile_origin: str,
    *,
    terrain_class_origin: str | None = None,
    terrain_msa_origin: str | None = None,
    dem_origin: str = "https://tiles.mapterhorn.com",
    analytics_origin: str | None = None,
    site_origin: str | None = None,
) -> dict[str, list[str]]:
    """Return the baseline CSP directives, allowlisting ``tile_origin``.

    ``tile_origin`` is the basemap origin the map page fetches its style
    JSON and vector tiles from — the sole part of the policy that varies
    with the environment.

    ``terrain_class_origin`` (SNOW-978) is the origin serving the terrain
    filter's class tiles, which since SNOW-1073 also paint the map's slope
    layer. Keyword-only and defaulted so the direct callers in
    ``tests/test_csp.py`` need not pass it; ``None`` — the default, and what
    an unset ``TERRAIN_CLASS_TILE_URL`` produces — omits it. It is appended
    to BOTH ``connect-src`` and ``img-src``: the map's ``terrainfilter://``
    protocol handler ``fetch()``es each tile and decodes it with
    ``createImageBitmap``, and ``img-src`` is otherwise ``'self' data:``
    only. (SNOW-1073 removed ``slope_origin``, swisstopo's slope raster's
    WMTS origin, with the layer.)

    Args:
        tile_origin: ``scheme://host[:port]`` of the basemap tile origin.
        terrain_class_origin: ``scheme://host[:port]`` of the terrain-class
            tile origin, or None to leave it out of the policy.
        terrain_msa_origin: ``scheme://host[:port]`` of the "steepest ground
            within 40 m" tiles (SNOW-1728), fetched and decoded exactly as
            the class tiles are. None leaves it out, and one equal to
            ``terrain_class_origin`` is not listed twice.
        dem_origin: ``scheme://host[:port]`` of the 3-D map's elevation
            tiles (SNOW-1444), derived from ``MAP_3D_DEM_TILE_URL``. It
            defaults to Mapterhorn's, the setting's own default, so the
            direct callers in ``tests/test_csp.py`` need not pass it.
        analytics_origin: the fivebar origin (SNOW-1180), appended to
            ``script-src`` for its tag and ``connect-src`` for what the tag
            sends, or None — no FIVEBAR_DOMAIN — to leave it out.
        site_origin: Snowdesk's own origin (SNOW-1541), from
            ``SITE_BASE_URL``, appended to ``form-action``. The GPX
            Explorer's account menu posts its sign-out form from
            gpx.snowdesk.info to Snowdesk's origin, which ``'self'`` does not
            cover there. None leaves ``form-action`` at ``'self'`` alone.

    Returns:
        The CSP directive name → source-list mapping.

    """
    # SNOW-1728: production serves both tilesets from one host.
    terrain_origins = list(
        dict.fromkeys(o for o in (terrain_class_origin, terrain_msa_origin) if o)
    )
    return {
        "default-src": ["'none'"],
        "base-uri": ["'self'"],
        "form-action": ["'self'", *([site_origin] if site_origin else [])],
        "frame-ancestors": ["'none'"],
        "script-src": [
            "'self'",
            "{nonce}",
            # SNOW-1180: the fivebar tag's script, and (connect-src below)
            # where it sends pageviews. Absent unless FIVEBAR_DOMAIN is set.
            *([analytics_origin] if analytics_origin else []),
        ],
        # 'unsafe-inline' is required because (a) map.html uses inline style=""
        # attributes on legend swatches and the debug pill, and (b) map.js +
        # MapLibre GL set element.style programmatically, which CSP treats as
        # inline-style. Refactoring these into CSS classes is tracked as a
        # follow-up and is out of scope for the initial policy.
        "style-src": [
            "'self'",
            "'unsafe-inline'",
        ],
        # SNOW-978: the class tiles are decoded as images, so their origin
        # has to be here as well as in connect-src below.
        # The first-launch intro's weather clip (static/img/intro/weather.mp4).
        "media-src": ["'self'"],
        "img-src": [
            "'self'",
            "data:",
            *terrain_origins,
            # SNOW-1260: swisstopo's ski-touring routes, a raster overlay
            # the route draw mode shows under the line being drawn.
            SWISSTOPO_WMTS_ORIGIN,
        ],
        "font-src": ["'self'", "data:"],
        # MapLibre creates its tile-parser workers from blob: URLs; /sw.js is
        # our own service worker (served from /).
        "worker-src": ["'self'", "blob:"],
        # The winter map past the border fetches OpenFreeMap's style + vector
        # tiles from its origin via fetch() (SNOW-1460); derived from
        # OPENFREEMAP_STYLE_URL
        # (env-configurable, SNOW-242) so the two settings never drift. Leave
        # self in for XHRs issued against our own API endpoints.
        "connect-src": [
            "'self'",
            tile_origin,
            # swisstopo winter/light: the style JSON, sprite, glyphs and both
            # source TileJSONs come from the unsharded host, but the TileJSON
            # points the tiles themselves at five numbered shards —
            # vectortiles0…4.geo.admin.ch, for ch.swisstopo.base.vt and
            # ch.swisstopo.relief.vt alike. CSP has no host wildcard that
            # matches a subdomain prefix, so each shard is named. Confirmed
            # against the live TileJSONs (SNOW-833); re-check them if swisstopo
            # ever adds a shard, because a missing one is invisible while the
            # policy is report-only and blanks the basemap the moment it isn't.
            "https://vectortiles.geo.admin.ch",
            *SWISSTOPO_TILE_SHARDS,
            # Regional national basemaps: IGN Plan IGN (France) and
            # basemap.at (Austria) — style JSON, vector tiles, sprites, glyphs.
            "https://data.geopf.fr",
            "https://mapsneu.wien.gv.at",
            # SNOW-978: the terrain filter's class tiles, fetched by the
            # map's protocol handler. Absent while the setting is unset.
            # Env-derived like tile_origin above, so the setting and the
            # policy cannot drift.
            *terrain_origins,
            # SNOW-1260: MapLibre fetches raster tiles with fetch(), so the
            # ski-routes overlay's origin is here as well as in img-src.
            SWISSTOPO_WMTS_ORIGIN,
            # SNOW-1438: the 3D map's elevation tiles, fetched by
            # MapLibre's raster-dem source in /map/'s 3D view and
            # prefetched by its 3D roundel. SNOW-1444: derived from
            # MAP_3D_DEM_TILE_URL, so the setting and the policy cannot
            # drift when the URL moves to our own copy.
            dem_origin,
            # SNOW-1445: AWS's open Terrarium tiles, which the 3D view
            # falls back to when Mapterhorn fails.
            "https://s3.amazonaws.com",
            *([analytics_origin] if analytics_origin else []),
        ],
        "manifest-src": ["'self'"],
        "report-uri": ["{report_uri}"],
    }


OPENFREEMAP_STYLE_URL = config(
    "OPENFREEMAP_STYLE_URL",
    default="https://tiles.openfreemap.org/styles/liberty",
)
OPENFREEMAP_ORIGIN = basemap_origin(OPENFREEMAP_STYLE_URL)

# SNOW-1073 removed SLOPE_TILE_URL / SLOPE_TILE_ORIGIN, swisstopo's
# ``ch.swisstopo.hangneigung-ueber_30`` slope raster. The map's slope layer
# is painted from TERRAIN_CLASS_TILE_URL below now — see
# docs/decisions/slope-layer-is-painted-from-our-class-tiles.md.

# SNOW-917: the terrain HEIGHT tileset's origin — a 5 m Int16 grid in
# EPSG:3035, published by SNOW-908 from the snowdesk-tiles repo. It answers
# "how steep is the ground here" for one point, server side, where
# TERRAIN_CLASS_TILE_URL below is what the browser paints from.
#
# SNOW-1459: terrain/v2 (SNOW-1505) covers the Alps — swissALTI3D in
# Switzerland and Liechtenstein, our Mapterhorn copy clipped to the
# national surveys beyond — and its grid.json lists both sources, which
# track.terrain_sources ranks. v1 (Switzerland only) stays published, so a
# rollback points this back at it. Production reads it from the env.
#
# A BASE, NOT AN XYZ TEMPLATE, and the difference is deliberate.
# ``TERRAIN_CLASS_TILE_URL`` is handed verbatim to the browser, which
# substitutes the placeholders itself, so the template IS the setting.
# Django composes two different paths under this one — ``grid.json`` for
# the geometry and ``{x}/{y}.s16`` for a tile — so a template would have
# to be edited to reach the definition that describes it.
#
# NO CSP ENTRY, and it must not go through ``basemap_origin`` or
# ``csp_defaults``: nothing in a browser fetches this. Every request to it
# is a server-side ``requests.get`` from
# ``track.terrain``, which a page policy does not govern.
TERRAIN_TILE_BASE_URL = config(
    "TERRAIN_TILE_BASE_URL",
    default="https://tiles.snowdesk-data.info/terrain/v2",
)

# SNOW-994: the vector tiles a recorded route's lift rides are named from
# (apps/routes/services/lift_kinds.py) — swisstopo's base.vt inside
# Switzerland, OpenFreeMap's OpenMapTiles planet beyond it, read at z14 for
# their ``transportation`` layer. The swisstopo setting is a tile template;
# the OpenFreeMap one is its TileJSON, whose ``tiles`` entry names the
# current planet build. NO CSP ENTRY, for TERRAIN_TILE_BASE_URL's reason:
# only the server's task fetches them.
LIFT_TILES_SWISSTOPO_URL = config(
    "LIFT_TILES_SWISSTOPO_URL",
    default=(
        "https://vectortiles.geo.admin.ch/tiles/ch.swisstopo.base.vt/v1.0.0/"
        "{z}/{x}/{y}.pbf"
    ),
)
LIFT_TILES_OPENFREEMAP_TILEJSON = config(
    "LIFT_TILES_OPENFREEMAP_TILEJSON",
    default="https://tiles.openfreemap.org/planet",
)

CSP_ENABLED = False
CSP_REPORT_ONLY = True
# SNOW-978: the terrain filter's class tiles — an XYZ PNG template whose
# pixels carry height, aspect octant and 5° slope band (contract in
# docs/decisions/terrain-filter-is-class-tiles-filtered-on-device.md),
# published by the snowdesk-tiles repo (SNOW-987). It defaults to EMPTY,
# meaning "feature off": the layer, its menu row and its CSP entry are all
# absent until an operator sets it — and since SNOW-1073 that includes the
# map's slope layer, which is the filter's slope mode. That is also why the
# origin is derived only when it is set — ``basemap_origin("")`` raises.
#
# SNOW-1459: production points it at terrain-class/v3 (SNOW-1505), cut
# across the Alps from terrain/v2 above, whose reach the map reads from
# static/js/terrain_coverage.js:
# https://tiles.snowdesk-data.info/terrain-class/v3/{z}/{x}/{y}.png
# v1 (Switzerland only) stays published for a rollback.
#
# Local dev can point it at the DEBUG-only fixture mirror:
# http://localhost:3000/dev/terrain-class/v1/{z}/{x}/{y}.png
TERRAIN_CLASS_TILE_URL = config("TERRAIN_CLASS_TILE_URL", default="")
TERRAIN_CLASS_TILE_ORIGIN = optional_basemap_origin(TERRAIN_CLASS_TILE_URL)

# SNOW-1728: the steepest ground within 40 m, Swiss PNG tiles at z12-14
# (docs/decisions/msa40-is-a-separate-swiss-tileset.md). The SLABS risk
# classes read it on the map (in the browser), in the location sheet and on
# saved routes (on the server). EMPTY, the default, rates every surface by
# the slope under the point, which is also the rollback. After setting it,
# run ``backfill_route_slope_samples --commit`` to fill in saved routes.
# Production:
# https://tiles.snowdesk-data.info/terrain-msa/v1/{z}/{x}/{y}.png
TERRAIN_MSA_TILE_URL = config("TERRAIN_MSA_TILE_URL", default="")
TERRAIN_MSA_TILE_ORIGIN = optional_basemap_origin(TERRAIN_MSA_TILE_URL)

# SNOW-1444: the 3D map's elevation tiles, an XYZ Terrarium WebP
# template handed verbatim to the browser (static/js/map_3d_core.js's
# createDemLoader fetches it, falling back to AWS per tile). Production
# points it at our own versioned copy of Mapterhorn, clipped to the
# supported area: https://tiles.snowdesk-data.info/dem/<version>/{z}/{x}/{y}.webp.
# A seasonal refresh publishes a new <version> and changes this value; a
# rollback changes it back (docs/runbooks/self-hosted-tiles.md). The
# default stays Mapterhorn's public set so development and tests need no
# tile origin.
MAP_3D_DEM_TILE_URL = config(
    "MAP_3D_DEM_TILE_URL",
    default="https://tiles.mapterhorn.com/{z}/{x}/{y}.webp",
)
MAP_3D_DEM_TILE_ORIGIN = basemap_origin(MAP_3D_DEM_TILE_URL)

# Base URL used when building absolute links in emails sent outside a request
# context (e.g. from management commands or background tasks), and the
# origin the GPX Explorer's sign-out form posts to (SNOW-1541).
SITE_BASE_URL = config("SITE_BASE_URL", default="http://localhost:8000")

CSP_DEFAULTS = csp_defaults(
    OPENFREEMAP_ORIGIN,
    terrain_class_origin=TERRAIN_CLASS_TILE_ORIGIN,
    terrain_msa_origin=TERRAIN_MSA_TILE_ORIGIN,
    dem_origin=MAP_3D_DEM_TILE_ORIGIN,
    analytics_origin=(
        FIVEBAR_ORIGIN if FIVEBAR_DOMAIN or EXPLORER_FIVEBAR_DOMAIN else None
    ),
    site_origin=basemap_origin(SITE_BASE_URL),
)


# SNOW-1612: the admin's own host (``admin.snowdesk.info``), served
# config.admin_urls by apps.core.admin_host.AdminHostMiddleware. Empty — the
# default, and every dev/test run — leaves the admin at /admin/ on the main
# site. Set, the main site no longer mounts /admin/ at all. The host must
# also be in ALLOWED_HOSTS. See docs/decisions/the-admin-is-a-host-routed-app.md.
ADMIN_HOST = config("ADMIN_HOST", default="")


def _csp_filter_request(request):  # type: ignore[no-untyped-def]
    """Skip CSP header emission for the admin — see note above.

    The admin is ``/admin/`` on the main site, or every path on
    ``ADMIN_HOST`` once it is set (SNOW-1612). The host is read at call
    time, through ``is_admin_host``, so a test's override holds.
    """
    from apps.core.admin_host import is_admin_host

    if is_admin_host(request):
        return False
    return not request.path.startswith("/admin/")


CSP_FILTER_REQUEST_FUNC = _csp_filter_request


# ---------------------------------------------------------------------------
# WebAuthn / Passkeys (FIDO2)
# ---------------------------------------------------------------------------
# RP_ID must exactly match the domain served — e.g. "snowdesk.info".
# ORIGIN must be the full https:// origin — e.g. "https://snowdesk.info".
# Both default to localhost values so development works without extra config.

WEBAUTHN_RP_ID = config("WEBAUTHN_RP_ID", default="localhost")
WEBAUTHN_RP_NAME = config("WEBAUTHN_RP_NAME", default="Snowdesk")
WEBAUTHN_ORIGIN = config("WEBAUTHN_ORIGIN", default="http://localhost:8000")


# ---------------------------------------------------------------------------
# Feature flags (django-waffle)
# ---------------------------------------------------------------------------
# Server-side feature flagging via the ``waffle`` app. Flags target users
# (``superusers``, ``staff``, individual ``users``, ``groups``, percentages)
# and live in the DB; toggle them at ``/admin/waffle/flag/``. New flags are
# introduced by adding an entry to ``apps/core/fixtures/waffle_flags.json``
# and nothing else — ``sync_waffle_flags`` reconciles the DB to that
# manifest on every deploy, so a migration-seeded row would be created and
# then deleted in the same build (see ``docs/feature-flags.md``).
#
# ``WAFFLE_FLAG_DEFAULT = False`` — a flag with no DB row evaluates to off.
# This is the only safe default: a typo in a ``flag_is_active(...)`` call
# fails closed instead of silently exposing the gated code path.
#
# ``WAFFLE_CREATE_MISSING_FLAGS = False`` — looking up an unknown flag must
# not auto-create it. Flag rows are intentional configuration; we want them
# declared in the manifest so reviewers see them in the diff.

WAFFLE_FLAG_DEFAULT = False
WAFFLE_CREATE_MISSING_FLAGS = False


# ---------------------------------------------------------------------------
# Admin-managed site banners (django-persistent-messages)
# ---------------------------------------------------------------------------
# A named predicate a banner can target instead of a user or an auth Group:
# ``PersistentMessage.target_custom_group`` is validated against these keys
# in the model's ``clean()``, so an unknown name is an admin form error
# rather than a banner that quietly shows to nobody.
#
# Empty on purpose. Snowdesk's audiences are "everyone" and "signed in",
# both of which the package's own TargetType covers; a predicate here would
# be a third targeting mechanism with no caller. Add one when a banner
# genuinely needs an audience the model cannot express.
MESSAGE_CUSTOM_GROUPS: dict[str, object] = {}


# ---------------------------------------------------------------------------
# Account-access token
# ---------------------------------------------------------------------------
# Maximum age (in seconds) for account-access tokens verified by
# apps/accounts/services/token.py.  Defaults to 24 hours.

ACCOUNT_TOKEN_MAX_AGE = config("ACCOUNT_TOKEN_MAX_AGE", default=86400, cast=int)


# ---------------------------------------------------------------------------
# Favourites (SNOW-413)
# ---------------------------------------------------------------------------
# Maximum number of Favourite rows a single user may hold at once, enforced
# by apps.favourites.services.create_favourite.

FAVOURITES_MAX_PER_USER = config("FAVOURITES_MAX_PER_USER", default=25, cast=int)


# ---------------------------------------------------------------------------
# Routes (SNOW-685)
# ---------------------------------------------------------------------------
# Maximum number of Route rows a single user may hold at once, enforced by
# apps.routes.services.routes.create_route.

ROUTES_MAX_PER_USER = config("ROUTES_MAX_PER_USER", default=25, cast=int)

# Largest .gpx upload apps.routes.views.route_create will accept, in bytes.
# 5 MB is comfortably above a full-day 1 Hz recording (a 30,000-point track
# is roughly 3 MB of GPX) while keeping a hostile upload away from the XML
# parser. Django's DATA_UPLOAD_MAX_MEMORY_SIZE is a separate, larger backstop
# on the request body as a whole.

ROUTE_UPLOAD_MAX_BYTES = config(
    "ROUTE_UPLOAD_MAX_BYTES", default=5 * 1024 * 1024, cast=int
)

# SNOW-1733 retired ROUTE_SHARE_MAX_AGE_DAYS: a line's link never expires.

# ---------------------------------------------------------------------------
# GPX Explorer (SNOW-1540)
# ---------------------------------------------------------------------------
# EXPLORER_HOST is the host the explorer answers on (``gpx.snowdesk.info``);
# apps.explorer.middleware serves apps.explorer.urls to a request for it.
# Empty — the default, and every dev/test run — routes nothing, so the site
# behaves as it did. The host must also be in ALLOWED_HOSTS and, for the
# upload's POST, its origin in CSRF_TRUSTED_ORIGINS.
EXPLORER_HOST = config("EXPLORER_HOST", default="")

# EXPLORER_AT_PATH serves the explorer at /gpx/ on any host, for staging,
# which has no explorer host (config/settings/staging.py turns it on). Off
# here and in production.
EXPLORER_AT_PATH = config("EXPLORER_AT_PATH", default=False, cast=bool)

# ---------------------------------------------------------------------------
# Weather page (SNOW-1655, SNOW-1707)
# ---------------------------------------------------------------------------
# WEATHER_HOST is the weather page's first host (``weather.snowdesk.info``).
# With WEATHER_SITE_AT_PATH off, apps.weather_site.middleware serves
# apps.weather_site.urls to a request for it; with it on, the host answers a
# 301 to the same path under SITE_BASE_URL/weather/, except its robots.txt.
# Empty, the default, routes nothing. The host must also be in ALLOWED_HOSTS.
WEATHER_HOST = config("WEATHER_HOST", default="")

# WEATHER_SITE_AT_PATH serves the page at /weather/ on any host
# (config/settings/production.py turns it on, and staging inherits it).
WEATHER_SITE_AT_PATH = config("WEATHER_SITE_AT_PATH", default=False, cast=bool)

# Largest file the explorer will analyse, in bytes, on its own or unpacked
# from a zip; larger gets a 413. The
# same 5 MB as ROUTE_UPLOAD_MAX_BYTES, for the same reason, but its own
# setting so the public, signed-out page can be tuned on its own.
EXPLORER_UPLOAD_MAX_BYTES = config(
    "EXPLORER_UPLOAD_MAX_BYTES", default=5 * 1024 * 1024, cast=int
)

# How far a climb or descent must go up or down, in metres, to be a leg of
# its own on the explorer; a smaller one joins its neighbour
# (apps.explorer.services.legs.simplify). Hugo, 23 Nov 2026: configurable.
EXPLORER_MIN_LEG_HEIGHT_M = config(
    "EXPLORER_MIN_LEG_HEIGHT_M", default=25.0, cast=float
)

# EXPLORER_FIVEBAR_DOMAIN, the explorer's fivebar site, is with FIVEBAR_DOMAIN
# above: the CSP admits fivebar for either.

# How many pending (followed-but-unclaimed) share tokens one session may
# hold. The list lives in request.session, which is a database row keyed by
# the session cookie, so it is bounded for the same reason any per-session
# list is: an unbounded one grows the session row on every share link a
# visitor follows. Five is more pending shares than anyone accumulates
# in one browsing session — the ordinary count is one, followed and claimed
# in the same minute — and the oldest is dropped rather than the newest
# refused, because the link just followed is the one the visitor means.

ROUTE_SHARE_MAX_PENDING = config("ROUTE_SHARE_MAX_PENDING", default=5, cast=int)

# SNOW-1542: how long a route carried over from the GPX Explorer waits in
# the session for its Save, in seconds. The parsed track (never the file)
# sits in request.session until the visitor saves it or opens another; an
# hour covers a sign-in round trip, magic link included, and keeps a track
# nobody saves from lingering. See
# docs/decisions/a-pending-upload-lives-in-the-session.md.

ROUTE_UPLOAD_PENDING_MAX_AGE_S = config(
    "ROUTE_UPLOAD_PENDING_MAX_AGE_S", default=3600, cast=int
)


# ---------------------------------------------------------------------------
# Trips (SNOW-819)
# ---------------------------------------------------------------------------
# SNOW-1737 removed TRIPS_MAX_PER_USER: a user may organise any number of
# trips. See docs/decisions/a-trip-is-a-day-a-route-is-a-line.md.
#
# SNOW-821 — trip sharing. SNOW-1584 removed TRIP_SHARE_MAX_AGE_DAYS: a trip's
# link now lasts until the end of the day after the trip (or 24 hours from a
# share made on the day or later), a fixed rule in
# apps.trips.services.shares.share_expiry_for with nothing left to configure.


# ---------------------------------------------------------------------------
# Offline download areas (SNOW-749)
# ---------------------------------------------------------------------------
# Maximum number of DownloadArea rows a single user may hold at once,
# enforced by apps.downloads.views.area_sync.
#
# Comfortably above what a device could hold: the per-run download ceiling is
# 200 MB (basemap_download_core.js's DOWNLOAD_CEILING_MB) and the largest
# offerable standing budget is a few times that, so a real user runs out of
# disk long before they run out of rows. The cap is here to bound a scripted
# client, not to ration a legitimate one — a user who has genuinely
# downloaded areas across several devices should never meet it.

DOWNLOAD_AREAS_MAX_PER_USER = config(
    "DOWNLOAD_AREAS_MAX_PER_USER", default=100, cast=int
)


# ---------------------------------------------------------------------------
# Field observations (SNOW-508)
# ---------------------------------------------------------------------------
# Radius, in kilometres, used by FieldObservation.objects.counts_near_point_for_day
# to scope reports to "near" a point (e.g. a resort). Configurable so the
# radius can be tightened without a code change.

FIELD_OBSERVATION_RADIUS_KM = config(
    "FIELD_OBSERVATION_RADIUS_KM", default=10.0, cast=float
)

# SITE_BASE_URL is defined above the CSP block (SNOW-1541), because the
# policy's form-action names its origin.

# Human-readable site name — used in structured data (JSON-LD), email
# subjects, and any other context that needs the brand string.
SITE_NAME = "Snowdesk"

# SNOW-399: environment label used to make a staging PWA install visibly
# distinct from a production one — different app name, theme colour, and
# icon set so the two home-screen icons can be told apart at a glance.
# Anything other than "production" is treated as a non-production install
# by the PWA manifest view (``apps.public.views.serve_manifest``) and the site
# ``<head>`` (``apps/public/templates/public/base.html``).
SITE_ENVIRONMENT = config("SITE_ENVIRONMENT", default="production")

# ---------------------------------------------------------------------------
# Error tracking (Sentry) — SNOW-1181
# ---------------------------------------------------------------------------
# Empty — the default, and every dev/test run — leaves the SDK
# uninitialised. Set on Render to the project's DSN (sentry.io EU region to
# start; any Sentry-compatible host is a DSN change). Events are labelled
# with SITE_ENVIRONMENT and RELEASE_VERSION, so production and staging can
# share one project. What is and is not sent: apps/core/sentry.py.
SENTRY_DSN = config("SENTRY_DSN", default="")
SENTRY_ENABLED = init_sentry(SENTRY_DSN, SITE_ENVIRONMENT, RELEASE_VERSION)

# SNOW-729: read-only production DSN, used only by `bin/sync-staging-data`
# to refresh staging's bulletins and resorts.
#
# Nothing in Django connects to it — the script drives pg_dump/psql and reads
# the variable from the environment itself (SNOW-736 removed the second
# DATABASES alias that used to exist for an ORM-based copy). It is declared
# here so it still resolves under every settings module, is shape-checked at
# deploy time by the SETTINGS_SPEC validator, and appears — redacted — in
# `manage.py dump_settings`.
PRODUCTION_DATABASE_URL = config("PRODUCTION_DATABASE_URL", default="")

# The production data feed, read by `pull_production_data` (SNOW-1197).
# A CLIENT's settings: the feed's base URL on the serving environment (e.g.
# https://snowdesk.info/api/data/v1/) and the client-credentials pair of the
# service client created for this environment in that environment's admin.
# Empty on production, which serves the feed and never pulls from it.
DATA_FEED_URL = config("DATA_FEED_URL", default="")
DATA_FEED_CLIENT_ID = config("DATA_FEED_CLIENT_ID", default="")
DATA_FEED_CLIENT_SECRET = config("DATA_FEED_CLIENT_SECRET", default="")
# Or a bearer token minted on the serving environment with `mint_feed_token`
# (SNOW-1254), which takes the place of the pair above. It is how a cloud dev
# environment is granted the feed: read-only, expiring, revocable on its own.
DATA_FEED_TOKEN = config("DATA_FEED_TOKEN", default="")
# A token minted for /api/data/v2/ (`mint_feed_token --resource .../v2/`),
# which `pull_reference_data` reads (SNOW-1272). A token is bound to its URL
# prefix, so a v1 token cannot open v2; with the client-credentials pair the
# client asks for a v2 token itself and needs none of this.
DATA_FEED_V2_TOKEN = config("DATA_FEED_V2_TOKEN", default="")

# django.contrib.sites — required by django.contrib.sitemaps (SNOW-218).
# 1 is the "example.com" row the sites migration creates, and nothing
# public reads its domain: the sitemap and the feeds build absolute URLs
# from SITE_BASE_URL (SNOW-1175 — the row was never edited, so until then
# every sitemap URL was on example.com).
SITE_ID = 1

# ---------------------------------------------------------------------------
# django-tasks background task queue
# ---------------------------------------------------------------------------
# Base default: ImmediateBackend — tasks run synchronously in the same process.
# This is a safe fallback (email is sent, just not off-thread) that prevents
# silent message loss if a deployment forgets to override to DatabaseBackend.
# development.py also sets ImmediateBackend explicitly (inline send into Mailpit).
# production.py overrides this to DatabaseBackend for durability + off-thread
# dispatch (requires a Render Background Worker running ``db_worker``).

TASKS = {
    "default": {
        "BACKEND": "django_tasks.backends.immediate.ImmediateBackend",
    }
}


# ---------------------------------------------------------------------------
# Email — SMTP everywhere.  Dev uses Mailpit (localhost:1025, no auth, no
# TLS); prod uses Resend's SMTP relay (smtp.resend.com:587, STARTTLS).
#
# Django 6.1 deprecated the flat EMAIL_HOST/EMAIL_PORT/… settings in favour
# of MAILERS: they are removed in Django 2028, and defining them alongside
# MAILERS is an error. The environment variables keep their EMAIL_* names, so
# no service's configuration changes. They are read into SMTP_* settings
# first, rather than straight into the dict, so apps.core.settings_spec can
# still validate and dump them — and because the test runner replaces MAILERS
# wholesale with a locmem backend that carries no OPTIONS.
# ---------------------------------------------------------------------------

SMTP_HOST = config("EMAIL_HOST", default="localhost")
SMTP_PORT = config("EMAIL_PORT", default=1025, cast=int)
SMTP_USERNAME = config("EMAIL_HOST_USER", default="")
SMTP_PASSWORD = config("EMAIL_HOST_PASSWORD", default="")
SMTP_USE_TLS = config("EMAIL_USE_TLS", default=False, cast=bool)

MAILERS = {
    "default": {
        "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
        "OPTIONS": {
            "host": SMTP_HOST,
            "port": SMTP_PORT,
            "username": SMTP_USERNAME,
            "password": SMTP_PASSWORD,
            "use_tls": SMTP_USE_TLS,
            # Seconds. Django's default waits for ever, and an admin action
            # or staging sends inside a request.
            "timeout": 15,
        },
    }
}

DEFAULT_FROM_EMAIL = config("DEFAULT_FROM_EMAIL", default="noreply@mail.snowdesk.info")

# The sender of ``mail_admins``. Django's default, root@localhost, is refused
# by Resend, so no admin alert could be delivered.
SERVER_EMAIL = DEFAULT_FROM_EMAIL

# SNOW-1327: bulletin alerts go from their own address, so a person can
# filter them, and so a complaint about an alert never lands on the address
# that carries sign-in links. Its domain must pass SPF/DKIM/DMARC alongside
# DEFAULT_FROM_EMAIL's before the first send (docs/alerts.md).
ALERTS_FROM_EMAIL = config(
    "ALERTS_FROM_EMAIL", default="Snowdesk alerts <alerts@mail.snowdesk.info>"
)

# SNOW-1503: where each message sent from /feedback/ is emailed, with
# Reply-To set to the sender. Empty (the default) sends nothing: the
# message is stored and read in the admin.
FEEDBACK_NOTIFY_EMAIL = config("FEEDBACK_NOTIFY_EMAIL", default="")

# SNOW-1503: the Reply-To on bulletin alert emails, so replying to an alert
# is feedback too (feedback@snowdesk.info in production). Empty adds none.
ALERTS_REPLY_TO_EMAIL = config("ALERTS_REPLY_TO_EMAIL", default="")

# SNOW-1631: who ``mail_admins`` reaches — the social briefing's failure and
# token warnings. Comma-separated addresses; empty (the default) sends none.
# Nothing in LOGGING mails admins, so setting it adds no error emails.
ADMINS = [
    address.strip().lower()
    for address in config("ADMINS", default="", cast=Csv())
    if address.strip()
]

# ---------------------------------------------------------------------------
# Social briefing publishing (SNOW-1631)
# ---------------------------------------------------------------------------
# The daily carousel posts to Instagram and the Facebook Page through Meta's
# Graph API (apps/social/services/meta.py). Every value is empty by default:
# with any of the first three empty, every social command exits non-zero
# with a message naming it, and nothing is posted. See docs/deployment.md.
META_PAGE_ID = config("META_PAGE_ID", default="")
META_IG_USER_ID = config("META_IG_USER_ID", default="")
META_PAGE_TOKEN = config("META_PAGE_TOKEN", default="")
META_GRAPH_VERSION = config("META_GRAPH_VERSION", default="v26.0")
# The bearer token GitHub Actions' render job presents to /api/social/. Empty
# refuses every call.
SOCIAL_RENDER_TOKEN = config("SOCIAL_RENDER_TOKEN", default="")
# The public origin of the R2 bucket snowdesk-social; a "ready" callback's
# image URLs must start with it. Empty accepts any https URL.
SOCIAL_IMAGE_BASE_URL = config("SOCIAL_IMAGE_BASE_URL", default="")
# SNOW-1647: a fine-grained GitHub token (Actions: read and write, this
# repository only) with which prepare and Re-render start the render job at
# once, rather than waiting for its cron, which GitHub runs hours late. Only
# production dispatches; there, empty mails admins that it could not.
SOCIAL_RENDER_DISPATCH_TOKEN = config("SOCIAL_RENDER_DISPATCH_TOKEN", default="")
SOCIAL_RENDER_REPO = config(
    "SOCIAL_RENDER_REPO", default="hugorodgerbrown/snowdesk-data-pipeline"
)
# The staff page (/_social/) shows the uploaded slides as thumbnails, so the
# bucket's origin joins img-src when it is set.
if SOCIAL_IMAGE_BASE_URL:
    CSP_DEFAULTS["img-src"].append(basemap_origin(SOCIAL_IMAGE_BASE_URL))

# ---------------------------------------------------------------------------
# Map — basemap style JSON URL consumed by MapLibre on /map/
# ---------------------------------------------------------------------------
# Changing basemap is a rare, deliberate event, so the vendor URLs live
# in this catalogue and the env picks a key rather than a raw URL. The
# resolved catalogue is passed through ``apps.public.views.map_view`` context
# and rendered as one ``<button data-basemap-key data-basemap-url>`` per
# style inside the ``#basemap-menu`` popover (SNOW-58); the env-resolved
# default key is rendered as ``data-default-basemap-key`` on ``#map``.
# ``static/js/map.js`` reads the catalogue from the menu's DOM at boot and
# resolves the active style from localStorage × the default key. To add a
# candidate: drop a new ``{key: url}`` entry here and set ``BASEMAP=<key>``
# in ``.env``. An unknown key raises at startup.
# SNOW-1615 retired ``openfreemap_liberty`` as a choice: the winter map
# draws France, Austria and Italy itself, from OpenFreeMap's tiles
# (``OPENFREEMAP_STYLE_URL``, still the data source past the border). A
# device that stored it falls back to the default; setting ``BASEMAP`` to
# it now fails the boot below.

BASEMAP_STYLES = {
    "swisstopo_winter": (
        "https://vectortiles.geo.admin.ch/styles/"
        "ch.swisstopo.basemap-winter.vt/style.json"
    ),
    "swisstopo_light": (
        "https://vectortiles.geo.admin.ch/styles/"
        "ch.swisstopo.lightbasemap.vt/style.json"
    ),
    # Regional national basemaps — a per-country equivalent to the
    # swisstopo styles (which cover CH only). Both are self-contained
    # MapLibre v8 style JSONs (absolute sprite/glyph URLs), free and
    # token-less. Coverage is national — outside their country they render
    # blank, so they are a comparison aid beside the winter map, which draws
    # all four countries. IGN "Plan IGN" covers France; basemap.at covers
    # Austria.
    # Italy (South Tyrol / Trentino) publishes only raster WMTS, which needs a
    # hand-built style object rather than a URL, so it is not included here.
    "ign_plan": (
        "https://data.geopf.fr/annexes/ressources/vectorTiles/styles/"
        "PLAN.IGN/standard.json"
    ),
    "basemap_at": "https://mapsneu.wien.gv.at/basemapvectorneu/root.json",
}

# SNOW-891: the ground each basemap actually draws, as EAWS country codes.
# The EAWS boundary outlines (Major / Minor / Micro) follow this rather than
# the layers menu's Bulletins rows — a national style renders blank past its
# own border, so outlines beyond it delineate ground the tiles do not cover.
# The Bulletins rows keep filtering the bulletin DATA, which is a separate
# question: someone on the Swiss basemap may still follow ALBINA.
#
# Every ``BASEMAP_STYLES`` key must appear here and every code must be one of
# the four countries the map carries, both checked at import below — a new
# basemap that forgets its coverage fails the boot rather than silently
# drawing no outlines, which is the bug this ticket fixed.
BASEMAP_COUNTRIES = {
    # The winter map's national coverage: what the offline downloads save
    # swisstopo for. Its outlines follow the ground it draws on screen, all
    # four countries (``_basemaps_for_picker`` in apps/map/views.py).
    "swisstopo_winter": ("ch",),
    "swisstopo_light": ("ch",),
    "ign_plan": ("fr",),
    "basemap_at": ("at",),
}

# The countries the map carries geometry for — the same four
# ``COUNTRY_KEYS`` in static/js/map_state.js lists. Italy has no national
# basemap of its own (see BASEMAP_STYLES above), so it is drawn only by the
# winter map past the border.
MAP_COUNTRY_CODES = ("ch", "fr", "at", "it")

_uncovered_basemaps = sorted(set(BASEMAP_STYLES) - set(BASEMAP_COUNTRIES))
if _uncovered_basemaps:
    raise ImproperlyConfigured(
        f"BASEMAP_COUNTRIES is missing {_uncovered_basemaps}. Every basemap "
        f"must declare the country codes it draws, or its EAWS boundary "
        f"outlines cannot be scoped to what the tiles cover."
    )

_unknown_basemap_countries = sorted(
    {
        code
        for codes in BASEMAP_COUNTRIES.values()
        for code in codes
        if code not in MAP_COUNTRY_CODES
    }
)
if _unknown_basemap_countries:
    raise ImproperlyConfigured(
        f"BASEMAP_COUNTRIES names {_unknown_basemap_countries}, which are not "
        f"countries the map carries. Valid codes: {list(MAP_COUNTRY_CODES)}"
    )

BASEMAP = config("BASEMAP", default="swisstopo_winter")

# SNOW-791: which drawing of the weather icons to serve. Snowdesk draws its
# own (bin/build-weather-icons) and that is the default; the other sets are
# kept for comparison at /_icon-sets/. See apps/weather/icon_sets.py for the
# registry and why every set shares one filename scheme. In DEBUG a
# ``?icons=<name>`` query parameter overrides this for the session, so the
# sets can be flipped against real data without a restart.
WEATHER_ICON_SET = config("WEATHER_ICON_SET", default="snowdesk")

try:
    BASEMAP_STYLE_URL = BASEMAP_STYLES[BASEMAP]
except KeyError as exc:
    raise ImproperlyConfigured(
        f"BASEMAP={BASEMAP!r} is not a known basemap. "
        f"Valid keys: {sorted(BASEMAP_STYLES)}"
    ) from exc

# Origin of the basemap the map page loads by default, for the <link
# rel="preconnect"> in home.html. Derived with the same callable the CSP uses
# so the hint and the policy cannot name different hosts.
#
# The active basemap, not OPENFREEMAP_STYLE_URL: a BASEMAP= override points
# first paint at swisstopo or IGN instead, and preconnecting to a host the
# page never contacts would open a connection to nothing. A visitor who has
# since picked a different basemap does get the wrong hint — that choice lives
# in localStorage and cannot be known server-side — which costs one unused
# socket, not correctness.
BASEMAP_ORIGIN = basemap_origin(BASEMAP_STYLE_URL)

# ---------------------------------------------------------------------------
# Map — what a first-time visitor sees on the map page (SNOW-872)
# ---------------------------------------------------------------------------
# Three more opening-view defaults, following ``BASEMAP`` above exactly: a
# catalogue in code, an env var that picks from it, a hard failure at import
# on anything the catalogue does not name, and the resolved value rendered as
# a ``data-`` attribute on ``#map`` for ``static/js/map.js`` to read.
#
# Before this they were hardcoded in FOUR places that had to agree by hand —
# ``map.js``'s boot IIFE, the same seed repeated in its ``styledata`` handler
# after a basemap swap, ``map_season_ribbon.js``, and the ``aria-checked``
# literals in ``_map_embed.html`` — so the opening view could not vary by
# environment and changing it meant editing three JavaScript files and a
# template. TODAY'S VALUES ARE THE DEFAULTS here, so nothing changed on
# merge; only the ability to override did.
#
# A default is a starting point, never an override: every one of these is
# read only when the device has no stored preference under the matching
# ``snowdesk.map.overlay.*`` key, so a returning visitor keeps whatever they
# last chose.

# The layers menu's "Bulletins" section lists PROVIDERS, so the env names
# providers too — ``MAP_DEFAULT_PROVIDERS=slf,albina`` is what an operator
# means. Each maps to the overlay key the DOM already keys off; the
# overlay-key → country-code routing stays where it already lives, in
# ``COUNTRY_GROUPS`` (static/js/map_state.js), because ALBINA publishes for
# two countries and a second copy of that mapping here would be the drift
# tests/map/test_map_country_groups.py exists to prevent.
MAP_BULLETIN_PROVIDERS = {
    "slf": "country.ch",
    "meteofrance": "country.fr",
    "albina": "country.albina",
}

# Which providers' bulletins are painted on a first visit. Default: SLF
# alone, the map's opening view since SNOW-172. Empty is legal and means an
# uncoloured map — a deliberate configuration, not a mistake, for an
# environment that wants the visitor to choose first.
MAP_DEFAULT_PROVIDERS = config("MAP_DEFAULT_PROVIDERS", default="slf", cast=Csv())

_unknown_providers = sorted(set(MAP_DEFAULT_PROVIDERS) - set(MAP_BULLETIN_PROVIDERS))
if _unknown_providers:
    raise ImproperlyConfigured(
        f"MAP_DEFAULT_PROVIDERS names {_unknown_providers}, which are not "
        f"known bulletin providers. Valid keys: {sorted(MAP_BULLETIN_PROVIDERS)} "
        f"(or empty for no bulletins)."
    )

# The overlay keys the page renders, derived from the provider names the way
# ``BASEMAP_STYLE_URL`` is derived from ``BASEMAP``.
MAP_DEFAULT_OVERLAYS = [MAP_BULLETIN_PROVIDERS[p] for p in MAP_DEFAULT_PROVIDERS]

# The EAWS boundary tiers, by the keys every consumer of the DOM contract
# uses: l1 = Major, l2 = Minor, l4 = Micro. At most ONE is on at a time
# (the menu's rows are independent, but the opening view names a single
# tier), so this is a single value rather than a list.
MAP_BOUNDARY_TIERS = ("l1", "l2", "l4")

# Which boundary tier is drawn on a first visit. Default: ``l4``, the micro
# regions the choropleth is painted onto. Empty is legal and means no
# boundary at all.
MAP_DEFAULT_BOUNDARY = config("MAP_DEFAULT_BOUNDARY", default="l4")

if MAP_DEFAULT_BOUNDARY and MAP_DEFAULT_BOUNDARY not in MAP_BOUNDARY_TIERS:
    raise ImproperlyConfigured(
        f"MAP_DEFAULT_BOUNDARY={MAP_DEFAULT_BOUNDARY!r} is not a known "
        f"boundary tier. Valid keys: {sorted(MAP_BOUNDARY_TIERS)} "
        f"(or empty for no boundary)."
    )

# The five opacity steps the Bulletins control offers. A deliberate second
# copy of ``STEPS`` in static/js/layer_visibility_core.js, and it earns its
# place by failing the deploy on a value off the scale rather than letting
# ``nearestStep`` silently snap 0.37 to 0.25 — an operator who set a value
# the map then ignored would have no way to tell. The copy is guarded by a
# parity test (tests/map/test_map_defaults.py).
MAP_OPACITY_STEPS = (0.0, 0.25, 0.5, 0.75, 1.0)

# How strongly the danger choropleth is painted on a first visit. Default:
# 0.5, the middle step. 0.0 is the off position — the map draws boundaries
# with no danger colour in them.
MAP_DEFAULT_OPACITY_STEP = config("MAP_DEFAULT_OPACITY_STEP", default=0.5, cast=float)

if MAP_DEFAULT_OPACITY_STEP not in MAP_OPACITY_STEPS:
    raise ImproperlyConfigured(
        f"MAP_DEFAULT_OPACITY_STEP={MAP_DEFAULT_OPACITY_STEP!r} is not one of "
        f"the map's opacity steps. Valid values: {list(MAP_OPACITY_STEPS)}"
    )

# SNOW-1529: how SLF's sub-level dots (3-, 3+) are drawn over the danger
# fill. The dots are the neighbouring level's full EAWS colour, so they are
# painted at a FRACTION of the fill's strength: 0.25 means a quarter of the
# Bulletin opacity step (Hugo, 19 Nov 2026; at the fill's own strength a 3+
# read as a 4). The RADIUS is in CSS pixels; the dots sit on an 8px lattice,
# two to a cell, and a radius over 2 would run each dot into its neighbour.
# See docs/decisions/sub-levels-are-dots-on-the-map.md.
MAP_SUBLEVEL_DOT_FRACTION = config(
    "MAP_SUBLEVEL_DOT_FRACTION", default=0.25, cast=float
)
MAP_SUBLEVEL_DOT_RADIUS = config("MAP_SUBLEVEL_DOT_RADIUS", default=1.25, cast=float)

if not 0 < MAP_SUBLEVEL_DOT_FRACTION <= 1:
    raise ImproperlyConfigured(
        f"MAP_SUBLEVEL_DOT_FRACTION={MAP_SUBLEVEL_DOT_FRACTION!r} must be above 0 "
        "and at most 1: a share of the fill's strength."
    )
if not 0.5 <= MAP_SUBLEVEL_DOT_RADIUS <= 2:
    raise ImproperlyConfigured(
        f"MAP_SUBLEVEL_DOT_RADIUS={MAP_SUBLEVEL_DOT_RADIUS!r} must be from 0.5 to 2 "
        "CSS pixels: smaller vanishes, larger runs into the next dot."
    )

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "{asctime} {levelname} {name} {process:d} {thread:d} {message}",
            "style": "{",
        },
        "simple": {
            "format": "{asctime} {levelname} {name} {message}",
            "style": "{",
        },
    },
    "filters": {
        "require_debug_true": {
            "()": "django.utils.log.RequireDebugTrue",
        },
        "require_debug_false": {
            "()": "django.utils.log.RequireDebugFalse",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "simple",
        },
        "file_django": {
            "class": "logging.handlers.RotatingFileHandler",
            "filename": LOGS_DIR / "django.log",
            "maxBytes": 10 * 1024 * 1024,  # 10 MB
            "backupCount": 5,
            "formatter": "verbose",
        },
        "file_pipeline": {
            "class": "logging.handlers.RotatingFileHandler",
            "filename": LOGS_DIR / "pipeline.log",
            "maxBytes": 10 * 1024 * 1024,  # 10 MB
            "backupCount": 5,
            "formatter": "verbose",
        },
        "file_errors": {
            "class": "logging.handlers.RotatingFileHandler",
            "filename": LOGS_DIR / "errors.log",
            "maxBytes": 10 * 1024 * 1024,  # 10 MB
            "backupCount": 5,
            "formatter": "verbose",
            "level": "ERROR",
        },
    },
    "loggers": {
        "django": {
            "handlers": ["console", "file_django"],
            "level": "INFO",
            "propagate": False,
        },
        "django.request": {
            "handlers": ["file_errors", "console"],
            "level": "ERROR",
            "propagate": False,
        },
        "apps.core": {
            "handlers": ["console", "file_pipeline", "file_errors"],
            "level": "DEBUG",
            "propagate": False,
        },
        "apps.regions": {
            "handlers": ["console", "file_pipeline", "file_errors"],
            "level": "DEBUG",
            "propagate": False,
        },
        "apps.bulletins": {
            "handlers": ["console", "file_pipeline", "file_errors"],
            "level": "DEBUG",
            "propagate": False,
        },
        # SNOW-1248: the providers' normalisation moved here from
        # apps.bulletins, so its lines keep going to the pipeline log.
        "apps.ingest": {
            "handlers": ["console", "file_pipeline", "file_errors"],
            "level": "DEBUG",
            "propagate": False,
        },
        "apps.accounts": {
            "handlers": ["console", "file_pipeline", "file_errors"],
            "level": "DEBUG",
            "propagate": False,
        },
        # SNOW-1182: the telemetry.client / telemetry.signal lines are the
        # only record of the PWA ops events now that PostHog is gone, and
        # most are INFO, which the WARNING root would drop.
        "apps.analytics": {
            "handlers": ["console", "file_errors"],
            "level": "INFO",
            "propagate": False,
        },
        # Python `warnings.warn(...)` calls are routed here via
        # `logging.captureWarnings(True)` below, so DeprecationWarning and
        # friends land in errors.log alongside everything else.
        "py.warnings": {
            "handlers": ["console", "file_errors"],
            "level": "WARNING",
            "propagate": False,
        },
    },
    "root": {
        "handlers": ["console", "file_errors"],
        "level": "WARNING",
    },
}

logging.captureWarnings(True)


# ---------------------------------------------------------------------------
# OAuth 2.1 for the MCP endpoints (mcp-auth, SNOW-1193)
# ---------------------------------------------------------------------------
# The django-oauth-toolkit preset every Titan project shares: one-hour access
# tokens, thirty-day rotating refresh tokens, PKCE S256, hashed storage,
# DCR and client metadata documents. docs/oauth.md has the flow.
OAUTH2_PROVIDER = oauth2_settings(
    resource_name="Snowdesk",
    # SNOW-1776: the public catalogue's find_trip_options and my_trips read the
    # user's own routes and trips on this scope, so the description says so.
    scope_description=(
        "Read avalanche bulletins, danger ratings, resorts and your saved routes "
        "and trips as you"
    ),
)
# The data feed's scope (SNOW-1197). Held only by the client-credentials
# tokens of service clients — apps.data_feed.auth refuses it on any other
# token — so it never appears on a person's consent page in practice.
OAUTH2_PROVIDER["SCOPES"] = OAUTH2_PROVIDER["SCOPES"] | {
    "data": "Read the production data feed (service clients only)",
    # SNOW-1512: planning a trip through Claude writes. A client asks for it
    # beside ``mcp``; DEFAULT_SCOPES stays ["mcp"], so a connection that does
    # not ask is read-only, and the trip writes refuse it
    # (apps.mcp_server.tools.ToolSpec.required_scope). Listed in the
    # metadata's scopes_supported, which DOT derives from this dict.
    "trips": "Create and change trips",
}
MCP_AUTH = {
    # A verified account, checked at consent and on every MCP call.
    "CAN_CONNECT": "apps.oauth.policy.verified_account",
    # The site CSP is django-csp-plus middleware, which the consent view's
    # csp_override cannot widen; its form-action 'self' would block the 302
    # after Allow. A meta-refresh page is a navigation, not a form submission.
    "CONSENT_RETURN": "page",
    # SNOW-1606: ChatGPT connects too. mcp-auth allows only Claude's and
    # loopback callbacks by default, so ChatGPT's authorize request
    # (redirect_uri https://chatgpt.com/connector_platform_oauth_redirect)
    # was refused with a 403. These are mcp-auth's own opt-in patterns,
    # host-wide on chatgpt.com and platform.openai.com.
    "REDIRECT_URI_PATTERNS": [
        *DEFAULT_REDIRECT_URI_PATTERNS,
        *CHATGPT_REDIRECT_URI_PATTERNS,
    ],
    "CONSENT_FORM_ACTION": [
        *DEFAULT_CONSENT_FORM_ACTION,
        "https://chatgpt.com",
        "https://platform.openai.com",
    ],
}
# Where DOT's consent view (and any login_required view) sends a visitor who
# is not signed in; sign-in returns them through ?next=.
LOGIN_URL = "accounts:sign_in"
