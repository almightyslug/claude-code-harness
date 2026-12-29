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
  after the design approval. The user sees it for the first time in step 7.
- `source`: a verbatim quote. A requirement or a decision with no quote is a
  question to the user.
- `check`: one statement that is true of a document that covers the item.

## 2. Write the spec

The user approves the contract in step 7, after the reviews. Go on with the
spec.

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
   open after round 2 goes to the user in step 7.
5. Fix each Minor finding in the spec.

## 6. Take the findings (logic review and UX review)

Ask the user nothing about a finding: the user judges the result in step 7.
The rules below hold for each finding of round 1 of the logic review, for each
Minor finding of round 2 and for each finding of the UX review. A Critical or
Important finding of round 2 stays out of the spec and goes into the first group
of step 7.

- Write the proposed fix into the spec. When the fix changes what a contract
  item says, change its `check` and keep its `source`. When the fix adds a
  behaviour, add an `addition` item with the finding as the source.
- A fix that reverses a decision of the user in `design-approved.md` stays out
  of the spec. Record the finding for the first group of step 7, with your
  recommendation. Do the same with a finding that has no fix, such as a
  question about the language of the interface.

## 7. Show the contract to the user (after the UX review, before the plan)

Compare the contract with `design-approved.md` in the cycle folder. Write one
message in the user's language and in plain words, with every item of the
contract. Leave out an empty group:

1. **Needs your decision:** each finding that reverses a decision of the user,
   and each finding that is open after round 2, with what happens today, the
   recommended answer and its cost.
2. **Changed after your design:** what it was, what it is now, and the finding
   that caused it.
3. **Added:** each `addition` item and why it is there.
4. **Dropped:** each point of the approved design that no contract item holds,
   and why.
5. **As you approved it:** every other item.

After a change that the user asks for, correct the spec and the contract, run
`stage.py spec next`, and show only the items that changed since this message.
`stage.py spec approve spec` records the approval of the contract and of the
spec.
