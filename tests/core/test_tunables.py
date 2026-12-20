"""
tests/core/test_tunables.py — Tests for apps.core.tunables (SNOW-1713).

Covers the registry (declaration order, duplicate keys, a default that
breaks its own limits), clean() (type, limits, step), value() and values()
(code default with no row, a saved override wins, a bad override is ignored
and logged), the shared cache (one query for many reads, dropped by
forget(), and a reader that read before a save cannot undo it) and store()
(writes, clears, refuses a bad value, retires the cache after the commit).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from typing import Any

import pytest
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.core import tunables
from apps.core.models import TunableValue
from apps.core.tunables import Tunable
from tests.factories import TunableValueFactory

SWITCH = Tunable(
    key="test.area.switch",
    group="Test area",
    label="Switch",
    description="A switch.",
    kind="bool",
    default=True,
)
SLIDER = Tunable(
    key="test.area.slider",
    group="Test area",
    label="Slider",
    description="A slider.",
    kind="int",
    default=60,
    minimum=15,
    maximum=100,
    step=5,
)
OTHER = Tunable(
    key="test.other.count",
    group="Another area",
    label="Count",
    description="A count.",
    kind="int",
    default=3,
    minimum=0,
    maximum=10,
)


@pytest.fixture(autouse=True)
def registry(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Give each test an empty registry and an empty cache."""
    monkeypatch.setattr(tunables, "_REGISTRY", {})
    cache.clear()
    yield
    cache.clear()


class TestRegistry:
    """register() and registered()."""

    def test_registered_lists_by_group_then_declaration(self) -> None:
        """Groups sort by name; within one, declaration order stands."""
        tunables.register(SWITCH, SLIDER, OTHER)
        assert tunables.registered() == [OTHER, SWITCH, SLIDER]

    def test_a_duplicate_key_raises(self) -> None:
        """A key declared twice is refused."""
        tunables.register(SWITCH)
        with pytest.raises(ImproperlyConfigured, match="declared twice"):
            tunables.register(SWITCH)

    def test_a_default_outside_its_limits_raises(self) -> None:
        """A declaration whose default breaks its limits is refused."""
        with pytest.raises(ImproperlyConfigured, match="default 5 is invalid"):
            Tunable(
                key="x.y.z",
                group="G",
                label="L",
                description="D",
                kind="int",
                default=5,
                minimum=10,
                maximum=20,
            )

    def test_an_int_without_limits_raises(self) -> None:
        """An int needs a minimum and a maximum."""
        with pytest.raises(ImproperlyConfigured, match="needs limits"):
            Tunable(
                key="x.y.z",
                group="G",
                label="L",
                description="D",
                kind="int",
                default=5,
            )

    def test_limits_and_shown_read_for_staff(self) -> None:
        """The Defaults page shows limits and values in words."""
        assert SLIDER.limits() == "15–100, step 5"
        assert SWITCH.limits() == "On or off"
        assert (SWITCH.shown(True), SWITCH.shown(False), SLIDER.shown(60)) == (
            "On",
            "Off",
            "60",
        )


class TestClean:
    """clean() checks type, limits and step."""

    @pytest.mark.parametrize("raw", [True, False])
    def test_a_bool_passes(self, raw: bool) -> None:
        """A switch takes True or False."""
        assert tunables.clean(SWITCH, raw) is raw

    @pytest.mark.parametrize("raw", [1, "true", None])
    def test_a_bool_refuses_anything_else(self, raw: object) -> None:
        """A switch takes nothing but a bool."""
        with pytest.raises(ValidationError):
            tunables.clean(SWITCH, raw)

    @pytest.mark.parametrize("raw", [15, 60, 100])
    def test_an_int_on_the_step_within_limits_passes(self, raw: int) -> None:
        """A slider takes minimum plus whole steps, up to its maximum."""
        assert tunables.clean(SLIDER, raw) == raw

    @pytest.mark.parametrize(
        ("raw", "code"),
        [
            (10, "limits"),
            (105, "limits"),
            (62, "step"),
            (True, "type"),
            ("60", "type"),
            (60.0, "type"),
        ],
    )
    def test_an_int_refuses_bad_values(self, raw: object, code: str) -> None:
        """Out of limits, off the step, or not an int: refused with its reason."""
        with pytest.raises(ValidationError) as caught:
            tunables.clean(SLIDER, raw)
        assert caught.value.code == code


@pytest.mark.django_db
class TestValue:
    """value() and values()."""

    def test_the_code_default_with_no_row(self) -> None:
        """No override: the code default."""
        tunables.register(SLIDER)
        assert tunables.value("test.area.slider") == 60

    def test_a_saved_override_wins(self) -> None:
        """A valid override replaces the code default."""
        tunables.register(SLIDER)
        TunableValueFactory.create(key="test.area.slider", value=80)
        assert tunables.value("test.area.slider") == 80

    @pytest.mark.parametrize("raw", [200, 62, "80", True])
    def test_a_bad_override_is_ignored_and_logged(
        self, raw: object, caplog: pytest.LogCaptureFixture
    ) -> None:
        """An override that fails its limits or type falls back, with a warning."""
        tunables.register(SLIDER)
        TunableValueFactory.create(key="test.area.slider", value=raw)
        with caplog.at_level(logging.WARNING, logger="apps.core.tunables"):
            assert tunables.value("test.area.slider") == 60
        assert "test.area.slider: saved value" in caplog.text

    def test_an_unknown_key_raises(self) -> None:
        """value() is only for declared keys."""
        with pytest.raises(KeyError):
            tunables.value("test.nothing")

    def test_values_strips_the_prefix(self) -> None:
        """values(prefix) keys each value by the rest of its key."""
        tunables.register(SWITCH, SLIDER, OTHER)
        TunableValueFactory.create(key="test.area.switch", value=False)
        assert tunables.values("test.area.") == {"switch": False, "slider": 60}


@pytest.mark.django_db
class TestCache:
    """The overrides come from the shared cache, rebuilt on a miss."""

    def test_many_reads_cost_one_query(self) -> None:
        """Every read after the first comes from the cache."""
        tunables.register(SWITCH, SLIDER)
        TunableValueFactory.create(key="test.area.slider", value=80)
        with CaptureQueriesContext(connection) as queries:
            for _ in range(5):
                tunables.value("test.area.slider")
                tunables.values("test.area.")
        assert len(queries) == 1

    def test_forget_drops_the_cache(self) -> None:
        """After forget(), a row written behind the cache's back is seen."""
        tunables.register(SLIDER)
        assert tunables.value("test.area.slider") == 60
        TunableValue.objects.create(key="test.area.slider", value=90)
        assert tunables.value("test.area.slider") == 60
        tunables.forget()
        assert tunables.value("test.area.slider") == 90


type Commits = Callable[..., AbstractContextManager[list[Callable[[], Any]]]]


@pytest.mark.django_db
class TestStore:
    """store() writes and clears overrides, then retires the cache on commit."""

    @pytest.fixture(autouse=True)
    def _commits(self, django_capture_on_commit_callbacks: Commits) -> None:
        """Keep the commit hook for the tests."""
        self.commits = django_capture_on_commit_callbacks

    def test_writes_an_override_and_drops_the_cache(self) -> None:
        """A new value is saved and read at once."""
        tunables.register(SWITCH, SLIDER)
        assert tunables.value("test.area.slider") == 60
        with self.commits(execute=True):
            written = tunables.store({"test.area.slider": 70, "test.area.switch": None})
        assert written == 1
        assert TunableValue.objects.get(key="test.area.slider").value == 70
        assert tunables.value("test.area.slider") == 70

    def test_none_clears_an_override(self) -> None:
        """None deletes the row: back to the code default."""
        tunables.register(SLIDER)
        TunableValueFactory.create(key="test.area.slider", value=80)
        with self.commits(execute=True):
            assert tunables.store({"test.area.slider": None}) == 1
        assert not TunableValue.objects.exists()
        assert tunables.value("test.area.slider") == 60

    def test_an_unchanged_value_writes_nothing(self) -> None:
        """Saving the saved value again is no change."""
        tunables.register(SLIDER)
        TunableValueFactory.create(key="test.area.slider", value=80)
        assert tunables.store({"test.area.slider": 80}) == 0

    def test_a_bad_value_is_refused_and_nothing_is_written(self) -> None:
        """store() checks every value before it writes any."""
        tunables.register(SWITCH, SLIDER)
        with pytest.raises(ValidationError):
            tunables.store({"test.area.switch": False, "test.area.slider": 7})
        assert not TunableValue.objects.exists()

    def test_the_cache_is_retired_only_after_the_commit(self) -> None:
        """Until the write commits, readers keep the old value."""
        tunables.register(SLIDER)
        assert tunables.value("test.area.slider") == 60
        with self.commits() as callbacks:
            tunables.store({"test.area.slider": 70})
            assert tunables.value("test.area.slider") == 60
        assert len(callbacks) == 1
        callbacks[0]()
        assert tunables.value("test.area.slider") == 70

    def test_a_reader_from_before_a_save_cannot_undo_it(self) -> None:
        """Old rows cached late go under the retired version, unread."""
        tunables.register(SLIDER)
        TunableValueFactory.create(key="test.area.slider", value=80)
        stale_key = f"{tunables.CACHE_KEY}:{tunables._version()}"
        stale_rows = dict(TunableValue.objects.values_list("key", "value"))
        with self.commits(execute=True):
            tunables.store({"test.area.slider": 70})
        cache.set(stale_key, stale_rows)
        assert tunables.value("test.area.slider") == 70

    def test_forget_starts_a_version_when_there_is_none(self) -> None:
        """An evicted version is replaced, not an error."""
        tunables.register(SLIDER)
        cache.delete(tunables.VERSION_KEY)
        tunables.forget()
        assert isinstance(cache.get(tunables.VERSION_KEY), int)
