"""
apps/explorer/services/trim.py — a GPX file cut to a window of time (SNOW-1560).

The explorer's "Remove from the route" drops the day's first or last leg.
The page works out the window of time that is left and posts it with the
file; this module cuts the file to it, and the trimmed bytes are then
analysed, carried over to Snowdesk or downloaded as any file is.

One public entry point, ``trim_gpx``: raw ``.gpx`` bytes and two instants
in, the same document out with every ``<trkpt>`` and ``<rtept>`` whose
``<time>`` falls outside ``[start, end]`` removed, and every ``<trkseg>``
left with no point removed too. A point with no readable time is kept:
only a time can put a point outside the window. Everything else in the
file (metadata, names, extensions, waypoints) is left as it was.

Parsing goes through ``defusedxml`` under the same guards as
``apps.routes.services.gpx.parse_gpx``, so an XXE or entity-bomb payload
is a ``GPXParseError`` here too. Elements are matched on their local name,
as there, because GPX 1.0, GPX 1.1 and some exporters use different
namespaces or none.

ElementTree names a namespace ``ns0`` unless told its prefix, so the
prefixes the file declares are read while it is parsed and handed back
when it is written: the default namespace and the others (``gpxtpx`` and
the like) alike, through ``register_namespace``.
"""

from __future__ import annotations

import io
import logging
import re
import threading
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from defusedxml.ElementTree import ParseError, iterparse
from django.utils.dateparse import parse_datetime

from apps.routes.services.gpx import GPXParseError

if TYPE_CHECKING:
    from collections.abc import Callable

    # Type-only, as in apps/routes/services/gpx.py: defusedxml returns
    # plain stdlib elements.
    # nosemgrep: python.lang.security.use-defused-xml.use-defused-xml
    from xml.etree.ElementTree import Element  # noqa: S405

logger = logging.getLogger(__name__)

#: The point elements a window applies to.
_POINT_TAGS = frozenset({"trkpt", "rtept"})

#: The fewest points a trimmed file may keep, as ``parse_gpx`` requires.
_MIN_POINTS = 2

#: ElementTree's own generated prefixes, which ``register_namespace``
#: refuses.
_RESERVED_PREFIX = re.compile(r"ns\d+$")

#: Held while the prefixes are registered and the document written.
_SERIALISE_LOCK = threading.Lock()


def _local(tag: str) -> str:
    """Return an element tag's local name, dropping any ``{namespace}``.

    Args:
        tag: The raw ``element.tag`` string.

    Returns:
        The portion after the closing brace, or the whole tag.

    """
    return tag.rpartition("}")[2]


def _point_time(element: "Element") -> datetime | None:
    """Return a point's ``<time>`` as an aware datetime, or None.

    Read from a direct child only, as ``parse_gpx`` reads it, and stamped
    UTC when it carries no offset (GPX 1.1 mandates UTC).

    Args:
        element: A ``<trkpt>`` or ``<rtept>``.

    Returns:
        The time, or None when absent or unreadable.

    """
    for child in element:
        if _local(child.tag) != "time":
            continue
        try:
            parsed = parse_datetime((child.text or "").strip())
        except ValueError:
            return None
        if parsed is None:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


def _parse(raw: bytes) -> tuple["Element", dict[str, str]]:
    """Parse GPX bytes, collecting the namespace prefixes they declare.

    Args:
        raw: The file's bytes.

    Returns:
        The root element and ``{prefix: uri}``, "" for the default.

    Raises:
        GPXParseError: When the bytes are not well-formed XML, are
            refused by defusedxml, or are not a ``<gpx>`` document.

    """
    namespaces: dict[str, str] = {}
    root: Element | None = None
    try:
        for event, item in iterparse(io.BytesIO(raw), events=("start", "start-ns")):
            if event == "start-ns":
                prefix, uri = item
                namespaces.setdefault(prefix, uri)
            elif root is None:
                root = item
    except ParseError as exc:
        raise GPXParseError(f"Not a well-formed XML document: {exc}") from exc
    except ValueError as exc:
        # defusedxml's EntitiesForbidden / DTDForbidden family.
        raise GPXParseError(f"Rejected XML document: {exc}") from exc
    if root is None or _local(root.tag) != "gpx":
        raise GPXParseError("Not a <gpx> document.")
    return root, namespaces


def _serialise(root: "Element", namespaces: dict[str, str]) -> bytes:
    """Write the document back, under the prefixes it declared.

    Args:
        root: The (trimmed) root element.
        namespaces: ``{prefix: uri}`` as ``_parse`` read them.

    Returns:
        UTF-8 bytes with an XML declaration.

    """
    # The stdlib ElementTree serialiser: it only writes, and the tree came
    # from defusedxml. The import is local so the module's one parser
    # import stays the defused one.
    # nosemgrep: python.lang.security.use-defused-xml.use-defused-xml
    from xml.etree import ElementTree  # noqa: PLC0415, S405

    default = namespaces.get("")
    if default is not None and any(
        not element.tag.startswith("{") for element in root.iter()
    ):
        # An element under ``xmlns=""`` would be written into the default
        # namespace, a different document.
        raise GPXParseError("An element undeclares the default namespace.")
    # ``register_namespace`` is process-wide, so the prefixes are set and
    # the document written under one lock. Each prefix maps to one URI at a
    # time, and every URI this document uses is declared in it, so the
    # file's own mapping is the one in force. (``tostring``'s
    # ``default_namespace`` would refuse the unqualified ``lat`` and
    # ``lon`` attributes.)
    # The registry is put back as it was afterwards: an uploaded file can
    # declare any number of prefixes, and none of them may outlive its own
    # request in the worker's memory.
    with _SERIALISE_LOCK:
        # The stdlib keeps no public way to undo ``register_namespace``.
        registry: dict[str, str] = vars(ElementTree)["_namespace_map"]
        saved = dict(registry)
        try:
            for prefix, uri in namespaces.items():
                if not _RESERVED_PREFIX.match(prefix):
                    ElementTree.register_namespace(prefix, uri)
            written: bytes = ElementTree.tostring(
                root, encoding="UTF-8", xml_declaration=True
            )
        finally:
            registry.clear()
            registry.update(saved)
    return written


def _outside(element: "Element", start: datetime, end: datetime) -> bool:
    """Return whether an element is a point timed outside ``[start, end]``.

    Args:
        element: Any element of the document.
        start: The first instant kept.
        end: The last instant kept.

    Returns:
        True for a ``<trkpt>`` or ``<rtept>`` with a time outside the
        window; False for any other element and an untimed point.

    """
    if _local(element.tag) not in _POINT_TAGS:
        return False
    moment = _point_time(element)
    return moment is not None and not start <= moment <= end


def _remove_children(root: "Element", doomed: Callable[["Element"], bool]) -> int:
    """Remove every element under ``root`` that ``doomed`` picks.

    Args:
        root: The document's root.
        doomed: Whether an element goes.

    Returns:
        How many were removed.

    """
    removed = 0
    for parent in list(root.iter()):
        for child in list(parent):
            if doomed(child):
                parent.remove(child)
                removed += 1
    return removed


def trim_gpx(raw: bytes, start: datetime, end: datetime) -> bytes:
    """Return a GPX file with the points outside ``[start, end]`` removed.

    Every other element, attribute and extension is written back. Two
    things are not: XML comments, which the parser drops, and namespace
    declarations nothing in the document uses, which the serialiser drops.
    Neither carries a recording's data.

    Args:
        raw: The file's bytes.
        start: The first instant to keep, tz-aware.
        end: The last instant to keep, tz-aware.

    Returns:
        The trimmed document's bytes.

    Raises:
        GPXParseError: When the bytes are not a GPX document we can read
            or write back, or fewer than two points are left.

    """
    root, namespaces = _parse(raw)
    removed = _remove_children(root, lambda child: _outside(child, start, end))
    _remove_children(
        root,
        lambda child: (
            _local(child.tag) == "trkseg"
            and not any(_local(point.tag) == "trkpt" for point in child)
        ),
    )
    kept = sum(1 for element in root.iter() if _local(element.tag) in _POINT_TAGS)
    if kept < _MIN_POINTS:
        raise GPXParseError(
            f"A trimmed route needs at least {_MIN_POINTS} points; {kept} left."
        )
    logger.info("Explorer trimmed a track: removed=%s kept=%s", removed, kept)
    return _serialise(root, namespaces)
