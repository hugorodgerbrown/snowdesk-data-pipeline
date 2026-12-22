"""Tests for bin/render-feature-map — the feature map renderer.

Two jobs. The registry guard reads the real ``docs/features.yaml`` and the
shipped waffle manifest, so a flag added without a feature (or a feature
naming a flag that is gone) fails here, which is what keeps the registry in
step with the product. The rest unit-tests the status rules against small
synthetic registries and synthetic flag and ticket answers, because those
rules are where the decisions live.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from apps.core.management.commands.sync_waffle_flags import DEFAULT_MANIFEST_PATH
from apps.core.services.waffle_sync import load_manifest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
RENDER_FEATURE_MAP = REPO_ROOT / "bin" / "render-feature-map"


def _load() -> ModuleType:
    """Import the extensionless renderer as a module."""
    spec = importlib.util.spec_from_loader(
        "render_feature_map",
        importlib.machinery.SourceFileLoader(
            "render_feature_map", str(RENDER_FEATURE_MAP)
        ),
    )
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["render_feature_map"] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


fm = _load()


def _feature(**kwargs: Any) -> dict[str, Any]:
    """A registry entry with the required keys filled in."""
    return {"name": "Thing", "what": "Does a thing", "status": "live", **kwargs}


# --- The registry guard --------------------------------------------------------


def test_registry_loads() -> None:
    """The shipped registry passes its own shape check and is not empty."""
    data = fm.load_registry(fm.DEFAULT_REGISTRY)
    assert sum(len(g["features"]) for g in data["groups"]) > 50


def test_every_manifest_flag_is_a_feature() -> None:
    """A manifest flag no feature names is a gated feature missing from the map."""
    manifest = {spec.name for spec in load_manifest(DEFAULT_MANIFEST_PATH)}
    named = fm.registry_flags(fm.load_registry(fm.DEFAULT_REGISTRY))
    assert manifest - named == set(), "add these flags' features to docs/features.yaml"


def test_every_feature_flag_is_in_the_manifest() -> None:
    """A feature naming a removed flag would be drawn from a flag that is gone."""
    manifest = {spec.name for spec in load_manifest(DEFAULT_MANIFEST_PATH)}
    named = fm.registry_flags(fm.load_registry(fm.DEFAULT_REGISTRY))
    assert named - manifest == set(), "these flags are not in the manifest"


# --- Shape checks --------------------------------------------------------------


@pytest.mark.parametrize(
    "entry",
    [
        _feature(colour="red"),
        _feature(status="shipped"),
        _feature(what=""),
        _feature(tickets=["SNOW-1"]),
        _feature(status="planned", flag="x"),
        _feature(status="planned", stage="soon"),
        _feature(stage="next"),
    ],
)
def test_check_feature_rejects(entry: dict[str, Any]) -> None:
    """Unknown keys and values, and keys on the wrong status, are refused."""
    with pytest.raises(fm.RegistryError):
        fm.check_feature("Group", entry)


# --- Status rules --------------------------------------------------------------

FLAGS = {
    "open": {"name": "open", "everyone": True, "superusers": True},
    "su": {"name": "su", "everyone": None, "superusers": True, "staff": False},
    "staff": {"name": "staff", "everyone": None, "superusers": False, "staff": True},
}


@pytest.mark.parametrize(
    ("flag", "expected"),
    [
        ("open", ["live", "Thing", "Does a thing", ""]),
        ("su", ["gated", "Thing", "Does a thing", "superusers"]),
        ("staff", ["gated", "Thing", "Does a thing", "staff"]),
    ],
)
def test_flag_decides_live_or_gated(flag: str, expected: list[str]) -> None:
    """A flagged feature is Live only while its flag is on for everyone."""
    warn: list[str] = []
    assert fm.resolve(_feature(flag=flag), FLAGS, {}, warn) == expected
    assert warn == []


def test_unknown_flag_warns_and_draws_live() -> None:
    """A flag production does not hold is reported, not silently gated."""
    warn: list[str] = []
    assert fm.resolve(_feature(flag="gone"), FLAGS, {}, warn)[0] == "live"
    assert warn == ["Thing: flag gone is not in production"]


@pytest.mark.parametrize(
    ("states", "stage"),
    [
        (["Backlog"], "later"),
        (["Backlog", "In Progress"], "next"),
        (["Requires input"], "next"),
        (["Todo"], "next"),
    ],
)
def test_tickets_decide_next_or_later(states: list[str], stage: str) -> None:
    """Any moving ticket makes a planned feature Next."""
    ids = [f"SNOW-{n}" for n in range(1, len(states) + 1)]
    entry = _feature(status="planned", tickets=ids)
    result = fm.resolve(entry, FLAGS, dict(zip(ids, states, strict=True)), [])
    assert result[0] == stage


def test_done_tickets_stay_next_until_released() -> None:
    """A merged ticket is not in production yet, so its feature stays Next."""
    warn: list[str] = []
    entry = _feature(status="planned", tickets=["SNOW-1"])
    assert fm.resolve(entry, FLAGS, {"SNOW-1": "Done"}, warn)[0] == "next"
    assert warn == ["Thing: done, so Next until released; if released, move to live"]


def test_dropped_tickets_warn() -> None:
    """A planned feature whose tickets were all dropped is reported, and Later."""
    warn: list[str] = []
    entry = _feature(status="planned", tickets=["SNOW-1"])
    assert fm.resolve(entry, FLAGS, {"SNOW-1": "Canceled"}, warn)[0] == "later"
    assert warn == ["Thing: every ticket was dropped; remove it or ticket it again"]


def test_planned_without_tickets_uses_stage() -> None:
    """With no ticket, the registry's own stage decides."""
    entry = _feature(status="planned", stage="next")
    assert fm.resolve(entry, FLAGS, {}, [])[0] == "next"
    assert fm.resolve(_feature(status="planned"), FLAGS, {}, [])[0] == "later"


def test_tag_shortens_ticket_ids() -> None:
    """Several tickets read "SNOW-1662, 1645"."""
    assert fm.shorten(["SNOW-1662", "SNOW-1645"]) == "SNOW-1662, 1645"


# --- Rendering -----------------------------------------------------------------


def test_render_end_to_end(tmp_path: Path) -> None:
    """The command reads both answers and writes a page carrying the data."""
    registry = tmp_path / "features.yaml"
    registry.write_text(
        "groups:\n"
        "  - name: G\n"
        "    features:\n"
        "      - {name: A, what: '</script> x', status: live, flag: su}\n"
        "      - {name: B, what: b, status: planned, tickets: [SNOW-9]}\n",
        encoding="utf-8",
    )
    flags = tmp_path / "flags.json"
    flags.write_text(json.dumps({"flags": list(FLAGS.values())}), encoding="utf-8")
    tickets = tmp_path / "tickets.json"
    tickets.write_text(
        json.dumps([{"identifier": "SNOW-9", "status": "In Review"}]),
        encoding="utf-8",
    )
    out = tmp_path / "page.html"
    fm.main(
        [
            "--registry", str(registry),
            "--flags", str(flags),
            "--tickets", str(tickets),
            "--release", "115",
            "--date", "2026-12-22",
            "--output", str(out),
        ]
    )  # fmt: skip
    html = out.read_text(encoding="utf-8")
    assert "on 22 Dec 2026 (release 115)" in html
    assert '["gated", "A", "<\\/script> x", "superusers"]' in html
    assert '["next", "B", "b", "SNOW-9"]' in html
