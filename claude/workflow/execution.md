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
  finding, stop and ask the user.
- A task that is blocked on a deferred operation (the destructive-operation
  guard denied a command and recorded it) takes the same `open after cap` path:
  `python3 ~/.claude/tools/stage.py task answer --plan <plan> --cap <deferred id>`
  logs it with the deferred id and prints the next action.
- When the driver prints
  `python3 ~/.claude/tools/stage.py task answer --plan <plan> --accept <N>`,
  the stage offers this accept option in the questions file, translated into
  the owner's language: "Accept the stop: the task counts as done, its cause
  stays open and is listed in the end-of-cycle message, the stage goes on with
  the next task. No later question asks about it." The command logs the stop
  with the Status "accepted by the owner", completes the task and prints the
  next action. The point of control is `task_driver.py`. The stage session
  runs this command, so an agent can reach it. A stop that the owner did not
  accept can be logged as accepted: the owner loses the end-of-cycle question
  for it and the log names the owner falsely. The end-of-cycle message still
  lists the entry with "check it before the merge", and the owner still
  decides the merge. A second `action: wait` in a row of `task checks` for the same
  task makes the stage ask the owner with three options: "Wait and run the
  checks again" (recommended), the accept option, and "Stop the cycle".
- A task gets one new dispatch on the fallback model of its agent (the role
  `<agent>-fallback` in `models.json`) before it blocks. The driver issues it
  for the second returned report of a phase, for the implementer status
  `blocked` or `needs_context`, and for an empty commit range. A second such
  failure, or a failure of an agent that already ran on its fallback model,
  blocks the task.
- `stage.py task accept` appends one line per report to
  `~/.claude/state/node-outcomes.jsonl`: the agent, its model, the phase and
  the outcome. `cycle-stats.py close` shows the shares per agent and model.

### Decisions the stage settles

An implementer that hands back `needs_decision` asks questions, requests files
that the plan does not list, or both. The driver numbers these items and prints
one of two actions:

- `action: settle`: the stage settles every item itself.
- `action: ask`: the owner answers the items marked `(owner)`, and the stage
  settles the items marked `(stage)`.

An item goes to the owner in two cases:

- The topic of the question is `behaviour`, `access`, `data`, `dependency` or
  `safeguard`. The stage settles a question with the topic `other`.
- The file is a protected file: agent configuration, the hooks, the settings,
  `.git/`, `.githooks/`, `.husky/`, `.github/`, and in the repository of the
  harness each guard path. The stage can add every other file inside the
  repository.

For a protected file the driver prints the question and its two options. Fill
the part in brackets, `<what it protects>`. A questions file holds at most four
questions. When the owner has more, write further files one after the other, and
start the first question of each file with the sentence that the driver prints
for this file.

Then write the outcomes file that the driver names, a JSON list with one object
per item, and run the printed command:

```bash
python3 ~/.claude/tools/stage.py task settle --plan <plan> --outcomes <file>
```

| Field | Meaning |
|---|---|
| `item` | the number that the driver printed |
| `outcome` | `add` or `refuse` for a file, `rule` for a question |
| `text` | for a question the choice and why, in the form `<choice>, because <why>`; for a file why it is added or refused |
| `cost` | what it costs if the outcome is wrong |
| `owner_answer` | the answer of the owner, verbatim; only for an item marked `(owner)` |

How the stage chooses:

- For a question, take the recommended option, which is the first one, or the
  option that agrees best with the spec.
- For a file, choose `add` when the task needs the file to finish the approved
  plan, else `refuse`.
- For a question that the owner answered, the choice is the answer of the owner.
- An owner answer that permits a file with a condition is `add`. An owner answer
  that does not permit the file is `refuse`.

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

When a task blocks after a repeated request for a refused file, the driver also
prints the lines `refused file:` and `option:`. The question to the owner then
names the file and who refused it, the stage or the owner, and has one more
option: "Open <path> and go on with the task". When the owner chooses it, run
the printed command:

```bash
python3 ~/.claude/tools/stage.py task answer --plan <plan> --open <path>
```

The command replaces the refusal in the findings log with the answer of the
owner, adds the file to the focus of the task and resumes the implementer. It
takes only the file that the driver offers.

An implementer whose check fails, while the plan says that this check passes
only after a later task, asks nothing: it writes a note in its report and hands
back `done_with_concerns`.

### Class stop

`report.py route` prints `class-stop: <path>` when a re-review at round 1
reports a blocking finding of a class that the previous fix-round file already
holds. The fix-round file then starts with a `# Class stop` section. The
orchestrator rules `close` or `accept` alone, one option per class. `drop` needs an owner answer:

1. Close the class at the same point or at another point, with a named cost
   (none, one extra owner prompt, a narrower feature, a revert to an earlier
   design).
2. Accept the residual: name what still gets through and its cost.
3. Drop the check: when the orchestrator holds that neither option 1 nor
   option 2 is worth its cost, the stage asks the owner through the questions
   file, one question per class, and the ruling follows the answer.

The question is English source text that the main session translates:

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

A free-text answer does not count as drop. The stage asks the question again
with the three options, and the new question starts with: "Your answer "<owner
text>" does not pick one of the three options, so the check stays unchanged for
now. Pick one option. The stage writes your text into the ruling of the option
you pick."

Record each ruling with:

```bash
python3 ~/.claude/tools/report.py rule <fix-round file> --class <label> --option close|accept|drop --ruling "<what and why>" --cost "<cost if wrong>" --plan <plan> [--task <N>] [--owner-answer "<the chosen option label, verbatim>"]
```

- `rule` adds `- Ruling:` and `- Cost if wrong:` to the class-stop entries of
  the findings log, appends a `# Ruling` section to the fix-round file, and
  prints the ledger line
  `Ruling: <option>: <ruling> - cost if wrong: <cost>`. Write that line to the
  ledger.
- After `resume`, the stage session runs `rule` with `--owner-answer` set to
  the label of the option that the owner chose; `rule` refuses `--option drop`
  without it and writes it as a `- Owner answer:` line next to `- Ruling:`. A
  ruling that follows an owner answer for `close` or `accept` also carries
  `--owner-answer`.
- Options `close` and `drop` add a block `## <label>. Class <label>`. The next
  re-review must hold a finding of that class. The implementer reports one
  `fixes` item with `finding` set to the label; for `drop` it has
  `level: class` and the residual `check removed`.
- Option `accept` adds no block.
- The class block counts toward the fix round it starts, under the cap of two.
- A fix-round file with no `## ` block after the rulings starts no fix round.
  The task completes when nothing else is open.

### 2. Findings log: the user decides

File: `docs/superpowers/findings/<plan-basename>.md`. It is not part of the
skill's workspace, so it survives the workspace deletion.

Fixed in the task: Critical and Important findings that belong to the current
task. Logged only, never fixed without a user decision:

- every Minor finding (it stays in the findings log, is not presented for a
  decision, and is fixed only when the owner asks for it);
- every finding outside the current task, at any severity;
- every Critical or Important finding that is open after the cap.

`report.py route` writes these entries. Each entry is self-contained: what is
wrong, where (`file:line`), what it risks, the estimated cost of the fix, and
its source (task number or final review). Rulings the skill asks the
orchestrator to make are still recorded and reported; a ruling never decides
"fix or do not fix" for a logged finding. An entry with a `- Ruling:` line
records a decision already made at a class stop: by the owner when the entry has an `- Owner answer:` line, else by the orchestrator. It needs no
owner decision before its fix.

### 3. One plan branch, one draft pull request

- One branch per plan. `stage.py task checks` pushes it and opens one draft
  pull request into the target repo's default branch once, at the last plan
  task. At an earlier task it runs the `Checks:` command of the plan head and
  pushes nothing. Do not push the branch between tasks.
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

1. Whole-branch review: dispatch `subagent_type: branch-reviewer` on the
   orchestrator's model with the review package over `merge-base..HEAD`, the
   plan, the spec, the findings log and the ledger. Save its JSON to
   `<workspace>/final-review.json` and run `report.py route` with
   `--agent-type branch-reviewer`, `--round 0` and without `--task`.
2. Fix Critical and Important findings: one fix sub-agent
   (`subagent_type: implementer`) with `final-fix-round.md`. Its dispatch
   prompt names the base: the `HEAD` that the final review saw. Run
   `report.py check` on its report with that `--base`,
   `--fix-round <fix-round file>` (`final-fix-round.md`) and without `--task`.
   Then a scoped re-review: `subagent_type: re-reviewer`, whose dispatch prompt
   says it reviews the final fix wave, and `report.py route` with `--round 1` or
   `--round 2` and without `--task`.
   Maximum two rounds. The rest goes to the findings log.
3. Before the message to the owner, run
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
   4, first part. The message holds, in this order:

   1. The output of `close` without its last line, and for a small plan the
      skip line.
   2. The section "Decided without you", then the section "Decided by you",
      both as "The list for the owner" below says.
   3. The merge plan: what merges where, which checks are green, what the repo
      still requires, for example the external security review.
   4. Every other logged finding that is not Minor, with the owner's decision
      and its result: "fixed", "deferred to TODO.md" or "rejected by the
      owner". An entry with the Status "accepted by the owner" has the result
      "stop accepted by the owner, the cause is still open: check it before the
      merge". List every entry with a `- Ruling:` line and an
      `- Owner answer:` line as an owner decision, with the item "Class
      <label>, task <N>: your choice "<option label>". Result: <the check is
      removed / the class is closed at <point> / the gap is accepted>. What
      still gets through: <residual>."
   5. When the findings log holds at least one entry whose `- Source:` line ends
      with `(minor)` and does not start with `- Source: plan review`, the line
      "Minor findings are recorded in the findings log <path of the log>. They
      need no decision. The log is not committed and is deleted together with
      the worktree of this cycle." `<path of the log>` is
      `docs/superpowers/findings/<plan-basename>.md`. This line is all that the
      message says about the Minor findings.

   Each entry of the findings log stands in one place of the message, and each
   item explains itself inline.

   The list for the owner: the quoted texts are English source texts. Write
   them, with the headings, in the owner's language.

   - "Decided without you" starts with the last line of `close`, moved here:
     "The stage made <N> decisions without you: <F> files and <Q> questions. The
     full record is in <path of the findings log>, until the worktree of this
     cycle is deleted." Then it lists every entry in three groups, with one
     numbering through all groups:
     1. Files, the entries `decided by the stage` with a `- File:` line: "<n>.
        The stage let the agent change <path>, because <reason>. If this is
        wrong: <cost>." A refused file says "did not let the agent change".
     2. Questions, the entries `decided by the stage` with a `- Question:` line:
        "<n>. The agent asked: <question>. The stage chose: <choice>, because
        <why>. If this is wrong: <cost>."
     3. Rulings that the stage made alone after a repeated finding, the entries
        with a `- Ruling:` line and no `- Owner answer:` line, in the form of
        group 2.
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
   - "Decided by you" has one line for each entry with the Status
     `decided by the owner`: "<question in one sentence> Your answer: <label or
     text as you saw it>." It ends with: "If one of these answers is not yours,
     say so before you approve the merge." With no such entry, leave the section
     out.
4. First part, in the final review stage session: for each logged finding that
   is not Minor, ask the owner for a decision through the questions file. An
   entry with the Status "accepted by the owner", "decided by the stage" or
   "decided by the owner", or with a `- Ruling:` line, gets no question. After
   `resume`, dispatch the approved fixes with their re-review.
   An entry with the Status "question for the owner" is a question of a
   reviewer. Ask it with the options of its `- Options:` line, the first one
   recommended, and end the question with "The branch now does this: <current
   behaviour>." The option that matches the code has the description "Nothing
   changes." Each other option has the description "One more fix and a review
   before the merge. <What the user of the product then sees>." After the answer
   set the Status of the entry to `decided by the owner` and add the line
   `- Owner answer: <the answer, verbatim>`. An entry that another entry
   `decided by the owner` already answers gets no question.
   Second part: The main session runs the deferred operations, the pull
   request state and the merge. For each deferred
   operation in `python3 ~/.claude/tools/deferred.py list`, run its replay
   line exactly as `list` printed it. The native prompt at the replay is the
   owner's approval: do not ask about a deferred operation in chat or in a
   choice form first. When the owner declines the prompt, run
   `deferred.py drop <id>`. Then mark the pull request ready, and follow the
   repo's merge path. The merge gets the same native prompt.
