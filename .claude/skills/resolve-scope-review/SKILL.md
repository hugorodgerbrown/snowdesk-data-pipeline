---
name: resolve-scope-review
description: |
  Claude's second and last round on a Linear ticket's scope: read Codex's
  scope review (running it first if the ticket has none), answer every
  suggestion and question, revise the user scope
  (description) and technical scope (scoping comment) in place, reply under
  Codex's review, and move the ticket from Todo
  to Ready for dev — or to Requires input when a question needs Hugo. Also
  takes a Requires input ticket the rest of the way once Hugo has answered on
  it. Use when the user says "resolve the review on SNOW-NN", "Codex has
  replied on NN", "pick up Codex's comments", "I've answered NN", or
  "/resolve-scope-review NN". Also used by a scheduled Routine — when invoked
  with `routine` (or `sweep` / `--no-approval`) and no ticket, it sweeps every
  Todo ticket, with no approval gate. Do NOT use for:
  scoping a ticket for the first time (`scope`), implementing one (`implement`),
  or asking Codex for a second review — there is one round.
user-invocable: true
# Three renderings of the one Linear connector — the tool prefix differs per
# client surface (CLI, cloud, Desktop); list all three. See .claude/README.md.
allowed-tools: Agent, Bash, Read, Grep, Glob, EnterPlanMode, ExitPlanMode, mcp__Linear, mcp__claude_ai_Linear, mcp__bee16520-0a2b-446d-b267-fbf9f62cf3a8
---

# Resolve the scope review on SNOW-$1

The scope loop is **Claude → Codex → Claude, once** (see
`docs/linear-workflow.md` → "Scope review"). `scope` was the first Claude
turn: it wrote the user scope into the description, posted the technical
scope as the scoping comment, posted the review request, and left the ticket
in `Todo`. Codex's review, run by `bin/codex-scope-review`, is the
`## Codex scope review` reply under that request. This skill is the last
turn: it ends with the ticket in `Ready for dev` or `Requires input`, never
back with Codex.

**There is one scope per ticket.** This skill never posts a second scoping
comment: it edits the original in place, so the ticket always has exactly one
scope and `implement` always reads that one.

## Modes

- **Interactive** (default) — a ticket number was given. A revised user scope
  is shown through plan mode for approval before anything is written. A
  revision to the technical scope alone needs no approval.
- **Routine** — args contain `routine`, `sweep` or `--no-approval`. With no
  ticket number, sweep (Step 0). No plan mode, no approval gate: write, move,
  and report. A routine never touches a `Requires input` ticket — those wait
  for Hugo.

## The comments this skill reads

Claude posts to Linear through Hugo's account, Codex's review included, so a
comment's author cannot tell the three apart. Comments are told apart by
their opening marker instead:

| Comment | Author | Opens with |
|---|---|---|
| **The user scope** | the ticket description | Summary, Before, After, Not changing, Open questions |
| **The technical scope** (the scoping comment) | Hugo's account | Approach, Touch list, Tests. A ticket scoped before 2026-11-07 has the old shape: this comment also holds Open questions, and the description is plain |
| **The review request** | Hugo's account | `**Scope review requested.**`, or before 2026-12-20 `@Codex This is a **scope review only` |
| **The review** | Hugo's account, or before 2026-12-20 Codex | `## Codex scope review` |
| **Claude's response** | Hugo's account, a reply in the review's thread | `### Response to Codex's review` |
| **Hugo's answers** | Hugo's account | anything without one of the markers above or below |
| **Claude's answers note** | Hugo's account, a reply under Hugo's answer | `### Answers folded in` |

**Everything is read from the thread of the latest review request.** A
ticket can carry more than one request, when it was parked and scoped again
later. The review is the `## Codex scope review` comment that replies to the
**latest** review request, and Claude's response counts only as a reply to
that review. A review or response in an older thread belongs to an earlier
scope and is ignored. Without this rule, an old response would read as "round
done" and the new scope would never be resolved.

Any other Codex comment is ignored, in particular the summary of a run that
implemented the ticket by mistake, which is not a review.

## Step 0 — Sweep (routine mode with no ticket only)

`list_issues` for team `SNOW` in state `Todo`. Since the scope workflow, Todo
holds only tickets that are waiting on Codex or have just been reviewed, so
the list is short. Run Steps 1–5 on each. Keep going on a failure: one
bad ticket does not stop the sweep. If `bin/codex-scope-review` exits 69, no
review can run here: skip every ticket that has none, and say so in the
report.

Finish with a one-line report per ticket processed, e.g.:

> SNOW-1301 → Ready for dev (Codex approved).
> SNOW-1302 → Requires input (1 question for Hugo: cache lifetime).

## Step 1 — Read the ticket

`get_issue` for SNOW-$1, then `list_comments`, and find the comments in the
table above.

**State:**

- `Todo` → continue below.
- `Requires input` → interactive only; go to **Step 6**.
- `Backlog` → not scoped yet; point at `scope` and stop.
- Anything later → nothing to do; stop.

**In `Todo`:**

- No Codex review under the latest review request → run it now: steps 2 and 3
  of `docs/linear-workflow.md` → "The review request", then carry on with the
  review it returns. Do not post a second request. If the script fails, say
  why and stop (in a sweep, skip); never write the review yourself.
- **Claude's response already exists under that review** → this ticket
  has had its round. Never respond twice: that guard is what keeps the loop
  to one round. The ticket still being in `Todo` means an earlier run
  responded and then failed to move it, so finish Step 5.2 from the scope's
  current Open questions and stop.
- A review with no `**Verdict:**` line is still a review: read it as
  `Changes requested`, and treat each point it makes as a suggestion.

## Step 2 — Approved

`**Verdict:** Approved` with no Suggestions and no Questions:

1. `save_issue`: state `Ready for dev`.
2. Write no comment. The scope stands as it is, and the review's Notes are on
   the ticket for `implement` to read.
3. Report: "SNOW-$1 → Ready for dev (Codex approved)."

## Step 3 — Changes requested: answer every point

Ground each answer in the code. Delegate to the `scoper` agent when the
review asks for something that needs real exploration; otherwise read the
files directly.

- **Each suggestion** is **accepted** (the scope changes) or **declined**
  (with the reason, citing the code or a rule). Never ignore one.
- **Each question** is **answered** from the code, the ticket or
  `docs/decisions/`, or it is **for Hugo**: a product decision, a priority
  call, anything the code cannot settle. Do not guess a product decision to
  avoid `Requires input`.
- Carry forward the scope's own Open questions the same way.
- **A change to the user scope goes back to Hugo.** Hugo signed off the user
  scope before Codex saw it, so an accepted suggestion that changes it beyond
  wording (an After line added or dropped, something moved into or out of Not
  changing, a ticket split in two) is not folded in silently. State it as a
  question for Hugo in Open questions, naming the change and asking him to
  confirm, so Step 5 moves the ticket to `Requires input`. A change to the
  technical scope alone (a missing touch-list path, a better test, a different
  way to build the same After lines) does not go back. The call is Claude's
  (`AGENTS.md` → Workflow), in routine mode too.

Then write two things:

1. **The revised scope.** Each part a change touches, rewritten whole with the
   accepted changes folded in, so `implement` reads one complete scope rather
   than a diff. Each revised part opens with the line
   `_Revised after Codex's review, <YYYY-MM-DD>._` Open questions, in the user
   scope, holds only the questions for Hugo (`None.` if there are none). An
   old-shape ticket is revised in its own shape.
2. **The response.** This is a reply in the review's thread:

   ```markdown
   ### Response to Codex's review
   1. Suggestion 1 — accepted: <what changed in the scope>.
   2. Suggestion 2 — declined: <why, citing code or rule>.
   3. Question 1 — answered: <answer>.
   4. Question 2 — for Hugo (now in the scope's Open questions).
   ```

## Step 4 — Approve (interactive only)

Hugo signs off the user scope only, so only a change to it needs approval.

- **The user scope changed** (wording included) → `EnterPlanMode`, then at once
  `ExitPlanMode` with the revised user scope verbatim. Leave out the technical
  scope and the response. Do not write anything until it is approved. If it is
  rejected with edits, revise it, update the technical scope to match, and
  re-present it.
- **Only the technical scope changed** → no approval; go straight to Step 5.

Do not consult Codex again.

## Step 5 — Write and move

1. Edit the scope in place: the user scope with `save_issue` on the
   description, the technical scope with `save_comment` and **the scoping
   comment's `id`**. Then post the response with `save_comment`,
   using `parentId` = the review's `id`. Write the scope first: the response
   is the guard, so it must not exist before the scope it describes.
2. `save_issue`, in one call:
   - Open questions empty → state `Ready for dev`.
   - Open questions non-empty → state `Requires input`, with
     `assignee: "hugo@rodger-brown.com"` so it lands in Hugo's queue.
3. Report: "SNOW-$1 → Ready for dev" or "SNOW-$1 → Requires input (n
   questions for Hugo: …)".

## Step 6 — Requires input: fold in Hugo's answers

Hugo's answers are his comments, either replies or top-level comments, that
are newer than Claude's response and carry no marker from the table.

- **Recovery first.** Claude's answers note may already be newer than every
  answer, and the scope's Open questions may be `None.`. That means an earlier
  run folded the answers in and then failed to move the ticket. Move it to
  `Ready for dev` and stop.
- No answers → say the ticket is still waiting on Hugo, name the open
  questions, and stop.
- Otherwise apply each answer to the scope, as Step 3 does for a review
  point. An answer can change the scope's shape, for example by bringing work
  in or ruling it out, so re-check the touch list and tests against the code
  rather than only deleting the question. Then:
  1. If the user scope changed, show it through plan mode for approval, as in
     Step 4. A technical-only change needs no approval.
  2. Edit each part the answers change in place. Its first line becomes
     `_Revised after Codex's review and Hugo's answers, <YYYY-MM-DD>._`
  3. Reply under Hugo's answer with
     `### Answers folded in`, plus one line per answer naming what it changed.
  4. Open questions now empty → `Ready for dev`. Still not empty → leave it in
     `Requires input` and name the questions still open.

Codex is not asked again at any point in this step.

## Stops

- `Requires input` does not exist on the team (`list_issue_statuses`) →
  stop and say Hugo needs to create it in Linear (Settings → Teams → SNOW →
  Workflow, in the Unstarted group). Never substitute another state.
- `save_issue` fails after the response is posted → report it. The ticket
  stays where it was, and the next run finishes the move (Step 1's guard, or
  Step 6's recovery) rather than writing anything again.
