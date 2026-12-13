"""
apps/suunto/activities.py — the Suunto sports that arrive as trips (SNOW-1652).

``SNOW_ACTIVITY_IDS`` is the default of the ``SUUNTO_WORKOUT_ACTIVITY_IDS``
setting: Suunto's activity ids for ski touring, splitboarding,
snowshoeing, backcountry skiing and downhill skiing, from Suunto's
Activities list
(https://aspartnercontent.blob.core.windows.net/apizone/docs/Activities.pdf).
A workout of any other sport never comes in. Downhill skiing is in (Hugo,
12 Dec): a watch files lift-served days under it.

``SNOW_ACTIVITY_NAMES`` (SNOW-1670) names each one for the reader, under a
workout in "Import old trips" (``suunto:older``).

``config/settings/base.py`` reads it, so the only Django import is the lazy
``gettext_lazy``, which reads no setting until a name is rendered.
"""

from __future__ import annotations

from django.utils.functional import Promise
from django.utils.translation import gettext_lazy as _

# Suunto activity ids, read off Activities.pdf on 12 Dec 2026: ski touring
# 31, splitboarding 110, snowshoeing 65, backcountry skiing 107, downhill
# skiing 13.
SNOW_ACTIVITY_IDS: tuple[int, ...] = (31, 110, 65, 107, 13)

# Each snow sport's name, as a workout row in "Import old trips" spells it
# (SNOW-1670). Lazy, because settings imports this module before
# translation is ready.
SNOW_ACTIVITY_NAMES: dict[int, Promise] = {
    31: _("Ski touring"),
    110: _("Splitboarding"),
    65: _("Snowshoeing"),
    107: _("Backcountry skiing"),
    13: _("Downhill skiing"),
}
