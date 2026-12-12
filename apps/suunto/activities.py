"""
apps/suunto/activities.py — the Suunto sports that arrive as trips (SNOW-1652).

``SNOW_ACTIVITY_IDS`` is the default of the ``SUUNTO_WORKOUT_ACTIVITY_IDS``
setting: Suunto's activity ids for ski touring, splitboarding,
snowshoeing, backcountry skiing and downhill skiing, from Suunto's
Activities list
(https://aspartnercontent.blob.core.windows.net/apizone/docs/Activities.pdf).
A workout of any other sport never comes in. Downhill skiing is in (Hugo,
12 Dec): a watch files lift-served days under it.

No Django imports: ``config/settings/base.py`` reads it.
"""

from __future__ import annotations

# Filled from Suunto's Activities.pdf before merge (SNOW-1652)
SNOW_ACTIVITY_IDS: tuple[int, ...] = ()
