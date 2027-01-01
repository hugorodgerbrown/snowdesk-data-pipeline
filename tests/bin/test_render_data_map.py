"""Tests for bin/render-data-map — the data map renderer and its sync guard.

Hugo asked (1 Jan 2027) for the data map to stay in sync with the ontology.
The guard tests read the real ``docs/data-map.yaml``, the Django app
registry and ``docs/ontology.yaml``, so a model added without a place on the
map, a table the ontology never names, or a link that is no longer a foreign
key fails here. The committed ``docs/img/data-map.svg`` must be exactly what
the registry draws. The rest unit-tests the shape check and the page.
"""

from __future__ import annotations

import copy
import importlib.machinery
import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml
from django.apps import apps

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
RENDER_DATA_MAP = REPO_ROOT / "bin" / "render-data-map"
ONTOLOGY = REPO_ROOT / "docs" / "ontology.yaml"

# The apps whose stored models the map accounts for, every one.
MAPPED_APPS = ("regions", "locations", "weather", "bulletins", "ingest")
ONTOLOGY_CODE = re.compile(
    r"apps\.(regions|locations|weather|bulletins)\.models\.(\w+)"
)


def _load() -> ModuleType:
    """Import the extensionless renderer as a module."""
    spec = importlib.util.spec_from_loader(
        "render_data_map",
        importlib.machinery.SourceFileLoader("render_data_map", str(RENDER_DATA_MAP)),
    )
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["render_data_map"] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


dm = _load()
REGISTRY: dict[str, Any] = dm.load_registry(dm.DEFAULT_REGISTRY)
CONCEPTS: dict[str, Any] = yaml.safe_load(ONTOLOGY.read_text(encoding="utf-8"))[
    "concepts"
]


def _stored_models() -> dict[str, str]:
    """Return every concrete model in the mapped apps, by name, with its app."""
    found: dict[str, str] = {}
    for label in MAPPED_APPS:
        for model in apps.get_app_config(label).get_models():
            if not (model._meta.abstract or model._meta.proxy):
                found[model.__name__] = label
    return found


def _model(name: str) -> Any:
    """Return the model class called ``name`` in one of the mapped apps."""
    label = _stored_models()[name]
    return apps.get_model(label, name)


def _ontology_text() -> str:
    """Return every concept's name and text as one string to search."""
    return yaml.safe_dump(CONCEPTS, allow_unicode=True, width=10_000)


# --- The committed picture ---------------------------------------------------------


def test_committed_svg_matches_the_registry() -> None:
    """docs/img/data-map.svg is exactly what the registry draws."""
    assert dm.DEFAULT_SVG.read_text(encoding="utf-8") == dm.render_svg(REGISTRY), (
        "docs/img/data-map.svg is stale: run uv run python bin/render-data-map --svg"
    )


def test_check_passes_on_the_committed_svg() -> None:
    """``--check`` exits 0 while the committed SVG matches."""
    assert dm.main(["--check"]) == 0


def test_check_fails_on_a_stale_svg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--check`` exits 1 when the committed SVG differs from the registry."""
    stale = tmp_path / "data-map.svg"
    stale.write_text("<svg/>", encoding="utf-8")
    monkeypatch.setattr(dm, "DEFAULT_SVG", stale)
    assert dm.main(["--check"]) == 1


# --- In sync with the models -------------------------------------------------------


def test_every_stored_model_is_on_the_map_or_excused() -> None:
    """Each model in the mapped apps is a table on a line or in not_on_map."""
    accounted = set(dm.table_models(REGISTRY)) | set(REGISTRY["not_on_map"])
    missing = sorted(set(_stored_models()) - accounted)
    assert not missing, (
        f"add these to docs/data-map.yaml (a line's tables, or not_on_map "
        f"with a reason): {missing}"
    )


def test_every_named_model_exists() -> None:
    """No table or exemption names a model that is gone."""
    named = set(dm.table_models(REGISTRY)) | set(REGISTRY["not_on_map"])
    gone = sorted(named - set(_stored_models()))
    assert not gone, f"docs/data-map.yaml names models that do not exist: {gone}"


def test_each_table_sits_in_the_app_it_says() -> None:
    """A table marked ``at: ingest`` is in apps.ingest, and only those are."""
    stored = _stored_models()
    wrong = [
        t["model"]
        for line in REGISTRY["lines"]
        for t in line["tables"]
        if (t["at"] == "ingest") != (stored.get(t["model"]) == "ingest")
    ]
    assert not wrong, f"wrong `at` for: {wrong}"


def test_every_link_is_a_foreign_key_between_two_lines() -> None:
    """A link's field is a real relation to its ``to`` model, across two lines."""
    on_line = dm.table_models(REGISTRY)
    for link in REGISTRY["links"]:
        model_name, _, field_name = link["field"].partition(".")
        field = _model(model_name)._meta.get_field(field_name)
        assert field.is_relation, f"{link['field']} is not a relation"
        assert field.related_model.__name__ == link["to"], (
            f"{link['field']} points at {field.related_model.__name__}, "
            f"not {link['to']}"
        )
        assert on_line[model_name] != on_line[link["to"]], (
            f"{link['field']} joins two tables on the same line"
        )


# --- In sync with the ontology -----------------------------------------------------


def test_ontology_parses_cleanly() -> None:
    """Every key in the ontology is a string and no value went missing.

    An unquoted comma inside a flow mapping (``rel: {a: B (x, y)}``) silently
    splits a relation into a bogus key with no value, and a bare ``on:``
    becomes the boolean True; both hide a relation from this guard.
    """

    def walk(node: Any, path: str) -> list[str]:
        """Return the paths of bad keys and empty values under ``node``."""
        bad: list[str] = []
        if isinstance(node, dict):
            for key, value in node.items():
                if not isinstance(key, str):
                    bad.append(f"{path}: key {key!r} is not a string (quote it)")
                elif value is None and path.endswith(".rel"):
                    bad.append(f"{path}.{key}: no value (quote the relation)")
                bad.extend(walk(value, f"{path}.{key}"))
        elif isinstance(node, list):
            for item in node:
                bad.extend(walk(item, path))
        return bad

    assert walk(CONCEPTS, "concepts") == []


def test_every_table_is_named_in_the_ontology() -> None:
    """Each table on the map is an ontology concept or named inside one."""
    text = _ontology_text()
    unnamed = [
        model
        for model in dm.table_models(REGISTRY)
        if not re.search(rf"\b{re.escape(model)}\b", text)
    ]
    assert not unnamed, (
        f"docs/ontology.yaml never names {unnamed}: add each to the concept it "
        "belongs to (its `code`), or as a concept"
    )


def test_every_ontology_model_in_scope_is_on_the_map() -> None:
    """A concept coded as a model in a mapped app is on the map or excused."""
    accounted = set(dm.table_models(REGISTRY)) | set(REGISTRY["not_on_map"])
    missing = sorted(
        {
            match.group(2)
            for concept in CONCEPTS.values()
            for match in ONTOLOGY_CODE.finditer(str(concept.get("code") or ""))
        }
        - accounted
    )
    assert not missing, f"the ontology names models the map leaves out: {missing}"


def test_every_link_draws_an_ontology_relation() -> None:
    """A link's ``rel`` is a relation of its concept that points at ``to``."""
    for link in REGISTRY["links"]:
        if "no_rel" in link:
            assert link["no_rel"].strip(), f"{link['field']}: no_rel needs a reason"
            continue
        concept, _, relation = link["rel"].partition(".")
        assert concept in CONCEPTS, f"{link['rel']}: no concept {concept}"
        rels = CONCEPTS[concept].get("rel") or {}
        assert relation in rels, f"{link['rel']}: {concept} has no relation {relation}"
        assert re.search(rf"\b{re.escape(link['to'])}\b", str(rels[relation])), (
            f"{link['rel']} is {rels[relation]!r}, which does not name {link['to']}"
        )


# --- The shape check ---------------------------------------------------------------


def test_the_registry_has_every_line() -> None:
    """The four feeds are on the map, in order."""
    assert [line["id"] for line in REGISTRY["lines"]] == [
        "bulletins",
        "resorts",
        "weather",
        "snow",
    ]


@pytest.mark.parametrize(
    "mutate, message",
    [
        (
            lambda d: d["lines"][0]["stations"][0].update(lines=["a", "b", "c"]),
            "two lines",
        ),
        (lambda d: d["lines"][0]["stations"][0].update(col=9), "out of range"),
        (lambda d: d["lines"][0]["tables"][0].update(extra="x"), "table keys"),
        (
            lambda d: d["lines"][0]["tables"][0].update(at="elsewhere"),
            "ingest or snowdesk",
        ),
        (
            lambda d: d["lines"][1]["tables"].append(dict(d["lines"][0]["tables"][0])),
            "twice",
        ),
        (lambda d: d["links"][0].update(no_rel="why"), "exactly one"),
        (lambda d: d["links"][0].update(col=4), "col must be"),
        (lambda d: d["not_on_map"].update(Bulletin="x"), "both on the map"),
        (lambda d: d.update(columns=["one"]), "headings"),
    ],
)
def test_check_shape_rejects(mutate: Any, message: str) -> None:
    """Each shape mistake is refused with a message that names it."""
    data = copy.deepcopy(REGISTRY)
    mutate(data)
    with pytest.raises(dm.RegistryError, match=message):
        dm.check_shape(data)


# --- The page -------------------------------------------------------------------------


def test_page_without_counts_has_no_now_column() -> None:
    """With no counts, the tables have no Now column and no key figures."""
    page = dm.render_html(REGISTRY)
    assert "<th>Now</th>" not in page
    assert 'class="keys"' not in page
    assert "<code>SnowStationDay</code>" in page


def test_page_with_counts_shows_them() -> None:
    """Counts add the Now column, the key figures and the date they are from."""
    counts = {
        "as_of": "1 January 2027",
        "keys": [["1,007", "forecast points"]],
        "models": {"Location": "1,130 <b>"},
    }
    page = dm.render_html(REGISTRY, counts)
    assert "<th>Now</th>" in page
    assert "<b>1,007</b><span>forecast points</span>" in page
    assert "as of 1 January 2027" in page
    assert "1,130 &lt;b&gt;" in page


def test_html_flag_writes_the_page(tmp_path: Path) -> None:
    """``--html`` writes a complete document."""
    out = tmp_path / "page.html"
    assert dm.main(["--html", str(out)]) == 0
    assert out.read_text(encoding="utf-8").startswith("<!DOCTYPE html>")
