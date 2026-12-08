"""Tests for bin/render-social-briefing — the CI slide photographer (SNOW-1631).

The network is never reached: the API's opener, the renderer and the
uploader are all stand-ins. What matters most is the dry-run boundary — a
dry run makes one GET and nothing else: no upload, no POST, no call to Meta
— and that a real run renders only a PENDING post, reports READY with the
uploaded URLs, and reports a failure back to Snowdesk.
"""

from __future__ import annotations

import datetime
import email.message
import importlib.machinery
import importlib.util
import io
import json
import sys
import urllib.error
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT = REPO_ROOT / "bin" / "render-social-briefing"

DAY = datetime.date(2026, 12, 7)
BASE = "https://snowdesk.example.test"
IMAGES = "https://social.example.test"


def _load() -> ModuleType:
    """Import the extensionless script as a module."""
    spec = importlib.util.spec_from_loader(
        "render_social_briefing",
        importlib.machinery.SourceFileLoader("render_social_briefing", str(SCRIPT)),
    )
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["render_social_briefing"] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


rsb = _load()


class _Response(io.BytesIO):
    """A urlopen response: readable and a context manager."""

    def __enter__(self) -> _Response:
        """Return itself."""
        return self

    def __exit__(self, *exc: object) -> None:
        """Nothing to close."""


class FakeSite:
    """Plays Snowdesk's render API; records every request."""

    def __init__(self, briefing: dict[str, Any]) -> None:
        """Hold what the GET answers."""
        self.briefing = briefing
        self.requests: list[tuple[str, str, Any]] = []

    def __call__(self, request: Any, timeout: float) -> _Response:
        """Answer one request."""
        body = json.loads(request.data) if request.data else None
        self.requests.append((request.get_method(), request.full_url, body))
        assert request.full_url.startswith(BASE), request.full_url
        assert request.get_header("Authorization") == "Bearer token"
        # Cloudflare refuses urllib's default User-Agent (error 1010).
        assert request.get_header("User-agent") == rsb.USER_AGENT
        if request.get_method() == "GET":
            return _Response(json.dumps(self.briefing).encode())
        return _Response(b'{"status": "READY"}')

    def methods(self) -> list[str]:
        """Return each request's method."""
        return [method for method, _url, _body in self.requests]


def _config(tmp_path: Path, *, dry_run: bool, resort: str | None = None) -> Any:
    """Return a run's Config."""
    return rsb.Config(
        base_url=BASE,
        token="token",
        day=DAY,
        resort=resort,
        dry_run=dry_run,
        out_dir=tmp_path,
        image_base=IMAGES,
        endpoint="https://r2.example.test",
    )


def _pending(post_id: int = 7) -> dict[str, Any]:
    """Return the GET answer for a PENDING Verbier post."""
    return {
        "id": post_id,
        "status": "PENDING",
        "resort": "verbier",
        "slides": rsb.slide_paths("verbier", DAY),
        "preview": False,
    }


def _renderer(calls: list[list[str]]) -> Any:
    """Return a renderer that writes nothing and records the URLs."""

    def render(urls: list[str], out_dir: Path) -> list[Path]:
        calls.append(list(urls))
        return [out_dir / f"slide-{n}.jpg" for n in range(1, len(urls) + 1)]

    return render


def _no_upload(*args: Any, **kwargs: Any) -> list[str]:
    """Fail the test if anything is uploaded."""
    raise AssertionError("uploaded in a dry run")


class TestDryRun:
    """The pure boundary: one GET, then only files on the runner."""

    def test_renders_and_uploads_nothing_posts_nothing(self, tmp_path: Path) -> None:
        """A PENDING post in a dry run: rendered; no upload, no POST."""
        site = FakeSite(_pending())
        rendered: list[list[str]] = []
        code = rsb.run(
            _config(tmp_path, dry_run=True),
            rsb.Api(BASE, "token", opener=site),
            renderer=_renderer(rendered),
            uploader=_no_upload,
        )
        assert code == 0
        assert site.methods() == ["GET"]
        assert rendered == [
            [f"{BASE}/social/briefing/verbier/2026-12-07/{n}/" for n in range(1, 6)]
        ]
        assert not any("graph.facebook.com" in url for _m, url, _b in site.requests)

    def test_renders_the_rotation_preview(self, tmp_path: Path) -> None:
        """No post yet: the preview's resort is rendered."""
        site = FakeSite(
            {"id": None, "status": None, "resort": "verbier", "preview": True}
        )
        rendered: list[list[str]] = []
        rsb.run(
            _config(tmp_path, dry_run=True),
            rsb.Api(BASE, "token", opener=site),
            renderer=_renderer(rendered),
            uploader=_no_upload,
        )
        assert len(rendered[0]) == 5
        assert site.methods() == ["GET"]

    def test_resort_override(self, tmp_path: Path) -> None:
        """--resort renders another resort's slides."""
        site = FakeSite(_pending())
        rendered: list[list[str]] = []
        rsb.run(
            _config(tmp_path, dry_run=True, resort="chamonix"),
            rsb.Api(BASE, "token", opener=site),
            renderer=_renderer(rendered),
            uploader=_no_upload,
        )
        assert "/social/briefing/chamonix/" in rendered[0][0]

    def test_a_render_failure_reports_nothing(self, tmp_path: Path) -> None:
        """A dry run that fails still POSTs nothing."""
        site = FakeSite(_pending())

        def broken(urls: list[str], out_dir: Path) -> list[Path]:
            raise rsb.RenderError("no chromium")

        code = rsb.run(
            _config(tmp_path, dry_run=True),
            rsb.Api(BASE, "token", opener=site),
            renderer=broken,
            uploader=_no_upload,
        )
        assert code == 1
        assert site.methods() == ["GET"]

    def test_no_resort_does_nothing(self, tmp_path: Path) -> None:
        """Nothing qualifies: exit 0, nothing rendered."""
        site = FakeSite({"id": None, "status": None, "resort": None, "preview": True})
        rendered: list[list[str]] = []
        code = rsb.run(
            _config(tmp_path, dry_run=True),
            rsb.Api(BASE, "token", opener=site),
            renderer=_renderer(rendered),
            uploader=_no_upload,
        )
        assert code == 0
        assert rendered == []


class TestRealRun:
    """Render, upload, report."""

    def test_pending_is_rendered_uploaded_and_reported_ready(
        self, tmp_path: Path
    ) -> None:
        """Four `aws s3 cp` calls, then ready with the public URLs."""
        site = FakeSite(_pending())
        commands: list[list[str]] = []
        uploader = lambda paths, job, config: rsb.upload(  # noqa: E731 — a one-line stand-in
            paths, job, config, runner=lambda cmd, check: commands.append(cmd)
        )
        code = rsb.run(
            _config(tmp_path, dry_run=False),
            rsb.Api(BASE, "token", opener=site),
            renderer=_renderer([]),
            uploader=uploader,
        )
        assert code == 0
        assert site.methods() == ["GET", "POST"]
        method, url, body = site.requests[1]
        assert url == f"{BASE}/api/social/briefing/7/ready/"
        assert body == {
            "image_urls": [
                f"{IMAGES}/briefing/2026-12-07/verbier-{n}.jpg" for n in range(1, 6)
            ]
        }
        assert len(commands) == 5
        assert commands[0][:3] == ["aws", "s3", "cp"]
        assert (
            commands[0][4] == "s3://snowdesk-social/briefing/2026-12-07/verbier-1.jpg"
        )
        assert "--endpoint-url" in commands[0]

    @pytest.mark.parametrize("status", ["READY", "PUBLISHED", "FAILED", None])
    def test_only_a_pending_post_is_rendered(
        self, tmp_path: Path, status: str | None
    ) -> None:
        """Anything else, or no post: exit 0, nothing done."""
        briefing = {**_pending(), "status": status}
        if status is None:
            briefing["id"] = None
        site = FakeSite(briefing)
        rendered: list[list[str]] = []
        code = rsb.run(
            _config(tmp_path, dry_run=False),
            rsb.Api(BASE, "token", opener=site),
            renderer=_renderer(rendered),
            uploader=_no_upload,
        )
        assert code == 0
        assert rendered == []
        assert site.methods() == ["GET"]

    def test_a_failure_is_reported(self, tmp_path: Path) -> None:
        """Render fails: POST failed with stage render and the message."""
        site = FakeSite(_pending())

        def broken(urls: list[str], out_dir: Path) -> list[Path]:
            raise rsb.RenderError("slide 3 answered 404")

        code = rsb.run(
            _config(tmp_path, dry_run=False),
            rsb.Api(BASE, "token", opener=site),
            renderer=broken,
            uploader=_no_upload,
        )
        assert code == 1
        method, url, body = site.requests[-1]
        assert (method, url) == ("POST", f"{BASE}/api/social/briefing/7/failed/")
        assert body["stage"] == "render"
        assert "slide 3 answered 404" in body["message"]

    def test_a_resort_mismatch_is_refused(self, tmp_path: Path) -> None:
        """A real run renders only the day's resort."""
        site = FakeSite(_pending())
        code = rsb.run(
            _config(tmp_path, dry_run=False, resort="chamonix"),
            rsb.Api(BASE, "token", opener=site),
            renderer=_renderer([]),
            uploader=_no_upload,
        )
        assert code == 1
        assert site.methods() == ["GET"]

    def test_upload_needs_the_bucket_settings(self, tmp_path: Path) -> None:
        """No endpoint or image origin: a clear error."""
        config = rsb.Config(
            base_url=BASE,
            token="token",
            day=DAY,
            resort=None,
            dry_run=False,
            out_dir=tmp_path,
            image_base="",
            endpoint="",
        )
        job = rsb.Job(7, "verbier", DAY, [])
        with pytest.raises(rsb.RenderError, match="R2_ENDPOINT"):
            rsb.upload([tmp_path / "a.jpg"], job, config)


class TestApi:
    """The HTTP edge."""

    def test_an_http_error_is_a_render_error(self) -> None:
        """A 401 names its status."""

        def refuse(request: Any, timeout: float) -> Any:
            raise urllib.error.HTTPError(
                request.full_url,
                401,
                "Unauthorized",
                email.message.Message(),
                io.BytesIO(b"no"),
            )

        with pytest.raises(rsb.RenderError, match="HTTP 401"):
            rsb.Api(BASE, "token", opener=refuse).get_day(DAY)

    def test_an_unreachable_site_is_a_render_error(self, tmp_path: Path) -> None:
        """No connection: exit 1, and nothing else attempted."""

        def offline(request: Any, timeout: float) -> Any:
            raise urllib.error.URLError("down")

        code = rsb.run(
            _config(tmp_path, dry_run=False),
            rsb.Api(BASE, "token", opener=offline),
            renderer=_renderer([]),
            uploader=_no_upload,
        )
        assert code == 1


class TestArguments:
    """The command line and the environment."""

    def test_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Today in Zurich, production, not a dry run."""
        monkeypatch.setenv("SOCIAL_RENDER_TOKEN", "t")
        monkeypatch.delenv("SNOWDESK_BASE_URL", raising=False)
        config = rsb.parse_args([])
        assert config.base_url == rsb.DEFAULT_BASE_URL
        assert config.dry_run is False
        assert config.day == rsb.swiss_today()

    def test_a_missing_token_stops(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """No token: argparse's usage error."""
        monkeypatch.delenv("SOCIAL_RENDER_TOKEN", raising=False)
        with pytest.raises(SystemExit):
            rsb.parse_args(["--dry-run"])

    def test_swiss_today(self) -> None:
        """23:30 UTC on 6 Dec is 7 Dec in Zurich."""
        late = datetime.datetime(2026, 12, 6, 23, 30, tzinfo=datetime.UTC)
        assert rsb.swiss_today(late) == DAY


def test_the_slide_count_matches_the_app() -> None:
    """SNOW-1637: the script's own SLIDE_COUNT is the briefing's."""
    from apps.public.social_briefing import SLIDE_COUNT

    assert rsb.SLIDE_COUNT == SLIDE_COUNT == 5
