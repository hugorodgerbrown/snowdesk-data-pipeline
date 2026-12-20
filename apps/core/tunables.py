"""
apps/core/tunables.py — values staff change in the admin, no deploy (SNOW-1713).

A *tunable* is a value the code declares with a default and limits, such as
the weather map's Layers defaults. Staff can override it on the admin's
"Defaults" page (``apps.core.admin.TunableValueAdmin``); the override is a
``TunableValue`` row and wins over the code default from the next page load.

* ``Tunable`` — one declaration: key, group, label, description, kind
  (``bool`` or ``int``), default and, for ``int``, minimum, maximum and step.
* ``register(*tunables)`` — declare them. A surface declares its own in a
  ``tunables.py`` module that its ``AppConfig.ready()`` imports, so a later
  value joins the Defaults page by one declaration, with no admin work.
* ``value(key)`` / ``values(prefix)`` — the value to use now: a saved,
  valid override, else the code default.
* ``store(changes)`` — write overrides (or clear them), then ``forget()``.

Every read goes through one dict of all overrides, kept in the shared cache
(``DatabaseCache`` in production, so every web worker sees a change at once)
and rebuilt from the table on a miss. The dict sits under a versioned key,
and ``forget()`` moves the version on, once the write has committed: a reader
that read the old rows before a save can only write them under the old
version, which nobody reads again. Writes call ``forget()`` inline: no
signals (docs/decisions/no-signals-for-side-effects.md).

An override that no longer passes its tunable's limits (a code limit moved
after it was saved) is ignored and logged, so the page falls back to the
code default rather than break. See
docs/decisions/tunable-defaults-live-in-the-admin.md.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import transaction

from apps.core.models import TunableValue

logger = logging.getLogger(__name__)

# One cache entry holds every override, {key: raw JSON value}, under
# "tunables:v1:<version>". The version lives under its own key, kept until
# forget() moves it on.
CACHE_KEY = "tunables:v1"
VERSION_KEY = f"{CACHE_KEY}:version"

# A backstop only: every write through ``store()`` drops the entry at once.
# The hour bounds how long a row changed outside the Defaults page (a shell,
# a data migration) can go unseen.
CACHE_SECONDS = 60 * 60

type Kind = Literal["bool", "int"]
type Value = bool | int


@dataclass(frozen=True)
class Tunable:
    """One value staff can change in the admin.

    Attributes:
        key: Dotted, unique: ``<surface>.<area>.<name>``, e.g.
            ``weather.map.fade``.
        group: The Defaults page's heading for it, e.g. "Weather map".
        label: Its name on the Defaults page.
        description: One line on what it changes.
        kind: ``"bool"`` or ``"int"``.
        default: The code default, used while no valid override is saved.
        minimum: The lowest allowed value (``int`` only).
        maximum: The highest allowed value (``int`` only).
        step: Allowed values are ``minimum`` plus a whole number of steps
            (``int`` only).

    """

    key: str
    group: str
    label: str
    description: str
    kind: Kind
    default: Value
    minimum: int | None = None
    maximum: int | None = None
    step: int = 1

    def __post_init__(self) -> None:
        """Refuse a declaration whose own default breaks its limits."""
        if self.kind == "int" and (self.minimum is None or self.maximum is None):
            raise ImproperlyConfigured(f"Tunable {self.key}: an int needs limits.")
        try:
            clean(self, self.default)
        except ValidationError as error:
            raise ImproperlyConfigured(
                f"Tunable {self.key}: default {self.default!r} is invalid: "
                f"{'; '.join(error.messages)}"
            ) from error

    def limits(self) -> str:
        """Return the limits as staff read them: "10–100, step 5", or "On or off"."""
        if self.kind == "bool":
            return "On or off"
        return f"{self.minimum}–{self.maximum}, step {self.step}"

    def shown(self, raw: Value) -> str:
        """Return a value as staff read it: "On", "Off" or the number."""
        if self.kind == "bool":
            return "On" if raw else "Off"
        return str(raw)


_REGISTRY: dict[str, Tunable] = {}


def register(*tunables: Tunable) -> None:
    """Declare tunables.

    Args:
        *tunables: The declarations, in the order the Defaults page lists
            them within their group.

    Raises:
        ImproperlyConfigured: A key is already declared.

    """
    for each in tunables:
        if each.key in _REGISTRY:
            raise ImproperlyConfigured(f"Tunable {each.key} is declared twice.")
        _REGISTRY[each.key] = each


def registered() -> list[Tunable]:
    """Return every declared tunable, by group, then in declaration order."""
    return sorted(_REGISTRY.values(), key=lambda each: each.group)


def get(key: str) -> Tunable:
    """Return one declared tunable.

    Raises:
        KeyError: No tunable has that key.

    """
    return _REGISTRY[key]


def clean(tunable: Tunable, raw: object) -> Value:
    """Check a value against a tunable's kind, limits and step.

    Args:
        tunable: The declaration.
        raw: The value, as a form or the table holds it.

    Returns:
        The value.

    Raises:
        ValidationError: Wrong type, out of the limits, or off the step.

    """
    if tunable.kind == "bool":
        if not isinstance(raw, bool):
            raise ValidationError("Must be on or off.", code="type")
        return raw
    # bool is an int in Python; it is never a number here.
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValidationError("Must be a whole number.", code="type")
    minimum = tunable.minimum if tunable.minimum is not None else raw
    maximum = tunable.maximum if tunable.maximum is not None else raw
    if not minimum <= raw <= maximum:
        raise ValidationError(f"Must be from {minimum} to {maximum}.", code="limits")
    if (raw - minimum) % tunable.step:
        raise ValidationError(
            f"Must be {minimum} plus a multiple of {tunable.step}.", code="step"
        )
    return raw


def _version() -> int:
    """Return the overrides' cache version, starting one if there is none."""
    found = cache.get(VERSION_KEY)
    if isinstance(found, int):
        return found
    # add(), not set(): two workers starting at once keep the first one's.
    cache.add(VERSION_KEY, time.time_ns(), None)
    found = cache.get(VERSION_KEY)
    return found if isinstance(found, int) else 0


def overrides() -> dict[str, object]:
    """Return every saved override, {key: raw value}, from the shared cache.

    The version is read before the rows: rows read before a save that lands
    meanwhile go under the version that save retires, never the new one.
    """
    key = f"{CACHE_KEY}:{_version()}"
    found = cache.get(key)
    if isinstance(found, dict):
        return found
    rows = dict(TunableValue.objects.values_list("key", "value"))
    cache.set(key, rows, CACHE_SECONDS)
    return rows


def _resolve(tunable: Tunable, saved: Mapping[str, object]) -> Value:
    """Return a tunable's value from a dict of overrides."""
    if tunable.key not in saved:
        return tunable.default
    try:
        return clean(tunable, saved[tunable.key])
    except ValidationError as error:
        logger.warning(
            "Tunable %s: saved value %r ignored (%s); using the code default %r.",
            tunable.key,
            saved[tunable.key],
            "; ".join(error.messages),
            tunable.default,
        )
        return tunable.default


def value(key: str) -> Value:
    """Return the value to use now for one tunable.

    Raises:
        KeyError: No tunable has that key.

    """
    return _resolve(get(key), overrides())


def values(prefix: str) -> dict[str, Value]:
    """Return the value to use now for every tunable under a key prefix.

    Args:
        prefix: The start of the keys, dot included, e.g. ``"weather.map."``.

    Returns:
        {key with the prefix stripped: value}, e.g. ``{"fade": 60, …}``, so a
        template reads ``layer_defaults.fade``.

    """
    saved = overrides()
    return {
        key[len(prefix) :]: _resolve(tunable, saved)
        for key, tunable in _REGISTRY.items()
        if key.startswith(prefix)
    }


def forget() -> None:
    """Retire the cached overrides, so the next read sees the table.

    Moves the version on rather than deleting the entry, so a reader still
    holding rows from before cannot put them back where readers look.
    """
    try:
        cache.incr(VERSION_KEY)
    except ValueError:
        # No version yet (or evicted): any new one retires the old entries.
        cache.set(VERSION_KEY, time.time_ns(), None)


def store(changes: Mapping[str, Value | None]) -> int:
    """Save overrides, or clear them back to the code default.

    Args:
        changes: {key: value to save, or None to use the code default}.

    Returns:
        How many rows were written or deleted.

    Raises:
        KeyError: A key is not declared.
        ValidationError: A value fails its tunable's limits.

    """
    checked = {
        key: None if raw is None else clean(get(key), raw)
        for key, raw in changes.items()
    }
    saved = dict(TunableValue.objects.values_list("key", "value"))
    written = 0
    with transaction.atomic():
        for key, raw in checked.items():
            if raw is None:
                if key in saved:
                    TunableValue.objects.filter(key=key).delete()
                    written += 1
            elif (
                key not in saved
                or saved[key] != raw
                or type(saved[key]) is not type(raw)
            ):
                TunableValue.objects.update_or_create(key=key, defaults={"value": raw})
                written += 1
        # After the commit, even inside an outer transaction: a reader in
        # between would cache the old rows under the new version.
        transaction.on_commit(forget)
    if written:
        logger.info("Tunables: %d override(s) written or cleared.", written)
    return written
