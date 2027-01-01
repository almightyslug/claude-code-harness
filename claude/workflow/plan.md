# Development workflow: the plan stage

A repo's own CLAUDE.md wins on conflict.

2. Plan: `superpowers:writing-plans`. Read the skill `test-audit` first.
   A task whose test passes the authoring gate of that skill starts with this
   failing test (`superpowers:test-driven-development`) and names the behaviour that it protects
   and the regression that makes it fail. Any other task carries the line
   `No test: <reason>`. This replaces two rules of the superpowers skills.
   In `writing-plans`, the section "Review Focus" lists the uncovered inputs
   for the reviewers, and a line of it gets a test only when that test passes
   the gate. In `test-driven-development`, the rule "every new function has a
   test" and the item "Edge cases and errors covered" do not apply. Every
   task carries a
   `Model:` line whose first word is an allowed model of the agent type
   `implementer` in `~/.claude/workflow/models.json`, or `orchestrator` for a
   task the orchestrator does itself; text after that word is free. A task
   whose diff is risky (security, authorization, data migration, concurrency)
   carries the line `Review: risky`. The failing test step of a task has a
   line ``Run: `<command>` `` and, as the next line, `Expected: FAIL ...`: the
   driver runs that command at the base of the task with the new test files
   before the task skips the task review. A task that fixes a class tests
   the reported example, and one other input when that test passes the gate.
   A task that builds a check, a parser or a filter carries the
   `- Unknown input:` line of its change in the spec, copied letter by letter.
   The plan head, before the first
   task, carries one
   line `Checks: <command>`: the short check of the repo, that is, the
   analyzers and the fast tests, which wait for no resource that another run
   on the machine holds. When the one test command of the repo is such a
   check, it is the `Checks:` command. The driver runs it after each task and
   each fix round. When `Checks:` leaves out a test of the repo (an end-to-end
   run, a slow test, a test that waits for a shared resource), the plan head has
   a second line `Full checks: <command>`, which runs the analyzers and every
   test of the repo. The driver runs it in place of `Checks:` after the last task
   and after each fix round of the last task, and pushes the branch only after it
   passed. "The two check lines" below describes both commands.
   A task has a step that runs a test outside `Checks:` only when a defect of this
   task shows in no shorter check, and the step says so. The plan head also carries one
   line `Pull request title: <title>`, for example
   `Pull request title: feat(server): show the build times`: the title starts
   with a Conventional Commits type, and the driver opens the pull request
   with it. The line `**Goal:**` is one sentence on one line, because the
   driver writes it into the draft pull request, where other people read it.
   A package that a task or `Checks:` needs goes into the project (Python
   `.venv`, `npm ci`), and the commands call it from there: the sandbox refuses
   a machine-wide install.
   Every task carries one line `Depends on: none` or `Depends on: <N>, <M>, ...`
   with the numbers of the tasks whose output the task uses. The line names
   only earlier tasks, that is, tasks with a lower number. Do not name a task
   only because it shares a file with the task: the plan check adds an edge
   for each shared path of the file lists.
   Before a task adds a function, the plan names the `KNOWLEDGE.md` of the
   package and the owner module that the task uses, or says that the
   knowledge is new and adds its map line.
   When the design adds or changes a zone, a group of people, a data item, a
   component or a flow, one task updates `project-profile.yaml`. When the spec
   stage changed this file, the first task commits the change.
   When a task changes a folder that a document describes (its first line is
   `<!-- describes: <folder>/ ... -->`), its file list names this document, and
   the task corrects what becomes untrue in it.
   The project decides about its analyzers. The plan check prints one
   `Recommended:` line for each analyzer that `practices-check.py` does not
   find. The plan adds one only when the spec or the owner asks for it.
   A task that adds an analyzer records old findings as exceptions at the line
   or item, as `~/.claude/practices/common.md` says.
3. Plan check: run `node ~/.claude/tools/plan-check.mjs check <plan>` first.
   Fix every reported defect and read every `No test:` reason. When the check
   exits 0, dispatch `subagent_type: plan-reviewer` on the model `opus`
   before Task 1. It reads the plan against the spec. Save its JSON report and run
   `report.py route` with `--round 0` and without `--task` (see "Reports and
   checks" in `~/.claude/workflow/common.md`). Amend the plan from `plan-fix-round.md`; a second round, at most,
   follows the same steps with `--round 1` and `--round 2` for the re-reviews;
   its dispatch prompt names `plan-fix-round.md`, and the reviewer reads only
   the amended tasks and the tasks that share a file with them.
   The plan needs no approval of the owner: the plan check and the plan reviewer
   check it.

## The two check lines

The driver gives the command of `Checks:` two environment variables:

- `TASK_BASE`: the commit from before the task.
- `TASK_TESTS`: the paths of the `Test:` lines of the task, relative to the root
  of the repo, one path in each line. It is empty when the task has none.

In a repo whose tests take long, `Checks:` calls a script of the project that
chooses the tests from them. The changed files of the task are the output of
`git diff --name-only --diff-filter=d "$TASK_BASE"` and the untracked files
(`git ls-files --others --exclude-standard`). The script runs:

1. the analyzers;
2. the changed test files and the files of `TASK_TESTS`;
3. the fast tests of each changed package and of each package that depends on it;
4. in place of 2 and 3, every test that needs no shared resource, when a file
   changed that all packages use (the list of the packages, the lock file, a
   shared test helper) or when `TASK_BASE` is not set.

The last task of a plan with no line `Full checks:` runs `Checks:` without the two
variables, so such a script then runs every test that it can.

`Full checks:` ends with exit code 75 when another run holds a shared resource, and
the driver then runs the whole command again. Put the part that waits for this
resource first in the command when the other parts find few defects. When a short
part, such as the analyzers, finds most defects, that part stays first, so that a
failure shows early.

## The update of a plan

A finished plan belongs to the version of the spec that it was written for.
After the owner approves a changed spec, each stage refuses to start until
`python3 ~/.claude/tools/stage.py start plan --update --spec <spec>` ends with
`done`. The update starts when neither the execution stage nor the final review
runs. Its session gets the plan, the difference of the spec
(`spec-change.diff` in the cycle folder) and the numbers of the tasks that are
finished or in work. It changes only the part of the plan that the difference
affects:

1. Name each task that the difference affects, and each task that uses a file, a
   function or a result of such a task.
2. Write again only those of them that did not start. The session can also add,
   remove and renumber tasks that did not start.
3. A task that is finished or in work keeps its number and its text. When the
   difference affects it, the plan gets a new task that brings its result to the
   new spec, before the first task that needs this result and after the task in
   work. The number of a new task is higher than the number of each task that is
   finished or in work.
4. When the difference affects no task, the plan stays as it is.

When no task is in work, the branch is not pushed yet and no task is left to do,
the plan gets a last task with `Model: orchestrator`. Its checks run the line
`Full checks:` of the plan head, or `Checks:` when the plan has no such line, push
the branch and open the pull request.

The update ends with step 3, the plan check and the plan review. The plan check
reads the whole plan. Before each review, write the difference of the plan with
the `git diff` command of the prompt, and name `spec-change.diff` and
`plan-change.diff` in the prompt of the reviewer. The result file names `needs`
for the whole plan, also when no task changed.

`plan-before.md` in the cycle folder holds the plan from before the update; leave
it as it is. `stage.py` compares the plan with it. When a task that is finished or
in work has another number or text, or when the last task is missing, the session
corrects the plan one time; a second defect stops the stage with `failed`.
