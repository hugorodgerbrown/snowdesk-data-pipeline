---
name: dry-run-default-commands
description: Management commands never alter data by default — explicit --commit (preferred) or confirmed --dry-run shapes
status: current
last-reviewed: 2026-12-20
---

# Management commands are read-only by default

**Decision.** A management command invoked with no arguments must not write
to the database, send mail, or call a paid/rate-limited external service.
Two safe shapes are allowed (never mixed in one command): an explicit
`--commit` flag (preferred for new commands), or `--dry-run` plus a
`Proceed? [y/N]` prompt with `--no-input` for unattended runs.

**Why.** These commands run against production data on a schedule; an
operator exploring flags, a mistyped cron line, or an agent probing
behaviour must not be able to mutate state accidentally. Making the
destructive path opt-in turns "ran the wrong command" from an incident
into a no-op.

**A preview is a summary (20 Dec 2026).** Without `--commit` a command
summarises its impact, by type (rows it would create, update, delete),
instead of printing a line per row. A thousand countdown lines hide the
few numbers an operator reads a preview for. The per-row countdown stays
on a `--commit` run, where it shows progress. First applied to
`pull_reference_data` (SNOW-1703); other commands adopt it when next
changed.

**Consequences.** The bare invocation is always safe to run for discovery.
Production schedulers must pass `--commit` (or `--no-input`) explicitly.
Full rules and the command catalogue: [management-commands.md](../management-commands.md).
