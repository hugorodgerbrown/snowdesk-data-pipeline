"""
tests/offline/test_page_errors.py — which page errors fail an offline journey.

Pure tests of ``tests/offline/page_errors.py``: no browser, no server.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.offline.page_errors import file_page_error, is_cut_by_close

_CUT = (
    "Fetch API cannot load https://vectortiles.geo.admin.ch/fonts/"
    "Frutiger%20Neue%20Regular/0-255.pbf due to access control checks."
)


def _error(name: str, message: str, stack: str = "at f (x.js:1:1)") -> SimpleNamespace:
    """Build a stand-in for Playwright's page error."""
    return SimpleNamespace(name=name, message=message, stack=stack)


@pytest.mark.parametrize(
    "message", [_CUT, "Cache API operation failed: Context is stopped"]
)
def test_webkits_wordings_for_a_cut_request_are_recognised(message: str) -> None:
    """Both of WebKit's wordings for a request cut mid-flight are known."""
    assert is_cut_by_close(message)


def test_an_ordinary_error_is_not_a_cut_request() -> None:
    """A real script error is never mistaken for a cut request."""
    assert not is_cut_by_close("ReferenceError: pwaMap is not defined")


def test_a_cut_request_during_the_journey_still_fails_it() -> None:
    """Before teardown starts the close, a cut request is the app's doing."""
    errors: list[str] = []
    file_page_error(_error("TypeError", _CUT), errors, {"closing": False})
    assert len(errors) == 1


def test_a_request_the_close_cut_is_not_counted() -> None:
    """Once the close has begun, WebKit's cut-request error is the close's."""
    errors: list[str] = []
    file_page_error(_error("TypeError", _CUT), errors, {"closing": True})
    assert errors == []


def test_any_other_error_during_the_close_still_fails() -> None:
    """The close excuses cut requests only, not a script that died."""
    errors: list[str] = []
    file_page_error(
        _error("ReferenceError", "x is not defined"), errors, {"closing": True}
    )
    assert errors == ["ReferenceError: x is not defined\nat f (x.js:1:1)"]


def test_an_anonymous_rejection_is_never_counted() -> None:
    """No name and no stack names nothing anyone can act on."""
    errors: list[str] = []
    file_page_error(_error("", "undefined", stack=""), errors, {"closing": False})
    assert errors == []
