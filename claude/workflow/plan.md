# Development workflow: the plan stage

A repo's own CLAUDE.md wins on conflict.

2. Plan: `superpowers:writing-plans`. Every task that changes code starts with
   a failing test (`superpowers:test-driven-development`). Every task carries a
   `Model:` line whose first word is an allowed model of the agent type
   `implementer` in `~/.claude/workflow/models.json`, or `orchestrator` for a
   task the orchestrator does itself; text after that word is free. A task
   whose diff is risky (security, authorization, data migration, concurrency)
   carries the line `Review: risky`. The failing test step of a task has a
   line ``Run: `<command>` `` and, as the next line, `Expected: FAIL ...`: the
   driver runs that command at the base of the task with the new test files
   before the task skips the task review. A task that fixes a class tests it
   with input variants. The plan head, before the first task, carries one
   line `Checks: <command>`: the short check of the repo, that is, the
   analyzers and the fast tests, which wait for no resource that another run
   on the machine holds. When the one test command of the repo is such a
   check, it is the `Checks:` command. The driver runs it after each task and
   each fix round. When `Checks:` leaves out a test of the repo (an end-to-end
   run, a slow test, a test that waits for a shared resource), the last task
   that changes code has one step that runs every such test before the commit.
   An earlier task has such a step only when a defect of this task shows in no
   shorter check, and the step says so. The plan head also carries one
   line `Pull request title: <title>`, for example
   `Pull request title: feat(server): show the build times`: the title starts
   with a Conventional Commits type, and the driver opens the pull request
   with it. A package that a task or
   `Checks:` needs goes into the project (Python `.venv`, `npm ci`), and the
   commands call it from there: the sandbox refuses a machine-wide install.
   Every task carries one line `Depends on: none` or `Depends on: <N>, <M>, ...`
   with the numbers of the tasks whose output the task uses. The line names
   only earlier tasks, that is, tasks with a lower number. Do not name a task
   only because it shares a file with the task: the plan check adds an edge
   for each shared path of the file lists.
   Before a task adds a function, the plan names the `KNOWLEDGE.md` of the
   package and the owner module that the task uses, or says that the
   knowledge is new and adds its map line.
   When a task changes a folder that a document describes (its first line is
   `<!-- describes: <folder>/ ... -->`), its file list names this document, and
   the task corrects what becomes untrue in it.
   Missing analyzers of `practices-check.py`: Task 1 names them in one line
   `Analyzers: <item id>, ...` and its `Modify:` line names each file that a
   command item calls; an analyzer that `Checks:` cannot reach goes into that
   line. Task 1 records old findings as exceptions at the line or item, as
   `~/.claude/practices/common.md` says, formats the whole repository, and
   names the command that lists the exceptions in `CLAUDE.md` or `AGENTS.md`.
3. Plan check: run `node ~/.claude/tools/plan-check.mjs check <plan>` first.
   Fix every reported defect and read every `No test:` reason. When the check
   exits 0, dispatch `subagent_type: plan-reviewer` on Opus 5.5 (opus)
   before Task 1. It reads the plan against the spec. Save its JSON report and run
   `report.py route` with `--round 0` and without `--task` (see "Reports and
   checks" in `~/.claude/workflow/common.md`). Amend the plan from `plan-fix-round.md`; a second round, at most,
   follows the same steps with `--round 1` and `--round 2` for the re-reviews;
   its dispatch prompt names `plan-fix-round.md`, and the reviewer reads only
   the amended tasks and the tasks that share a file with them.
