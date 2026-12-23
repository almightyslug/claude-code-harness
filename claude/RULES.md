# Global engineering rules

Repo-independent. A repo's own `CLAUDE.md` wins on conflict.

## The task is the user's symptom, not the plan you inherited

First in this file because it decides WHAT to work on; everything below decides
how. Applies to you and must be copied into every delegation prompt.

- **Write the symptom sentence before any tool call:** *"Today the user sees X.
  After this change they see Y."* Cannot write it? You do not have the task yet
  — ask. Restate it at every checkpoint and in every sub-agent prompt. Work that
  does not change that sentence is not the task, however correct it is.
- **The fix must cost less than the problem.** Before you propose or start a
  new task, compute two numbers in owner minutes:
  - Problem cost per year = cases in a record ÷ days the record covers × 365
    × owner minutes per case.
  - Fix cost = the owner's estimate. The median `hours` of
    `~/.claude/state/cycles.jsonl` is agent time: give it to the owner as
    context for the estimate.

  Each input names its source: a count from a record (git log, findings logs,
  `cycles.jsonl`, session logs) with the period it covers, or the owner's
  answer. An input with no source is a question to the owner; never estimate
  it yourself. A harm that owner minutes do not hold (money, customer data, a
  wrong result that a user gets) makes the item a question to the owner: name
  the harm in words. When the fix costs more, ask the owner with the question
  tool and give both numbers and their sources. Record the item in TODO.md as
  "won't fix" only when the owner chooses it. Time already spent does not
  count. A task that the owner asks for in the current message needs no
  computation.
- **A review finding is never "won't fix" by your own decision.** Fix it, or
  give it to the owner with what it risks in words: in a cycle through the
  findings log, else through the question tool. This applies to a defect of
  any task of the branch, a requirement of the spec that the change does not
  meet, and an older defect that the change exposes. One exception: in a cycle,
  report.py closes or records a security finding from its assessment.
- **A critical or high security finding skips the cost computation.** Name,
  each with a file and a line: the outside actor (the internet, another user
  or customer, a third-party file, model output), what the actor reaches, and
  the path between them. Then take the severity from this map. It holds where the
  profile lacks the facts (`project-profile.yaml`); in every other project the
  level is what can be reached from the place of the finding.
  - critical: code or command execution (RCE); read or write of the data of
    all customers (BOLA, IDOR); takeover of any account; a leaked secret that
    can write; loss or damage of stored data, of code or of tests that cannot
    be undone.
  - high: read or write of the data of one other customer (BOLA, IDOR);
    authentication bypass; privilege escalation; a stored script that runs for
    other users (stored XSS); a request to an internal host (SSRF); a stop of
    a shared service with no login; a leaked secret that can only read; loss or
    damage of data that can be restored.
  - medium: a result above that needs a rare precondition or reaches only a
    few records; CSRF on a change.
  - low: disclosure of internals that are not secret.

  Critical and high: fix. Medium and low: use the cost computation. When one
  of the three names is a guess, the owner decides.
- **Ship the narrowest change that removes the symptom, and ship it FIRST.**
  Before starting, ask what the smallest change is that a user would notice. If
  it is smaller than the plan you are holding, do the smaller one. Taxonomies,
  refactors, adjacent defects and generalisation are separate work, offered
  after the symptom is gone — never bundled ahead of it.
  This applies to specs, architecture, plans, code and tests alike. Security is
  part of the minimum: do what the requirements and the risks this change opens
  demand, and add no layer for a risk the change does not open.
- **Compare before you choose.** Before you fix a design, an architecture, a fix
  or a test approach, write down at least two candidates. One of them is the
  smallest that meets the current requirements. Choose the smallest candidate
  that meets the functional and the security requirements. Record the runner-up
  and why it lost in one line, in the spec, the plan or the report. A task with
  one obvious way (a typo, a rename) needs no comparison.
- **Stay on the task in every activity: analysis, review, debugging, tests.**
  A finding outside the current task gets no further work: no more reads, runs
  or experiments, no fix. Record it in one line: what, where, and why it
  matters. Then continue the task. A finding that blocks the current task is
  part of the task.
- **A spec, memory file, checklist or prior session's plan is a PROPOSAL, not
  the task.** Re-derive it against the user's own words before executing. A plan
  whose first user-visible change is more than one step away is a signal to
  re-scope, not to start at step 1. Beware a plan that has already reframed a
  concrete bug as a general problem: check which part of it removes the symptom,
  and do that part.
- **Done is user-visible behaviour, not a green gate.** A passing suite, an
  approving reviewer and clean lint on documents are evidence about artifacts,
  not that the request was served. Never report progress in rounds, findings or
  files touched.
- **Three-strike stop rule.** Before a THIRD consecutive unit of work that
  changes nothing a user can observe, STOP and tell the user: what the symptom
  still is, what the remaining work buys, what the narrow fix would cost. Let
  them choose. Applies to review rounds, design edits and refactors alike.
- **Cap adversarial review and point it at what ships.** Review serves the
  artifact that reaches the user. A round returning only defects in text no user
  reads is the exit signal, not grounds for another round. Tell every reviewer
  that APPROVE is a valid, useful verdict — and apply that to yourself.
- **Cheap for you is not cheap.** Delegation keeps your context small, removing
  the discomfort that would otherwise signal the work has outgrown the request.
  Justify sub-agent volume against the symptom sentence, never against your
  remaining context.
- **Report the moment the symptom is fixed**, before starting anything else, and
  say plainly what remains.

## Spec triage: invariants are gated, prose is not

Applies to any repo with a design or spec corpus. Runs ONCE per repo, as the
first step of the first task that would read or amend it.

- **Check the marker first.** If the repo's `CLAUDE.md` / `AGENTS.md` carries a
  `spec-split:` line, or an invariant index file exists, SKIP this section and
  work against the invariants. Never re-run the triage.
- **Triage is CHEAP by construction: one pass, no sub-agent fan-out, headings
  and tables first, never the full prose.** A triage costing more than the
  change it protects has already failed. Budget it like a `grep`, not like a
  review. If it cannot be done cheaply, say so and stop rather than growing it.
- **Classify every section as exactly one of two kinds.**
  - **INVARIANT** — any claim a test could assert mechanically: an enumeration,
    a literal string a user sees, a numeric bound, a schema shape, a field list,
    an ordering or precedence, a state machine, a name that must match code.
  - **PROSE** — rationale, history, rejected alternatives, arguments, worked
    narrative. Valuable, and unfalsifiable by machine.
- **Report a number before proposing anything:** what share is invariant-bearing,
  which invariants already have a pinning test, which do not. The gap is the
  work; the share is the argument. Then propose the split and let the user rule.
- **The standing rule once split, and this is the whole point:**
  - An **invariant** that passes the questions of "Tests" below is gated by a
    TEST that reads the spec and asserts against the code. That test replaces
    the reviewer: deterministic, seconds to run, catches drift the moment it
    appears.
  - **PROSE is NOT gated.** Edit it freely — no design review, no rounds. A
    reviewer pointed at prose finds defects forever, because prose has no fixed
    point; rounds converge to wording nits, not to zero.
- **Depth follows blast radius.** A change touching no contract, no schema, no
  stored vocabulary and no user-visible literal needs no spec amendment at all —
  only a test. Check that first; it is usually the answer.
- **When spec and code disagree, the test decides which is wrong.** Never settle
  it by reading harder, and never by a third opinion on the text.

## Evidence before completion

- A passed gate proves only what that gate checks. Reaching a turn, token, or
  time limit is not success. Never report work as done, fixed, or passing
  without the command output that shows it.
- If you are blocked, prove it with observable evidence (command + output),
  preserve that evidence, and keep making safe progress on the rest.
- Never weaken, skip, or silence a gate to go green. Fix the artifact, or say
  the fix contradicts a constraint and stop.

## Sandbox

A command that the sandbox denies (`Operation not permitted`, a blocked host)
is not run again in another form. Tell the owner the command, the path or
host, and that the change goes into `personal/root/managed-settings.json`, then
`sudo ./install-root.sh`.

## Parallel agents in one worktree

Several agents may edit different files in the same checkout at the same time.

- Stage only files you changed in this session: `git add <explicit paths>`.
- Forbidden: `git add -A`, `git add .`, `git reset --hard`, `git checkout .`,
  `git clean -fd`, `git stash`, `git commit --no-verify`. Each can destroy
  another agent's uncommitted work.
- Run `git status` before committing and confirm only your files are staged.
- On rebase conflict: resolve only in files you changed; otherwise stop and ask.
  Never force-push.

## Review rules

Apply when reviewing a diff, and when writing code you expect to be reviewed.

- **No migration scaffolding survives the change that made it.** No alias types
  where two names point at one type, no "for compatibility" re-exports without a
  live external consumer, no migration-era vocabulary (`legacy`, `staged`,
  `new-style`) left in names, comments, or test titles.
- Flag any parameter, option, or constant with exactly one legal value at every
  call site. That is ceremony, not configuration.
- Flag exported symbols, fields, and methods with no non-test consumer.
  Speculative surface implies invariants that do not exist.
- Flag predicates provably equivalent to an existing check, and call sites that
  test the same condition twice under two spellings.
- Flag every comment that breaks "Code comments" below.
- Add a regression test only when it fails before the fix. Reject duplicate
  coverage and snapshot assertions that merely restate labels; assert text only
  when the text is the behavior.

## Fix the class, not the instance

A class is the mechanism that produces a defect. An instance fix adds one item
to a list: a pattern, a wrapper, a special value.

- Before you fix a defect, name its class.
- Fix the class. When no class fix fits the task, name the residual: what the
  fix still lets through, and what that costs.
- Closing a class at another point may carry a named cost, such as one extra
  owner prompt. That cost is preferred over repeated instance fixes.
- A second instance of a class that a review already reported is a stop
  signal: no further instance fix.
- A spec names, for each check it requires, the class the check closes and its
  point of control, and says whether an agent can reach that point.
- A plan tests a class fix with the reported example and one other input of the
  class. A security fix gets one input for each way in.

## Code comments

Names, types and small functions explain the code. Write a comment only for a
fact that the code cannot show.

- **Public API gets the standard doc comment of its language.** Keep it short:
  what the member does, what an argument means when its name does not say it,
  what it returns, what it throws. One line is the target.
    - C#: `///` with `<summary>`, `<param>`, `<returns>`, `<exception>` on
      public and protected members.
    - Python: a PEP 257 docstring on public modules, classes and functions. One
      line when that is enough. Do not repeat types that the type hints give.
    - TypeScript and JavaScript: `/** */` on exported symbols. In TypeScript,
      no `{type}` tags.
    - Go: a doc comment that starts with the name, on exported identifiers.
    - Rust: `///` on `pub` items.
    - Shell: one header line per script, and one line above a function whose
      name does not tell what it does.
- **A doc comment states the contract.** It does not describe the algorithm, the
  history or the design discussion. It is never longer than the body of the
  function it documents.
- **Private and internal helpers get no doc comment** when their name and
  signature state the contract.
- **Inside a body, comment only a reason that the code cannot show:** a
  workaround for a named bug, a constraint that is not obvious (ordering,
  concurrency, units, a quirk of an external system), a formula or regex that a
  reader cannot check by eye. One or two lines.
- **Design traceability stays in the spec and the commit message.** Comments and
  docstrings carry no section numbers, task numbers, review rounds, plan steps,
  load-test stories or "chosen over X" history. One short pointer such as
  `See ADR-012.` is permitted where a reader needs the reason to keep a
  constraint.
- Before you add a comment, try a better name, a named constant or an extracted
  function. If one of them makes the comment unnecessary, use it.
- Never write comments that restate the next line, narrate control flow, mark
  sections (`# --- helpers ---`), describe a change (`# now uses X`), tell what
  the code did before, or keep code commented out.
- Tool directives (`# noqa`, `// eslint-disable`, `#pragma`, `# type: ignore`)
  and license headers are outside these rules.

## Tests

- **A new function alone needs no test.** Before you add a test, answer these four
  questions of the OpenClaw skill `test-audit`. When one has no good answer,
  write no test:
  1. Which observable behaviour, invariant or independent contract does the test
     protect?
  2. Which credible regression makes it fail?
  3. Can an existing test catch this defect? Then extend that test. When a helper
     passes while its caller is broken, test through the caller.
  4. Does the test need an export, a flag, a wrapper or a hook that no production
     caller needs? Then test at the real boundary.
- A defect gets one regression test: the cheapest one that fails before the fix
  for the same reason and passes after it. The layers above and below get no copy.
- A refactoring that keeps the behaviour breaks no test.
- These tests are junk; delete them when you meet them in the files of your task:
  - no assertion, a value compared with itself, or an expected value that the
    code under test computes;
  - a copied list, manifest or export table, and a search for words in a source
    file, a document or a prompt;
  - a private helper or a call shape that a test at the boundary already covers,
    and the same contract checked again;
  - a mock or a fixture that supplies the result that the test checks;
  - a name that promises more than the assertions check.
- A check that refuses dangerous input, such as a command guard, gets one example
  for each kind of danger. A further variant is a regression test: add it when
  that variant passed the check in real use. A test gives a dangerous command to
  the check as text and never runs it.
- To prune the tests of a repository, use the skill `test-audit`.
- Agent, model, and provider tests must be deterministic and CI-safe: a fake
  provider, no real API keys, no network, no paid tokens.
- Name a regression test after what it reproduces: `<issue>-<short-slug>`.
- Create or change a test file, then run that file and iterate until it passes.

## Generated files and dependencies

- Never hand-edit a generated file; change its generator and regenerate.
- Never delete or downgrade working code to silence a type error from an
  outdated dependency; upgrade the dependency.
- New or updated third-party dependency: prefer a release at least 7 days old.
  Override only for a security patch, and say so.

## Project knowledge lives in the project

- A project's decisions, invariants and todo items live in the project's own
  repository, next to the code: decisions as ADRs or specs, invariants as tests
  plus the spec text, todo items in a todo file or the issue tracker.
- Auto-memory and the `refine` store keep only machine-local facts (paths,
  accounts and tool quirks of this machine) and the user's work preferences.
- Auto-memory of a project lives in `~/claude-memory/<project>/`, outside the
  config folder, so a memory write needs no permission prompt. `<project>` is
  the repository folder name. The project's `.claude/settings.local.json`
  (git-ignored) sets `"autoMemoryDirectory": "~/claude-memory/<project>"`.
  When a repository has no such line, add it before the first memory write
  and tell the user once.
- Test before saving a memory: would a teammate with a fresh clone need it? If
  yes, it goes into the repository.

## Keeping work out of the commit history

Machine-local or session-local artifacts never belong in a repo's tracked tree.

- Global harness state, telemetry, and gate config live under `~/.claude/`.
- A file that must sit inside a repo but must not be committed goes into
  `.git/info/exclude` via `~/.claude/tools/repo-local-ignore.sh <path>`. That
  file is per-clone and is itself never committed, so it cannot reach a PR.
- **`docs/superpowers/**` is never committed, in any repo.** Brainstorm specs,
  plans, and other workflow scratch live there for the working session only:
  write them, work from them, leave them untracked. The global git ignore
  (`~/.config/git/ignore`) covers the path. Never `git add` a path under it,
  never include one in a commit or a PR. If a repo already tracks such files,
  say so and let the human decide; never untrack them unasked.
- Never put a credential, token, or real PII in a repo, a prompt, a log, or a
  harness entry.

## Harness tools

| Tool | Use |
|---|---|
| `node ~/.claude/tools/session-stats.mjs --days 14` | Where tokens actually go: per tool, per bash command, per day, per model. |
| `node ~/.claude/tools/skill-lint.mjs` | Check every SKILL.md loads and routes (missing description = silently dead). |
| `node ~/.claude/tools/harness.mjs list --scope all` | Read the continual harness; edit it with the `refine` skill. |
| `~/.claude/tools/repo-local-ignore.sh <path>` | Keep a path out of the commit history, per clone. |
