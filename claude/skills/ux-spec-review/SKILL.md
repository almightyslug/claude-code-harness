---
name: ux-spec-review
description: 'Use when a written design spec changes what a user sees or does (screens, chat bot messages, buttons, commands, texts) and must be checked for UX problems before the implementation plan. Use after the contract check and the logic review of a spec. Triggers: "UX review", "check the UX", "usability review", "/ux-spec-review".'
---

# UX spec review

Find the UX problems in a text spec before code exists. The writer of the
spec takes your proposed fixes, and the owner judges the result on the decision page. You only propose: never edit the spec, the contract or the repo.

Inputs: the spec path. Optional: the repo path, to read the current screens,
texts, menus and commands.

Rules, rule codes and source quotes: `references/checklists.md`. Read it first.

## Procedure

1. Read the whole spec. If you have the repo, read the current user texts,
   keyboards, menus and command list, and the repo's own UI rules (its
   `CLAUDE.md`, `AGENTS.md`, style or design guide). Write down what exists
   today.
2. Find the platform: Telegram bot, iOS, Android, web, other. If
   `references/checklists.md` has no section for it, open the platform
   vendor's official guideline from the P table there and check the spec
   against the pages that match its screens. Cite the page URL.
3. List the top user tasks that the spec touches, 4 to 8. Start from: first
   use, create an item, correct it, delete it, see a result or report, change a
   setting. Add the tasks of each new feature.
4. Walk each task step by step, as the spec writes the messages and buttons.
   At each step ask W1 to W4. A "no", or a step the spec does not define, is a
   finding.
5. Run the checklists: H always. C for a conversational interface. T for a
   Telegram bot. P for the platform guideline from step 2. E for every error,
   empty list and failure the spec names or implies. M for every user text, in
   the UI language. A for every button, image, chart and status mark. R for
   each rule in the repo's own UI rules.
6. Merge findings that name one problem. Keep all their rule codes.
7. Set the flag "changes existing behaviour" to `yes` when the fix changes a
   screen, text, button, command or flow that exists before this spec (in the
   code, or the spec says it stays). If an additive fix also removes the
   problem, propose that fix and set `no`. Product design of existing behaviour
   belongs to another person; the owner adds and fixes.
8. Drop findings that are not UX: data models, algorithms, accuracy of
   recognition. The logic review owns them.

## Output

Write the report to the file path that the dispatch prompt gives. Run
`node ~/.claude/tools/ux-report-check.mjs <report-path>` and fix the report
until the exit code is 0. Return the path and the report.

Write in English. Quote the spec verbatim in its own language. Write proposed user texts in the interface language that the spec states. When the spec states none, add a finding that asks the owner for the interface language, and write the proposed texts in English.

```markdown
## Tasks walked
1. <task>: <step> -> <step> -> <step>

## Findings
| # | Finding | Spec quote | Rule | Sev | Proposed fix | Changes existing behaviour |
|---|---|---|---|---|---|---|
| 1 | <what the user meets, one sentence> | "<verbatim line>" (<section heading>) | W2, T3 (CW, TGA) | 3 | <one concrete change> | no |

## Checks with no findings
- <code>: <what you checked, one line>
```

- Sort rows by severity, highest first. Severity is 1 to 4 on the SEV scale.
- Spec quote: when the spec is silent, write `silent:` and the heading of the
  section that should define it.
- One fix per row, concrete enough to paste into the spec: a button label, a
  text, a step.
- "Checks with no findings" lists every checklist code that you ran and that
  found nothing. Skip the codes of checklists that do not apply.

## Common mistakes

| Mistake | Correct |
|---|---|
| A finding that cites a section number only | Quote the spec line, or `silent:` plus the heading |
| A fix that rewrites an existing text, with the flag `no` | Flag `yes`, or find an additive fix |
| Severity words (high, medium) | The number 1 to 4 |
| Logic or data findings in the table | Leave them to the logic review |
| Free-form recommendations and questions after the table | Every proposal is a row |
