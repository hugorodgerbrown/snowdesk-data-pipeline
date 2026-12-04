"""
tests/core/test_http.py — Tests for apps.core.http.

``client_ip``: the leftmost-XFF path, multi-hop XFF chains, whitespace
trimming, missing/empty header fallback to REMOTE_ADDR, and the
empty-string fallback when neither header is present.

``is_speculative`` (SNOW-551): which requests a browser made on its own
initiative rather than because somebody chose to visit.

``origin_path`` (SNOW-1587): the page the sign-in and feedback links name,
which on those pages is the page they were reached from, never themselves.

``nested_origin_url``: the clean URL those pages redirect an old chain to.
"""

from __future__ import annotations

from urllib.parse import urlencode

import pytest
from django.test import RequestFactory

from apps.core.http import (
    client_ip,
    is_speculative,
    nested_origin_url,
    origin_path,
)


class TestClientIp:
    """Tests for client_ip(request)."""

    @pytest.fixture()
    def rf(self) -> RequestFactory:
        """Return a Django RequestFactory for building synthetic requests."""
        return RequestFactory()

    def test_returns_remote_addr_when_no_xff(self, rf: RequestFactory) -> None:
        """Falls back to REMOTE_ADDR when X-Forwarded-For is absent."""
        request = rf.get("/", REMOTE_ADDR="203.0.113.5")
        assert client_ip(request) == "203.0.113.5"

    def test_prefers_leftmost_xff_entry(self, rf: RequestFactory) -> None:
        """Returns the leftmost (client) entry from X-Forwarded-For."""
        request = rf.get(
            "/",
            HTTP_X_FORWARDED_FOR="203.0.113.1, 10.0.0.1, 172.16.0.1",
            REMOTE_ADDR="10.0.0.1",
        )
        assert client_ip(request) == "203.0.113.1"

    def test_single_xff_entry(self, rf: RequestFactory) -> None:
        """A single X-Forwarded-For value is returned as-is."""
        request = rf.get(
            "/",
            HTTP_X_FORWARDED_FOR="203.0.113.42",
            REMOTE_ADDR="10.0.0.1",
        )
        assert client_ip(request) == "203.0.113.42"

    def test_xff_leading_whitespace_stripped(self, rf: RequestFactory) -> None:
        """Whitespace around entries in X-Forwarded-For is stripped."""
        request = rf.get(
            "/",
            HTTP_X_FORWARDED_FOR="  203.0.113.7  , 10.0.0.1",
            REMOTE_ADDR="10.0.0.1",
        )
        assert client_ip(request) == "203.0.113.7"

    def test_returns_empty_string_when_neither_header_present(
        self, rf: RequestFactory
    ) -> None:
        """Returns '' when both X-Forwarded-For and REMOTE_ADDR are absent."""
        request = rf.get("/")
        # Remove REMOTE_ADDR if RequestFactory set it.
        request.META.pop("REMOTE_ADDR", None)
        request.META.pop("HTTP_X_FORWARDED_FOR", None)
        assert client_ip(request) == ""

    def test_empty_xff_falls_back_to_remote_addr(self, rf: RequestFactory) -> None:
        """An empty X-Forwarded-For header falls back to REMOTE_ADDR."""
        request = rf.get(
            "/",
            HTTP_X_FORWARDED_FOR="",
            REMOTE_ADDR="203.0.113.9",
        )
        assert client_ip(request) == "203.0.113.9"


class TestIsSpeculative:
    """Tests for is_speculative(request) — SNOW-551."""

    @pytest.fixture()
    def rf(self) -> RequestFactory:
        """Return a Django RequestFactory for building synthetic requests."""
        return RequestFactory()

    def test_plain_get_is_a_real_visit(self, rf: RequestFactory) -> None:
        """A GET with no Sec-Purpose is somebody actually visiting."""
        assert is_speculative(rf.get("/")) is False

    @pytest.mark.parametrize("purpose", ["prefetch", "prerender"])
    def test_speculative_purposes(self, rf: RequestFactory, purpose: str) -> None:
        """prefetch and prerender are both the browser's own initiative."""
        assert is_speculative(rf.get("/", HTTP_SEC_PURPOSE=purpose)) is True

    def test_structured_header_value(self, rf: RequestFactory) -> None:
        """Sec-Purpose is structured — match on the token, not the whole value."""
        request = rf.get("/", HTTP_SEC_PURPOSE="prefetch;anonymous-client-ip")
        assert is_speculative(request) is True

    def test_case_insensitive(self, rf: RequestFactory) -> None:
        """Header values are matched case-insensitively."""
        assert is_speculative(rf.get("/", HTTP_SEC_PURPOSE="Prefetch")) is True

    def test_head_is_speculative_whatever_the_header_says(
        self, rf: RequestFactory
    ) -> None:
        """A HEAD fetches no content for a human to read."""
        assert is_speculative(rf.head("/")) is True

    def test_other_purposes_are_real_visits(self, rf: RequestFactory) -> None:
        """An unrecognised Sec-Purpose does not suppress logging."""
        assert is_speculative(rf.get("/", HTTP_SEC_PURPOSE="navigate")) is False


class TestOriginPath:
    """Tests for origin_path(request) (SNOW-1587)."""

    @pytest.fixture()
    def rf(self) -> RequestFactory:
        """Return a Django RequestFactory for building synthetic requests."""
        return RequestFactory()

    def test_an_ordinary_page_is_itself(self, rf: RequestFactory) -> None:
        """Off the sign-in and feedback pages the current page is named."""
        assert origin_path(rf.get("/map/", {"d": "2026-12-01"})) == "/map/?d=2026-12-01"

    def test_sign_in_names_its_next(self, rf: RequestFactory) -> None:
        """On sign-in the page named is the one it was reached from."""
        request = rf.get("/account/sign-in/", {"next": "/resorts/saas-fee/"})
        assert origin_path(request) == "/resorts/saas-fee/"

    def test_feedback_names_its_from(self, rf: RequestFactory) -> None:
        """On feedback the page named is the one it was reached from."""
        request = rf.get("/feedback/", {"from": "/map/?resort=leysin"})
        assert origin_path(request) == "/map/?resort=leysin"

    def test_thanks_names_its_from(self, rf: RequestFactory) -> None:
        """The thank-you page carries ``from`` too and is unwrapped the same."""
        request = rf.get("/feedback/thanks/", {"from": "/help/"})
        assert origin_path(request) == "/help/"

    def test_nested_chains_unwrap_to_the_real_page(self, rf: RequestFactory) -> None:
        """The chain the scraper built comes back to the page at its centre."""
        inner = "/feedback/?from=%2Fresorts%2Fsaas-fee%2F"
        middle = "/account/sign-in/?next=" + inner.replace("%", "%25").replace(
            "?", "%3F"
        ).replace("=", "%3D")
        request = rf.get("/account/sign-in/", {"next": middle})
        assert origin_path(request) == "/resorts/saas-fee/"

    def test_a_chain_past_the_cap_is_the_home_page(self, rf: RequestFactory) -> None:
        """More nesting than a person could click through answers ``/``."""
        url = "/resorts/saas-fee/"
        for _ in range(5):
            url = "/feedback/?" + urlencode({"from": url})
        request = rf.get("/feedback/", {"from": url})
        assert origin_path(request) == "/"

    @pytest.mark.parametrize(
        "candidate",
        ["https://evil.example/", "//evil.example/", "resorts/x/", "", "/\\evil"],
    )
    def test_an_unsafe_origin_is_the_home_page(
        self, rf: RequestFactory, candidate: str
    ) -> None:
        """Anything but a same-site relative path is replaced by ``/``."""
        request = rf.get("/account/sign-in/", {"next": candidate})
        assert origin_path(request) == "/"

    def test_an_unknown_path_is_itself(self, rf: RequestFactory) -> None:
        """A path no URL matches is named as it is."""
        assert origin_path(rf.get("/no-such-page/")) == "/no-such-page/"


class TestNestedOriginUrl:
    """Tests for nested_origin_url(request): old chains get one clean URL."""

    @pytest.fixture()
    def rf(self) -> RequestFactory:
        """Return a Django RequestFactory for building synthetic requests."""
        return RequestFactory()

    def test_a_chain_unwraps_to_the_page_at_its_centre(
        self, rf: RequestFactory
    ) -> None:
        """The crawler's chain becomes the feedback page for the real page."""
        url = "/help/how-to-read-a-bulletin/"
        for wrapper in ("/feedback/", "/account/sign-in/"):
            param = "next" if "sign-in" in wrapper else "from"
            url = f"{wrapper}?{urlencode({param: url})}"
        request = rf.get("/feedback/", {"from": url})
        assert nested_origin_url(request) == (
            "/feedback/?from=%2Fhelp%2Fhow-to-read-a-bulletin%2F"
        )

    def test_sign_in_keeps_its_other_parameters(self, rf: RequestFactory) -> None:
        """Only ``next`` is rewritten; ``intent`` rides along."""
        request = rf.get(
            "/account/sign-in/",
            {"next": "/feedback/?from=%2Fmap%2F", "intent": "upload"},
        )
        assert nested_origin_url(request) == (
            "/account/sign-in/?next=%2Fmap%2F&intent=upload"
        )

    def test_a_chain_past_the_cap_goes_home(self, rf: RequestFactory) -> None:
        """Deeper than ``origin_path`` unwraps, the origin is ``/``."""
        url = "/map/"
        for _ in range(6):
            url = "/feedback/?" + urlencode({"from": url})
        request = rf.get("/feedback/", {"from": url})
        assert nested_origin_url(request) == "/feedback/?from=%2F"

    @pytest.mark.parametrize(
        ("path", "data"),
        [
            ("/feedback/", {"from": "/map/?d=2026-12-01"}),
            ("/feedback/", {}),
            ("/feedback/thanks/", {"from": "/help/"}),
            ("/account/sign-in/", {"next": "/resorts/saas-fee/"}),
            ("/map/", {"from": "/feedback/"}),
            ("/account/sign-in/", {"next": "http://["}),
            ("/feedback/", {"from": "http://["}),
        ],
    )
    def test_a_clean_url_is_left_alone(
        self, rf: RequestFactory, path: str, data: dict[str, str]
    ) -> None:
        """No chain, or not a sign-in or feedback page: no redirect."""
        assert nested_origin_url(rf.get(path, data)) is None

    def test_a_post_is_left_alone(self, rf: RequestFactory) -> None:
        """A form post is never redirected, whatever its query string."""
        request = rf.post("/feedback/?from=%2Ffeedback%2F")
        assert nested_origin_url(request) is None
