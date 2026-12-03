---
name: a-bulletin-alert-is-about-one-country
description: Why a bulletin alert is one push and email per country (SNOW-1622) — CountryMessage, country_of, alert-<cc>-<date> topic and tag
status: current
last-reviewed: 2026-12-03
---

# A bulletin alert is about one country

**Decision (SNOW-1622, Hugo 2026-12-03).** Each hourly run sends a person
one message per country whose bulletins changed for them, not one message
for everything. Switzerland, France, Austria and Italy are each their own
push and email. The push reads "Switzerland · Monday's bulletin" /
"Verbier, Val d'Hérens. Released 16:00.", the time in the phone's zone,
the provider not named.

## Why

- **The trigger is a release.** SLF, Météo-France and ALBINA publish at
  different times. One bundled message either waited for the slowest or
  went out half-full and was followed by a second that repeated the
  first. A message per country goes when that country's bulletin lands.
- **Country, not provider.** ALBINA releases Austria and Italy together,
  but a reader thinks in countries; which provider wrote it is an
  implementation detail (Hugo). The Today page groups by country for the
  same reason (SNOW-1621), so a tapped alert lands on a page that reads
  the same way.
- **No bundling.** Hugo accepted up to four pushes on a busy evening: few
  people follow regions in four countries.

## How

- `evaluate_account` builds `AccountRun.messages`, a `CountryMessage` per
  country (`_country_messages`, grouping by `country_of(row.log_region)`),
  ordered by each country's earliest `issued_at`, then by code.
- `deliver` claims every row in one transaction as before, then queues a
  worker per country (`_queue_messages` → `_queue_claimed`). A country
  whose rows another run holds queues nothing; one partly lost is
  re-worded from its own winners only.
- **Topic and tag** are `alert-<cc>-<YYYYMMDD>` or `season-<cc>`
  (`alert_topic`), so a newer French alert never replaces a waiting Swiss
  one, and the phone keeps one notification per country and day.
- **Powder** (SNOW-1575) stays one a day: the snow rides the first
  country's message, or goes alone with no country.
- **The time slot.** The push carries `body_template` with a `{time}`
  slot instead of `body_lead`, so the service worker and the declarative
  body fill in the reader's clock. An old service worker, which knows
  only `body_lead`, shows the server's body unchanged.

## Not done

- No jump to the country's section when a push is tapped: it opens
  `/today/` as every alert does (Hugo).
