# Development workflow: the execution stage

A repo's own CLAUDE.md wins on conflict.

4. Execution: `superpowers:subagent-driven-development`, with the overrides in
   this file and in `~/.claude/workflow/common.md`. Everything these files do not override stays as the skill says:
   progress ledger, task briefs and review packages as files, pre-flight
   conflict scan, continuous execution, no fixes in the orchestrator session.
5. End of cycle: see `~/.claude/workflow/end-of-cycle.md`.

The orchestrator runs `python3 ~/.claude/tools/stage.py task next --plan <plan>`,
does the action it prints and runs `stage.py task accept` after each
hand-back. A dispatch uses the printed prompt unchanged: `agent_guard.py`
refuses any other prompt.

Each plan task runs in its own session. When a task completes and more tasks
follow, the driver prints `action: end-session`: end the turn and write no
output file. `stage.py` starts a new session, which runs `stage.py task next`
and goes on with the next task. All state of the stage is in the driver state,
the progress ledger and the findings log.

## Overrides of `subagent-driven-development`

### 1. Two fix rounds per task

- The driver sends a task to the task review in four cases: the task has
  `Review: risky`, the task has no failing test, `report.py check` found a
  defect in the implementer report, or the task has a settled item. Every other
  task goes from the implementer to its checks. An item that is settled in a fix
  round sends the task to the re-review of this round.
- Before a task skips the task review, `report.py check --red` runs each
  `Run:` command of a step with `Expected: FAIL` in two clean trees: at
  `HEAD`, and at the base of the task with the test files of the task from
  `HEAD`. A test file is a changed file that the report or a `Test:` line
  names, or whose path marks a test (`tests/`, `test_`, `_test.`, `.test.`,
  `.spec.`). A command that passes at `HEAD` and fails at the base gives a
  `red:` line in the progress ledger. Every other result is a defect and sends
  the task to the task review.
- The task review stays the skill's task review, dispatched as
  `subagent_type: task-reviewer`. It checks spec compliance and task quality.
  It runs
  `node ~/.claude/tools/text-lint.mjs --range <base>..HEAD --warnings` on the
  diff and judges each warning.
- A Critical or Important finding that is still open after round 2 goes to the
  findings log as `open after cap`; `report.py route --round 2` writes these
  entries. Continue with the next task. If a later task builds on the open
  finding, write a question with the id `F<n>` of its entry, except for a
  finding of the kind `security`: its question waits for the one batch at the
  end of the cycle. `stage.py` decides who answers. The form of the question, its
  options and the `report.py answer` command are in step 4 of
  `~/.claude/workflow/end-of-cycle.md`.
- A fix round with findings starts with the phase `propose`: the implementer
  describes the fix of each open block of the fix-round file and changes no
  file. In the phase `proposal-review` the `proposal-reviewer` answers `accept`
  or `redo` for each description. The implementer describes only the refused
  fixes again, with the reasons of the reviewer. There are at most three
  proposals for each finding in a fix round. The tries are no fix rounds: they
  leave the count of two as it is. A round that a failed check opened starts
  with the phase `fix`.
- After the third `redo` the block of the finding leaves the fix-round file, and
  the finding goes to the findings log: as `open after cap`, or as
  `technical debt` for a security finding of the level medium or low. The task
  goes on with the phase `fix` for the accepted fixes, or with its checks when no
  fix was accepted. When a later task builds on the refused finding, the stage
  writes the question of "A class that came back" in
  `~/.claude/workflow/end-of-cycle.md` at once,
  and `stage.py` decides who answers; a security finding waits for the batch at
  the end of the cycle.
- Three stops belong to these phases. The stage writes a question that says the
  cause and what each affected defect does today, and `stage.py` decides who
  answers. "Go on" is the first option and the
  recommended one; for it, run the printed `--resume` command. The causes:
  - No accepted proposal: "The fix of <n> defects has not started, because no
    described fix is recorded as accepted. Nothing is lost: when you go on, the
    agents describe these fixes again."
  - A second unusable report with descriptions after the fallback: "The agent
    did not deliver a usable description of the fix: <what is missing>."
  - A reviewer that hands back `blocked`: "The reviewer could not check the
    described fixes: <its reason in plain words>."
- A task that is blocked on a deferred operation (the destructive-operation
  guard denied a command and recorded it) takes the same `open after cap` path:
  `python3 ~/.claude/tools/stage.py task answer --plan <plan> --cap <deferred id>`
  logs it with the deferred id and prints the next action.
- When the driver prints
  `python3 ~/.claude/tools/stage.py task answer --plan <plan> --accept <N>`,
  the stage offers this accept option in the questions file: "Accept the stop:
  the task counts as done, its cause stays open and is listed in the
  end-of-cycle message, the stage goes on with the next task. No later question
  asks about it." The label is this English text, because the driver reads it;
  the main session translates it for the owner. The option stands only in a
  question that goes to the owner, and it is never the recommended one. The
  command logs the stop with the Status "accepted by the owner", completes the
  task and prints the next action. After the answer "Keep the file closed and go
  on" the entry also has the line `- Reason: the owner kept <path> closed`. The
  last task of the plan first pushes the branch when it stopped before its push.
  The point of control is `task_driver.py`. The stage session runs this command,
  so an agent can reach it. A stop that the owner did not
  accept can be logged as accepted: the owner loses the end-of-cycle question
  for it and the log names the owner falsely. The end-of-cycle message still
  lists the entry with "check it before the merge", and the owner still
  decides the merge. In a plan with a line `Full checks:`, the last task runs this
  command also after an accepted stop and after `--cap`; see "The full checks"
  below. After a second `action: wait` in a row of `task checks` for
  the same task the stage writes a question with the options "Wait and run the
  checks again" (recommended) and "Stop the cycle", and `stage.py` decides who
  answers. When the checks wait again after that answer, the question goes to
  the owner, with the accept option between these two. A wait whose cause says that
  another run holds a shared resource needs no question: run the printed command
  again.
- A task gets one new dispatch on the fallback model of its agent (the role
  `<agent>-fallback` in `models.json`) before it blocks. The driver issues it
  for the second returned report of a phase, for the implementer status
  `blocked` or `needs_context`, and for an empty commit range. A second such
  failure, or a failure of an agent that already ran on its fallback model,
  blocks the task.
- A fix round with no commit goes to the re-review when a question was settled
  that no reviewer has checked. The package then holds the whole task. With only
  settled files or checked questions, the round counts as an empty commit range.
  A round that a failed check opened runs the checks again.
- `stage.py task accept` appends one line per report to
  `~/.claude/state/node-outcomes.jsonl`: the agent, its model, the phase and
  the outcome. `cycle-stats.py close` shows the shares per agent and model.

### The full checks

The last task of a plan runs the line `Full checks:` of the plan head in place of
`Checks:`. The push and the pull request follow only after it passed.

- Run `stage.py task checks` with Bash `run_in_background` and
  `timeout: 7200000`, and wait for its exit notice before you end the turn: the
  command can run longer than a Bash call in the foreground.
- `action: wait` with the cause "another run holds a shared resource" (exit code
  75): run the same command again, each time that it prints this, with no question.
- A failure starts a fix round, at most two. After the second one, for a task with
  `Model: orchestrator` and after an accepted stop, the driver prints `action: ask`
  with the failed command, and the task stays open. Write a question with the
  options "Run the full checks again" (recommended) and "Stop the work", and
  `stage.py` decides who answers. When the checks fail again after that answer, the
  question goes to the owner, with the accept option between these two.
- "Stop the work" ends the stage with the status `blocked`, and the summary names
  the failed command. A later `stage.py start execution` runs the full checks again.
- The driver takes `--accept <N>` for failed full checks only when the owner chose
  the accept option after this failure. The next `stage.py task checks` then pushes
  the branch without the full checks.

`stage.py` takes the status `done` of the execution stage only when each task of
the plan is complete.

### Decisions the stage settles

An implementer that hands back `needs_decision` asks questions, requests files
that the plan does not list, or both. The driver numbers these items and prints
`action: settle`: the stage settles every item itself. Each item has a mark:

- `(stage)`: a question of any topic, or a file that the stage can add.
- `(protected)`: a protected file, which is agent configuration, the hooks, the
  settings, `.git/`, `.githooks/`, `.husky/`, `.github/`, and in the repository
  of the harness each guard path. The stage always refuses it, and the
  implementer finishes without the file.

Then write the outcomes file that the driver names, a JSON list with one object
per item, and run the printed command:

```bash
python3 ~/.claude/tools/stage.py task settle --plan <plan> --outcomes <file>
```

| Field | Meaning |
|---|---|
| `item` | the number that the driver printed |
| `outcome` | `rule` for a question, `add` or `refuse` for a file, only `refuse` for an item marked `(protected)` |
| `text` | for a question the choice and why, in the form `<choice>, because <why>`; for a file why it is added or refused |
| `cost` | what it costs if the outcome is wrong |

How the stage chooses:

- For a question of each topic, take the recommended option, which is the first
  one. When it contradicts the spec, take the option that agrees with the spec.
- For a file marked `(stage)`, choose `add` when the task needs the file to
  finish the approved plan, else `refuse`.
- For a file marked `(protected)`, choose `refuse`.

The command writes the driver state, one entry per item in the findings log and
the added files in the focus of the task, and prints the action that resumes the
implementer with all outcomes. When it refuses the outcomes file, it writes
nothing and names the item and the cause: correct the file and run the same
command again. When the driver stops between two writes, the next driver command
writes the rest.

Each later dispatch prompt of an implementer lists all settled items of the
task. The prompt of a review lists the items that are settled since the last
review. A repeated item counts as a returned report, and the message names the
outcome: a request for a file that is already open or already refused, or a
question with the same text as a settled one. The second returned report starts
the fallback model, and the next two block the task.

When the implementer stops the task and the stage refused a file, the driver can
offer this file with the line `refused file:`, which names who refused it. It
offers the file that the implementer requested again, else each refused
protected file, one after the other. A stop of a reviewer offers no file.

For a file that is not protected, the recommended option is "Open <path> and go
on with the task". Take it with the printed command:

```bash
python3 ~/.claude/tools/stage.py task answer --plan <plan> --open <path> --by-stage
```

For a protected file only the owner opens it. The driver prints the question and
its options. Fill the parts in angle brackets: the entry of the file in the
findings log has the reason of the agent. The options, in this order:

- "Open <path> for this task": run
  `python3 ~/.claude/tools/stage.py task answer --plan <plan> --open <path>`.
- "Keep the file closed and go on": run the printed `--accept <N>` command. For
  the last task of the plan, the driver then prints the checks command, which
  pushes the branch and opens the draft pull request. The driver leaves this
  option out when a defect of the fix round is a security finding of the level
  critical or high.
- "Stop the work": end the stage with the status `blocked`.

Without `--by-stage` the command opens a file only when the state of the stage
holds the permission of the owner for this file and this task. It replaces the
refusal in the findings log, adds the file to the focus of the task and resumes
the implementer. Words of the owner that set a condition go to the implementer
and to the reviewer. The command takes only the file that the driver offers.

An implementer whose check fails, while the plan says that this check passes
only after a later task, asks nothing: it writes a note in its report and hands
back `done_with_concerns`.

### When the stage stops for the owner

The stage writes each question into its questions file, and `stage.py` decides
who answers. It takes the recommended option itself, records it in the findings
log and continues the session with the message "No person answered.". It gives
a question to the owner in three cases only:

1. The same question came up twice: its matter already has an answer in this
   stage, from the stage or from the owner, so that answer did not settle it. An
   entry of the findings log with `- Earlier stage answer:` or `- Follows:` is
   such a matter too.
2. The work cannot be finished without a protected file that the plan does not
   list. The matter is `file:<path>`.
3. A dangerous security finding needs a decision: its entry has the Status
   `security question` and the line `- Asked by: final review`, or its path is
   dangerous and the recommended option is neither "Fix it now" nor "Close the
   class".

`stage.py` reads the matter from the `id` of the question, so give the `id` with
care: `F<n>` for an entry of the findings log, `file:<path>` for a protected
file, else a short name with words. A second question about the same matter has
the same `id`. While the current task is stopped, the file holds one question,
and its matter comes from the driver.

The message with the answers marks each one with `stage` or `owner`. Record an
answer marked `stage` as a decision of the stage. The first prompt of each new
session lists the earlier answers of the cycle: ask about such a matter again
only when its choice did not settle it.

### Class stop

`report.py route` prints `class-stop: <path>` when a re-review at round 1
reports a blocking finding of a class that the previous fix-round file already
holds. The fix-round file then starts with a `# Class stop` section. The
orchestrator rules `close` or `accept` alone, one option per class. `drop` needs an answer:

1. Close the class at the same point or at another point, with a named cost
   (none, one extra owner prompt, a narrower feature, a revert to an earlier
   design).
2. Accept the residual: name what still gets through and its cost.
3. Drop the check: when the orchestrator holds that neither option 1 nor
   option 2 is worth its cost, the stage writes one question per class into the
   questions file, with the id `task-<N>-class-<label>`. `stage.py` decides who
   answers, and the ruling follows the answer.

A class with a security path of the level critical or high has only the option
`close`: `report.py rule` refuses `accept` and `drop` for it.

The question is English source text; the main session translates it for the
owner:

- Question: "The check of class <label> in task <N> found the same defect
  twice: <what the check protects, one sentence>. What happens to this check?"
- Option "Remove the check" (recommended; the stage asks only when the
  orchestrator holds that the other two options cost more): "The check is
  removed. From now on this gets through: <residual>. Cost if this choice is
  wrong: <cost>."
- Option "Close the class: <point of control>": "<named cost: an extra owner
  prompt, a narrower feature or a revert>."
- Option "Keep the check and accept the gap": "What still gets through:
  <residual>, and its cost." This label never starts with "Accept the stop",
  the label of the task-stop option.

A free-text answer does not count as drop. The stage writes the question again
with the same id and the three options, so it goes to the owner. The new
question starts with: "Your answer "<owner
text>" does not pick one of the three options, so the check stays unchanged for
now. Pick one option. The stage writes your text into the ruling of the option
you pick."

Record each ruling with:

```bash
python3 ~/.claude/tools/report.py rule <fix-round file> --class <label> --option close|accept|drop --ruling "<what and why>" --cost "<cost if wrong>" --plan <plan> [--task <N>] [--owner-answer "<the chosen option label, verbatim>" | --stage-answer "<the option label>"]
```

- `rule` adds `- Ruling:` and `- Cost if wrong:` to the class-stop entries of
  the findings log, appends a `# Ruling` section to the fix-round file, and
  prints the ledger line
  `Ruling: <option>: <ruling> - cost if wrong: <cost>`. Write that line to the
  ledger.
- A ruling that follows a question carries its answer, for each option. After
  the answers arrive, the stage session runs `rule` with `--owner-answer` set to
  the label of an answer marked `owner`, or with `--stage-answer` set to the
  label of an answer marked `stage`. `rule` writes it as a line `- Owner answer:` or
  `- Stage answer:` next to `- Ruling:`, and `--option drop` needs one of the
  two.
- Options `close` and `drop` add a block `## <label>. Class <label>`. The next
  re-review must hold a finding of that class. The implementer reports one
  `fixes` item with `finding` set to the label; for `drop` it has
  `level: class` and the residual `check removed`.
- Option `accept` adds no block.
- The class block counts toward the fix round it starts, under the cap of two.
- A fix-round file with no `## ` block after the rulings starts no fix round.
  The task completes when nothing else is open.

### 2. Findings log

File: `docs/superpowers/findings/<plan-basename>.md`. It is not part of the
skill's workspace, so it survives the workspace deletion. It is in the main
checkout of the clone, also for a command that runs in a worktree, and stays
there when the worktree is removed.

A finding of the kind `spec` or `quality` is fixed in the task when it is
Critical or Important and belongs to the current task. These are logged, and
fixed only after a decision:

- every Minor finding (it stays in the findings log, is not presented for a
  decision, and is fixed only when the owner asks for it);
- every finding outside the current task, at any severity;
- every Critical or Important finding that is open after the cap.

A finding of the kind `security` has an assessment, and `report.py route`
decides its place with this table:

| Finding | What happens | Owner sees it |
|---|---|---|
| `path`, level critical or high, in the task, not `changes_approved` | blocks: the stage fixes it in a fix round, at any size of the fix | one line about the fix; a question only when the stage has no fix for it or its answer did not help |
| `path`, level critical or high, in the task, `changes_approved` | the other tasks go on; a question in the one batch at the end of the cycle; the merge waits for the answer | question |
| `path`, level critical or high, outside the task | logged; a question after the final review; neither the stage nor the merge waits for the fix | question |
| `path`, level medium or low | recorded as technical debt, does not block | one line in the final list |
| `no-path`, `permitted`, `gone` | closed with its proof | no, only in the log |

A medium or low finding of the task with a `small` fix and without
`changes_approved` joins a fix round that another finding starts. When the
re-review says that it is not addressed, it is recorded as technical debt.

The line `- Assessment:` of such an entry holds the assessment with the computed
level. The Status is one of these:

- `security question`: the owner decides. The line `- Asked by:` names the
  session that asks, `final review` or `main session`.
- `technical debt`: recorded, does not block.
- `closed: no path`, `closed: permitted by <name>`, `closed: gone` or
  `closed: accepted by the owner`.
- `class stop` or `open after cap`, as for the other kinds.
- `fixed`: a path of the level critical or high that a fix closed. The line
  `- Changed:` says what the fix changed, in words that need no knowledge of the
  code, and the line `- Lines:` has its added and removed lines without tests.
  The line `- Fix round:` has the number of the round; it is absent when
  `report.py fixed` wrote the Status after an answer.
- `decided by the stage` or `decided by the owner`: who answered a finding that
  had no Status, or a `question for the owner`.

The latest review of a security finding decides its open entry. An entry is open
when it has the Status `security question`, `open after cap` or `technical debt`
and none of the lines `- Owner answer:`, `- Stage answer:` and `- Ruling:`. `report.py route`
finds it by the title and the place of the finding and replaces its judgement
under the same number: it becomes a question, `open after cap`, `technical debt`,
`fixed` or closed. A medium or low finding that a fix round closed gets
`closed: gone`. During a fix round the entry stays as it is until the re-review.
An entry with the Status `security question` or `open after cap` changes only
for a finding of the same class. A finding of another class gets an entry of its
own; a medium or low one that a fix round closed adds no entry.
A question that the final review asks stays with it when the review of a later
task finds the same defect outside its task. When the log holds several findings
with this title and place, a question stays open: only a finding that asks the
owner with the same component, class, result and level replaces it, and each
other judgement gets an entry of its own. A class stop counts as a finding of
its own only when no other entry has its component and its class.

When a review reports the finding of an entry with a `- Stage answer:` line
again, `report.py route` renames the line to `- Earlier stage answer:`: that
answer did not help, so the entry has no answer. A new entry of this finding, or
of the same class in the same source, has the line `- Follows: F<n>` with the
number of the answered entry. Each later replacement keeps both lines. An entry
that is open keeps its number. An entry with another Status, for example `fixed`
or `decided by the stage`, stays as the record of that decision, and the finding
gets a new entry or goes into the fix round.

`report.py route` writes these entries. Each entry is self-contained: what is
wrong, where (`file:line`), what it risks, the estimated cost of the fix, and
its source (task number or final review). Rulings the skill asks the
orchestrator to make are still recorded and reported; a ruling never decides
"fix or do not fix" for a logged finding. An entry with a `- Ruling:` line
records a decision already made at a class stop: by the owner when the entry has an `- Owner answer:` line, else by the stage. It needs no
owner decision before its fix.

A finding whose fix the reviewer refused three times has these lines:

- `- Refused proposals: 3`: the number of refused descriptions.
- `- Refused because:`: the reason of the last refusal.
- `- Counts for:`: only for a ruled class, the title and the place of each other
  stopped finding that the entry stands for. The class-stop entries of this
  class get the line `- Refused proposals:` too: their ruling was not carried
  out, and the answer to the entry of the class counts for them.

`report.py route` holds such a finding back from each fix round until its entry
has an `- Owner answer:` line or a `- Stage answer:` line. An entry with a
`- Earlier stage answer:` line and a Status that is not open holds nothing back.

### 3. One plan branch, one draft pull request

- One branch per plan. `stage.py task checks` pushes it and opens one draft
  pull request into the target repo's default branch once, at the last plan
  task, after the command of `Full checks:` (`Checks:` when the plan head has no
  such line) passed. At an earlier task it runs the `Checks:` command of the plan
  head and pushes nothing. Do not push the branch between tasks.
- The user authorizes the push of the plan branch and the draft pull request
  for every cycle. Never merge, and never mark the pull request ready, without
  a user decision in the current cycle.
