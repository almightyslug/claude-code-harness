---
name: focus
description: 'Write or update the focus contract for the current task: the symptom sentence, the files that may be edited, the tests that may be touched. A hook then blocks edits outside it. Use before any task from a plan, when the user says "focus", "only this", "do not touch the rest", "/focus", or to widen or close a focus ("widen the focus", "close the focus", "/focus off").'
---

Use this skill before the first edit of any planned task, and whenever the user
asks to widen or close the focus.

## Contract file

`<project>/.claude/focus/<session_id>.json`, where `<session_id>` is the value of
`CLAUDE_CODE_SESSION_ID`. Each session has its own contract; sub-agents share the
parent's session id:

```json
{
  "symptom": "Today the user sees X. After the fix the user sees Y.",
  "task": "short task title from the plan",
  "files": ["src/cart/total.py", "tests/cart/test_total.py"],
  "tests": ["tests/cart/test_total.py"],
  "widened": []
}
```

- `files`: glob patterns relative to the project root. `src/cart/*` covers the
  tree under it. Keep the list as short as the task allows.
- `tests`: the tests that define done for this task.
- `widened`: appended when the user widens the focus: `{"path": ..., "reason": ...}`.
  In a stage session `stage.py task settle` also appends each file that it adds to
  the current task. A path in `widened` is one literal file name.

## Procedure

1. Write the symptom sentence. If you cannot, ask the user one question and stop.
2. For a planned task, run
   `node ~/.claude/tools/plan-check.mjs focus <plan> <N> --symptom "<text>"`; it
   writes the contract file from the task's file list. Otherwise list the files
   from the task text. Do not read the whole project.
3. Without a plan, write `.claude/focus/<session_id>.json`. That folder and `PARKED.md` are in the
   global gitignore (`~/.config/git/ignore`), so they never get committed; check with
   `git check-ignore -v .claude/focus/ PARKED.md` and add them there if missing.
4. Tell the user in two sentences: the symptom, and the files you will touch.
   Example: "I change only the cart total calculation and its test. Anything I
   find on the way goes to PARKED.md, and I leave it as it is."
5. Work. When the hook blocks an edit, do not retry with another tool. Either
   park the finding or ask the user to widen.

## Widening

Only after the user says so. Append the path to `files`, record it under
`widened` with the user's reason, say in one sentence what is now in scope.
Never widen because a subagent asked.

## Closing

When the task is done and verified, delete this session's
`.claude/focus/<session_id>.json` (or run `/focus off`, which deletes only this
session's file). Read `PARKED.md` aloud to the user as a list of one-liners and
ask which, if any, becomes the next task. Do not start one on your own.
