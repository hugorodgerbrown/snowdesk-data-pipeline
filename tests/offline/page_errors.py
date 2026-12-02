"""
tests/offline/page_errors.py — which page errors fail an offline journey.

``offline_map_page`` records every named page error a journey raises and
fails the journey on any of them. Two kinds are left out: an anonymous
rejection, which names nothing anyone can act on, and a request WebKit
reports as cut once teardown has begun closing the context, which the close
made and the app did not. Kept apart from ``conftest.py`` so the rule has
tests of its own (``test_page_errors.py``).
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

# What WebKit says, as a page error, of a fetch or Cache API call that a
# closing context cut off (seen on release runs v84 to v86): the
# request is torn down mid-flight and WebKit words that as a failed access
# check, or as a stopped context.
_CUT_BY_CLOSE_MARKERS = (
    "due to access control checks",
    "Context is stopped",
)


def is_cut_by_close(message: str) -> bool:
    """Whether a page error's message is WebKit's word for a cut request.

    Only consulted once teardown has drained the page and begun closing
    the context, so a request the app itself fails mid-test still fails it.

    Args:
        message: The page error's message.

    Returns:
        True when the message is one of WebKit's cut-request wordings.

    """
    return any(marker in message for marker in _CUT_BY_CLOSE_MARKERS)


def file_page_error(err: Any, page_errors: list[str], phase: dict[str, bool]) -> None:
    """Record a page error, unless it is anonymous or cut by the close.

    An unhandled rejection carrying a non-Error value reaches
    Playwright with no name, no message and no stack — it stringifies
    to "undefined" and names neither what broke nor where. Under a
    deliberately severed network the app's own fetch paths (htmx's
    sendError among them) produce these by design, so failing on one
    would make every test in this suite permanently red for a reason
    no one can act on, which is how a suite gets switched off.

    What this guard is actually for is the NAMED error — the
    template-tag-in-a-JS-comment parse failure, the undefined symbol,
    the script that died halfway through an offline render and made it
    look like it worked. Those all carry a message, and those stay
    fatal. The anonymous ones are still visible, in the console log
    attached to every failure.

    The other exception is a request the context's own close cut off, once
    ``phase["closing"]`` is set (``is_cut_by_close``). That one is logged,
    not recorded: the close made it, not the app.

    Args:
        err: Playwright's page error.
        page_errors: Where a recorded error goes.
        phase: ``{"closing": bool}``, set when teardown starts the close.

    """
    # Anonymous means exactly that: no name and no stack. The message
    # is not part of the test — a rejection carrying `undefined` has
    # the message "undefined", which looks like content and is not.
    if not err.name and not err.stack:
        return
    text = f"{err.name}: {err.message}\n{err.stack}".strip()
    if phase["closing"] and is_cut_by_close(err.message):
        logger.warning("Cut by the context's close, not counted: %s", text)
        return
    page_errors.append(text)
