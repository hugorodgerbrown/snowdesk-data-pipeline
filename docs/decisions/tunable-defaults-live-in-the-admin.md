---
name: tunable-defaults-live-in-the-admin
description: Tunables, TunableValue, admin Defaults page — code-declared defaults (weather map Layers) staff change without a deploy
status: current
last-reviewed: 2026-12-20
---

# Tunable defaults live in the admin

**Decision.** A default that staff may want to change without a deploy is
declared in code as a *tunable* (`apps.core.tunables.Tunable`: key, group,
label, description, kind, default, limits) next to the surface that uses it,
in that app's `tunables.py`, imported from its `AppConfig.ready()`. Staff
override it on one admin page, "Defaults" (`TunableValueAdmin`, which replaces
the `TunableValue` changelist). An override is a `TunableValue` row. The
weather map's Layers switches and sliders were the first group (SNOW-1713).

**Why.** Hugo tunes the weather map's defaults by eye and wanted to reset
them without a deploy (20 Dec 2026), and asked for a pattern other numeric
defaults could use. Holding the declaration in code keeps the default, the
limits and the description reviewed with the code that reads them; holding
the override in a table lets it change at once. One page built from the
registry means a new value needs one declaration and no admin work.

Waffle switches and flags were rejected: they hold on/off only, not numbers
with limits. A settings or environment variable needs a redeploy.

**How it reads.** `value(key)` and `values(prefix)` read one dict of every
override from the shared cache (`DatabaseCache` in production, so every
worker sees a change), rebuilt from the table on a miss. Writes go through
`store()`, which checks every value with `clean()` and then calls `forget()`
inline once the write commits (no signals:
[no-signals-for-side-effects.md](no-signals-for-side-effects.md)). The dict
sits under a versioned key, and `forget()` moves the version on rather than
deleting the entry: a reader that read the rows before a save can only cache
them under the retired version, so it cannot undo the save (Codex, PR 2033).
An override that no longer passes its limits, because the code's limits
moved, is ignored with a warning, and the code default stands.

**Consequences.**

- The page needs `core.change_tunablevalue`; view-only staff are refused.
  Rows are never added, edited or deleted one by one.
- A reader's own saved choices (localStorage) still win over a default. The
  weather map's Layers panel has a Reset button that clears them
  (`storm_panels.js`).
- Removing a tunable from code leaves its row unread; it does no harm.
- The /map/ tuning panels are not tunables yet; each can join by its own
  change.
