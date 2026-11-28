# TODO

Only large work items go here: one paragraph for each, with the decision and
the next step.

## Two job fields in the profile schema

Found on 2026-11-28 in the Hamn product. Slice 1.4 added two optional fields
of a component to the product copy of `project-profile.schema.json`:
`schedule` ("For a component of the kind job: a cron expression of five
fields, in UTC, at whose minutes the job runs.", string) and `before_start`
("For a component of the kind job: true when the job runs before the
services start.", boolean). `edge-questions.py stale` refuses a copy that
differs from the harness schema, so `schema` removed them from the product
copy in slice 1.5. Add both fields to the harness schema.

## Short path for a small change of a guard file

Decided on 2026-11-27. A change of a guard file (hooks, settings, the stage
tools) skips the full cycle when it changes at most 3 files and 20 lines, the
full local test command passes, an independent reviewer approves the diff,
and the owner approves the full diff in a prompt. `short-path.py` is itself a
guard file, so this change takes one full cycle.

## Cycle: gaps that an outside review of the guards found

Found on 2026-11-27; one full cycle, because each change is a guard file.

1. `claude/hooks/bash_guard.py` takes the target of `cp` and `install` as a
   folder also when it is a file: with the focus `src/a.txt`, the command
   `cp other/x.txt src/a.txt` is denied with the wrong path `src/a.txt/x.txt`.
   The deny is false and opens nothing.
2. The focus guard does not see writes through `git mv` and
   `git checkout <ref> -- <path>`; check their target paths like any write.
   `git apply` and `patch` take their paths from the diff file; while a focus
   is active, ask the owner.
3. A deletion that does not look like `rm` passes: `rsync --delete`,
   `git branch -D`, `eval "rm -rf ..."` and a command name from a variable
   (`X=rm; $X -rf`). Treat the explicit commands as dangerous commands, and
   `eval` and a command name from a variable as an unknown command. Code inside
   an interpreter (`shutil.rmtree` in `python3 -c`) stays open; see the sandbox
   item.

## Research: the sandbox of Claude Code under the hooks

The built-in Bash sandbox (Seatbelt on macOS) closes writes and deletions
outside the working folder for every child process, which the hooks cannot.
It is a layer under the hooks: the Edit and Write tools run outside it, and it
allows everything inside the working folder. `stage.py`, the task driver and
`claude -p` write to `~/.claude`, which the sandbox always denies. Start with
one trial session with `--settings '{"sandbox":{"enabled":true}}'` and list
what breaks.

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

Decided on 2026-11-28. The full audit runs once per release, because a run on
the whole repository costs too much for each cycle. The first run covers the
whole repository; each next run covers only the changes since the last audited
release. The cycle decides what a release is in a project, where the report
goes and how its findings get to work. It is a separate cycle after the cycle
of the coding practices.

## Parallel execution of independent plan tasks

Decided on 2026-10-18, changed on 2026-11-28. Each plan task has a
`Depends on:` line, and `plan-check.mjs check` adds an edge between two
tasks that share a file. A task starts when all the tasks that it depends
on are done, so independent tasks run at the same time in separate git
worktrees. Each task keeps its own review, and one final review reads the
whole branch. Merges into the plan branch go in task order; a merge
conflict sends the task back to sequential execution. Limit in this
repository: tasks edit the shared live `~/.claude`. A later cycle decides
on the scheduler from the `Graph:` line of the plan check on the plan of
the fourth cycle.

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
