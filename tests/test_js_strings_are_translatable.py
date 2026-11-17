"""
tests/test_js_strings_are_translatable.py — the JS↔template string contract
(SNOW-620).

Eight modules stopped writing user-facing English as JS literals and
started reading it out of a `<template>` their surface partial renders.
That pairing is held together by nothing but a matching string key, and it
fails *silently*: rename a `data-string` in the template, or a key in the
JS fallback object, and the module quietly serves its English fallback
forever. Nothing goes red, nothing logs, and the locale is simply never
used. This module is what makes that loud.

`bin/i18n-lint` covers the other direction — a string that never got
marshalled at all.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from django.test import Client
from django.urls import reverse

REPO_ROOT = Path(__file__).resolve().parent.parent
JS_ROOT = REPO_ROOT / "static" / "js"
TEMPLATE_ROOTS = (REPO_ROOT / "templates", REPO_ROOT / "apps")

# `self.pwaStrings.read('<id>', { … })` — the id plus the whole fallback
# object, which is then mined for its keys.
READ_CALL_RE = re.compile(
    r"pwaStrings\.read\(\s*['\"](?P<template_id>[^'\"]+)['\"]\s*,\s*\{"
    r"(?P<body>.*?)\n\s*\}\s*\)",
    re.S,
)

# The same call with the fallbacks passed as a NAMED constant rather than
# an object literal — `pwaStrings.read('<id>', FALLBACKS)`. SNOW-907's
# offline audit is the first module that needs the object in its own right:
# it also runs on static/offline.html, where `pwaStrings` is not loaded at
# all, and there the fallbacks are not a safety net but the copy. Inlining
# seventy strings at the call site to satisfy the scan above would be the
# tail wagging the dog, so the scan follows the name instead.
READ_CALL_NAMED_RE = re.compile(
    r"pwaStrings\.read\(\s*['\"](?P<template_id>[^'\"]+)['\"]\s*,\s*"
    r"(?P<name>[A-Z][A-Z0-9_]*)\s*\)"
)

# A key in that object literal: bare (`close:`) or quoted (`'no-coverage':`).
# Anchored to the start of a line so a `:` inside a string value cannot
# masquerade as one. The indent varies — map.js reads at module scope, the
# rest inside an IIFE — so it is matched loosely rather than pinned.
FALLBACK_KEY_RE = re.compile(
    r"^\s+(?:['\"](?P<quoted>[^'\"]+)['\"]|(?P<bare>[A-Za-z_$][\w$]*))\s*:",
    re.M,
)

# The helper itself, whose module docstring demonstrates a `read()` call.
# Documentation of the API is not a use of it.
HELPER = "i18n_strings.js"

TEMPLATE_BLOCK_RE = re.compile(
    r"<template\s+id=\"(?P<id>[^\"]+)\"\s*>(?P<body>.*?)</template>", re.S
)
DATA_STRING_RE = re.compile(r"data-string=\"(?P<key>[^\"]+)\"")


def _js_read_calls() -> dict[str, tuple[Path, set[str]]]:
    """Map each strings-template id to the module and keys that expect it."""
    out: dict[str, tuple[Path, set[str]]] = {}
    for path in sorted(JS_ROOT.rglob("*.js")):
        if path.name == HELPER:
            continue
        text = path.read_text(encoding="utf-8")
        for match in READ_CALL_RE.finditer(text):
            keys = {
                m.group("quoted") or m.group("bare")
                for m in FALLBACK_KEY_RE.finditer(match.group("body"))
            }
            out[match.group("template_id")] = (path, keys)
        for match in READ_CALL_NAMED_RE.finditer(text):
            body = _named_object_body(text, match.group("name"))
            if body is None:
                pytest.fail(
                    f"{path.name} reads '{match.group('template_id')}' with "
                    f"{match.group('name')}, which is not declared as an object "
                    f"literal in the same file — the scan cannot see its keys."
                )
            keys = {
                m.group("quoted") or m.group("bare")
                for m in FALLBACK_KEY_RE.finditer(body)
            }
            out[match.group("template_id")] = (path, keys)
    return out


def _named_object_body(text: str, name: str) -> str | None:
    """The body of a `var <name> = { … };` object literal in `text`.

    Brace-counted rather than matched by regex: the fallback objects hold
    apostrophes and braces inside their copy, and a lazy `.*?` would stop
    at the first `}` in a sentence.
    """
    start = text.find(f"var {name} = {{")
    if start == -1:
        return None
    open_at = text.index("{", start)
    depth = 0
    for index in range(open_at, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return text[open_at + 1 : index]
    return None


def _template_blocks() -> dict[str, tuple[Path, set[str]]]:
    """Map each rendered strings-template id to its file and its keys."""
    out: dict[str, tuple[Path, set[str]]] = {}
    for root in TEMPLATE_ROOTS:
        for path in sorted(root.rglob("*.html")):
            text = path.read_text(encoding="utf-8")
            for match in TEMPLATE_BLOCK_RE.finditer(text):
                template_id = match.group("id")
                if not template_id.endswith("-strings-template"):
                    continue
                out[template_id] = (
                    path,
                    {
                        m.group("key")
                        for m in DATA_STRING_RE.finditer(match.group("body"))
                    },
                )
    return out


JS_CALLS = _js_read_calls()
TEMPLATES = _template_blocks()


def test_the_scan_found_the_modules_it_is_meant_to_cover() -> None:
    """Guard the regexes themselves.

    Every assertion below is driven by these two scans, so a regex that
    silently matched nothing would turn this whole module into a no-op that
    reports green. SNOW-620 converted eight modules.
    """
    assert len(JS_CALLS) >= 9, sorted(JS_CALLS)
    assert len(TEMPLATES) >= 9, sorted(TEMPLATES)


@pytest.mark.parametrize("template_id", sorted(JS_CALLS))
def test_every_module_has_a_template_rendering_its_strings(template_id: str) -> None:
    """A module reading an id nothing renders serves English forever."""
    module, _ = JS_CALLS[template_id]

    assert template_id in TEMPLATES, (
        f"{module.name} reads '{template_id}', but no template renders it — "
        f"the module will silently fall back to English in every locale."
    )


@pytest.mark.parametrize("template_id", sorted(JS_CALLS))
def test_every_key_the_module_expects_is_rendered(template_id: str) -> None:
    """A key present in JS but absent from the template is a silent fallback."""
    module, js_keys = JS_CALLS[template_id]
    if template_id not in TEMPLATES:
        pytest.skip("covered by test_every_module_has_a_template_rendering_its_strings")
    template, template_keys = TEMPLATES[template_id]

    missing = js_keys - template_keys
    assert not missing, (
        f"{module.name} expects {sorted(missing)} from '{template_id}', but "
        f"{template.name} does not render them — untranslatable in every locale."
    )


@pytest.mark.parametrize("template_id", sorted(TEMPLATES))
def test_no_template_renders_a_string_nothing_reads(template_id: str) -> None:
    """The reverse: copy translated, paid for, and never shown.

    Catches the rename done in the template but not the JS, which the
    forward check cannot see.
    """
    template, template_keys = TEMPLATES[template_id]
    if template_id not in JS_CALLS:
        pytest.fail(f"{template.name} renders '{template_id}', but no module reads it.")
    module, js_keys = JS_CALLS[template_id]

    orphaned = template_keys - js_keys
    assert not orphaned, (
        f"{template.name} renders {sorted(orphaned)} for '{template_id}', but "
        f"{module.name} never reads them."
    )


def _virtualenv_dir_names() -> list[str]:
    """Return the name of every virtualenv sitting in the repository root.

    ``makemessages`` walks the whole tree, and a virtualenv is a tree of
    third-party source: ``click``'s own catalogue strings raise a *fatal*
    xgettext error, which fails this test for a reason that has nothing to
    do with the repository. Ignoring ``.venv`` and ``.tox`` by name is not
    enough — a tox run with a mis-set ``toxworkdir`` leaves envs named after
    their tox environment (``test/``, ``lint/``, ``django-checks/``) in the
    root, and those are what actually broke this test locally. Detect them
    by their ``pyvenv.cfg`` instead, which is what makes a directory a
    virtualenv regardless of its name.

    Returns:
        Directory names, relative to the repo root, safe to pass to
        ``makemessages --ignore``.

    """
    return sorted(
        child.name
        for child in REPO_ROOT.iterdir()
        if child.is_dir() and (child / "pyvenv.cfg").exists()
    )


class TestMakemessages:
    """The end-to-end claim: these strings now reach the catalogue."""

    @pytest.mark.skipif(
        shutil.which("xgettext") is None,
        reason=(
            "gettext is a local-only requirement — docs/i18n.md is explicit "
            "that CI and the build container do not install it."
        ),
    )
    def test_previously_invisible_strings_reach_the_po_file(
        self, tmp_path: Path
    ) -> None:
        """Run makemessages for real and look for the strings in the output.

        The static checks above prove the JS and the templates agree with
        each other. Only this proves the premise underneath them — that a
        string in a `<template>` is a string `makemessages` can see, which
        is the entire reason for the change.
        """
        locale_dir = tmp_path / "locale"
        locale_dir.mkdir()

        ignore_args: list[str] = []
        # ``.tox`` is the tox workdir: a directory *of* virtualenvs rather
        # than one itself, so the pyvenv.cfg probe below does not see it.
        for pattern in ("node_modules", ".tox", *_virtualenv_dir_names()):
            ignore_args += ["--ignore", pattern]

        result = subprocess.run(  # noqa: S603
            [
                sys.executable,
                "manage.py",
                "makemessages",
                "-l",
                "de",
                "--no-location",
                *ignore_args,
            ],
            capture_output=True,
            text=True,
            check=False,
            cwd=REPO_ROOT,
            env={
                "PATH": Path(sys.executable).parent.as_posix()
                + ":"
                + os.environ.get("PATH", ""),
                "DJANGO_SETTINGS_MODULE": "config.settings.development",
                "HOME": os.environ.get("HOME", ""),
            },
        )
        po_path = REPO_ROOT / "locale" / "de" / "LC_MESSAGES" / "django.po"
        try:
            assert result.returncode == 0, result.stderr
            catalogue = po_path.read_text(encoding="utf-8")

            # One string from each of the surfaces this ticket converted.
            for msgid in (
                "Not cached — view online first",  # map_layer_sync_status.js
                "Sign in to save a place.",  # favourites.js
                "Play timelapse",  # map.js
                "Something went wrong — please try again.",  # report.js
                "Snowdesk needs a refresh",  # sw_register.js
                "No syncs yet.",  # sync_log.js
                "No bulletin coverage for this location.",  # favourites_offline.js
                "Five lists of what you have saved, each opened by its own roundel.",  # the Saved rail's tour step
            ):
                assert msgid in catalogue, f"{msgid!r} did not reach the catalogue"
        finally:
            # makemessages writes into the repo's own LOCALE_PATHS; the de
            # catalogue is a scratch artefact of this test, not a tracked file.
            shutil.rmtree(po_path.parent.parent, ignore_errors=True)


class TestLoadOrder:
    """`i18n_strings.js` must execute before every module that reads it."""

    # Consumers whose <script> tag is declared inside a surface partial that
    # renders in {% block content %} — i.e. EARLIER in the document than the
    # script block at the end of <body>.
    CONTENT_BLOCK_CONSUMERS = (
        "js/report.js",
        "js/favourites.js",
        "js/map_downloads_manager.js",
    )

    @pytest.mark.django_db
    def test_the_helper_is_ordered_before_every_consumer(self, client: Client) -> None:
        """Every `pwaStrings` consumer loads after the helper, on the map page.

        Deferred scripts execute in DOCUMENT order, and each consumer calls
        `window.pwaStrings.read()` at IIFE time. A consumer that runs first
        gets `undefined` and throws, taking its whole surface down.

        This is a real regression, not a hypothetical: the helper was first
        placed with the scripts at the end of `<body>`, below
        `{% block content %}`. The three modules above are loaded from
        surface partials rendered *inside* that block, so all three threw on
        the map homepage and the e2e suite went red across the board. Vitest
        cannot see it — those suites import the helper explicitly first.

        Asserted on rendered output rather than by reading the template, so
        it holds however the tags get moved between base, blocks and
        partials.
        """
        html = client.get(reverse("public:map")).content.decode()

        helper = html.find("js/i18n_strings.js")
        assert helper != -1, "i18n_strings.js is not loaded on the map page"

        for consumer in self.CONTENT_BLOCK_CONSUMERS:
            at = html.find(consumer)
            assert at != -1, f"{consumer} is not loaded on the map page"
            assert helper < at, (
                f"{consumer} is loaded BEFORE i18n_strings.js — it calls "
                f"window.pwaStrings at IIFE time, so it will throw and take "
                f"its surface down. Move the helper earlier, not the consumer."
            )

    @pytest.mark.django_db
    def test_the_helper_is_ordered_before_every_consumer_sitewide(
        self, client: Client
    ) -> None:
        """The same, for the consumer that loads on every page.

        `favourites_offline.js` is declared in `base.html` itself rather
        than a surface partial, so it moves independently of the three
        above and needs its own assertion.
        """
        html = client.get(reverse("public:map")).content.decode()

        helper = html.find("js/i18n_strings.js")
        consumer = html.find("js/favourites_offline.js")

        assert helper != -1
        assert consumer != -1
        assert helper < consumer
