# Snowdesk Claude Code workflow

Skills and agents for taking a Linear ticket from a one-line description
through to a merged PR, plus a few utilities (security audit, project status
updates).

## Layout

```
.claude/
├── skills/
│   ├── scope/                  ← Backlog → Todo, with Codex's review
│   ├── implement/              ← Ready for dev → In Progress → PR open
│   ├── work-on/                ← scope + implement chained in one session
│   ├── merge-prs/              ← land a batch of PRs, one at a time
│   ├── release/                ← fast-forward `release` → production deploy
│   ├── audit-security/         ← security audit of the codebase
│   ├── audit-code/             ← whole-codebase drift audit (SNOW-269)
│   ├── audit-pages/            ← product state of every public page (used by Routine)
│   ├── audit-map/              ← technical review of the map subsystem (used by Routine)
│   ├── post-project-update/    ← Linear project status update (used by Routine)
│   ├── report-churn/           ← weekly churn chart (used by Routine)
│   ├── plan-month/             ← rolling 30-day plan + Linear priorities (used by Routine)
│   ├── write-explainer/        ← a public explainer page under docs/explainers/
│   └── create-ticket/          ← make a Linear ticket (front of the lifecycle)
└── agents/
    ├── scoper.md               ← used by scope
    ├── implementer.md          ← used by implement
    ├── reviewer.md             ← used by implement
    ├── code-auditor.md         ← used by audit-code
    ├── security-auditor.md     ← used by audit-security
    └── documenter.md           ← on-demand doc maintenance
```

## The two layers

| Concept | What it is | How invoked | Where it lives |
|---|---|---|---|
| **Agent** | Subprocess with its own system prompt, tool allowlist, and model. Returns one message. | `Agent(subagent_type=…)` — usually by a skill | `.claude/agents/<name>.md` |
| **Skill** | A reusable playbook. Description carries trigger phrases; the body loads only when invoked. | Typed as `/<name>`, or auto-invoked when the user's phrasing matches the description | `.claude/skills/<name>/SKILL.md` |

(There used to be a third layer — `.claude/commands/` slash commands — but
commands and skills are now a unified mechanism, and the one command,
`snow-audit`, has been converted to the `audit-security` skill.)

## Naming convention

- **kebab-case, lowercase.**
- **No namespace prefixes** (`snow-`, `linear-`): project skills are already
  scoped to this project. Prefixes are for plugins.
- **Every skill is an imperative verb phrase** — the name completes
  "Claude, …" (`scope`, `implement`, `create-ticket`, `work-on`, `merge-prs`,
  `post-project-update`). Keep the name as short as unambiguity allows; add
  the object as soon as the bare verb could mean two things — which is why
  the security audit is `audit-security` and the drift audit is `audit-code`,
  not a bare `audit` that competes with both.

  There is **no separate "reference skill" category**, and no `-guide`
  suffix. There used to be two, and both turned out to be misfiled: one
  duplicated `implement`'s trigger and was deleted; the other described the
  procedure for making a ticket and is now simply `create-ticket`. If a skill
  earns its keep, it is because Claude *does* something with it — name the
  act. Genuine background knowledge that isn't an action belongs in
  `AGENTS.md` or `docs/`, not in a skill with a noun for a name.
- **Agents are agent-nouns naming the role** (`scoper`, `implementer`,
  `reviewer`, `code-auditor`, `security-auditor`). Where an agent is the sole
  worker for a skill, the pair should read as verb → actor on the same
  object, so the mapping is guessable from either side:

  ```
  scope          → scoper
  implement      → implementer
  audit-code     → code-auditor
  audit-security → security-auditor
  ```

  Not every skill needs an agent — `create-ticket`, `merge-prs`, `release`,
  `post-project-update`, `audit-pages`, `audit-map`, `report-churn` and
  `write-explainer` do their work inline, and `work-on` only chains two
  other skills; that is fine. An agent
  nothing invokes and nobody asks for is dead weight, though: delete it
  rather than rename it. (`qa` was removed on exactly those grounds: no
  caller, no use in 464 sessions.)

**One deliberate exception: `release` is a bare noun.** The imperative rule
exists to keep *auto-invocation* unambiguous, and `release` carries
`disable-model-invocation: true` — it can only be typed, so there is nothing
to disambiguate at the point of use. Don't "fix" it to `cut-release`.

## Frontmatter rules

Three fields carry weight; the rest is prose.

- **`allowed-tools` is a grant, not a restriction.** It pre-approves tools for
  the turn that invokes the skill — it never removes one. So a name that
  matches nothing fails *silently*: you get a permission prompt where you
  expected none, and nothing errors. Use the canonical tool names from the
  [tools reference](https://code.claude.com/docs/en/tools-reference) — in
  particular the subagent tool is **`Agent`**, not `Task`, and there is no
  `Task` alias. To actually withhold a tool, use `disallowed-tools`.
- **MCP grants name a configured server**: the Linear connector UUID
  `mcp__bee16520-0a2b-446d-b267-fbf9f62cf3a8`, not `mcp__linear`. Required on
  every skill that calls Linear (eight of the thirteen today), not just
  Routine ones — see "MCP permissions" below.
- **`disable-model-invocation: true` on anything with an irreversible side
  effect** (`release` deploys production, `merge-prs` squash-merges). It makes
  the skill human-only. Do **not** put it on a skill a Routine may fire —
  `post-project-update` and `audit-code` both support unattended mode, and
  the flag also blocks a scheduled task.

`user-invocable` defaults to `true`; set it to `false` only for a reference
skill that isn't a meaningful thing to type.

## Ticket lifecycle

```
(conversation) ──"make a ticket"──▶ Backlog / Todo ──"scope NN"──▶ Ready for dev
                       │                                  │
                 (create-ticket:                    (scope skill +
                  may post a clean                   scoper agent)
                  scope and land                          │
                  straight in Ready)                      │
                                                          ▼
                            "implement NN" ──────▶ In Progress
                                    │
                            (implement skill:
                             branch + plan gate,
                             implementer ⇄ reviewer,
                             push + PR)
                                    ▼
              PR opened ──▶ In Review ──merge──▶ Done
                                  (GitHub–Linear integration)
```

`work-on NN` chains the two: scope (if the ticket is still in Todo) then
implement, in one session. Two approval gates either way: the scope and the
implementation plan.

## Auto-invocation phrases

You don't need to remember slash commands — say what you want:

- "make a ticket for that" / "log this as a bug" → create-ticket
- "scope SNOW-42" → scope
- "implement 42" / "go ahead and build it" → implement
- "work on 42" / "take 42 through to review" → work-on
- "run a security audit" → audit-security
- "audit the code for drift" → audit-code
- "what state are the pages in" / "page audit" → audit-pages
- "review the map" / "map review" → audit-map
- "post a daily update for Snowdesk" → post-project-update
- "update the churn chart" / "how's throughput been" → report-churn
- "plan the month" / "prioritise the backlog" → plan-month

A bare "audit the project" matches neither on purpose — say which audit you
mean, or Claude will ask.

`merge-prs` and `release` are the exception: they carry
`disable-model-invocation: true`, so no phrasing triggers them. Type
`/merge-prs` or `/release`.

## State machine guarantees

Each workflow skill enforces a hard precondition on Linear ticket state:

| Skill         | Required state         | Transitions to              |
|---------------|------------------------|-----------------------------|
| create-ticket | — (creates the ticket) | Backlog, Todo, or Ready for dev |
| scope         | Backlog                | Todo (XS: Ready for dev)    |
| implement     | Ready for dev          | In Progress, then In Review |
| work-on       | Backlog, Todo or Ready for dev | In Review           |

`create-ticket` is the only one with no required starting state — it makes the
ticket. A scoped ticket lands in `Todo` with Codex's review (an XS one with no open
questions in `Ready for dev`), or in `Backlog` if its approach is unsettled.

Tickets in the wrong state cause the skill to stop and explain why.

## Skills that run unattended

Four skills are invoked by scheduled Routines and run without an approval
gate. All live in this repo (not under `~/.claude/`) so the remote Routine
environment can find them after cloning, and none carries
`disable-model-invocation` — that flag would block the scheduled task.

- **`post-project-update`** — once a day, posts a Linear project status update.
- **`report-churn`** — once a week, re-renders the churn chart and republishes
  its artifact. Publishes nothing else: no PR, no Linear write.

- **`plan-month`** — every Monday, ranks the open tickets against the
  competitor doc into a four-week plan, raises up to three Backlog tickets
  for unticketed competitor ideas, sets Linear priority to match each
  ticket's week (never touching Urgent), and republishes its artifact.

- **`audit-map`** — once a week, re-verifies the previous map review against
  the code, raises a parent ticket with one scoped child per new finding, and
  opens a PR carrying the dated artefact. Unlike `audit-pages`, which
  deliberately only reports, this one writes to Linear — see
  `docs/map-reviews/README.md` for why the two differ.

`audit-code` and `audit-pages` also support Routine mode, invoked the same way.

Invoked interactively (e.g. "post a project update for Snowdesk"),
`post-project-update` restores its approval gate: draft → review → post.
`report-churn` has no gate in either mode — republishing a generated page is
reversible and touches nothing else.

## MCP permissions

Two connectors, both from claude.ai, both authorised against the Anthropic
account so they work in local, remote and Routine sessions alike:

- **Linear** — full read/write. Every skill here talks to Linear through it.
- **Render** — read-only. Services, deploys, logs, metrics and workspaces are
  pre-approved; the write tools are denied outright, and the Postgres and Key
  Value tools are denied too (`query_render_postgres` runs SQL against the
  production database, and the Key Value tools can surface secrets).

### The server name depends on the client surface

A permission rule matches the tool NAME, and **the prefix differs between
clients**. Three prefixes have each been observed actually invoking Linear:

| Prefix | `entrypoint` | Sessions observed |
|---|---|---|
| `mcp__bee16520-0a2b-446d-b267-fbf9f62cf3a8__` | `claude-desktop` | 75 |
| `mcp__claude_ai_Linear__` | `cli` | 1 (2026-09-04) |
| `mcp__Linear__` | cloud | 1 (2026-09-04 probe) |

**How much to trust this.** The Desktop row is solid. The other two rest on a
single observation each, because the local transcript history is almost
entirely Desktop (~101k desktop records against ~1.7k cli). No client has ever
been recorded using another client's prefix, so there is no counterexample —
but absence of one across a lopsided sample is weak evidence, not proof.

**The mechanism, settled 2026-09-05.** There is ONE Linear connector install.
`ListConnectors` reports it as `installedServerId:
bee16520-0a2b-446d-b267-fbf9f62cf3a8`, `installState: connected` — the same id
the Desktop prefix uses — so the three prefixes are one install rendered under
different names per client, not three installs. The transcripts could not
distinguish this and `~/.claude.json` does not carry the id; `ListConnectors`
does, and it is the cheapest way to check the id is still current after a
reconnect. The table still governs what to write: the rendering rule per client
remains unobserved, so list every prefix regardless.

Render is assumed to behave the same way: `mcp__f5febe82-…__` is observed on
`claude-desktop` (6 sessions), and `mcp__Render__` is #783's claim for cloud.
The CLI and cloud rows for Render are unobserved.

**Regardless of mechanism, list every prefix and remove none.** The argument is
cost asymmetry, not sample size: a prefix absent from this client is inert and
silent, while a missing one costs an approval prompt — or, unattended, a stall.
That asymmetry is what #783 got wrong on 2026-09-02, concluding from a tool
listing that the UUID "never appears in a tool name" and swapping it out.

**Confirm a name by invocation, never by reading a tool listing** — and when
you check the transcripts, the client field is `entrypoint`.

The failure is silent in both directions, which is what makes this so easy to
get wrong: a rule naming a server that is not present on this surface is inert
and raises no error, and the only symptom of a missing one is an approval
prompt where you expected none — or, in an unattended run, a stall.

### If you are seeing a Linear approval prompt, read this first

**Do not start by editing `settings.json`.** Four consecutive sessions
(2026-09-02 to 2026-09-05) "fixed" a recurring Linear prompt there and the
prompt came back, because Gate 2 was not what was firing. The repo side was
re-verified end to end on 2026-09-05 and is correct:

| Checked | Result |
|---|---|
| `permissions` block nesting in `settings.json` | correct (rules under `permissions`, not top level) |
| `mcp__<server>__*` allow syntax | valid — [docs](https://code.claude.com/docs/en/permissions#mcp) say a glob is accepted after a literal `mcp__<server>__` prefix |
| All three Linear prefixes present | yes (`mcp__Linear__*`, `mcp__claude_ai_Linear__*`, `mcp__bee16520-…__*`) |
| Connector install id still current | yes — `ListConnectors` returns `bee16520-…`, connected |
| Every Linear-touching skill's `allowed-tools` | all eight carry the three server names (`audit-code`, `audit-map`, `audit-pages`, `create-ticket`, `implement`, `post-project-update`, `scope`, `work-on`); the other five never call Linear |
| Stale server names (`linear-server`, `mcp__linear__…`) | none anywhere in `.claude/` |

With all of that true, a prompt that still appears is **Gate 1**, below, which
no file in this repo can override. Go to claude.ai → Settings → Connectors →
Linear and look at the tool the prompt names; if it reads `Ask`, that is the
whole cause, and setting it to `Allow` is the whole fix.

**Confirmed 2026-09-05.** That is what it was: the prompts stopped after a
change at the connector, with no repo change involved. Four days of
`settings.json` edits could not have worked, and the next session should not
try a fifth.

Read the tool name off the prompt itself ("Allow Claude to use **Get issue**
(Linear)?") — it is the one piece of evidence that distinguishes the gates, and
it is not recoverable afterwards from anything in the repo.

### Two gates, and only one is in this repo

**Gate 1 — the connector's own per-tool permissions**, at claude.ai →
Settings → Connectors. A tool set to `ask` there prompts on every call and no
allow rule or permission mode overrides it. Check here first; it is usually
already `allow`.

The 2026-09-04 cloud probe demonstrated this gate directly: `get_issue` and
`save_comment` ran unprompted while `delete_comment` asked, in a session whose
`settings.json` allowed `mcp__Linear__*` wholesale. An allow rule cannot widen
past Gate 1. That also makes Gate 1 the **strongest** place to enforce Render
read-only — setting Render's write tools to `block` at claude.ai holds in every
environment, needs no name guessing, and survives an untrusted checkout.

**Gate 2 — Claude Code's permission system.** `permissions.allow` in
`.claude/settings.json` is discarded entirely in an untrusted folder, and a
remote Routine starts in a fresh checkout that has never seen a trust dialog.
**Workspace trust never gates a skill's `allowed-tools`**, so that frontmatter
is the grant that survives — which is why every Linear-touching skill carries
the names itself rather than relying on `settings.json`.

That failure mode is not hypothetical: on 2026-08-23 a Routine blocked on
"Allow Claude to use Get issue (Linear)?" because `scope`, `implement`,
`work-on` and `create-ticket` still named a deleted `linear-server` while the
other three skills had been migrated.

Diagnosis order when a session stalls on a connector prompt: the connector's
tool permission at claude.ai → the skill's `allowed-tools` → and only then
`settings.json`, which cannot help an untrusted run.

**Do not add a `.mcp.json`.** It would declare an OAuth-only server that a
remote container cannot authenticate (the flow needs an interactive session),
and project-scoped servers carry their own first-use trust prompt on top. A
local server also *shadows* the connector of the same name — that is what
`linear-server` and `render` did until SNOW-717, reporting "needs
authentication" forever while the connectors worked and stayed invisible.
Remote access already works via the connectors. An API key must never be
committed here, including through `${VAR}` interpolation — see invariant 5 in
[`AGENTS.md`](../AGENTS.md).

### Where the Bash grants live

`.claude/settings.local.json` is **gitignored**, so nothing in it reaches a
cloud session. Every grant the documented dev loop needs — `uv`, `npm`, `gh`,
`git`, `bin/*`, `pre-commit` — therefore lives in the committed
`settings.json`. Keep `settings.local.json` for genuinely machine-local things
only; a grant parked there is invisible to Cloud and to Routines.

### Which file a setting belongs in

Three files, one question each (SNOW-1028):

| File | Holds | Test |
|---|---|---|
| `.claude/settings.json` (committed) | Everything this project needs on any machine: the Bash, WebFetch and MCP grants, the denies and the hooks. No `sandbox` block — see the third property below | Would a cloud session or a fresh worktree need it? |
| `~/.claude/settings.json` (user) | Everything true of the machine rather than the project: `sandbox.enabled`, `excludedCommands` (`"git *"`, `"gh *"`), the network allowlist, cache paths under `~`, the GPG agent socket | Would another repo on this machine need it too? |
| `.claude/settings.local.json` (gitignored) | A per-checkout preference such as `outputStyle`; in the MAIN checkout only, `sandbox.filesystem.allowRead: ["./.env"]` if sessions run there | Is it neither of the above? |

Three properties of the sandbox decide where an entry can go:

- **A `./` path resolves against the file that holds it.** In a project file
  `./.env` is the checkout's `.env`; in `~/.claude/settings.json` the same
  string means `~/.claude/.env` and grants nothing. A project-relative
  allowance therefore cannot be global.
- **A `permissions.deny` `Read(...)` rule is also a sandbox read-deny**, and a
  read-denied directory refuses file creation, rename and delete whatever
  `allowWrite` says. The committed file denies reads of secrets only
  (`~/.ssh`, `~/.aws`, the credentials file, `**/.env`); a deny on `.tox`,
  `node_modules`, `__pycache__` or a cache directory stops tox, `npm ci` and
  ruff from running inside the sandbox.
- **An allowance on `.env` hands the file to every sandboxed process.**
  `Read(**/.env)` stops the Read tool and any sandboxed command from opening
  the `.env` in the session's checkout, and Django cannot start without its
  settings: python-decouple loads the file before the first setting is read.
  `sandbox.filesystem.allowRead: ["./.env"]` would re-open it — for Django,
  and equally for `python3 -c` or `node`, both of which are allowed without
  a prompt. So the committed file carries no such allowance, and a worktree
  holds no `.env` to allow: `bin/init-worktree` writes a `settings.ini` with
  a throwaway `SECRET_KEY` instead, which decouple reads first
  ([`docs/worktrees.md`](../docs/worktrees.md#settings-and-the-bash-sandbox)).
  The main checkout is the one place a real `.env` sits in a session's
  directory; an allowance for it is a per-machine decision and lives in that
  checkout's `settings.local.json`.

One gap the committed file does not close: the deny is anchored to the
session's own directory, so a worktree session can still open the MAIN
checkout's `.env` by its absolute path (measured 2026-09-30). Nothing in a
worktree needs that file any more. The candidate fix is a deny on its
absolute path — `Read(~/Projects/<checkout>/.env)` in
`~/.claude/settings.json`, where a machine path belongs. It has not been
applied or tested.

`gh pr merge` and `git push --force` sit in `permissions.ask` rather than
`allow` or `deny`: possible when you invoke `merge-prs` or the commit
re-signing flow, never silent, and blocked by default in an unattended run
where nobody can answer the prompt.

## What's NOT here

- **A `Stop` hook on failing tests, or a `PostToolUse` lint wrapper.** Hooks
  themselves are no longer absent: two `SessionStart` entries, one
  `SessionEnd`, and — since SNOW-858 — a `PreToolUse` deny on three
  prohibited Bash commands. All four are catalogued in
  [`docs/claude-code-hooks.md`](../docs/claude-code-hooks.md). What is still
  not here is anything reacting to a *file change*: the lint guards run as
  pre-commit hooks instead, which protects every committer rather than only a
  Claude Code session. Beyond that, the state-machine preconditions in the
  skills cover the main drift scenarios.
- **Sub-specialised agents.** No separate Django / frontend / task-worker
  agents. Single `implementer` until proven insufficient.
- **Autonomous merging or releasing.** `merge-prs` and `release` both exist,
  but both carry `disable-model-invocation: true` — you start them, never
  Claude.
- **Workflow procedures in AGENTS.md or CLAUDE.md.** Those files state rules:
  conventions, project facts and the workflow's rules. Procedures live in the
  skills.

## Iterating

The skills are short on purpose. When you hit friction, ask:

- Friction in *what to do* → fix the skill
- Friction in *how the work is done* → fix the agent
- Friction repeated three times → consider a hook

Don't preemptively complicate.
