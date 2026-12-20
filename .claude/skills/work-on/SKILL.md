---
name: work-on
description: |
  Work a Linear ticket as far as it can go in this session: scope it, run
  Codex's scope review (Backlog → Todo), resolve the review and implement it
  through to an open PR (Todo → Ready for dev → In Progress → In Review),
  with the scope approval gates intact (there is no plan approval). The ticket may be referenced as a bare number — every ticket in
  this project is SNOW-prefixed, so "work on 295" means SNOW-295. Use when
  the user says "work on SNOW-NN", "work on NN", "take NN through to
  review", "scope and implement NN", "do SNOW-NN end to end", or any
  phrasing that asks for both scoping and implementation of one ticket in
  one go. Do NOT use for: scoping only (`scope` skill), implementing an
  already-scoped ticket when the user only asks to implement (`implement`
  skill), resuming work on an existing branch, or any message without a
  ticket reference.
allowed-tools: Skill, mcp__Linear, mcp__claude_ai_Linear, mcp__bee16520-0a2b-446d-b267-fbf9f62cf3a8
---

# Work on SNOW-$1

Run the `scope`, `resolve-scope-review` and `implement` skills in turn so
SNOW-$1 moves as far towards In Review as it can. Codex's scope review sits
between the first two. `scope` runs it in this session, so a fresh ticket
takes one run, unless the review cannot run here (a cloud session). This
skill is a pure orchestrator: it
adds state dispatch and the handoff between phases, and nothing else. Each
phase's own rules — preconditions, approval gates, pause directives, stop
conditions — apply unchanged. Never duplicate or shortcut a sub-skill's
steps from here; invoke the skill and follow it.

## Step 0 — Parse the arguments

- **Ticket:** the canonical form is the bare number (`/work-on 295`), since
  every ticket in this project carries the `SNOW-` prefix. Accept
  `SNOW-295` too, but normalise to the bare number for passing to the
  sub-skills (they template it as `SNOW-$1`).
- **Pause directive:** any trailing instruction (e.g. *"work on SNOW-123
  but stop before pushing"*) belongs to the implement phase. Hold it and
  pass it through verbatim in step 3 — do not act on it during scoping.

## Step 1 — Dispatch on ticket state

Fetch the ticket with the Linear MCP `get_issue` tool and branch on state:

- **Backlog** → step 2 (scope), then step 2b, then step 3 if it reached
  `Ready for dev`.
- **Todo** → step 2b (which runs the review first if the ticket has none),
  then step 3 if it reached `Ready for dev`.
- **Requires input** → stop: a question is waiting on Hugo. Once it is
  answered on the ticket, `/resolve-scope-review` takes it on.
- **Ready for dev** → already scoped and reviewed; go straight to step 3.
- **Deferred** → stop: the ticket is parked.
- **In Progress** → stop: work already exists. Suggest switching to the
  ticket's branch and using `/implement` in resume mode instead.
- **In Review / Done** → stop: nothing to do.

The sub-skills re-check state themselves — that redundancy is fine and
intentional. This dispatch exists so the user gets a clear answer up front
rather than a failure two steps in.

## Step 2 — Scope phase

Invoke the Skill tool with `skill: scope` and the ticket number as args,
and follow the scope skill in full — including presenting the user scope via
plan mode and waiting for sidebar approval.

- If the user approves: the scope and Codex's review are posted to Linear and
  the ticket is in `Todo`. Continue to step 2b. An XS ticket skips the review
  and is already in `Ready for dev` (go to step 3) or `Requires input` (stop).
- If the review could not run, **stop here** and say why: "Scope posted, no
  Codex review yet. Run `/work-on NN` where Codex is signed in."
- If the user rejects and asks for revisions: stay in the scope phase
  until a revision is approved.
- If the user rejects and abandons (or the scope skill hits one of its
  hard stops): stop entirely. Do not implement a ticket whose scope was
  not approved.

## Step 2b — Resolve-review phase

Invoke the Skill tool with `skill: resolve-scope-review` and the ticket
number, and follow it in full, including its plan-mode approval of a
revised user scope.

- Ticket ends in `Ready for dev` → continue to step 3 **without asking
  whether to continue** — proceeding is the whole point of this skill. A
  brief "Review resolved — moving on to implementation." is enough.
- Ticket ends in `Requires input` → stop and name the questions for Hugo.

## Step 3 — Implement phase

Invoke the Skill tool with `skill: implement` and args of the ticket
number plus any pause directive held from step 0. Follow the implement
skill in full: branch creation, ticket to In Progress, the plan (written
without an approval stop), implementer/reviewer loop, query-count check, push, PR, ticket
to In Review.

The implement skill re-fetches the ticket and its comments, so it will
find both parts of the scope, which step 2b revised in place if Codex asked
for changes. If it cannot find a scoping comment on a `Ready for dev`
ticket, stop and surface that — something went wrong with the Linear
write; do not improvise a scope.

## Step 4 — Report

The implement skill's own final report stands. Add a one-line wrap-up for
the whole run, e.g.:

> "SNOW-NN: Codex's review resolved, PR opened at <url>, ticket now In
> Review."

or, when the review could not run:

> "SNOW-NN scoped, no Codex review yet. Run `/work-on NN` where Codex is
> signed in."

## Failure handling

If any sub-skill stops at one of its hard stops (wrong state, missing
scoping comment, branch already exists, repeated review blocker), that
stop is final for this skill too. Report where in the chain it stopped and
why, so the user can resume with the narrower skill (`/scope`,
`/resolve-scope-review` or `/implement`) once the blocker is resolved. Never work around a
sub-skill's stop to keep the chain moving.
