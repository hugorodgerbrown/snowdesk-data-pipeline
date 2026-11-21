"""
apps/ingest/sources/meteofrance.py — Météo-France's DPBRA API and BRA archive.

The HTTP half of the Météo-France pipeline, moved out of
``apps/bulletins/services/meteofrance_fetcher.py`` (SNOW-1249):

  resolve_base_url            an explicit override, else
                              ``METEOFRANCE_API_BASE_URL``.
  dpbra_session               one keep-alive session per run for the DPBRA
                              API, carrying the key and a bounded connect
                              retry (SNOW-1380).
  fetch_meteofrance_bulletin  one massif's DPBRA XML, behind the APIM key —
                              or, for a ``file://`` base URL, read from a
                              local mirror so a keyless session can run it.
  pdf_session                 a session for the archive, with its User-Agent.

The BRA archive on data.gouv.fr (SNOW-1538) files every issue's XML and PDF
under ``data/BULLETIN/BRA/YYYY/MM/DD/{xml,pdf}/``, by the Paris day it was
published, and needs no key:

  list_archive_day            every key one issue day holds, from the
                              bucket's S3 ListObjectsV2 endpoint
                              (``METEOFRANCE_ARCHIVE_LIST_URL``).
  fetch_archive_file          one file's bytes, from
                              ``METEOFRANCE_ARCHIVE_FILE_URL``.
  ArchiveListings             a run's listings, one request per issue day.
  bulletin_pdf_url            the archive PDF one bulletin was published as,
                              failing open to ``""``.

Translating the XML is ``apps/ingest/normalise/meteofrance/translator.py``;
the walks across massifs and archive days live in ``apps/ingest/runs.py``.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlparse
from zoneinfo import ZoneInfo

import requests
from defusedxml.ElementTree import ParseError, fromstring
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from apps.ingest import conf
from apps.ingest.normalise.meteofrance.massifs import normalise_slug

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT = 30  # seconds

# How many times a refused or failed connect to the DPBRA API is retried
# (SNOW-1380). Météo-France's gateway occasionally refuses a new TCP
# connection outright; a retry after a short pause almost always lands.
# Only the connect is retried: a read error or any HTTP status (404, 401,
# 429, 5xx) surfaces at once, exactly as before.
CONNECT_RETRIES = 3
# urllib3 2.x waits 0 s before the first retry, then factor × 2^(n-1):
# 0, 1 s, 2 s at 0.5 — about three seconds added in the worst case.
CONNECT_BACKOFF_FACTOR = 0.5

MF_USER_AGENT = "snowdesk/1.0 (+https://snowdesk.info)"


def pdf_session() -> requests.Session:
    """Return a session for the BRA archive, identifying Snowdesk.

    One session is shared across a run's archive listings and file fetches
    for connection reuse.

    Returns:
        A ``requests.Session`` carrying ``MF_USER_AGENT``.

    """
    session = requests.Session()
    session.headers["User-Agent"] = MF_USER_AGENT
    return session


def dpbra_session(api_key: str) -> requests.Session:
    """Return a keep-alive session for the DPBRA API (SNOW-1380).

    A run fetches every massif over this one session, so it opens one
    TCP+TLS connection instead of one per massif — the gateway's refusals
    were of new connections, 35 of which a run used to open in four
    seconds. The mounted adapter retries a failed connect a bounded number
    of times and nothing else.

    Separate from ``pdf_session``: that one talks to the BRA archive on
    data.gouv.fr, a different host, and carries no key.

    Args:
        api_key: The APIM key, sent as the ``apikey`` header.

    Returns:
        A ``requests.Session`` carrying the key, ``MF_USER_AGENT`` and the
        connect retry.

    """
    retry = Retry(
        total=CONNECT_RETRIES,
        connect=CONNECT_RETRIES,
        read=0,
        status=0,
        other=0,
        backoff_factor=CONNECT_BACKOFF_FACTOR,
        allowed_methods=frozenset({"GET"}),
        raise_on_status=False,
    )
    session = requests.Session()
    session.headers["apikey"] = api_key
    session.headers["User-Agent"] = MF_USER_AGENT
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


def resolve_base_url(base_url: str | None) -> str:
    """
    Resolve the effective API base URL for this pipeline run.

    An explicit ``base_url`` wins (used by ``fetch_bulletins --local-mirror``
    to forward ``settings.METEOFRANCE_API_LOCAL_MIRROR_URL``); otherwise the
    live ``settings.METEOFRANCE_API_BASE_URL`` is used. The mirror setting
    is *never* picked up implicitly — matching the SLF and ALBINA fetchers
    so a stale ``.env`` value cannot silently redirect a live run.

    Args:
        base_url: Explicit override from the caller, or ``None``.

    Returns:
        The resolved base URL string.

    """
    if base_url is not None:
        return base_url

    return conf.text("METEOFRANCE_API_BASE_URL")


# The key prefix every BRA archive file sits under, then ``YYYY/MM/DD/``.
ARCHIVE_PREFIX = "data/BULLETIN/BRA/"

_PARIS = ZoneInfo("Europe/Paris")

# A PDF key: ``…/YYYY/MM/DD/pdf/VANOISE_20261112150258.pdf``. The massif is
# the upper-case, hyphenated slug; the stamp is the PDF's creation time in
# UTC, a minute or two after the issue's @DATEDIFFUSION.
_PDF_KEY_RE = re.compile(
    r"^data/BULLETIN/BRA/\d{4}/\d{2}/\d{2}/pdf/(?P<slug>.+)_(?P<stamp>\d{14})\.pdf$"
)
_STAMP_FORMAT = "%Y%m%d%H%M%S"


class ArchiveListingError(Exception):
    """The BRA archive answered a listing with something that is not one."""


def archive_day_prefix(issue_date: date) -> str:
    """Return the key prefix of one issue day in the BRA archive.

    Args:
        issue_date: The Paris day the bulletins were published.

    Returns:
        ``data/BULLETIN/BRA/YYYY/MM/DD/``.

    """
    return f"{ARCHIVE_PREFIX}{issue_date:%Y/%m/%d}/"


def _local_name(tag: str) -> str:
    """Return an XML tag without its ``{namespace}``."""
    return tag.rsplit("}", 1)[-1]


def _parse_listing(content: bytes) -> tuple[list[str], str | None]:
    """Read one ListObjectsV2 page into its keys and continuation token.

    Args:
        content: The response body.

    Returns:
        ``(keys, token)``, the token ``None`` unless the page is truncated
        and names the next one.

    Raises:
        ArchiveListingError: The body is not XML, or not a ListBucketResult,
            or is truncated with no token to the next page.

    """
    try:
        root = fromstring(content)
    except ParseError as exc:
        raise ArchiveListingError(f"Unparseable archive listing: {exc}") from exc
    if _local_name(root.tag) != "ListBucketResult":
        raise ArchiveListingError(
            f"Unexpected archive listing root <{_local_name(root.tag)}>"
        )
    # ``Key`` appears only inside ``Contents`` in a ListObjectsV2 page.
    found: dict[str, list[str]] = {
        "Key": [],
        "IsTruncated": [],
        "NextContinuationToken": [],
    }
    for element in root.iter():
        name = _local_name(element.tag)
        if name in found and element.text:
            found[name].append(element.text.strip())
    keys = [key for key in found["Key"] if key]
    truncated = found["IsTruncated"][:1] == ["true"]
    token = next(iter(found["NextContinuationToken"]), None) or None
    if not truncated:
        return keys, None
    if token is None:
        raise ArchiveListingError(
            "Truncated archive listing with no continuation token"
        )
    return keys, token


def list_archive_day(issue_date: date, session: requests.Session) -> list[str]:
    """Return every key the BRA archive holds for one issue day.

    Follows ``NextContinuationToken`` until the listing is complete. A day
    with nothing published — out of season, or not yet uploaded — is an
    empty list, not an error.

    Args:
        issue_date: The Paris day the bulletins were published.
        session: The run's archive session (see ``pdf_session``).

    Returns:
        The keys, ``xml/`` and ``pdf/`` alike, in the order listed.

    Raises:
        requests.RequestException: A request failed or answered non-2xx.
        ArchiveListingError: A page could not be read as a listing, or the
            listing repeated a continuation token.

    """
    url = conf.text("METEOFRANCE_ARCHIVE_LIST_URL")
    prefix = archive_day_prefix(issue_date)
    keys: list[str] = []
    token: str | None = None
    seen: set[str] = set()
    while True:
        params: dict[str, str] = {"list-type": "2", "prefix": prefix}
        if token is not None:
            params["continuation-token"] = token
        response = session.get(url, params=params, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        page, token = _parse_listing(response.content)
        keys.extend(page)
        if token is None:
            return keys
        if token in seen:
            # A token the bucket already gave would page forever.
            raise ArchiveListingError(f"Archive listing repeated token {token!r}")
        seen.add(token)


def archive_file_url(key: str) -> str:
    """Return the public URL of one BRA archive key.

    Keys carry spaces (``xml/Aspe Ossau_….xml``), so the path is quoted.

    Args:
        key: A key from ``list_archive_day``.

    Returns:
        The file's URL under ``METEOFRANCE_ARCHIVE_FILE_URL``.

    """
    base = conf.text("METEOFRANCE_ARCHIVE_FILE_URL").rstrip("/")
    return f"{base}/{quote(key.removeprefix(ARCHIVE_PREFIX))}"


def fetch_archive_file(key: str, session: requests.Session) -> bytes:
    """Return one BRA archive file's bytes.

    Args:
        key: A key from ``list_archive_day``.
        session: The run's archive session (see ``pdf_session``).

    Returns:
        The file's content.

    Raises:
        requests.RequestException: The request failed or answered non-2xx.

    """
    response = session.get(archive_file_url(key), timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    return response.content


@dataclass
class ArchiveListings:
    """One run's BRA archive listings, each issue day listed once.

    The archive walk and every bulletin's PDF lookup ask for the same few
    days; this keeps the answer, a failure included, so a run lists each
    day at most once.

    Attributes:
        session: The run's archive session (see ``pdf_session``).

    """

    session: requests.Session
    _keys: dict[date, list[str]] = field(default_factory=dict)
    _errors: dict[date, Exception] = field(default_factory=dict)
    _reported: set[date] = field(default_factory=set)

    def has(self, issue_date: date) -> bool:
        """Say whether ``issue_date`` has been listed (or failed) this run.

        Args:
            issue_date: The Paris day the bulletins were published.

        Returns:
            True when asking for it again makes no request.

        """
        return issue_date in self._keys or issue_date in self._errors

    def first_failure(self, issue_date: date) -> bool:
        """Say whether this is the first report of ``issue_date``'s failure.

        Two walks can ask for one issue day; its failure is one failed
        record, so only the first report counts.

        Args:
            issue_date: The Paris day whose listing failed.

        Returns:
            True the first time it is asked for a day, False after.

        """
        if issue_date in self._reported:
            return False
        self._reported.add(issue_date)
        return True

    def keys(self, issue_date: date) -> list[str]:
        """Return the keys of one issue day, listing it on first ask.

        Args:
            issue_date: The Paris day the bulletins were published.

        Returns:
            The day's keys.

        Raises:
            requests.RequestException: The listing failed (now or earlier
                in the run).
            ArchiveListingError: The listing could not be read.

        """
        if issue_date in self._errors:
            raise self._errors[issue_date]
        if issue_date not in self._keys:
            try:
                self._keys[issue_date] = list_archive_day(issue_date, self.session)
            except (requests.RequestException, ArchiveListingError) as exc:
                self._errors[issue_date] = exc
                raise
        return self._keys[issue_date]

    def to_string(self) -> str:
        """Return a short label for logs."""
        return f"ArchiveListings({len(self._keys)} day(s))"

    def __str__(self) -> str:
        """Delegate to ``to_string``."""
        return self.to_string()


def _nearest_pdf_key(
    keys: list[str], massif_slug: str, published: datetime
) -> str | None:
    """Return the massif's PDF key whose stamp is nearest ``published``.

    Args:
        keys: One issue day's keys.
        massif_slug: The bulletin's slug, as ``normalise_slug`` folds it.
        published: The bulletin's publication instant, timezone-aware.

    Returns:
        The key, or ``None`` when the day holds no PDF for the massif.

    """
    best: tuple[float, str] | None = None
    for key in keys:
        match = _PDF_KEY_RE.match(key)
        if match is None or normalise_slug(match["slug"]) != massif_slug:
            continue
        stamp = datetime.strptime(match["stamp"], _STAMP_FORMAT).replace(tzinfo=UTC)
        gap = abs((stamp - published).total_seconds())
        if best is None or gap < best[0]:
            best = (gap, key)
    return best[1] if best is not None else None


# ---------------------------------------------------------------------------
# HTTP / local-mirror fetcher
# ---------------------------------------------------------------------------


def fetch_meteofrance_bulletin(
    massif_id: int,
    base_url: str,
    api_key: str,
    session: requests.Session | None = None,
) -> bytes | None:
    """
    Fetch the DPBRA XML for one massif from the MeteoFrance APIM.

    If ``base_url`` starts with ``file://``, the function reads the XML from
    the local filesystem at ``<directory>/massif-{massif_id:03d}.xml`` so
    integration tests can run without a live API key.

    Args:
        massif_id: The MeteoFrance integer massif ID (1..74).
        base_url: The API base URL, or a ``file://`` directory URI for local
            mirror use.
        api_key: The MeteoFrance APIM key sent as the ``apikey`` header.
            Unused for ``file://`` base URLs.
        session: The run's ``dpbra_session``. A one-off session is built
            when ``None``, so a lone call still gets the connect retry.

    Returns:
        The raw XML bytes, or ``None`` when a ``file://`` mirror holds no
        file for this massif. The live API never returns ``None``.

    Raises:
        RuntimeError: ``base_url`` is a live HTTP(S) URL and ``api_key``
            is empty.
        requests.HTTPError: The API returns any non-2xx status, 404
            included (SNOW-1534).
        requests.ConnectionError: Every connect attempt failed.

    """
    if base_url.startswith("file://"):
        return _read_local_mirror(massif_id, base_url)

    if not api_key:
        raise RuntimeError(
            "METEOFRANCE_API_KEY must be set when base_url is not a file:// mirror."
        )

    # SNOW-1534: Météo-France moved the bulletin from ``/massif/{id}/BRA``
    # to a query string over the summer of 2026; the old path 404s for
    # every massif.
    url = f"{base_url.rstrip('/')}/massif/BRA"
    params: dict[str, str | int] = {"id-massif": massif_id, "format": "xml"}
    logger.debug(
        "Fetching MeteoFrance bulletin: massif=%d url=%s params=%s",
        massif_id,
        url,
        params,
    )

    if session is None:
        # A lone call owns its one-off session, so it closes it too; the
        # walk passes its own and closes that when the walk ends.
        own = dpbra_session(api_key)
        try:
            response = own.get(url, params=params, timeout=REQUEST_TIMEOUT)
        finally:
            own.close()
    else:
        response = session.get(url, params=params, timeout=REQUEST_TIMEOUT)

    # SNOW-1534: a 404 is an error, never "no bulletin today". The old path
    # 404'd for every massif for a whole summer and each run passed as a
    # success; raising makes the walk count the massif as failed, which
    # fails the run and reaches Sentry.
    response.raise_for_status()
    return response.content


def _read_local_mirror(massif_id: int, base_url: str) -> bytes | None:
    """
    Read a DPBRA XML from the local mirror directory.

    Constructs the path ``<mirror_dir>/massif-{massif_id:03d}.xml`` and
    returns the file contents. Returns ``None`` when the file does not exist,
    mirroring the HTTP-404 semantics of the live path.

    Args:
        massif_id: The MeteoFrance integer massif ID.
        base_url: A ``file://`` URI pointing at the mirror directory.

    Returns:
        The raw XML bytes, or ``None`` when the file is absent.

    """
    parsed = urlparse(base_url)
    # Percent-decoded: ``Path.as_uri()`` (the development default) escapes a
    # space or non-ASCII character in the checkout path, and a raw
    # ``%20`` names a directory that does not exist.
    mirror_dir = Path(parsed.netloc + unquote(parsed.path))
    xml_path = mirror_dir / f"massif-{massif_id:03d}.xml"
    if not xml_path.exists():
        logger.debug("Local mirror: no file for massif %d at %s", massif_id, xml_path)
        return None
    return xml_path.read_bytes()


def bulletin_pdf_url(raw: dict[str, Any], listings: ArchiveListings) -> str:
    """Return the archive PDF for one translated bulletin, or ``""``.

    Lists the BRA archive's issue day — the Paris day of the bulletin's
    ``publicationTime`` (@DATEDIFFUSION) — and picks the PDF whose massif
    matches ``customData.MF.massif`` and whose stamp is nearest the
    publication instant: a massif has one PDF per issue, and a day can hold
    two. The massif is read from ``customData.MF.massif`` (e.g.
    ``"ASPE OSSAU"``), folded by ``normalise_slug`` to the key's form
    (``ASPE-OSSAU``), not from ``regions[0]["name"]``.

    Fails open: the archive is uploaded the day after an issue, so a fresh
    bulletin has no PDF yet, and no failure here may stop a bulletin being
    stored. A blank link is resolved again on a later run
    (``apps.ingest.store.store_bulletin``).

    Args:
        raw: A CAAML v6 bulletin translated from DPBRA XML.
        listings: The run's archive listings.

    Returns:
        The PDF URL, or ``""`` when it cannot be resolved.

    """
    massif_name: str = raw.get("customData", {}).get("MF", {}).get("massif", "") or ""
    published_str: str = raw.get("publicationTime") or ""
    if not (massif_name and published_str):
        return ""
    try:
        published = datetime.fromisoformat(published_str.replace("Z", "+00:00"))
        if published.tzinfo is None:
            published = published.replace(tzinfo=UTC)
        issue_day = published.astimezone(_PARIS).date()
        key = _nearest_pdf_key(
            listings.keys(issue_day), normalise_slug(massif_name), published
        )
    except Exception as exc:
        logger.info(
            "bulletin_pdf_url: could not resolve pdf_url for %s: %s",
            raw.get("bulletinID", ""),
            exc,
        )
        return ""
    if key is None:
        logger.info(
            "bulletin_pdf_url: no archive PDF yet for %s", raw.get("bulletinID", "")
        )
        return ""
    return archive_file_url(key)
