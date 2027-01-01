# Development workflow: rules common to the plan and execution stages

A repo's own CLAUDE.md wins on conflict.

Spec, plan and findings files live under `docs/superpowers/` and are never
committed (RULES.md, "Keeping work out of the commit history").

## Orchestrator

- One orchestrator per cycle. It runs on the most capable generally available
  Opus model at effort `high`. `modelSettings` in `~/.claude/settings.json` sets the effort and needs an entry for
  each new model: for Opus 5.5 and later, Claude Code ignores the top-level `effortLevel` of that file.
- The orchestrator plans, dispatches and verifies. It does not edit project
  files, write code or fix findings, except in a plan task with `Model: orchestrator`, which it does itself. It may read, run verification commands,
  keep the ledger and the findings log, and run git branch, push and `gh pr`
  operations.
- At the start of a cycle, tell the user in one line which models are in use.
- A harness tool call is one bare command, with no `cd`, `;`, `&&`, `|`, `>`, loop or `$(...)`; the working folder of the session is the repository.

## Models

The model of each sub-agent role and the allowed models of each agent type are
in `~/.claude/workflow/models.json`. `agent_guard.py` refuses a dispatch
outside them. It also refuses each start of an `implementer` and each message to one
outside a stage. A correction that the owner orders after the final review is open:
the prompt and each message name the absolute path of its plan.

## Security context for risky reviews

For the final review, the dispatch prompt carries, copied verbatim from
`~/.claude/skills/security-audit/`, the sections "Core discipline" and
"Validation rules" of the file that matches the diff. For the task review of a
risky diff, the prompt that the task driver issues tells the reviewer to read
the same sections itself; the orchestrator adds nothing to that prompt. The
file that matches the diff:

- Hooks, agent files, sub-agent prompts, tools that read model output, MCP:
  `AI-AND-LLM.md`.
- `install.sh`, CI, dependencies, plugins, skills from outside:
  `SUPPLY-CHAIN-AND-RELEASE.md`.
- Data of several tenants or owners, object links, exports, deletion:
  `DATA-ISOLATION-AND-LIFECYCLE.md`.
- `unsafe` code, calls into C: `MEMORY-SAFETY-AND-BINARY.md`.
- HTTP handlers, sessions, sign-in: `WEB-PROTOCOL-AND-AUTH.md`.
- Limits, queues, timeouts: `RESOURCE-EXHAUSTION-AND-AVAILABILITY.md`.
- Code that runs in a browser: `CLIENT-SIDE.md`.
- Any other risky diff: the one block of `ATTACK-CLASSES.md` whose title
  matches the changed code. That file has no such sections, so the prompt
  carries the block only.

A diff that matches two rows gets both.

## Sub-agents

The `SubagentStart` hook (`~/.claude/hooks/subagent_context.py`) injects the
standing rules into every sub-agent: the language rule (English in reports,
files, commit messages and pull request text; a verbatim quote keeps its own
language; a product text is in the interface language that the spec states),
the failing test of a task first, task scope only, no
delegation, no push and no pull request. Agents of a type with a report schema get the report
rule of that schema. `spec-logic-reviewer`, `spec-ux-reviewer` and
`spec-decision-reader` keep the output format of their agent files. Any other
agent type gets the compressed report style.
Do not repeat these rules in dispatch prompts. Write dispatch
prompts in English.

The agent file of each role carries its report contract. That contract wins
over any report format in the skill's prompt templates: a dispatch prompt
built from a template leaves out the template's report-format section. The
`PreToolUse` hook `report_gate.py` checks every hand-back before delivery and
sends a defective report back to the sub-agent. A hand-back that reaches the
orchestrator as `report withheld by report_gate: ...` gets the skill's
handling of `BLOCKED`.

### 4. Reports and checks

The workspace is the folder that the skill's `scripts/sdd-workspace <plan>`
prints (`.superpowers/sdd/<plan-basename>/`). The agent id comes from the
Agent tool result. `--agent-type` is the agent that the orchestrator
dispatched.

`stage.py task next` and `stage.py task accept` do the file names, the checks
and the round count of a plan task.

The plan review and the final review run `report.py route` without
`--task` and with `--round <R>`. `<R>` is 0 for the first review and 1 or 2 for
the re-review after fix round 1 or 2. Their fix-round files are
`plan-fix-round.md` and `final-fix-round.md`. `route` refuses a re-review that
lacks a finding id of the file as it stands, and at `--round 2` it logs the
open findings as `open after cap`.

The final review gives `route` the option
`--head <the commit that the review package ends with>`, and for a re-review also
`--fix-base <the HEAD before the fix round>`. A plan review has no commit and
needs neither. When `route` exits 3, `HEAD` is another commit than `--head` and
nothing was written: make a new package and dispatch the reviewer again in the
same round.

### 5. Decisions

`check`, and `route` without `--task`, print the decisions of a report under a
`Decisions:` heading. The stage writes the `Decisions:` lines of one output as
questions into one questions file, each with an `id` that names its matter, and
`stage.py` decides who answers: "When the stage stops for the owner" in
`~/.claude/workflow/execution.md` has the cases. Send the answers back to the
agent in one message that keeps the mark `stage` or `owner` of each answer.

- An implementer with `needs_decision`: the driver prints `action: settle`. Do
  it at once, as "Decisions the stage settles" in
  `~/.claude/workflow/execution.md` says. The task goes on after the printed
  `stage.py task settle` command.
- A question of a task reviewer or a re-reviewer of a task waits in the findings
  log for the end of the cycle, and the work goes on. When the implementer
  cannot fix a finding without the answer, it hands the question back, and the
  driver prints the action. The questions of the plan review and the final
  review go into the questions file before the next fix round, and `stage.py`
  decides who answers.

### 6. Stall watch

After the first sub-agent dispatch of a plan, start the stall watch under the
`Monitor` tool, with `timeout_ms` at its maximum; re-arm it on each expiry
until the cycle ends:

```bash
python3 ~/.claude/tools/stall-watch.py --minutes 15 --loop 60
```

Each output line names a stalled agent: agent id, description, minutes of
silence. Before the first dispatch, `stall-watch.py` exits 2 because the
session has no subagents folder. On a stall of a plan task agent, stop the
agent with `TaskStop`, run `stage.py task reset --plan <plan>`, then
`stage.py task next --plan <plan>`.
On a stall of a reviewer outside a plan task, stop the agent with `TaskStop`
and dispatch the same role again.

An agent that the orchestrator stopped for any other reason is reported at
most once; ignore that line.
