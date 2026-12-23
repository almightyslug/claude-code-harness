---
name: project-profile
description: 'Check or write the project profile (project-profile.yaml), the short description of who can reach what in a project. Use right after the owner approves a design in the spec pipeline and before the contract, and when a project has no profile. Triggers: "project profile", "/project-profile".'
---

# Project profile

`project-profile.yaml` at the root of a project describes its zones, people,
data, components and flows. The threat model and the severity of a security
finding come from it. The script is `~/.claude/tools/edge-questions.py`.

Every text in quotes «...» below is fixed. Show it to the owner in the owner's
language, translated as close to the text as the language permits.

## 1. Check or write the profile

1. No profile in the project: draft `project-profile.yaml` from the code or
   from the content of the project, in the format of `profile-format.md`
   (this directory). When the project has no `project-profile.schema.json`, run
   `python3 ~/.claude/tools/edge-questions.py schema <repo>`: it writes the
   harness schema as the first schema of the project. Then run
   `python3 ~/.claude/tools/edge-questions.py validate <repo>/project-profile.yaml`.
   Exit 0 means the draft passes. Exit 1 prints one defect line for each
   defect: fix the draft and run `validate` again until it exits 0. Go to the
   profile confirmation. A new profile and a rewritten profile have the first
   line `# yaml-language-server: $schema=project-profile.schema.json`
   and the project schema next to them.
2. A profile exists: run
   `python3 ~/.claude/tools/edge-questions.py validate <repo>/project-profile.yaml`.
   Exit 0 means the profile passes: go on with the `contract` skill. Exit 1
   prints one defect line for each defect: fix the profile and run `validate`
   again until it exits 0, then do the profile confirmation.
   When the script says that the profile is in format 1, write the profile
   again in format 2 (`profile-format.md`) from the code and from the old
   file, and run `validate` in the same way.
   The confirmation then starts with this fixed text: «The profile of
   this project was in the old format. I wrote it again in the new one. The
   new profile describes: zones (where the code runs and who can reach it: this
   machine, a closed network or the internet), groups of people, data and its
   class, components (programs, datastores and external services) and flows
   (who calls whom and what is written on the way). Below is one line per
   component.»
   When the project schema still describes format 1, tell the owner; the
   owner replaces the schema.
3. The schema belongs to the project: `project-profile.schema.json` next to
   the profile, committed by the owner. It can differ from the harness
   schema. `schema <repo>` never changes an existing file. When a defect line
   needs a change of the schema, show the line to the owner and wait until the
   owner changes and commits the schema. A line that starts with `note:` names a
   field that the threat model needs and the profile does not have; the profile
   is valid. Show each note to the owner in the profile confirmation.

## 2. Profile confirmation

Start with one sentence on what the profile is for: a security finding gets its
severity from it. Then show one line per new or changed component. The line
names, in plain words, where the component runs, who or what starts it,
which datastores it writes, which external services it calls and which data
classes it carries. A flow gets no line of its own. A zone, a group of people
and a data item that no component line names get one line each.

A field name (`writes`, `access`) or an object name (`run-cycle-stats`) stands
next to its real name (file, script, folder) and its meaning. Example: «the
plugin script (a command starts it and it ends): runs on this machine; you start
it in the terminal; it writes the settings files of the work repositories; it
calls no external service».

When the profile is new in the project, add the message «I
will also add a line to CLAUDE.md that says that project-profile.yaml
describes the project.» Then make one question-tool call «Is the project
profile correct?» with the options «Yes, save it» (recommended) and «No, I
will correct it» (description: «Write in the "Other" field what to change»). On a correction, change the profile
and ask the same call again, with only the changed lines.

When the profile is new in the project, add this line to the project's
`CLAUDE.md` (or `AGENTS.md` when that is the project's file):
"`project-profile.yaml` describes this project: its zones, people, data,
components and flows. A change that adds or changes one of them updates it.
Its format is `project-profile.schema.json`."

## 3. The plan

When this skill changed `project-profile.yaml`, the first plan task lists it in
its files and commits the change. When the design adds or changes a zone, a
group of people, a data item, a component or a flow, one plan task updates the
profile.
