---
name: contract
description: 'Write the contract for a spec (the user''s requirements and decisions, each with a verbatim source) and check the spec: Jev for coverage, then a logic review. Use in the brainstorming architectural path right after the user approves the design, and again right after the spec is written. Triggers: "contract", "check the spec", "/contract".'
---

# Contract

The contract is the fixed list of questions that every later check asks. Jev
answers each question in under a second, so the spec check takes seconds.

## 1. Write the contract (after the design approval, before the spec)

File: `docs/superpowers/specs/<date>-<topic>-contract.json`, next to the spec.
Never commit it.

```json
{
  "spec": "<date>-<topic>-design.md",
  "request": "<the user's request, verbatim>",
  "items": [
    { "id": "R1", "kind": "requirement", "source": "<verbatim quote from the request>", "check": "The document specifies that ..." },
    { "id": "D1", "kind": "decision", "source": "<verbatim quote of the user's answer>", "check": "The document specifies that ..." },
    { "id": "A1", "kind": "addition", "source": "<verbatim quote of the finding or of the spec>", "check": "The document specifies that ..." }
  ]
}
```

- `requirement` (`R<n>`): a thing the request asks for.
- `decision` (`D<n>`): a choice the user made in the discussion.
- `addition` (`A<n>`): a thing that a review or the writer of the spec added
  after the design approval. It goes onto the decision page or into the list of
  the other decisions, as `~/.claude/workflow/decision-page.md` says.
- `source`: a verbatim quote. A requirement or a decision with no quote is a
  question to the user.
- `check`: one statement that is true of a document that covers the item.

## 2. Write the spec

The user approves the contract together with the spec in step 7, and reads the
decision page in place of the contract. Go on with the spec.

## 3. Check the spec (after the spec is written)

```bash
node ~/.claude/tools/jev-check.mjs spec <spec.md> --contract <contract.json>
```

- Exit 64: read the stderr line, fix what it names, and run again.
- `jev-check skipped: <reason>`: tell the user the reason in one line. Go to
  step 5.

## 4. Act on each flag

- `missing`: add the item to the spec, then run the check again.
- `added`: keep the text only when the approved design or a finding needs it,
  and add an `addition` item for it. Else delete the text from the spec. Run
  the check again.
- `error`: run the check again once. If the error stays, tell the user.

Show the user the final counts line.

## 5. Logic review (every spec, after step 4)

Jev checks coverage only: one question per contract item. It cannot find a
contradiction between two sections, a rule that the defined data cannot
compute, or a place where the plan writer must guess. The logic review finds
those. Both checks are required; neither replaces the other.

1. Dispatch one reviewer: `subagent_type: spec-logic-reviewer`, with the model
   of the role `spec-logic-reviewer` in `~/.claude/workflow/models.json`.
   The agent file `~/.claude/agents/spec-logic-reviewer.md` holds the review text.
   The dispatch prompt gives the spec path and the contract path.
2. Fix every Critical and Important finding in the spec, as step 6 says.
3. Run step 3 again: a fix can drop or add a contract item.
4. If round 1 had Critical or Important findings, run a second round on the
   fixed spec. There is no third round. A Critical or Important finding that is
   open after round 2 goes into part 2 of the decision page.
5. Fix each Minor finding in the spec.

## 6. Take the findings (logic review and UX review)

Ask the user nothing about a finding: the user judges the result on the decision
page. The rules below hold for each finding of round 1 of the logic review, for
each Minor finding of round 2 and for each finding of the UX review. A Critical
or Important finding of round 2 stays out of the spec and goes into part 2 of the
decision page.

- Write the proposed fix into the spec. When the fix changes what a contract
  item says, change its `check` and keep its `source`. When the fix adds a
  behaviour, add an `addition` item with the finding as the source.
- A fix that reverses a decision of the user in `design-approved.md` stays out
  of the spec. Record the finding for part 2 of the decision page, with your
  recommendation. Do the same with a finding that has no fix, such as a
  question about the language of the interface.

## 7. Show the decision page to the user (after the comparison, before the plan)

Write each message of this step in the user's language, also the texts that are
quoted here in English. The files of this step are in the cycle folder.

### The first message

One message holds these parts in this order:

1. `decision-page.md` as written, in full.
2. The open entries of the second agent, when `stage.py spec next` prints a line
   `open: <path>` that names a report `spec-decisions-<key>.md`. They stand
   directly below the unchanged page under the heading "The second agent does
   not agree", and their numbers continue the numbers of the page. Each entry
   gives five facts in plain words: what the second agent says is missing or
   wrong, what happens if it is right, the answer of the author, the recommended
   answer, and its cost. The path of the report stands below the entries, for
   the original words.
3. This text, when part 2 of the page has entries or when open entries of the
   second agent stand below the page:

   ```text
   <n> points need your decision: <numbers>. Reply with the number and your answer, or write 'as recommended' to take every recommended answer. The approval prompt opens after each point has an answer.
   ```

4. The last sentence, which the action of `stage.py spec next` gives.

Each time you show the page or parts of it, save the full text of the page as
`decision-page-shown.md`.

### The answers of the user

Write each answer of the user to a point into the contract, as a `decision` item
with the words of the user as its `source`. When the answer changes the spec or
the page, correct them. Then run `stage.py spec next`.

### After a correction before the approval

Correct the spec, the contract and the page, and run `stage.py spec next` until
the approval is the open step again. The message has one line for each change
since the last message, with what it was and what it is now. Then it shows the
parts of the page that differ from `decision-page-shown.md`, and the parts 2 to
4 of the first message.

### After a change of an approved spec

The message starts with "Changed since your last approval:" and one line for
each difference between the spec and `spec-approved.md`, also a small one: what
it was, what it is now and why. One of these follows:

- The parts of the page that differ from `decision-page-approved.md`, the page
  of the last approval.
- When no part differs, this text: "The decision page is the same. Only these
  details of the spec changed."
- When the folder has no `decision-page-approved.md`, the whole page.

The parts 2 to 4 of the first message stand at the end.

### When only the contract changed

One sentence says what changed in the contract and that the spec is the same.
The last sentence of the first message follows.

The `item:` lines of `stage.py spec next` name the changed items of the
contract. They are help for you, and the message says the change in plain words.

`stage.py spec approve spec` records the approval of the contract and of the
spec, and keeps the page as `decision-page-approved.md`.
