# TODO

Only large work items go here: one paragraph for each, with the decision and
the next step.

## Short path for a small change of a guard file

Decided on 2026-11-27. A change of a guard file (hooks, settings, the stage
tools) skips the full cycle when it changes at most 3 files and 20 lines, the
full local test command passes, an independent reviewer approves the diff,
and the owner approves the full diff in a prompt. `short-path.py` is itself a
guard file, so this change takes one full cycle.

## Gaps that an outside review of the guards found

Found on 2026-11-27. `claude/hooks/bash_guard.py` takes the target of `cp` and
`install` as a folder also when it is a file: with the focus `src/a.txt`, the
command `cp other/x.txt src/a.txt` is denied with the wrong path
`src/a.txt/x.txt`. The deny is false and opens nothing. The focus guard does
not see writes through `git apply`, `patch -p1 < p.diff`,
`git checkout main -- other/x.txt` and `git mv`.

## One real product cycle as an example

Publish one complete cycle of a product repository next to the harness: the
spec, the contract with the owner's words, the plan, the review reports and the
cycle statistics. Today `docs/superpowers/` is never committed, so a reader of a
product repository sees no link between the harness and a change.

## Minor findings stay out of this file

At the end of each cycle `report.py todo` copies every Minor finding of the
findings log into `TODO.md` (`claude/workflow/execution.md`, "End of cycle").
This made the file grow to 62 KB of small items. Change the end of the cycle
so that Minor findings stay in the findings log of the cycle.

## A harness cycle starts from data

Decided on 2026-11-27. A cycle that changes the harness starts only when a
number in `~/.claude/state/cycles.jsonl` or a real failure in a product cycle
shows the problem. 14 of the first 22 measured cycles changed the harness. Add
the rule to `claude/RULES.md`.

## The security review starts from the project profile

Decided on 2026-11-24. The reconnaissance and the coverage ledger of the
`security-audit` skill use the flows of `project-profile.yaml` that cross a
zone as their first units; the ledger counts surface, boundary and attack
class. The reconnaissance agents check and extend the profile. The export of
the profile to the Threagile format is part of that cycle.

## Parallel execution of independent plan tasks

Decided on 2026-10-18. `plan-check.mjs` splits a plan into waves of tasks that
share no file and use no output of an unfinished task. The orchestrator runs a
wave in separate git worktrees, at most N tasks at once, where N follows the
remaining 5-hour and weekly limits. Each task keeps its own review. Merges into
the plan branch go in task order; a merge conflict sends the task back to
sequential execution. Limit in this repository: tasks edit the shared live
`~/.claude`.

## A queue of cycles for overnight work

The owner approves the designs of several cycles in advance. Each next cycle
builds on the unmerged branch of the previous cycle. The owner approves all
merges and deferred operations at once when the queue is done. Cost: a
rejected lower pull request makes each cycle above it do its work again.

## Integration research agent

Start when the first real integration with an external API appears in a
project. Port the `integration-researcher` agent of a third-party plugin as an
adapted copy in `claude/agents/`: it reads only the vendor documentation, backs
each value with the page URL, and puts each value that it cannot back under
`Unverified`. Add rate limits, pagination, webhooks and their signature check,
error codes, sandbox and SDK version.
