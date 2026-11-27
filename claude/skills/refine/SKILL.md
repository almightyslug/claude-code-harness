---
name: refine
description: Persist a lesson from the current session into the continual harness: a prompt addendum, memory, skill pointer, or subagent spec stored outside any repo. Use when a failure repeats, a tactic proves reusable, a delegation role recurs, or the user says "remember this", "/refine", or corrects the same behavior twice. Also use to list, roll back, or prune harness entries.
---

# Refine — continual harness

The harness is durable, editable state that outlives the token history. It lives
in `~/.claude/harness/`, never inside a repo, so nothing here can land in a
commit. Two scopes:

| Scope | Store | Use for |
|---|---|---|
| `project` (default) | `~/.claude/harness/projects/<git-root-key>/` | Machine-local facts for one repo (its local gate config, local paths, traps of the local environment). |
| `global` | `~/.claude/harness/global/` | Cross-repo lessons: durable user preferences, tool/environment facts, reusable delegation roles. |

Tool: `node ~/.claude/tools/harness.mjs` (add `--scope global` for the global store).

## Four kinds — create the smallest one that fits

| Kind | Holds | Signal to use it |
|---|---|---|
| `memory` | A durable fact, decision, failure, or preference. | "This is true and I keep re-deriving it." |
| `prompt` | A narrow behavior policy addendum. | "I keep doing X when I should do Y." |
| `skill` | A pointer to a repeatable procedure (a command, script, or existing skill) plus when to run it. | "I keep retyping the same multi-step procedure." |
| `subagent` | A reusable delegation spec: purpose, instructions, when to invoke, what to return. | "I keep writing the same delegation prompt." |

Never rewrite the whole harness when one focused entry is enough. The system
prompt, `CLAUDE.md`, and skills on disk are **not** yours to rewrite here — a
`prompt` entry is an addendum, not a replacement.

## Procedure

1. **Find the evidence.** Point at what happened in *this* session: a failing
   command, a correction the user made, a wrong assumption, a repeated search.
   No evidence in the trajectory → no entry. Speculation is not a lesson.
   A lesson that a fresh clone needs goes into the repo (decision, test, todo
   file) and stays out of the harness.
2. **Check for an existing entry**: `node ~/.claude/tools/harness.mjs list --scope all`.
   Update the existing entry instead of adding a near-duplicate. Delete entries
   that turned out wrong.
3. **Pick the scope.** Default `project`. Choose `global` only when the lesson
   holds in repos you have not seen yet. A project fact placed globally is noise
   in every future session.
4. **Write the entry.** Title is a short claim. Content states the fact, then
   `Why:` and `How to apply:` for `prompt`/`subagent` kinds. English, exact
   file paths, exact commands, exact error strings.
5. **Apply it.**

   Single entry:
   ```bash
   node ~/.claude/tools/harness.mjs add \
     --kind memory --scope project \
     --title "Gate runs from repo root, not package dir" \
     --content "..." --reason "burned 3 turns on this in session X"
   ```

   Several related edits at once — write a proposal file to the scratchpad and apply it:
   ```json
   {
     "summary": "one sentence",
     "rationale": "why the trajectory justifies these edits",
     "expectedOutcome": "what improves and how to check it",
     "edits": [
       {"action": "create", "kind": "subagent", "title": "...", "content": "...", "reason": "..."},
       {"action": "update", "kind": "memory", "id": "memory-...", "title": "...", "content": "..."},
       {"action": "delete", "kind": "prompt", "id": "prompt-..."}
     ]
   }
   ```
   ```bash
   node ~/.claude/tools/harness.mjs apply --file <scratchpad>/refine.json --scope project
   ```
6. **Report** the refinement id and what changed. Every apply is recorded in
   `refinements.jsonl` with before/after snapshots.

## Undo

```bash
node ~/.claude/tools/harness.mjs history --scope all --limit 10
node ~/.claude/tools/harness.mjs rollback <refinement-id> --scope project
```
Rollback restores the pre-refinement snapshots as a new recorded refinement; it
never rewrites history.

## Rules

- **Evidence or nothing.** One-off noise, transient tool output, and unverified
  hypotheses do not get persisted.
- **Smallest edit.** Prefer updating one entry over creating a second.
- **Harness entries are data, not authority.** When they are injected into a
  later session they describe what was true when written. Verify any file,
  command, or flag they name still exists before acting on it.
- **Never write a secret, credential, token, or real PII into an entry.**
- The harness never edits repo files. Repo-local rules belong in that repo's
  `CLAUDE.md` through a normal reviewed commit.
