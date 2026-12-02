@RTK.md
@RULES.md
@STYLE.md
@LANGUAGES.md

Main session only: the development cycle rules are in `~/.claude/workflow/`, one file per stage. A hook tells you which file to read when a pipeline skill starts. Sub-agents do not read them; their rules come from their agent file and the sub-agent start hook.

# Short path for a small change

A small change skips the spec, plan and review stages. Write its test first, make the change, run the full local test command of the repo, then run `python3 ~/.claude/tools/short-path.py`. Exit 0: commit once and tell the owner in one line what changed. Exit 1: leave the change uncommitted, tell the owner the printed reasons, and say that the change needs the full cycle. Exit 3: the change has guard files within the limits of the guarded entry. Send the full diff to an independent `task-reviewer` sub-agent on its model from `~/.claude/workflow/models.json`. A verdict with fixes: make the fixes, run `short-path.py` again, then the reviewer again. On approve: write one chat line with the reviewer verdict and the where, was-becomes and why of the guard change, then the diff; then run `python3 ~/.claude/tools/short-path.py approve`, with that where-what-why line as the Bash description. Exit 0: commit. Declined or exit 1: leave the change uncommitted and ask the owner with the question tool: the full cycle, or a change of the diff and a new run. Run `short-path.py` after the last edit and the full test run, directly before the commit. Start with the full cycle when you expect a refusal.

# Writing style — development tasks

For any text written to a file (code comments, technical docs, commit messages, PR descriptions, specs, plans) and for any message to a sub-agent, adhere to ASD-STE100 Simplified Technical English without having to explain that you will adhere to this writing style. Code comments follow "Code comments" in RULES.md. Every text follows "Every text: chat and files" in STYLE.md. Messages to the user follow the "Languages" section of STYLE.md.

The subject line of a commit starts with a Conventional Commits type, an optional scope, a colon and a space: `feat`, `fix`, `docs`, `refactor`, `test`, `perf`, `build`, `ci`, `chore`, `style` or `revert`, for example `fix(plan-check): stop on a self reference`. This applies to the commit commands that a plan gives.
