"""
apps/weather_site/tunables.py — the weather map's Layers defaults (SNOW-1713).

Declares the "Weather map" group on the admin's Defaults page
(``apps.core.tunables``): the four Layers switches and the three Layers
sliders. ``WeatherSiteConfig.ready()`` imports this module.
``views._map_context`` passes ``tunables.values(PREFIX)`` to the Layers panel
as ``layer_defaults``, which renders each switch's state, each slider's value
and its default tick. A reader's own saved choices (localStorage) still win
until they press Reset.

The defaults and limits are those the panel had before (Hugo, 20 Dec 2026):
EAWS, Alpine and air on, Wind off; Wind 50 (10–100), Regions 35 (0–100),
Map 60 (15–100), steps of 5.
"""

import logging

from apps.core.tunables import Tunable, register

logger = logging.getLogger(__name__)

PREFIX = "weather.map."
GROUP = "Weather map"

register(
    Tunable(
        key=f"{PREFIX}eaws",
        group=GROUP,
        label="EAWS regions",
        description="Layers switch: the EAWS region borders start on.",
        kind="bool",
        default=True,
    ),
    Tunable(
        key=f"{PREFIX}alpine",
        group=GROUP,
        label="Alpine regions",
        description="Layers switch: the Alpine climate regions start on.",
        kind="bool",
        default=True,
    ),
    Tunable(
        key=f"{PREFIX}wind",
        group=GROUP,
        label="Wind",
        description="Layers switch: the wind particles start on.",
        kind="bool",
        default=False,
    ),
    Tunable(
        key=f"{PREFIX}air",
        group=GROUP,
        label="Warmer or colder air",
        description="Layers switch: the air-change wash starts on.",
        kind="bool",
        default=True,
    ),
    Tunable(
        key=f"{PREFIX}wind_strength",
        group=GROUP,
        label="Wind strength (%)",
        description="Layers slider: how strong the wind particles draw.",
        kind="int",
        default=50,
        minimum=10,
        maximum=100,
        step=5,
    ),
    Tunable(
        key=f"{PREFIX}regions",
        group=GROUP,
        label="Regions strength (%)",
        description="Layers slider: how strong the climate regions draw.",
        kind="int",
        default=35,
        minimum=0,
        maximum=100,
        step=5,
    ),
    Tunable(
        key=f"{PREFIX}fade",
        group=GROUP,
        label="Map strength (%)",
        description="Layers slider: how strong the base map draws.",
        kind="int",
        default=60,
        minimum=15,
        maximum=100,
        step=5,
    ),
)
