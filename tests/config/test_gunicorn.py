"""
tests/config/test_gunicorn.py — How many requests the web service answers at once.

SNOW-1790. Loaded through gunicorn's own config class, with the variable a
host sets to start more processes.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from django.conf import settings
from gunicorn.app.wsgiapp import WSGIApplication


def test_one_process_answers_several_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    """One gthread worker, whatever WEB_CONCURRENCY says."""
    monkeypatch.setenv("WEB_CONCURRENCY", "3")
    monkeypatch.delenv("GUNICORN_CMD_ARGS", raising=False)
    path = Path(settings.BASE_DIR) / "gunicorn.conf.py"
    monkeypatch.setattr("sys.argv", ["gunicorn", "--config", str(path), "config.wsgi"])

    cfg = WSGIApplication().cfg

    assert cfg is not None
    assert cfg.workers == 1
    assert cfg.worker_class_str == "gthread"
    assert cfg.threads > 1
    assert cfg.max_requests > 0
    assert cfg.keepalive >= 60
