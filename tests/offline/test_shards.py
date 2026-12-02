"""
tests/offline/test_shards.py — the split of the offline suite across CI jobs.

Pure tests of ``tests/offline/shards.py``: no browser, no server. They run
in whichever shard draws them, in milliseconds.
"""

from __future__ import annotations

import pytest

from tests.offline.shards import (
    DEFAULT_MINUTES,
    MINUTES,
    assign,
    minutes,
    parse_shard,
)


def test_parse_shard_reads_index_and_total() -> None:
    """``2/4`` is the second of four shards."""
    assert parse_shard("2/4") == (2, 4)


@pytest.mark.parametrize("value", ["4", "0/4", "5/4", "a/4"])
def test_parse_shard_refuses_a_bad_value(value: str) -> None:
    """A malformed or out-of-range shard fails loudly, never runs nothing."""
    with pytest.raises(ValueError):
        parse_shard(value)


def test_every_test_lands_in_exactly_one_shard() -> None:
    """The shards together are the whole suite, with no test twice."""
    nodeids = [f"tests/offline/{key}" for key in MINUTES] + [
        "tests/offline/test_new.py::test_not_in_the_table[chromium]"
    ]
    shards = assign(nodeids, 4)
    flat = [nodeid for shard in shards for nodeid in shard]
    assert sorted(flat) == sorted(nodeids)


def test_the_recorded_suite_splits_evenly_in_four() -> None:
    """No shard carries more than a quarter of the suite plus one long test."""
    nodeids = [f"tests/offline/{key}" for key in MINUTES]
    loads = [
        sum(MINUTES[n.split("tests/offline/", 1)[1]] for n in shard)
        for shard in assign(nodeids, 4)
    ]
    assert max(loads) <= sum(MINUTES.values()) / 4 + max(MINUTES.values())
    assert max(loads) - min(loads) <= 1.0


def test_assign_is_deterministic_and_keeps_collection_order() -> None:
    """Every job computes the same split, in the order pytest collected."""
    nodeids = [f"tests/offline/{key}" for key in MINUTES]
    first = assign(nodeids, 3)
    assert first == assign(list(nodeids), 3)
    for shard in first:
        assert shard == sorted(shard, key=nodeids.index)


def test_an_unknown_test_counts_as_the_default() -> None:
    """A test the table does not name still runs, weighted as the default."""
    shards = assign(["a", "b"], 2)
    assert shards == [["a"], ["b"]]
    assert DEFAULT_MINUTES > 0


def test_this_modules_own_tests_weigh_nothing() -> None:
    """The pure tests here never tip the split of the browser journeys."""
    assert minutes("tests/offline/test_shards.py::test_x") == 0.0
    assert minutes("tests/offline/test_new.py::test_y[chromium]") == DEFAULT_MINUTES


def test_every_webkit_run_lands_in_the_last_shard() -> None:
    """Only the last job needs WebKit's system libraries."""
    nodeids = [f"tests/offline/{key}" for key in MINUTES]
    shards = assign(nodeids, 4)
    webkit = [n for n in nodeids if n.endswith("[webkit]")]
    assert webkit and all(n in shards[-1] for n in webkit)
    assert not any(n.endswith("[webkit]") for shard in shards[:-1] for n in shard)
