---
name: the-ontology-grounds-every-agent
description: Why docs/ontology.yaml exists — shared domain concepts, relations, axioms, banned and ambiguous words every agent reads whole
status: current
last-reviewed: 2026-11-30
---

# The ontology grounds every agent

**Decision** (Hugo, 30 Nov 2026). [`docs/ontology.yaml`](../ontology.yaml)
is Snowdesk's one statement of what its domain things are and how they
relate. Every agent reads it whole before reasoning about the domain.
`AGENTS.md` says so in one line. It holds:

- **Axioms**: the five rules most mangled conversations break, each linking
  the decision record that set it.
- **Concepts**: one line saying what each thing is, its code symbol, its
  relations, the words to use (`say`) and the words not to use (`not`).
- **Ambiguous words**: words that mean more than one thing here (tour,
  plan, band, area, pin, bulletin, source, day, forecast…). They are never
  used bare.
- **Competency questions**: questions an agent grounded in the file can
  answer by walking its relations. Use them to test it.

It covers the domain only. UI vocabulary (sheets, roundels, panels) belongs to
the design system, and code symbols in depth belong to
[`docs/glossary.md`](../glossary.md). The ontology links into both and
replaces neither.

**Naming decisions made with it:**

- **Bare "tour" is banned.** Say SAC tour, recorded trip, canonical track
  or touring terrain. The code's `create_tour` family is renamed under
  SNOW-1598.
- **A 5° slope bucket is a slope step.** A *slope class* is one of the six
  buckets, and a *slope band* is a run of segments sharing a class. The
  terrain-class identifiers (`BAND_DEG`, `band_for`, `STEEP_BAND`, the
  `band_deg` key in `tiles.json`) are renamed under SNOW-1599 rather than here, because
  `tiles.json` is a published contract shared by both repos.
- **A resort's highest forecast point reads "Top"**, the word its
  `ResortLocation` role uses. "Summit" is kept for a real summit: a PEAK,
  or an SAC tour's target. This reverses SNOW-1157's chip label, which chose
  "Summit" because it names the place rather than the relationship. The
  chip names a role, so a resort whose top lift station stands below the
  summit would otherwise be labelled with a place it is not.
- **Product talk says "saved place".** `Favourite` is only the model's name.

## Why

- **Agents kept mangling semantics.** Several agents and LLMs work on the
  project, and each rebuilt the domain from whatever it happened to read.
  The glossary is 160 KB and about 300 terms that mix domain, UI and
  infrastructure, with no relations. An agent reads part of it, so no two
  agents end up with the same model.
- **Relations are the missing half.** "A resort has no danger of its own"
  and "a trip's line is a snapshot of its route" are relations, not
  definitions. A term list cannot state them.
- **Small enough to read whole.** The file aims to stay under 25 KB, so
  reading all of it costs about as much as reading one large module.
- **YAML, not OWL or JSON-LD.** It is for grounding agents, not for formal
  reasoning. YAML can be read by both people and code, and it lets a later
  lint check that every `code` symbol still exists.

## Consequences

- When a new domain term gets a code symbol, it gets a glossary line. When
  it changes what a thing *is* or how it relates to others, it also gets an
  ontology entry.
- When code, docs and the ontology disagree, the ontology states the
  intended meaning, and the disagreement is fixed rather than picked
  between.
- The glossary's duplicate "Region centroid" rows are now split into
  *Region centroid* (the `Location`) and *Region centre* (the polygon
  field).
