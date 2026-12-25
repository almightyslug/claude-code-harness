# Development workflow: the execution stage

A repo's own CLAUDE.md wins on conflict.

4. Execution: `superpowers:subagent-driven-development`, with the overrides in
   this file and in `~/.claude/workflow/common.md`. Everything these files do not override stays as the skill says:
   progress ledger, task briefs and review packages as files, pre-flight
   conflict scan, continuous execution, no fixes in the orchestrator session.
5. End of cycle: see "End of cycle" below.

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
  end of the cycle. `stage.py` decides who answers.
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
  writes the question of "A class that came back" in "End of cycle" at once,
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

### 7. End of cycle

The execution stage ends before step 1. The final review stage session runs
steps 1 to 3 and the first part of step 4; for a small plan it runs step 3 and
the first part of step 4. The main session runs the rest of step 4. See
`~/.claude/workflow/stages.md`.

A plan is small when it has at most 4 tasks, no task has `Review: risky`, and
the branch changes at least one file and no guard path
(`~/.claude/tools/guard_paths.py`). `stage.py`
decides it when it starts the final review stage. For a small plan, the message
has the skip line as the first line after the `close` output.

1. Whole-branch review: run
   `python3 ~/.claude/tools/threat_model.py --out <workspace>/threat-model.md`,
   then dispatch `subagent_type: branch-reviewer` on the orchestrator's model
   with the review package over `merge-base..HEAD`, the path of
   `threat-model.md`, the plan, the spec, the findings log and the ledger. Save
   its JSON to `<workspace>/final-review.json` and run `report.py route` with
   `--agent-type branch-reviewer`,
   `--head <the commit that the package ends with>`, `--round 0` and without
   `--task`.
   When `route` exits 3, here or in step 2, `HEAD` is another commit than the end
   of the package, and nothing was written: make a new package and dispatch the
   reviewer again in the same round. The stale run does not count as a round.
2. Fix Critical and Important findings. Each fix of `final-fix-round.md` is
   described and accepted before its code is written. Save each report as a JSON
   file in the workspace.
   1. Start the round, with `<R>` 1 or 2:

      ```bash
      python3 ~/.claude/tools/report.py proposal start --plan <plan> --round <R>
      ```

      It prints `round: <r>`. Use this `<r>` in the two later `proposal`
      commands of the round: it is above `<R>` when an earlier fix wave has used
      the number. When it prints `open: 0`, go on with step 6.
   2. Dispatch `subagent_type: implementer` with the prompt "Describe the fix of
      each open block of <workspace>/final-fix-round.md as "Describe the fix
      first" of your agent file says. Change no file and make no commit."
   3. Check its report:

      ```bash
      python3 ~/.claude/tools/report.py proposal check <report> --plan <plan> --round <r> --agent <id>
      ```

      Hand each `defect:` line back to the agent, and check its next report.
      `package: none` stands above the decisions that the agent needs: get them
      as "Decisions" in `common.md` says, resume the agent with the answers, and
      check its next report. For a line `protected file:`, do what "A protected
      file" below says.
   4. Dispatch `subagent_type: proposal-reviewer` with the prompt "Check the
      described fixes of the final review in the package <package>." and the
      path that `package:` prints.
   5. Save its answers:

      ```bash
      python3 ~/.claude/tools/report.py proposal answer <report> --plan <plan> --round <r>
      ```

      Hand a `defect:` line back to the reviewer. For a `blocked:` line, write
      a question with the cause of a blocked reviewer from "Two fix rounds per
      task"; `stage.py` decides who answers.
      While `open:` is above 0, repeat from step 2: resume the implementer with
      the same prompt and the file that `reasons:` names.
   6. With `accepted: 0` the round has no code and no re-review. Else dispatch
      `subagent_type: implementer` for the code of the accepted fixes, with
      `final-fix-round.md`. Its prompt names the plan and the base: the `HEAD`
      that the final review saw. Run `report.py check` on its report with that `--base`,
      `--fix-round <fix-round file>` (`final-fix-round.md`) and without `--task`.

   A fix that the owner orders at the end of the cycle has no proposal, because
   the owner has judged it: dispatch the implementer for the code, with a
   prompt that names the plan, and run `check` without `--fix-round`. Its re-review stays. A new fix round that this
   re-review opens starts with a description, as each other one.

   **A protected file.** `report.py check` without `--task` and `proposal check`
   print a line when an implementer needs a protected file:
   - `protected file: <path>`: resume the implementer with the instruction to
     fix the finding without the file.
   - `protected file: ask with the id file:<path>`: write a question into the
     questions file with the id `file:<path>` and this text: "The work needs a
     change in the protected file <path>, which the plan does not list. The
     change: <what>. Reason: <reason>. This file <what it protects>. You can
     also answer in your own words and set a condition." Its options, in this
     order:
     - "Open <path> for this fix": resume the implementer with the words of the
       owner verbatim, and put them into the prompt of the re-reviewer.
     - "Keep the file closed and go on", with the description "This part stays
       undone, and the final report lists it.": run
       `python3 ~/.claude/tools/report.py keep-closed --plan <plan> --path <path>`
       with `--finding <id>` for a finding of `final-fix-round.md`, or with
       `--entry F<n>` for an entry of the findings log. Then resume the
       implementer for the other findings. Its proposal for this finding says
       that nothing changes, and its `fixes` item has the level `instance` and
       names what stays undone. Tell the proposal-reviewer and the re-reviewer
       that the owner kept the file closed, and tell the re-reviewer to keep the
       title and the place of the finding. When no other finding is left, the
       round has no code and no re-review. A finding with a path of the level
       critical or high has no such option.
     - "Stop the work": end the stage with the status `blocked`.

   After the code comes a scoped re-review: `subagent_type: re-reviewer`, whose
   dispatch prompt says it reviews the final fix wave, names `threat-model.md`
   and lists each refused finding with no answer: "With the owner, do not
   report again: "<title>" at <where>." Then run
   `report.py route` with `--head <the commit that the package ends with>`,
   `--fix-base <the HEAD that the final review saw>` (in round 2 the `HEAD`
   before that round), `--round 1` or `--round 2` and without `--task`.
   Maximum two rounds. The rest goes to the findings log.
3. Before the message to the owner, and after the answers and fixes of step 4,
   first part, run
   `python3 ~/.claude/tools/cycle-stats.py close --plan <plan>`. The cycle
   ends at this step; the summary does not wait for the merge.
   - When `close` is refused because the start is not recorded, take the time
     of the first `brainstorming` call of the cycle from all transcripts of the
     repository, because brainstorming ran in the main session. Run `close`
     again with `--start <ISO time>`. The message then says "The cycle start comes from the session logs: <time>." before the
     summary.
   - When `close` exits 1 for any other reason, the message holds its error
     line in place of the summary, followed by "The cycle summary is not recorded.".
     The end-of-cycle step continues.
   The final review stage session writes the message in the owner's language to
   `final-review-message.md` in the cycle folder, with no length limit, and
   names the file in `artifacts` of its result. It writes the file after step
   4, first part. Directly before the message it runs
   `python3 ~/.claude/tools/report.py record-debt --plan <plan>`, then
   `python3 ~/.claude/tools/threat_model.py --out <workspace>/threat-model.md`,
   so that the threat model holds a limit that an answer added. The message
   holds, in this order:

   1. The output of `close` without its last line, and for a small plan the
      skip line. When the workspace has at least one file
      `*-proposal-package-*.md` and each of them holds "The comparison was not
      done:", this line stands below: "Jev gave no hints in this cycle: <cause
      in plain words>. The reviewer checked each described fix without them."
   2. The sections "Decided without you", "Fixed without a question", "Decided
      by you" and "Recorded, not fixed", in this order, as "The list for the
      owner" below says.
   3. The merge plan. It starts with each limit that `threat-model.md` shows
      with the words "proposed in this branch, no effect":
      - an added limit: "**Your merge also accepts this limit.** For <the
        component in plain words>: "<text>". After the merge, a finding that
        this limit permits is closed: you get no question and no line about it.
        If you do not want this, say so before you approve the merge, and the
        limit is taken out."
      - a changed limit: "**Your merge also changes this limit.** Before: "<old
        text>". After: "<new text>"." and the same last two sentences.

      Then it says what merges where, which checks are green, what the repo
      still requires, for example the external security review.
   4. Every other logged finding that is not Minor, with the owner's decision
      and its result: "fixed", "deferred to TODO.md" or "rejected by the
      owner". A security finding with an `- Owner answer:` line stands here too:
      - with the Status `fixed`: "fixed. <Who> could <what they got> by <what
        they did>. Changed: <what>. <n> lines."
      - with the Status `technical debt`: "recorded in the local list
        docs/superpowers/tech-debt.md".
      - with the answer "Reject it": "rejected by the owner".

      An open question with the line `- Asked by: main session` has the result
      "you are asked about it after this message; the merge does not wait". An
      entry with the Status "accepted by the owner" whose `- Reason:` starts
      with "the owner kept " stands only under "Decided by you". Each other
      entry with this Status has the result "stop accepted by the owner, the
      cause is still open: check it before the merge". List every entry with a
      `- Ruling:` line and an `- Owner answer:` line as an owner decision, with
      the item "Class <label>, task <N>: your choice "<option label>". Result:
      <the check is removed / the class is closed at <point> / the gap is
      accepted>. What still gets through: <residual>."

      Such an entry that also has the line `- Refused proposals:` has this item
      in its place: "Your choice "<option label>" was not carried out: the
      reviewer refused three descriptions of the fix. Your later answer:
      "<label>". Result: <result>." The later answer stands in the entry of the
      refused class. That entry and this item are one item of the message, and a
      class-stop entry that the stage ruled alone is part of it too.
   5. When the findings log holds at least one entry whose `- Source:` line ends
      with `(minor)` and does not start with `- Source: plan review`, and whose
      Status is neither `technical debt` nor starts with `closed`, the line
      "Minor findings are recorded in the findings log <path of the log>. They
      need no decision. The log is not committed and stays in the main
      checkout." `<path of the log>` is
      `docs/superpowers/findings/<plan-basename>.md`. This line is all that the
      message says about the Minor findings.

   Each entry of the findings log stands in one place of the message, and each
   item explains itself inline. A question of a stage with the line
   `- Matter: F<n>` ends with the result of that finding in place of a final
   state, for example "Result: fixed." or "Result: deferred to TODO.md." The
   finding that it names has no item of its own. An entry whose Status starts
   with `closed` stays in the log only; the merge plan shows a limit that the
   owner accepted.

   The list for the owner: the quoted texts are English source texts. Write
   them, with the headings, in the owner's language.

   - "Decided without you" starts with the last line of `close`, moved here:
     "The stage made <N> decisions without you: <F> files and <Q> questions. The
     full record is in <path of the findings log>." Then it lists every entry
     in three groups, with one numbering through all groups:
     1. Files, the entries `decided by the stage` with a `- File:` line: "<n>.
        The stage let the agent change <path>, because <reason>. If this is
        wrong: <cost>." A refused file says "did not let the agent change".
     2. Questions, the entries `decided by the stage` with a `- Question:` line.
        A question of a plan task: "<n>. The agent asked: <question>. The stage
        chose: <choice>, because <why>. If this is wrong: <cost>." A question of
        a stage, which has a `- Matter:` line: "<n>. The question was:
        <question>. The stage chose: <choice>, because <why>. The other options
        were: <labels>. If this is wrong: <cost>."
     3. Rulings that the stage made with no question after a repeated finding,
        the entries with a `- Ruling:` line and none of the lines
        `- Owner answer:`, `- Stage answer:`, `- Earlier stage answer:` and
        `- Refused proposals:`, in the form of a question of a plan task. A
        ruling with a `- Stage answer:` line is part of the item of its question.
   - Each entry whose decision led to a change ends with its final state: "The
     change is in the branch.", "The review took the change out." or "The review
     still objects: see the open finding <title>." Read the state from the diff
     of the branch and from the findings of the class `beyond-plan`. An entry
     whose decision led to no change ends with its cost sentence and has no
     final state: a refused file, an added file that the agent left as it was, a
     choice that keeps the code, or a ruling that accepts the gap. Describe the
     work in words, with no task number and no topic.
   - After the list the section ends with: "To reverse a decision, reply with
     its number before you approve the merge. The change is then corrected and
     reviewed, and the merge waits for it." When all three groups are empty, the
     section says in place of the list that the stage decided nothing alone.
   - After a reply with a number of this section, the main session has the
     decision made again before the merge: an implementer changes the branch as
     the owner says, a re-reviewer checks the change, and the pull request
     becomes ready only after that. This holds for a decision of the plan stage
     and of the final review too. For an entry with the line `- Matter: F<n>`,
     first replace the answer of the stage in the entry of the finding:

     ```bash
     python3 ~/.claude/tools/report.py answer --plan <plan> --entry F<n> --option <the new choice> --owner-answer "<the reply, verbatim>"
     ```
   - "Fixed without a question" has one line for each entry with the Status
     `fixed` and neither an `- Owner answer:` line nor a `- Stage answer:` line,
     the largest `- Lines:` first: "<Title>. <Who> could <what they got> by
     <what they did>. Changed: <what>. <n> lines." Entries with the same task in `- Source:` and the same
     `- Fix round:` were fixed together: their lines end with "<n> lines together
     with <titles>." With no such entry, leave the section out.
   - "Decided by you" has one line for each entry with the Status
     `decided by the owner`: "<question in one sentence> Your answer: <label or
     text as you saw it>." It also has one line for each entry with the Status
     `accepted by the owner` whose `- Reason:` starts with "the owner kept ":
     "Not done, because you kept <path> closed: <what is missing>." The section
     ends with: "If one of these answers is not yours, say so before you approve
     the merge." With no such entry, leave the section out.
   - "Recorded, not fixed" has one line for each entry with the Status
     `technical debt` and neither an `- Owner answer:` line nor a
     `- Stage answer:` line: "<n>. <Title>. <Who> can <what they get> by
     <what they do>. Why it does not block: <reason>. Fix: <easy, medium or
     hard>." An entry with a `- Recorded before:` line starts with "You recorded this on <date>, in the cycle <name>." An entry with the
     line `- Refused proposals:` has this sentence in place of "Fix: <easy,
     medium or hard>.": "The agents described a fix three times and the reviewer
     refused each one, the last time because <reason in one sentence>."
     - Use words that need no knowledge of the code. Names of flows, fields and
       functions, and `file:line`, stand only in the local list. The title is
       the same as there.
     - The reason names each input that lowered the level: "the most that can be
       lost is <result>" for a medium or low damage, "it works only when
       <condition>, which the attacker cannot cause" for `rare`, "<control>
       stands in the way" for a control.
     - The fix is easy for the cost `small`, medium for `medium` and hard for
       `large`.
     - The numbers go on from the last number of "Decided without you", or start
       at 1 when that section has no list. The items of the other sections have
       no number, so a number stands for one item of the message.
     - The section ends with: "To have one of them fixed, reply with its number
       before you approve the merge. The fix is then made and reviewed, and the
       merge waits for it. The others are in the local list
       docs/superpowers/tech-debt.md. To have one fixed later, name its title."
     - When `record-debt` failed, this text replaces the last two sentences:
       "The local list could not be written: <cause in words>. These findings
       are now only in <path of the findings log>, which stays in the main
       checkout."
     - When the last line of `threat-model.md` names missing facts, the section
       also has one of these texts:
       - "The project description project-profile.yaml does not say whose
         content <n> components read (<names>), and what a person could do with
         <m> kinds of data (<names>). Until it does, findings there are rated at
         their full damage, so you can get questions about defects with little
         effect. An agent can draft these facts when you ask for it; they count
         after you merge them."
       - "This project has no project-profile.yaml, so each security finding is
         rated at its full damage. An agent can draft it when you ask for it."
       - "project-profile.yaml has a mistake (<the defect in words>), so each
         security finding is rated at its full damage. An agent can correct it
         when you ask for it."
     - With a missing fact and no recorded entry, the section starts with "No
       finding was recorded in this cycle.", then has the text about the missing
       fact, and has no sentence about numbers. With neither an entry nor a
       missing fact, leave the section out.
4. First part, in the final review stage session: for each logged finding that
   is not Minor, write a question into the questions file, with the number `F<n>`
   of its entry as the `id`. `stage.py` decides who answers. An
   entry with the Status "accepted by the owner", "decided by the stage",
   "decided by the owner", "fixed" or "technical debt", with a Status that starts
   with "closed", with a `- Ruling:` line or with the line
   `- Asked by: main session` gets no question. An entry that has an
   `- Owner answer:` line or a `- Stage answer:` line already gets no question
   either. After the answers arrive, write each one into the log with the
   `report.py answer` command below, then dispatch the approved fixes with their
   re-review.
   An entry with the Status "question for the owner" is a question of a
   reviewer. Ask it with the options of its `- Options:` line, the first one
   recommended, and end the question with "The branch now does this: <current
   behaviour>." The option that matches the code has the description "Nothing
   changes." Each other option has the description "One more fix and a review
   before the merge. <What the user of the product then sees>." Write the answer
   into the log with `--option leave` for the option that matches the code, else
   with `--option fix`. The command sets the Status `decided by the owner` or
   `decided by the stage`. An entry that another entry
   `decided by the owner` already answers gets no question.
   A class that came back: an entry with the Status "open after cap" has no "Fix
   it now" in its `- Options:` line in two cases. With the line
   `- Earlier ids:` its class is one that the previous fix round already had.
   With the line `- Refused proposals:` the reviewer refused three descriptions
   of its fix. An entry with both lines is the second case.

   In the first case, ask it with these labels, the first one recommended:
   - "Close the class": "The fix closes the class at <point of control>. Cost:
     <none, one extra owner prompt, a narrower feature or a revert>. What works
     today and changes: <behaviour, or nothing>. What still gets through:
     <residual>. It is reviewed, and the merge waits for it."
     Before you ask, find the smallest point that every case of the class
     goes through; it can be the point of the earlier fixes. When no point holds every
     case, or the fix changes behaviour that works today outside the finding,
     recommend "Accept the gap" and put it first; for a security finding, name a narrower feature
     or a revert as the point.
   - "Accept the gap": "Nothing changes. What still gets through: <residual>, and
     its cost." Its result in the message is "the gap is accepted. What still
     gets through: <residual>".

   In the second case, the question is: "<What the defect does today, in one
   sentence.> The agents described a fix for it three times, and the reviewer
   refused each one, the last time because <reason in one sentence, in words that
   need no knowledge of the code>. <No code was written for it. | An earlier fix
   is in the branch and does not close the defect: <what it does>.> What should
   happen with the defect?" The line `- Refused because:` has the reason. Special
   cases add a sentence:
   - The entry has the line `- Counts for:`, before the last sentence: "Your
     answer also counts for <n> more defects with the same cause: <what each one
     does, a few words each>."
   - The owner chose the ruling of the class, at the start: "You chose "<option
     label>" for this defect. It was not carried out."
   - The owner already ordered a fix for this defect, at the start: "You ordered a
     fix for this defect. It was made and did not close the defect."
   - A later task needs the finding, so the question comes during the execution,
     at the start: "The next work builds on this defect, so the stage waits for
     your answer."

   Its options, in this order, the first one recommended:
   - "Close the class": "One more fix, for this defect and every defect with the
     same cause, at <place in plain words>. It differs from the refused ones:
     <how>. Cost: <cost>. What works today and changes: <behaviour, or nothing>.
     What still gets through: <residual>. It is reviewed, and the merge waits for
     it."
   - "Defer to TODO.md": "The branch can merge with the defect. It is written into
     TODO.md with the reason of the last refusal, so that a later fix can start
     from there." After this answer, write the defect into `TODO.md` like each
     other deferred finding, with the line `- Refused because:`.
   - "Accept the gap": "No more fixes: the defect stays in the product<, and so
     does the earlier fix>. What can happen: <harm in one sentence>."

   "Close the class" is not the recommended option when the stage finds no fix
   that differs from the refused ones, or when a fix that the owner ordered has
   already failed. Then recommend one of the other two and put it first.
   A typed answer that names a fix counts as "Close the class", and the prompt of
   the fix holds the text verbatim. For a typed answer that picks no option, ask
   again and start with: "Your answer "<owner text>" does not say what should
   happen with the defect, so nothing changed yet. Pick one option."
   Write each answer of the second case into the log with the `report.py answer`
   command below: `--option fix` for "Close the class", `--option leave` for the
   other two.

   In both cases the prompt of the fix names the point of control and each
   earlier id. A security finding keeps its other options and stays in the batch
   below. With the line `- Refused proposals:` its option "Close the class" has
   the description of the second case, and when an earlier fix is in the branch,
   its question says what this fix does.
   Ask the security findings of the task in one batch, after all tasks: each
   entry with the Status `security question` and the line
   `- Asked by: final review`, and each entry with the Status `open after cap`
   and an `- Assessment:` line. Use this form, in words that need no knowledge of
   the code: "<Who> can <what they get> by <what they do>. What already limits
   it: <controls, or "nothing was found">. You are asked because <reason>." The
   line `- Reason:` of the entry has the reason:
   - the fix contradicts this text that you approved: "<the quoted sentence>"
   - the defect is older than this work and outside its task
   - two fix rounds did not close it
   - the agents described a fix three times and the reviewer refused each one, the
     last time because <reason in one sentence>

   With a line `- Missing facts:` the question goes on: "The project description
   does not say <missing fact>, so this is rated at its full damage." With a line
   `- Recorded before:` the question starts with "You recorded this on <date>, in
   the cycle <name>." The options are the labels of the line `- Options:`, the
   first one recommended, with these descriptions:
   - "Fix it now" (recommended): "The fix changes <what>. It is reviewed, and the
     merge waits for it." For a defect outside the task the second sentence is:
     "It is made as a change of its own, and this merge does not wait."
   - "Record it in the local list": "It goes into docs/superpowers/tech-debt.md
     on this machine. Nothing about it is published. The branch can merge with
     the defect. Until a fix, <what can happen>."
   - "Leave it recorded" replaces "Record it in the local list" for a finding
     that the local list already holds. It is the recommended option for a
     defect outside the task; for a defect of the task it stands second, after
     "Fix it now".
   - "It is meant to be so": "The branch gets an accepted limit with this text:
     "<text>". You see it in the merge plan, and after the merge it is not asked
     again."
   - "Reject it": "Nothing changes and nothing is recorded. A later review can
     ask about it again."

   Write each answer into the log:

   ```bash
   python3 ~/.claude/tools/report.py answer --plan <plan> --entry F<n> --option fix|record|accept|reject|leave (--owner-answer "<the answer, verbatim>" | --stage-answer "<the option label>") [--name <name of the limit> --text "<text of the limit>"]
   ```

   Give `--owner-answer` for an answer that the message marks with `owner` and
   `--stage-answer` for an answer that it marks with `stage`. For a path of the
   level critical or high the stage can only choose `fix`, and only the owner can
   choose `accept`. An answer of the owner replaces an answer of the stage.

   - `fix`: "Fix it now", "Close the class" and "fix now". After the re-review of
     the fix approves, run
     `python3 ~/.claude/tools/report.py fixed --plan <plan> --entry F<n> --base <the HEAD before the fix> --changed "<what the fix changed, in words that need no knowledge of the code>"`.
   - `record`: "Record it in the local list" and "Leave it recorded".
   - `accept`: "It is meant to be so". It needs `--name` and `--text`, and adds
     the limit to `project-profile.yaml`. After the last such answer, commit
     `project-profile.yaml` by name with the subject
     `chore(profile): add an accepted limit`.
   - `reject`: "Reject it" and "reject".
   - `leave`: "Defer to TODO.md" for each entry, and "Accept the gap" for an entry
     with the line `- Refused proposals:`.

   Second part: The main session runs the deferred operations, the pull
   request state and the merge. In the same turn as the message, and before the
   merge command, it asks each question with the line `- Asked by: main session`
   in the same form, as `stages.md` says; the merge does not wait for the fix.
   For each deferred operation in `python3 ~/.claude/tools/deferred.py list`, run its replay
   line exactly as `list` printed it. The native prompt at the replay is the
   owner's approval: do not ask about a deferred operation in chat or in a
   choice form first. When the owner declines the prompt, run
   `deferred.py drop <id>`. Then mark the pull request ready, and follow the
   repo's merge path. The merge gets the same native prompt. Before it removes the
   worktree, the main session runs
   `python3 ~/.claude/tools/report.py record-debt --unanswered --plan <plan>`,
   also when an earlier run failed.
