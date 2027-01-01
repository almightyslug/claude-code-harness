# Development workflow: spec-driven, test-driven, executed by sub-agents

Applies to every development cycle: one spec, one plan, its execution.
A repo's own `CLAUDE.md` wins on conflict.

- `~/.claude/workflow/spec.md`: read when `brainstorming`, `project-profile`, `contract` or `ux-spec-review` starts.
- `~/.claude/workflow/decision-page.md`: read before you write or compare a decision page.
- `~/.claude/workflow/plan.md`: read with `common.md` when `writing-plans` starts.
- `~/.claude/workflow/common.md`: read with `plan.md` and with `execution.md`.
- `~/.claude/workflow/execution.md`: read with `common.md` when `subagent-driven-development`, `executing-plans` or `finishing-a-development-branch` starts.
- `~/.claude/workflow/end-of-cycle.md`: read with `execution.md` when `finishing-a-development-branch` starts, and in the final review stage.
- `~/.claude/workflow/stages.md`: read after the spec checks, and when a stage session runs.
