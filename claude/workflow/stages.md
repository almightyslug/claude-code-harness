# Development workflow: the stages in stage sessions

A repo's own CLAUDE.md wins on conflict.

This file is for the main session. After the spec checks, the plan stage, the execution stage and the final review stage each run in their own headless session. The runner is `~/.claude/tools/stage.py`. The main session holds the spec discussion and one short summary per stage.

After the approval of the spec, the plan stage, the execution stage and the final review stage follow each other. At `done`, the main session gives the owner the summary and starts the next stage in the same turn. Only the merge and the grant for `~/.claude` stay with the owner, each through its native prompt. When a plan task edits a file under `~/.claude`, the grant is asked at the start of the execution stage and of the final review stage.

The plan needs no approval of the owner: the plan check and the plan reviewer check it.

## Names

Use the stage names "plan", "execution" and "final review", translated into the owner's language, in every message and every form. The command names are `plan`, `execution` and `final-review`.

## Next step

Run `python3 ~/.claude/tools/stage.py cycle next --spec <spec>` and do what it prints.

## Run a stage

- Run every `start` and `resume` with Bash `run_in_background` and `timeout: 7200000`, as its own Bash call, with nothing before or after it; write an answers file with a separate call. The exit notice of the command wakes the main session. Do not poll.
- A stage can run longer than 2 hours. When the command ends by its timeout, run `stage.py show`. If it prints `state: running`, start a background wait with `run_in_background` and `timeout: 7200000`:
  `until ! python3 ~/.claude/tools/stage.py show <stage> --plan <plan> | grep -qx 'state: running'; do sleep 60; done`
  For the plan stage, use `--spec <spec>` in place of `--plan <plan>`. Start the wait again when it ends by its timeout and the state is still `running`.
- If `show` prints `state: running (interrupted)`, the stage process is gone. Run `start` again with the same arguments. It continues the same session.
- A continuation `start` never carries --grant-config, with one exception: the start that `cycle next` prints with --grant-config after an update of the plan. A `resume` carries it only when the stage started without the grant and its answers need an edit of agent configuration; the native prompt is the owner's approval.

## Exit codes of `start` and `resume`

After each exit, run `stage.py show <stage> (--spec <spec> | --plan <plan>)`. `show` prints at most 40 lines: the stage, the state, the summary and the path of a file to read.

- `0` with `state: done`: give the owner the summary in the owner's language, at most 5 lines, and start the next stage in the same turn. When `show` prints a line that starts with "The stage decided", the summary holds this line. Example: "The plan stage is done: a plan of 7 tasks, the plan check passed. I start the execution stage." After the final review stage, do what "End of cycle" says.
- `0` with `state: questions`: relay the questions (see "Questions").
- `3` (blocked) and `1` (failed): `show` prints a `stopped:` line with the stage, the task, the cause, the finished tasks and the full command. Give it to the owner in the language of the owner. When a document changed during the stage, name the changed file and say that the stage output was not accepted. Show log lines only when the owner asks. When the disk is full, the `stopped:` line has only the first sentence: give the owner the whole text of the `reason:` line, as "The disk is full" says. Then ask one choice form with these options:
  - "Fix the cause together, then run the stage again" (recommended for `blocked`)
  - "Run the stage again" (recommended for `failed`)
  - "Stop the cycle: the branch and the draft pull request stay as they are"

  For the first two options, run `start` again. In state `blocked` or `failed`, `start` begins a new session.
- `4` (refusal): the state is unchanged. Read the message. Common causes: the stage already runs, the previous stage is not `done`, the answers file is missing, the present spec has no approval (see "Approvals"), or the disk is full (see "The disk is full"). Tell the owner the cause in the owner's language.
- `64` (usage error): fix the arguments. No session started.

## The disk is full

Each stage has its own folder for temporary files below `/tmp/claude`, in `$TMPDIR` of its session. `stage.py` removes this folder after each plan task and at the end of the stage; it stays while the stage waits for an answer of the owner. Before each session and at the end of a stage, `stage.py` also removes the old folders, images and build cache that the owner lists in `~/.claude/disk-space.json`. When the disk is still too full before a session, `start` and `resume` exit with `4`, and an execution stage ends `blocked` after a plan task. The text starts with "Only <n> percent of the disk is free" and names what takes the space.

1. Give the owner the whole text, in the language of the owner.
2. Ask the owner before you delete anything: `stage.py` already removed what the list permits.
3. When space is free, run the same command again. After the state `blocked`, run the command of the `stopped:` line; the stage goes on with the next task.

A text that names `disk-space.json` and a field reports a defect of this file. Only the owner corrects it, in `personal/claude/disk-space.json` of the harness, and then runs `./install.sh`.

## Approvals

- The owner approves the design at the start of the spec stage, and at its end the decision page with the finished spec and the contract, in one native prompt. Between them the stage takes the fixes of the logic review and of the UX review without a question. `stage.py spec next` prints the command of the approval. Run it as its own Bash call, exactly as printed: `bash_guard.py` denies each other form. Open the prompt of the finished spec only after the reply of the owner to your message about the spec.
- A changed spec needs a new approval. When `start` or `resume` exits with `4` and says "the owner has not approved the present version of", run the `spec next` command that the text names and do what it prints.
- Before a stage starts, ask the owner in one batch for every approval the stage needs. The batch holds one item: the config gate.
- `bash_guard.py` always asks for a command that runs `stage.py` with `--grant-config`. That native prompt is the owner's approval. No choice form asks about it a second time.
- When the owner declines the prompt, ask one choice form with these options:
  - "Run the stage without the right to edit ~/.claude: tasks with such edits end blocked"
  - "Stop the cycle"

  Start the stage without `--grant-config` for the first option.
- Deferred operations are not in the batch. A stage session records them through the guard. The main session runs them at the end of the cycle.

## After a changed spec

A spec can change while a plan for its earlier version exists. A stage that runs goes on until it ends or until the owner stops it. Then:

1. Get the new approval, as "Approvals" says.
2. Run `cycle next`. It prints `stage.py start plan --update --spec <spec>`. This update writes again only the tasks that the change affects; the finished tasks and the task in work stay as they are.
3. Run `cycle next` again after the update. The execution stage goes on from its place, also when it was done and the plan has a new task. When no task is open, the final review follows.

A `run:` line below a `relay:` line is the command that sends the answers: relay the questions first, write the answers file, then run this command. It carries --grant-config, because the updated plan edits `~/.claude`.

A final review from before the change starts again with a new session, because it judged the branch by the earlier spec. `cycle next` prints its `start`.

## Questions

`stage.py` answers the questions of a stage with the recommended option and goes on. Only the questions for the owner arrive here: a question that came up before, a protected file, or a dangerous security finding. When `show` prints `state: questions`, read the questions file that it names. It holds 1 to 4 questions. Each question has 2 to 4 options and a `recommended` index. For each question `show` prints a line `<id>: <reason>`, which says why the owner is asked.

1. Translate the questions into the owner's language. Start each question with the stage name and the reason that `show` prints, without the id. Example: "The plan stage asks. This question came up before. The stage chose "ISO dates" without you, and that did not settle it. ..."
2. Put the recommended option first and end its label with "(recommended)", translated. When the reason names an earlier answer, mark the option of this answer with "already tried", translated.
3. Show all questions in one choice form.
4. Write the answers to `<stage>-answers.json` in the cycle folder, as `{"answers": {"date-format": {"option": <index>}}}`, with the `id` of each question as the key. The index is the position of the option in the questions file. Reordering the translated form does not change it. For a text typed in "Other", write `{"date-format": {"text": "<owner text>"}}`.
   For a question about a protected file, a typed text that clearly permits the file is `{"option": 0, "text": "<the words of the owner>"}`. When the text does not clearly permit it, ask the owner again: a text alone opens nothing.
5. Run `stage.py resume <stage> (--spec <spec> | --plan <plan>)` with Bash `run_in_background` and `timeout: 7200000`.

## While a stage runs

- Read in the repository only. Do not switch the branch.
- A change the owner asks for waits until the stage ends. Reply: "The <name> stage still runs. I will do this after it ends." Name the waiting request again in the message at the stage exit.
- When the owner asks about progress, run `stage.py show <stage> (--spec <spec> | --plan <plan>)` and answer in the owner's language. Example, for the line `step: task 4 of 7`: "The execution stage runs for 2 h 10 min. It is at task 4 of 7. It now waits for the usage limit reset at 14:30."
- When the owner asks to stop a stage, run `stage.py stop <stage> (--spec <spec> | --plan <plan>)`. Then say: "The <name> stage is stopped. Its commits stay on the branch; the start command runs it again."
- In a new main session, when the owner asks about the cycle, run `stage.py show` with no arguments. It lists the state of each stage of each cycle folder. Continue from the listed state.

## End of cycle

The final review stage runs end of cycle steps 1 to 3 and the first part of step 4 of `~/.claude/workflow/end-of-cycle.md`. For a small plan it runs step 3 and the first part of step 4. After it is `done`, the main session does the rest of step 4. The quoted texts for the owner are English source texts: write them in the owner's language. The text for GitHub stays in English.

1. Read the present description with `gh pr view <number> --json body` and compare it with each text that the harness saved before it sent it: the files `task-<n>-body-sent.md` in the workspace of the plan (`.superpowers/sdd/<plan-basename>/` in the checkout of the branch) and the files `pull-request-published-<k>.md` in the cycle folder. A match with any of them is a match. Compare the words only: line ends and empty lines do not count. When the words match no saved text, somebody changed the description, and your message names the difference from the nearest one: "Somebody changed the description on GitHub: <what was added, replaced or removed>". `pull-request.md` in the cycle folder takes its added texts from the present description: each text that another person added stands there once, directly before the attribution line, and a text that its author removed from the description goes out of the file. This includes a text that an earlier publication kept, which is the text in a file `pull-request-published-<k>.md` that step 3 of `end-of-cycle.md` did not write. An added text is the one text in `pull-request.md` that goes beyond the first paragraphs of the final message. An added text that names an open security finding stays out, and the message says so.
2. Show `final-review-message.md` to the owner as written. Then show the whole `pull-request.md` in a fenced block under the line "This English text goes to GitHub:", with the absolute path of the file.
3. In the same turn, and before the merge command, ask one choice form. Its first question is "May the description of the pull request go to GitHub?" with these options:
   - "Publish it (recommended)": "The text replaces the draft text, and the pull request becomes ready. The merge still waits for you."
   - "Change the text first": "Say what to change. You see the new text before anything is published."
   - "Keep it as a draft": "Nothing goes to GitHub, and the pull request stays a draft until you say so."

   After "Change the text first", change both texts, show the new text and ask again. After "Keep it as a draft", publish nothing: the pull request stays a draft until the owner says so.

   The same form holds each `security question` of the findings log that has the line `- Asked by: main session` and no `- Owner answer:` line. Use the form and the options of step 4 of `end-of-cycle.md`, with the sentence for a defect outside the task. Such a defect is older than the branch: it stopped no stage, and the merge does not wait for the fix. Run `report.py answer` for each answer.
   - "Fix it now" is a change of its own. Start it before you remove the worktree.
   - "It is meant to be so" before the merge: commit `project-profile.yaml` to the branch with the subject `chore(profile): add an accepted limit`, and show the label "Your merge also accepts this limit." with its text from `end-of-cycle.md` before the merge. After the merge, the limit goes into a change of its own.
4. After "Publish it", read the description again. When it changed since point 1, start again with point 1. Else copy `pull-request.md` to `pull-request-published-<k>.md` in the cycle folder, with the next free number from 1 as `<k>`. The files of earlier publications stay, because their text is still on GitHub when the session stops before the next command. Then run `gh pr edit <number> --body-file <the absolute path of pull-request.md>`, mark the pull request as ready and go on with the merge path of the repository. The owner decides the merge.
5. The section "Decided without you" tells the owner: "To reverse a decision, reply with its number". After such a reply, an implementer changes the branch as the owner says (its prompt and each message to it name the absolute path of this plan and of no unfinished plan), a re-reviewer checks the change, and the pull request becomes ready only after that and after the answer "Publish it". This holds for a decision of the plan stage and of the final review too. For an entry with the line `- Matter: F<n>`, first run `python3 ~/.claude/tools/report.py answer --plan <plan> --entry F<n> --option <the new choice> --owner-answer "<the reply, verbatim>"`: it replaces the answer of the stage in the entry of the finding. After a new choice `fix`, run the `report.py fixed` command of step 4 when the re-review approves.
6. A reply with the number of a finding of "Recorded, not fixed" is an approved fix, made and reviewed before the merge in the same way. After the re-review approves, run `python3 ~/.claude/tools/report.py fixed --plan <plan> --entry F<n> --base <the HEAD before the fix> --changed "<what the fix changed>"`, then remove its entry from docs/superpowers/tech-debt.md in the main checkout. With the Status `fixed`, a later `record-debt` leaves the entry out of the local list.
7. Run the deferred operations before the merge, as `end-of-cycle.md` says: `deferred.py list`, the replay line, and `deferred.py drop <id>` when the owner declines. The native prompt at the replay is the owner's approval.
8. Run `python3 ~/.claude/tools/report.py record-debt --unanswered --plan <plan>`, also when an earlier run failed. It writes each question with no answer into the local list. Then remove the worktree; the findings log is in the main checkout and stays there.

After an order of the owner that changes the branch: write both texts again from the whole change, as step 3 of `end-of-cycle.md` says, and run point 1 again. The second message starts with "Changed since the last message:" and one line for each order with its result. Then it shows the paragraphs from `**Before:**` to `**Risk:**`, the items that changed, the English text for GitHub and the path of the whole message, and asks the same question.
