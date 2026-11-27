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
    { "id": "D1", "kind": "decision", "source": "<verbatim quote of the user's answer>", "check": "The document specifies that ..." }
  ]
}
```

- `requirement` (`R<n>`): a thing the request asks for.
- `decision` (`D<n>`): a choice the user made in the discussion.
- `source`: a verbatim quote. An item with no quote is a question to the user.
- `check`: one statement that is true of a document that covers the item.
- `question` (optional): `"question": "<question id>"`. An item that answers an
  edge-case question carries the id from `<date>-<topic>-questions.json`. Its
  `check` reads: "The document specifies that, for <input or project>, <the
  answer>."
- Question items come from the `edge-cases` batch, where the owner gave the
  answer. They skip the approval step and step 2 does not show them.

## 2. Get the user's approval

Show the items that have no `question` field in chat as a numbered list in the
user's language: the item and its source. Then run
`python3 ~/.claude/tools/stage.py spec approve contract --spec <spec>`. The
native prompt of that command is the owner's approval; ask no choice form
about the contract. When the owner declines the prompt or asks for a change,
change the file and show the changed items again.

## 3. Check the spec (after the spec is written)

```bash
node ~/.claude/tools/jev-check.mjs spec <spec.md> --contract <contract.json>
```

- Exit 64: read the stderr line, fix what it names, and run again.
- `jev-check skipped: <reason>`: tell the user the reason in one line. Go to
  step 5.

## 4. Act on each flag

- `missing`: add the item to the spec, then run the check again.
- `added`: ask the user with the question tool. "Keep" adds a `decision` item
  with the user's answer as the source. "Remove" deletes the text from the spec.
  Run the check again.
- `error`: run the check again once. If the error stays, tell the user.

Show the user the final counts line.

## 5. Logic review (every spec, after step 4)

Jev checks coverage only: one question per contract item. It cannot find a
contradiction between two sections, a rule that the defined data cannot
compute, or a place where the plan writer must guess. The logic review finds
those. Both checks are required; neither replaces the other.

1. Dispatch one reviewer: `subagent_type: spec-logic-reviewer`, with the model
   of the role `spec-logic-reviewer` in `~/.claude/workflow/models.json`.
   The agent carries the review text of `logic-review.md` (this directory).
   The dispatch prompt gives the spec path and the contract path.
2. Fix every Critical and Important finding in the spec.
3. Run step 3 again: a fix can drop or add a contract item.
4. If round 1 had Critical or Important findings, run a second round on the
   fixed spec. There is no third round. A Critical or Important finding that is
   open after round 2 goes to the user with the question tool.
5. Tell the user, in plain words, each finding and its fix. Fix each Minor
   finding in the spec without a question and list these fixes in one line
   each.
