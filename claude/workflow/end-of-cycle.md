# Development workflow: the end of the cycle

A repo's own CLAUDE.md wins on conflict.

The execution stage ends before step 1. The final review stage session runs
steps 1 to 3 and the first part of step 4; for a small plan it runs step 3 and
the first part of step 4. The main session runs the rest of step 4. See
`~/.claude/workflow/stages.md`.

A plan is small when it has at most 4 tasks, no task has `Review: risky`, and
the branch changes at least one file and no guard path
(`~/.claude/tools/guard_paths.py`). `stage.py`
decides it when it starts the final review stage. For a small plan, the skip line
stands under the paragraphs of the first part of the message.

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
      task" in `~/.claude/workflow/execution.md`; `stage.py` decides who answers.
      While `open:` is above 0, repeat from step 2: resume the implementer with
      the same prompt and the file that `reasons:` names.
   6. With `accepted: 0` the round has no code and no re-review. Else dispatch
      `subagent_type: implementer` for the code of the accepted fixes, with
      `final-fix-round.md`. Its prompt names the plan and the base: the `HEAD`
      that the final review saw. Run `report.py check` on its report with that `--base`,
      `--fix-round <fix-round file>` (`final-fix-round.md`) and without `--task`.

   A fix that the owner orders at the end of the cycle has no proposal, because
   the owner has judged it: dispatch the implementer for the code, with a
   prompt that names the absolute path of the plan, as each later message to it
   does, and run `check` without `--fix-round`. Its re-review stays. A new fix round that this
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
     again with `--start <ISO time>`. Part 6 of the message then says "The cycle start comes from the session logs: <time>." before the
     summary.
   - When `close` exits 1 for any other reason, part 6 of the message holds its error
     line in place of the summary, followed by "The cycle summary is not recorded.".
     The end-of-cycle step continues.
   The final review stage session writes two files into the cycle folder after
   step 4, first part, and names both in `artifacts` of its result: the message
   in `final-review-message.md`, in the owner's language, with no length limit,
   and the text of the pull request in `pull-request.md`, in English. `stage.py`
   checks the labels of both files and sends a defect back to the session.
   Directly before the message the session runs
   `python3 ~/.claude/tools/report.py record-debt --plan <plan>`, then
   `python3 ~/.claude/tools/threat_model.py --out <workspace>/threat-model.md`,
   so that the threat model holds a limit that an answer added.
   The workspace stays until the main session removes the worktree, because the
   main session compares the description of the pull request with its files
   `task-<n>-body-sent.md`.

   **The message** holds, in this order:

   1. The paragraphs `**Before:**`, `**After:**`, `**Why this way:**` when a
      reader would question the choice, and `**Risk:**`, with the labels in the
      owner's language. The message starts with the first of them. A blank line
      stands only between two of them, so the whole text of a label is one
      paragraph.
      - The risk has the level by "The risk level" of
        `~/.claude/workflow/decision-page.md`, what can break and what no check
        covers. For the level high it also has two or three places as
        `<file>:<line>` with the reason.
      - An open security finding stands below these paragraphs, in the parts 2
        and 4, so that the paragraphs are safe to publish. With at least one open
        security finding, this line without a bold label stands directly under
        the paragraphs: "Not in the text for GitHub: <n> open security findings.
        They are below in this message, under <the headings of their sections>."
        The line stays out of `pull-request.md`.
      - For a small plan, the skip line stands under them.
      - A part that the repository demands in the text of a pull request stands
        below, under its own heading and with no bold label.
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
   6. The output of `close` without its last line. When the workspace has at
      least one file `*-proposal-package-*.md` and each of them holds "The
      comparison was not done:", this line stands below: "Jev gave no hints in
      this cycle: <cause in plain words>. The reviewer checked each described fix
      without them."

   Each entry of the findings log stands in one place of the message, and each
   item explains itself inline. A question of a stage with the line
   `- Matter: F<n>` ends with the result of that finding in place of a final
   state, for example "Result: fixed." or "Result: deferred to TODO.md." The
   finding that it names has no item of its own. An entry whose Status starts
   with `closed` stays in the log only; the merge plan shows a limit that the
   owner accepted.

   **The text of the pull request** holds, in this order:

   1. The issue when there is one, for example `Closes #<number>`.
   2. The paragraphs of part 1 of the message, translated into English. Each one
      starts a line with its label: `**Before:**`, `**After:**`,
      `**Why this way:**` when the message has this paragraph, and `**Risk:**`.
   3. At its end, the attribution line:
      `🤖 Generated with [Claude Code](https://claude.com/claude-code)`

   When the repository has its own rule for the text of a pull request, follow
   that rule, with two exceptions: the labels stay as they are here, and the text
   says only what part 1 of the message says. A part that the repository demands
   stands in both texts: in part 1 of the message below the paragraphs, and in
   `pull-request.md` in the place that the repository names.
   An open security finding stays out of `pull-request.md`, also as a hint: the
   message names it to the owner.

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
     becomes ready only after that and after the answer "Publish it". This holds
     for a decision of the plan stage and of the final review too. For an entry
     with the line `- Matter: F<n>`, first replace the answer of the stage in the
     entry of the finding:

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

   Second part: The main session publishes the description of the pull request,
   as "End of cycle" of `stages.md` says, then runs the deferred operations and
   the merge. The pull request becomes ready only after the answer "Publish it".
   In the same turn as the message, and before the merge command, the main
   session asks each question with the line `- Asked by: main session` in the
   same form, as `stages.md` says; the merge does not wait for the fix.
   For each deferred operation in `python3 ~/.claude/tools/deferred.py list`, run its replay
   line exactly as `list` printed it. The native prompt at the replay is the
   owner's approval: do not ask about a deferred operation in chat or in a
   choice form first. When the owner declines the prompt, run
   `deferred.py drop <id>`. Then follow the repo's merge path. The merge gets
   the same native prompt. Before it removes the
   worktree, the main session runs
   `python3 ~/.claude/tools/report.py record-debt --unanswered --plan <plan>`,
   also when an earlier run failed.
