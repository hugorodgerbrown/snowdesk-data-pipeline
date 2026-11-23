"""
apps/accounts/services/time_zone.py — the account's time zone (SNOW-1551).

An ``Account`` keeps the IANA zone its emails should name times in
(``Account.time_zone``), set from the browser at sign-up and changeable in
settings, and the zone it last declined to switch to
(``Account.time_zone_declined``). This module is the one rule for both:

- ``valid_zone(name)`` — the name when ``zoneinfo`` knows it, else ``None``.
  Every write path calls it: ``RegisterForm``, ``TimeZoneForm`` and the
  notice actions in ``time_zone_view``; ``validate_zone`` puts the same
  rule on the model fields.
- ``account_zone(account)`` — the saved zone, or Swiss time when none is
  saved, as every account was treated before.
- ``set_zone(account, name)`` — save a zone and clear the decline, so an old
  "Keep" cannot silence a later offer.
- ``zone_label(name)`` — the friendly name, from the IANA city segment.
- ``zone_groups()`` — every zone, grouped by area, for the settings select.
"""

from __future__ import annotations

import functools
import logging
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo, available_timezones

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

if TYPE_CHECKING:
    from django.utils.functional import _StrPromise

    from apps.accounts.models import Account

logger = logging.getLogger(__name__)

# The zone an account without a saved one is treated as: the Alps' clock,
# which is what every email named before SNOW-1551.
DEFAULT_ZONE = "Europe/Zurich"


@functools.cache
def _zone_names() -> frozenset[str]:
    """Return every IANA zone name ``zoneinfo`` knows, read once per process."""
    return frozenset(available_timezones())


def valid_zone(name: str | None) -> str | None:
    """
    Return ``name`` when it is a zone ``zoneinfo`` knows, else ``None``.

    Args:
        name: A candidate IANA zone name, such as ``"Europe/London"``.

    Returns:
        The name, with surrounding whitespace stripped, or ``None`` for a
        blank, unknown or non-string value.

    """
    if not isinstance(name, str):
        return None
    candidate = name.strip()
    return candidate if candidate in _zone_names() else None


def validate_zone(value: str) -> None:
    """
    Field validator for ``Account.time_zone`` and ``time_zone_declined``.

    Blank is allowed (the fields are ``blank=True``); anything else must
    pass ``valid_zone``.

    Args:
        value: The field's value.

    Raises:
        ValidationError: When ``value`` is set and is not a known zone.

    """
    if value and valid_zone(value) is None:
        raise ValidationError(
            _("%(value)s is not a known time zone."),
            code="invalid_time_zone",
            params={"value": value},
        )


def account_zone(account: Account) -> ZoneInfo:
    """
    Return the zone an account's times are written in.

    Args:
        account: The account.

    Returns:
        The saved zone, or ``Europe/Zurich`` when none is saved (or the saved
        one is no longer known).

    """
    name = valid_zone(account.time_zone) or DEFAULT_ZONE
    return ZoneInfo(name)


def set_zone(account: Account, name: str) -> None:
    """
    Save ``name`` as the account's zone and clear any declined zone.

    Clearing the decline means a "Keep" given for one zone cannot suppress
    the offer for another after the reader has chosen afresh.

    Args:
        account: The account to update.
        name: A zone ``valid_zone`` accepts.

    Raises:
        ValueError: When ``name`` is not a known zone.

    """
    zone = valid_zone(name)
    if zone is None:
        raise ValueError(f"Unknown time zone: {name!r}")
    account.time_zone = zone
    account.time_zone_declined = ""
    account.save(update_fields=["time_zone", "time_zone_declined", "updated_at"])
    logger.info("Account pk=%s time zone set to %s", account.pk, zone)


def zone_label(name: str) -> str:
    """
    Return a zone's friendly name, from its IANA city segment.

    ``"Europe/London"`` becomes ``"London"`` and ``"America/New_York"``
    becomes ``"New York"``. ``static/js/account_time_zone.js`` applies the
    same rule to the browser's zone.

    Args:
        name: An IANA zone name.

    Returns:
        The last path segment with underscores turned into spaces, or ``""``
        for a blank name.

    """
    return name.rsplit("/", 1)[-1].replace("_", " ")


def zone_groups() -> list[tuple[str | _StrPromise, list[tuple[str, str]]]]:
    """
    Return every known zone as ``<optgroup>``-shaped choices.

    Grouped by the area before the first slash (Africa, America, Europe and
    so on), areas in A–Z order and zones by label within each. A name with
    no area (``UTC``, ``GMT``) goes in a trailing "Other" group.

    Returns:
        ``[(area, [(name, label), ...]), ...]``, the shape Django's
        ``ChoiceField`` renders as ``<optgroup>`` elements.

    """
    groups: dict[str, list[tuple[str, str]]] = {}
    other: list[tuple[str, str]] = []
    for name in _zone_names():
        area, sep, _rest = name.partition("/")
        target = groups.setdefault(area, []) if sep else other
        target.append((name, zone_label(name)))
    ordered: list[tuple[str | _StrPromise, list[tuple[str, str]]]] = [
        (area, sorted(groups[area], key=lambda c: (c[1], c[0])))
        for area in sorted(groups)
    ]
    if other:
        ordered.append((_("Other"), sorted(other, key=lambda c: (c[1], c[0]))))
    return ordered
