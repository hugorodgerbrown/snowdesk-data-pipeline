"""
apps/ingest/sources/slf.py — The SLF CAAML list API.

The HTTP half of the SLF pipeline, moved out of
``apps/bulletins/services/slf_fetcher.py`` (SNOW-1249):

  resolve_base_url     which base URL a fetch uses — an explicit override,
                       then the ``SLF_API_LEGACY_URL`` pin (SNOW-900), then
                       ``SLF_API_BASE_URL``.
  fetch_bulletin_page  one page of the paginated list API, unwrapped to a
                       flat list of CAAML v6 bulletins.
  log_caaml_shape      what shape each page turned out to be.
  fetch_active_bulletins  the bulletins in force at one instant, from SLF's
                       single-bulletin endpoint (``SLF_API_BULLETIN_URL``) —
                       the only place the tendency bulletin is served
                       (SNOW-999).

The walk across pages lives in ``apps/ingest/runs.py``; deciding what to do
with each bulletin stays in the host app.
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from typing import Any

import requests

from apps.ingest import conf
from apps.ingest.normalise.slf import (
    CAAML_SHAPE_PER_REGION,
    DEFAULT_LANG,
    detect_caaml_shape,
    normalise_slf_response,
)

logger = logging.getLogger(__name__)

LANG = DEFAULT_LANG
# The list API's ``limit`` counts issues, not bulletins: an issue of the
# 2026/27 per-region export holds about 130 bulletins and weighs ~2.3 MB.
# ``iter_slf`` starts at FIRST_PAGE_SIZE and doubles up to PAGE_SIZE
# (SNOW-1567).
FIRST_PAGE_SIZE = 2
PAGE_SIZE = 50
REQUEST_TIMEOUT = 30  # seconds

# A page whose body is cut off mid-transfer (ChunkedEncodingError, as on
# 3 December 2026: "IncompleteRead(3835 bytes read, 261 more expected)")
# or whose connection drops is asked for again, this many times in all,
# waiting RETRY_WAIT_SECONDS times the attempt number in between. An HTTP
# error status is not retried: the API answered.
FETCH_ATTEMPTS = 3
RETRY_WAIT_SECONDS = 2.0
RETRYABLE_ERRORS: tuple[type[Exception], ...] = (
    requests.exceptions.ChunkedEncodingError,
    requests.exceptions.ConnectionError,
)


def resolve_base_url(base_url: str | None) -> str:
    """Pick the base URL one fetch should use.

    Three paths, in descending precedence:

    1. An explicit ``base_url`` argument, which is how
       ``fetch_bulletins --local-mirror`` points a run at the dev mirror.
       A caller that named a URL gets the URL it named.
    2. ``settings.SLF_API_LEGACY_URL``, when non-empty (SNOW-900) — the
       environment-variable pin back to the pre-2026/27 export.
    3. ``settings.SLF_API_BASE_URL``, the live API.

    The pin lives HERE rather than in the ``fetch_bulletins`` command so
    that it holds for every caller. It first shipped in the command, which
    left ``BulletinAdmin.backfill_view`` — which calls
    ``run_slf_pipeline`` with no ``base_url`` — fetching the live URL and
    ingesting the new schema straight past a configured rollback. A pin
    that one entry point ignores is worse than no pin, because it reads
    as applied.

    Args:
        base_url: The caller's explicit override, or ``None``.

    Returns:
        The base URL to build this request from.

    """
    if base_url is not None:
        return base_url

    legacy_url = conf.text("SLF_API_LEGACY_URL")
    if legacy_url:
        # WARNING, every fetch, for as long as it is set: this is an
        # emergency lever pointed at an endpoint SLF intend to retire, not
        # a configuration to settle into. A pin left on by accident should
        # be impossible to miss in the log.
        logger.warning(
            "SLF is pinned to settings.SLF_API_LEGACY_URL (%s) instead of "
            "SLF_API_BASE_URL (%s)",
            legacy_url,
            conf.text("SLF_API_BASE_URL"),
        )
        return legacy_url

    return conf.text("SLF_API_BASE_URL")


def fetch_bulletin_page(
    lang: str,
    limit: int,
    offset: int,
    base_url: str | None = None,
) -> list[dict[str, Any]]:
    """
    Fetch a single page of bulletins from the SLF CAAML list API.

    Args:
        lang: Language code ("en", "de", "fr", "it").
        limit: Maximum number of issues to return; each issue holds one
            or more bulletins, so the flat list returned can be longer.
        offset: Number of issues to skip (for pagination), like ``limit``.
        base_url: Override for the API base URL. Resolved by
            ``resolve_base_url``, so ``None`` picks up the legacy pin
            when one is set and the live API otherwise.

    Returns:
        A list of raw bulletin dicts as returned by the API.

    Raises:
        requests.HTTPError: If the API returns a non-2xx status.
        ValueError: If the response body cannot be parsed as JSON.

    Every page is classified by ``detect_caaml_shape`` and logged on the
    way out — at WARNING when the 2026/27 per-region export is what
    arrived (SNOW-900). Classification never blocks the fetch: the page
    is returned whatever shape it is.

    """
    resolved_base = resolve_base_url(base_url)
    url = f"{resolved_base}/{lang}/json"
    logger.debug(
        "Fetching SLF bulletins: lang=%s limit=%d offset=%d base=%s",
        lang,
        limit,
        offset,
        resolved_base,
    )

    response = _get_page(url, {"limit": limit, "offset": offset})
    response.raise_for_status()

    data: Any = response.json()
    bulletins = normalise_slf_response(data)
    log_caaml_shape(bulletins, resolved_base)
    return bulletins


def _get_page(url: str, params: dict[str, int | str]) -> requests.Response:
    """GET one page, asking again when its transfer is cut off.

    Args:
        url: The page's URL.
        params: Its query: ``limit`` and ``offset`` for a list page,
            ``activeAt`` for the single-bulletin endpoint.

    Returns:
        The response, whatever its status.

    Raises:
        requests.RequestException: The last attempt's error, once
            ``FETCH_ATTEMPTS`` have failed, or any error not retried.

    """
    for attempt in range(1, FETCH_ATTEMPTS + 1):
        try:
            return requests.get(url, params=params, timeout=REQUEST_TIMEOUT)
        except RETRYABLE_ERRORS as exc:
            if attempt == FETCH_ATTEMPTS:
                raise
            logger.warning(
                "SLF page %s %s cut off (attempt %d of %d), asking again: %s",
                url,
                params,
                attempt,
                FETCH_ATTEMPTS,
                exc,
            )
            time.sleep(RETRY_WAIT_SECONDS * attempt)
    raise AssertionError("unreachable")  # pragma: no cover — the loop returns or raises


def log_caaml_shape(bulletins: list[dict[str, Any]], base_url: str) -> None:
    """Log what shape a fetched page turned out to be.

    WARNING for the new per-region export, INFO otherwise: the whole point
    is that the changeover announces itself the first time it happens
    rather than being inferred later from a row count. The base URL is in
    the message because the shape is explicitly NOT a property of it —
    seeing the two together is what tells an operator whether pinning
    ``SLF_API_LEGACY_URL`` did anything.

    Args:
        bulletins: The normalised bulletin list from one page fetch.
        base_url: The base URL the page was fetched from.

    """
    detected = detect_caaml_shape(bulletins)
    level = (
        logging.WARNING if detected.shape == CAAML_SHAPE_PER_REGION else logging.INFO
    )
    logger.log(
        level,
        "SLF page shape=%s bulletins=%d regions=%d max_regions=%d markers=%s base=%s",
        detected.shape,
        detected.bulletin_count,
        detected.region_count,
        detected.max_regions_per_bulletin,
        ",".join(detected.markers) or "none",
        base_url,
    )


def fetch_active_bulletins(active_at: datetime) -> list[dict[str, Any]]:
    """Fetch the SLF bulletins in force at one instant (SNOW-999).

    Reads ``{SLF_API_BULLETIN_URL}/{lang}/json?activeAt=…``. Asked for an
    instant a day ahead, it answers with the evening's tendency bulletins,
    which the list API never serves. Every bulletin in the response is
    returned; telling a tendency from a day bulletin is the caller's
    (``is_slf_tendency``). A cut-off transfer is asked for again, as a list
    page is.

    Args:
        active_at: The instant; timezone-aware.

    Returns:
        The response's bulletins, unwrapped to a flat list.

    Raises:
        requests.HTTPError: If the API returns a non-2xx status.
        requests.RequestException: If the request fails.
        ValueError: If the response body cannot be parsed as JSON.

    """
    url = f"{conf.text('SLF_API_BULLETIN_URL')}/{LANG}/json"
    instant = active_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    logger.debug("Fetching SLF bulletins active at %s from %s", instant, url)
    response = _get_page(url, {"activeAt": instant})
    response.raise_for_status()
    return normalise_slf_response(response.json())
