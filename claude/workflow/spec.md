# Development workflow: the spec stage

A repo's own CLAUDE.md wins on conflict.

1. Spec: run `python3 ~/.claude/tools/stage.py spec next --spec docs/superpowers/specs/<date>-<topic>-design.md`
   at the start of the spec stage and after each action, and do what it prints.
   The last step is the approval of the decision page and of the finished spec by the owner.
2. First page: at the end of the brainstorming, before the spec, write the first page as "The first page"
   of `~/.claude/workflow/decision-page.md` says. The owner approves it, and the approved text goes word
   for word into `design-approved.md` of the cycle folder. No second agent reads this first page, because
   the spec does not exist yet.
