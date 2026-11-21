"""
apps/public/context_processors.py — Template context processors for the public site.

Exposes site-level settings as template variables so templates can build
absolute URLs without view-layer boilerplate, names the CSRF cookie for the
scripts that read it, and injects PWA version
metadata so ``static/js/pwa_version_check.js`` can compare the served
version against the server's declared min-version verdict.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import waffle
from django.conf import settings
from django.utils.functional import SimpleLazyObject

from apps.accounts.push_config import VAPID_PUBLIC_KEY
from apps.bulletins.services.alerts import account_places
from apps.core.sw_shell import served_cache_version
from apps.public.banners import banners_for_request, dismiss_url_for, kind_for
from apps.public.release import release_label
from apps.public.site_environment import PWAEnvironmentIdentity

if TYPE_CHECKING:
    from django.http import HttpRequest


def site_base_url(request: HttpRequest) -> dict[str, Any]:
    """
    Inject ``SITE_BASE_URL`` into every template context.

    Reads ``settings.SITE_BASE_URL`` (configured via ``.env`` / python-decouple,
    defaulting to ``"http://localhost:8000"`` in development) and exposes it as
    ``{{ SITE_BASE_URL }}`` so templates can build absolute URLs for OG/Twitter
    meta tags and other contexts that require a fully-qualified base URL.

    The trailing slash is stripped so templates can concatenate directly:
    ``{{ SITE_BASE_URL }}{% static 'social/og-default.png' %}`` produces a
    well-formed absolute URL without a double slash.

    Args:
        request: The incoming HTTP request (unused — value comes from settings).

    Returns:
        ``{"SITE_BASE_URL": str}`` with the base URL, trailing-slash stripped.

    """
    return {"SITE_BASE_URL": settings.SITE_BASE_URL.rstrip("/")}


def csrf_cookie_name(request: HttpRequest) -> dict[str, Any]:
    """
    Inject the CSRF cookie's name into every template context (SNOW-1541).

    The cookie is ``snowdesk_csrftoken`` rather than Django's ``csrftoken``,
    and staging's is named apart from production's, so a script cannot
    hard-code it. Both shells render it as
    ``<meta name="csrf-cookie-name">``, which ``static/js/csrf_cookie.js``
    reads each time a script asks for the token.

    Args:
        request: The incoming HTTP request (unused — value comes from settings).

    Returns:
        ``{"csrf_cookie_name": str}``.

    """
    return {"csrf_cookie_name": settings.CSRF_COOKIE_NAME}


def pwa_version(request: HttpRequest) -> dict[str, Any]:
    """
    Inject the PWA build identifier into every template context (SNOW-374).

    Exposes ``APP_VERSION`` (the build the server is serving) so
    ``base.html`` can bake it into a ``<meta>`` tag. The client-side
    version check (``static/js/pwa_version_check.js``) reads that tag at
    page load to know the version the current shell was delivered on,
    then compares it against ``X-App-Version`` on every response.

    ``APP_RELEASE_LABEL`` is the other half of the same subject and is
    deliberately not the same string: the SHA above identifies a build to
    a machine, this names the release to a person ("v24"), and the site
    footer shows it. See ``apps.public.release``.

    SNOW-869 gave that label a second reader, a
    ``<meta name="pwa-app-release">`` tag the update banner printed from.
    SNOW-1025 removed the banner's versioned copy and SNOW-1026 removed the
    tag, so the footer is again the label's only reader.

    ``PWA_SHELL`` (SNOW-1027) is the shell cache name this page was built
    against: the same ``CACHE_VERSION`` ``serve_sw`` injects into ``sw.js``,
    through the same ``served_cache_version``. ``sw_register.js`` compares
    it with a waiting worker's own ``CACHE_VERSION``. A match means the page
    came off the network as the build that worker holds, so the worker can
    take over at once rather than waiting for the page to be hidden. Like
    the two above it is a per-process constant, so it adds no ``Vary``.

    SNOW-609 removed the companion ``APP_MIN_VERSION`` value and its
    ``<meta name="pwa-app-min-version">`` tag: the forced-update verdict is
    a server decision (``update_required`` in the ``/api/version`` body),
    not a comparison the client can perform.

    Args:
        request: The incoming HTTP request (unused — value comes from settings).

    Returns:
        ``{"APP_VERSION": str, "APP_RELEASE_LABEL": str, "PWA_SHELL": str}``.
        An empty ``APP_VERSION`` is passed through unchanged — the client
        treats it as "no build declared" and makes the whole version check a
        no-op.
        An empty label means no release number is configured, and the
        footer omits it rather than rendering a blank.

    """
    return {
        "APP_VERSION": str(getattr(settings, "APP_VERSION", "")),
        "APP_RELEASE_LABEL": release_label(),
        "PWA_SHELL": served_cache_version(),
    }


def pwa_telemetry(request: HttpRequest) -> dict[str, Any]:
    """
    Inject the PWA telemetry master switch into every template context.

    Exposes ``PWA_TELEMETRY_ENABLED`` (from ``settings``, default True) so
    ``base.html`` can bake it into a ``<meta name="pwa-telemetry-enabled">``
    tag. ``static/js/telemetry.js`` reads that tag at load time and turns
    the whole client pipeline into a no-op when the value is ``"0"`` — no
    event buffering, no ``navigator.sendBeacon``, no ``/api/telemetry``
    POSTs. This is the client half of the operator-level off switch
    documented in ``docs/telemetry-pipeline.md``; the server receiver and
    the §16.2 server-emitted signals gate on the same setting.

    Args:
        request: The incoming HTTP request (unused — value comes from settings).

    Returns:
        ``{"PWA_TELEMETRY_ENABLED": bool}``. The template renders it as
        ``"1"`` / ``"0"`` via the ``yesno`` filter.

    """
    return {
        "PWA_TELEMETRY_ENABLED": bool(getattr(settings, "PWA_TELEMETRY_ENABLED", True)),
    }


# A route argument, ``<str:token>`` or ``<token>``; group 1 is its name.
_ROUTE_ARGUMENT = re.compile(r"<(?:\w+:)?(\w+)>")


def fivebar(request: HttpRequest) -> dict[str, Any]:
    """
    Inject the fivebar site domain and page path into every template context.

    Exposes ``FIVEBAR_DOMAIN`` (from ``settings``, default empty) so
    ``base.html`` renders the fivebar tag only where it is configured (SNOW-1180).
    An empty value — dev, test, any unconfigured deploy — renders no tag.

    Also exposes ``FIVEBAR_PATH``: on a route with a ``token`` argument
    (account access, verify, reset and change-email confirm, share links)
    it is the route pattern with each argument as ``:name`` —
    ``/account/access/:token/`` — and the tag passes it as ``data-path``, so
    fivebar counts the page without the token in it. A token is a
    capability. Empty everywhere else, where the real path is counted.

    Args:
        request: The incoming HTTP request.

    Returns:
        ``{"FIVEBAR_DOMAIN": str, "FIVEBAR_PATH": str}``.

    """
    path = ""
    match = getattr(request, "resolver_match", None)
    if match is not None and any("token" in name for name in match.kwargs):
        path = "/" + _ROUTE_ARGUMENT.sub(r":\1", match.route.lstrip("/"))
    return {
        "FIVEBAR_DOMAIN": (getattr(settings, "FIVEBAR_DOMAIN", "") or "").strip(),
        "FIVEBAR_PATH": path,
    }


def pwa_dev_shell_bypass(request: HttpRequest) -> dict[str, Any]:
    """
    Inject the dev-only shell-cache bypass flag into every template context (SNOW-585).

    Exposes ``SW_DEV_SHELL_BYPASS`` (from ``settings``, default False) so
    ``base.html`` can bake it into a ``<meta name="pwa-dev-shell-bypass">``
    tag, read synchronously at startup by ``static/js/sw_register.js`` and
    ``static/js/pwa_version_check.js`` to suppress the update banner (and
    its ``pwa.sw.update_available`` telemetry) whenever the bypass is
    active — a stale-shell reload is fixed on the first try, so a banner
    telling the developer to reload would be actively misleading. See
    ``docs/decisions/dev-bypasses-the-shell-cache.md``.

    Args:
        request: The incoming HTTP request (unused — value comes from settings).

    Returns:
        ``{"SW_DEV_SHELL_BYPASS": bool}``.

    """
    return {
        "SW_DEV_SHELL_BYPASS": bool(getattr(settings, "SW_DEV_SHELL_BYPASS", False)),
    }


def debug_log_visible(request: HttpRequest) -> dict[str, Any]:
    """
    Inject the debug-trace gate into every template context (SNOW-812).

    Exposes ``debug_log_visible`` so ``base.html`` can decide whether to
    render the debug-log panel and load ``static/js/debug_log.js`` at all.
    A context processor rather than a per-view context key — the panel is
    a universal surface (the map is only its richest producer), and a
    per-view key would have meant editing every public view to add one,
    and forgetting the next one.

    The flag is scoped to the ``GRP_DEBUG`` group (see
    ``apps/core/fixtures/waffle_flags.json``): everyone in it gets the
    toggle, and recording stays a per-device choice made in the panel. For
    everyone else neither the markup nor the recorder reaches the page,
    so every instrumented call site stays an optional-chain no-op.

    **Two guards, and both are load-bearing.** ``docs/feature-flags.md``
    records SNOW-749 deleting a ``download_sync`` flag before merge because
    its gate cost the homepage three queries. This flag gates a surface on
    ``base.html``, so it is read on that same page and has to answer that
    objection rather than repeat it. The first draft did repeat it —
    ``monitor_query_counts`` caught ``home`` at 5 -> 8.

    1. **Lazy.** A context processor runs for every ``render()``, so an
       eager read would bill responses that never render the panel at all:
       the JSON API endpoints returning a partial as ``{"html": ...}``
       (``apps.map.api.region_summary`` and friends) and every HTMX
       fragment. ``SimpleLazyObject`` defers it until a template actually
       reads the variable.
    2. **Anonymous short-circuit.** ``request.user.is_authenticated`` is
       evaluated first and, being ``and``, stops there for a visitor with
       no session — no waffle read, no ``waffle_flag`` row fetch, no
       group join. That is what keeps the homepage at its baseline, since
       waffle's own cache is cold on a first request and, in production,
       is ``DatabaseCache`` anyway: a warm cache trades three model
       queries for a cache-table one, not for none.

    **The trade the short-circuit makes.** It reads the flag as "never
    active for an anonymous request", which is true of the group scoping
    this flag ships with (``GRP_DEBUG``) but would NOT be true if an
    operator set ``everyone = Yes`` on it in the admin. That is deliberate:
    turning this particular flag on for everyone would ship a debug panel
    to every visitor, which is a mistake in its own right rather than a
    configuration worth supporting. Pinned by
    ``tests/public/test_debug_log_panel.py``, so it stays a stated contract
    rather than a silent optimisation.

    Args:
        request: The incoming HTTP request — the flag is per-user.

    Returns:
        ``{"debug_log_visible": SimpleLazyObject}``, truthy exactly when
        the request is authenticated AND the flag is active. Templates read
        it as a plain boolean.

    """
    return {
        "debug_log_visible": SimpleLazyObject(
            lambda: (
                request.user.is_authenticated
                and waffle.flag_is_active(request, "debug_log")
            )
        )
    }


def site_environment(request: HttpRequest) -> dict[str, Any]:
    """
    Inject PWA environment identity into every template context (SNOW-399).

    Reads ``settings.SITE_ENVIRONMENT`` and resolves it to a
    ``PWAEnvironmentIdentity`` whose fields are used by ``base.html`` and
    ``apps.public.views.serve_manifest`` to render a visibly distinct PWA
    install per environment — the manifest ``name``, the ``<title>``
    default, the ``apple-mobile-web-app-title``, the ``apple-touch-icon``
    href, and the ``theme-color`` meta tag all key off it.

    Exposed template variables:

    - ``SITE_ENVIRONMENT`` — the raw setting (e.g. ``"production"``,
      ``"staging"``).
    - ``SITE_NAME_DISPLAY`` — the human-facing brand string (e.g.
      ``"Snowdesk"`` on production, ``"Snowdesk (Staging)"`` on staging).
    - ``PWA_APPLE_TOUCH_ICON_URL`` — the (hashed) URL of the environment's
      ``apple-touch-icon-180.png``.
    - ``PWA_THEME_COLOR`` — hex string used in the ``<meta name="theme-color">``
      tag. Matches ``theme_color`` in the manifest so the OS chrome tint
      and the browser chrome tint match.
    - ``SITE_FAVICON`` — staticfiles path of the browser-tab favicon
      (``favicon.svg`` on production, the amber ``favicon-staging.svg``
      otherwise).
    - ``PWA_TITLE_SUFFIX`` — string appended after every ``<title>``
      block (empty on production, ``" — Staging"`` otherwise). Child
      templates already override ``{% block title %}`` with page-specific
      copy; the suffix rides outside the block so every page tab reads as
      staging without requiring each child template to opt in.

    Args:
        request: The incoming HTTP request (unused — identity is derived
            from ``settings.SITE_ENVIRONMENT``, not per-request).

    Returns:
        The template variables described above.

    """
    identity = PWAEnvironmentIdentity.from_settings()
    return {
        "SITE_ENVIRONMENT": identity.environment,
        "SITE_NAME_DISPLAY": identity.name_display,
        "PWA_APPLE_TOUCH_ICON_URL": identity.icon_url("apple-touch-icon-180.png"),
        "PWA_THEME_COLOR": identity.theme_color,
        "SITE_FAVICON": identity.favicon,
        "PWA_TITLE_SUFFIX": identity.title_suffix,
    }


def persistent_banners(request: HttpRequest) -> dict[str, Any]:
    """
    Inject the admin-managed site banners into every template context.

    ``templates/includes/_persistent_banners.html`` renders these under the
    nav on every page extending ``public/base.html``, so a notice authored
    in the admin needs no view change to appear. See ``apps.public.banners``
    for what "targeted at this user" means, and ``docs/site-banners.md``
    for the operator's side.

    Each entry is a ``{"message", "kind", "dismiss_url"}`` dict rather than
    the row itself. Both derived values depend on something the row cannot
    know on its own — which design-system status token its level paints in,
    and whether this reader's dismissal can be recorded at all — and
    resolving them here keeps them in testable Python rather than an
    ``{% if %}`` ladder in the partial.

    Lazy via ``SimpleLazyObject``: the banners are rendered inside a
    ``{% for %}``, so a response that never reaches it pays no query.

    Args:
        request: The incoming HTTP request.

    Returns:
        ``persistent_banners`` — a lazily-evaluated list of
        ``{"message", "kind", "dismiss_url"}`` dicts, most severe first.

    """
    return {
        "persistent_banners": SimpleLazyObject(
            lambda: [
                {
                    "message": message,
                    "kind": kind_for(message),
                    "dismiss_url": dismiss_url_for(message, request),
                }
                for message in banners_for_request(request)
            ]
        )
    }


def pwa_first_launch(request: HttpRequest) -> dict[str, Any]:
    """
    Inject the installed app's first-launch card context (SNOW-1513).

    ``base.html`` includes ``includes/_pwa_first_launch.html`` ("Turn on
    alerts?") when ``PWA_FIRST_LAUNCH`` is truthy, and loads the alerts
    opt-in scripts its "Turn on" calls. Truthy only for a signed-in reader
    with the ``bulletin_alerts`` flag on, because the card offers alerts.
    Its ``places`` is how many places the reader follows, switch on or off:
    ``account_places(user, alerts_only=False)``, the Today page's count.

    The guards ``debug_log_visible`` gives its reasons for, in its order:
    lazy, so a response that never renders ``base.html`` pays nothing, and
    ``is_authenticated`` first, so an anonymous request reads no flag and
    runs no query. Whether the page is the installed app on its first
    launch is the browser's to know, so the card ships hidden and
    ``static/js/pwa_install.js`` decides.

    Args:
        request: The incoming HTTP request.

    Returns:
        ``{"PWA_FIRST_LAUNCH": SimpleLazyObject}`` — ``{"places": int,
        "vapid_public_key": str}`` when the card applies, else ``{}``.

    """
    return {
        "PWA_FIRST_LAUNCH": SimpleLazyObject(lambda: _first_launch_context(request))
    }


def _first_launch_context(request: HttpRequest) -> dict[str, Any]:
    """Return the first-launch card's context, or ``{}`` when it does not apply.

    Args:
        request: The incoming HTTP request.

    Returns:
        ``places`` and ``vapid_public_key``, or an empty dict.

    """
    user = request.user
    if not user.is_authenticated or not waffle.flag_is_active(
        request, "bulletin_alerts"
    ):
        return {}
    places = account_places(user, alerts_only=False)
    return {"places": len(places), "vapid_public_key": VAPID_PUBLIC_KEY}
