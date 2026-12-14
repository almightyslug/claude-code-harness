---
name: edge-cases
description: 'Ask the owner the edge-case questions in one batch, right after the owner approves a design in the spec pipeline and before the contract and the spec. Checks the project profile, writes the design inputs, selects the questions from the catalog. Triggers: "edge cases", "/edge-cases".'
---

# Edge cases

The owner gets the edge-case questions after the design approval and before
the spec. The profile `project-profile.yaml` at the root of the project
describes its zones, people, data, components and flows. The catalog
`catalog.yaml` (this directory) holds the questions and their default answers.
The script is `~/.claude/tools/edge-questions.py`.

Every text in quotes «...» below is fixed. Show it to the owner in the owner's
language, translated as close to the text as the language permits.

## 1. Profile and document freshness

1. No profile in the project: draft `project-profile.yaml` from the code or
   from the content of the project, in the format of `profile-format.md`
   (this directory). The draft has a `verified_at` line with any 7 hexadecimal
   characters, because `stamp` replaces the value of that line and exits 1
   without it. When the project has no `project-profile.schema.json`, run
   `python3 ~/.claude/tools/edge-questions.py schema <repo>`: it writes the
   harness schema as the first schema of the project. Then run
   `python3 ~/.claude/tools/edge-questions.py validate <repo>/project-profile.yaml`.
   Exit 0 means the draft passes. Exit 1 prints one defect line for each
   defect: fix the draft and run `validate` again until it exits 0. Go to the
   profile confirmation, then run `stamp`. A new profile and a rewritten profile have
   the first line `# yaml-language-server: $schema=project-profile.schema.json`
   and the project schema next to them.
2. A profile exists: run `python3 ~/.claude/tools/edge-questions.py stale <repo>`.
   Exit 0 is fresh. Exit 1 is stale and the script prints the changed paths.
   When the script says that the profile is in format 1, write the profile
   again in format 2 (`profile-format.md`) from the code and from the old
   file, then run
   `python3 ~/.claude/tools/edge-questions.py validate <repo>/project-profile.yaml`.
   Exit 0 means the draft passes. Exit 1 prints one defect line for each
   defect: fix the draft and run `validate` again until it exits 0. Do the
   profile confirmation, then run `stamp`.
   The frame of that confirmation starts with this fixed text: «The profile of
   this project was in the old format. I wrote it again in the new one. The
   new profile describes: zones (where the code runs and who can reach it: this
   machine, a closed network or the internet), groups of people, data and its
   class, components (programs, datastores and external services) and flows
   (who calls whom and what is written on the way). Below is one line per
   component.»
   When the project schema still describes format 1, tell the owner; the
   owner replaces the schema.
3. Stale: read the changed files.
   - The profile needs a change: update the profile, do the profile
     confirmation, then run `python3 ~/.claude/tools/edge-questions.py stamp <repo>`.
   - The profile needs no change (docs, tests, a refactor): run `stamp` and ask
     no question. Write the freshness line at the top of the batch, for
     example «The project profile did not change. Since the last check 4 files
     changed: tests/test_report.py, docs/usage.md, claude/tools/report.py,
     README.md. None of them adds or changes a zone, a group of people, data,
     a component or a flow.» The line names up to ten paths, then the rest as a count.
4. The schema belongs to the project: `project-profile.schema.json` next to
   the profile, committed by the owner. It can differ from the harness
   schema. `schema <repo>` never changes an existing file. Never edit the
   project schema to make the profile pass: when a defect line needs a
   schema change, show the line to the owner and wait until the owner
   changes and commits the schema. A line that starts with `note:` names a
   field that the edge-case questions need and the profile does not have,
   and what is not asked because of it; the profile is valid. Show each note
   to the owner in the project check.
5. Living documents: run `python3 ~/.claude/tools/doc-fresh.py stale <repo>`.
   Exit 0 is fresh. Exit 1 prints each stale document with the changed paths
   of its folders, or a defect of its first line. For each stale document,
   read the changed files and the document, update the parts that no longer
   describe the code, then run
   `python3 ~/.claude/tools/doc-fresh.py stamp <repo> <document>`. Write one
   freshness line per document at the top of the batch, for example
   «services/server/ARCHITECTURE.md: since the last check 3 files changed in
   services/server/; I updated the section on the store.»

The frame comes first, before the profile confirmation and in plain words:
what the design builds, one sentence per new or changed input with a plain
name (for example «the script that sums the tokens and hours of a
cycle»); why the questions come now (the implementer does not guess
and the review does not ask later); that nothing is broken and the questions
are about code that is not written yet. After the frame, one sentence on what
the profile is for: it is the short description of the project from which
the questions are chosen. Then the profile confirmation.

Concrete-words rule: a field name (`writes`, `access`) or an object name
(`run-cycle-stats`) never stands alone in any line that the agent composes for
the owner: the profile confirmation lines, the freshness line, the skipped
topic lines, the questions and the default lines. Give the real name (file,
script, folder) and say what the field means. Example of a skipped topic:
«I do not ask about a repeat: no new script or hook stores anything.»

Profile confirmation: show one line per new or changed component. The line
names, in plain words, where the component runs, who or what starts it,
which datastores it writes, which external services it calls and which data
classes it carries. A flow gets no line of its own. A zone, a group of people
and a data item that no component line names get one line each. Each line
follows the concrete-words rule. Example: «the plugin script
(a command starts it and it ends): runs on this machine; you start it in the
terminal; it writes the settings files of the work repositories; it calls no
external service». When the profile is new in the project, add the message «I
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

Plan rules: the first plan task lists `project-profile.yaml` and the stamped
living documents in its files and commits their change. The plan has one task that merges the zones,
people, data, components and flows of the design file into
`project-profile.yaml`, with no `stamp`.

## 2. Design inputs

Write the objects that the design adds or changes to
`docs/superpowers/specs/<date>-<topic>-inputs.yaml`, next to the contract.
The file is the design file: a YAML file in the format of `profile-format.md`
with the blocks `zones`, `people`, `data`, `components` and `flows`, each
optional, and no other key. An object with a name that the profile has
replaces that object as a whole, so it carries every key of it. An object
with a new name adds an object.

Then run:

```bash
python3 ~/.claude/tools/edge-questions.py select <repo> --inputs docs/superpowers/specs/<date>-<topic>-inputs.yaml --out docs/superpowers/specs/<date>-<topic>-questions.json
```

Exit 1 is a defect or a stale profile: fix what the script names and run it
again. Never commit the inputs file or the questions file.

## 3. The batch for the owner

Build the batch from `<date>-<topic>-questions.json`, with its texts
(`question`, `default`, `topic`, `reason`) in the owner's language, in this
order:

1. Project check: the freshness line, when the profile needed no change, the
   skipped topics, one line each with its reason, and each line of `gaps`,
   in plain words.
2. Count: right after `select`, one sentence before the first call: «First I ask
   N important questions in forms with answer options, then I show the list
   of the other cases with default answers; you can accept it as a whole or
   change single lines.» N is the number of critical questions.
3. First call, first question: «Is the project described correctly: the
   profile line and the skipped topics above?» with the options «Correct»
   (recommended) and «The profile needs a fix» (description: «Write what
   changed in the project; I update the profile and ask only the new
   questions»). On the second option:
   update the profile, do the profile confirmation, run `stamp`, copy
   `<date>-<topic>-questions.json` to a second file, run `select` again, and
   compare the new file with the copy. Keep the answers given in the same call
   by question id, and go on with the re-check batch.
4. Critical questions through the question tool. The catalog text gives the
   topic. Show each question as a concrete situation of this design: how it
   happens, in the owner's actions or in system events, with real names
   (file, script, folder), and what happens with the proposed answer. Example:
   «You started cycle-stats.py in two terminals at once. I propose: the second
   run says at once that it already runs, and changes nothing.» Up to three in the first
   call, after the project check, and up to four in each next call. The
   catalog default is the first option, marked as recommended. Add one to
   three alternatives that fit the design. Each option has a description of
   one sentence that says what the project user sees and what the choice
   costs, for example «The second press is refused; the user sees the
   result of the first one. There is no double write.»
5. Default answers: every ordinary question, one numbered line each, grouped
   under the flow of each question, with the plain name of the flow as the
   group header (for example «you run edge-questions.py in the terminal»): the case as a concrete situation of this design
   and the default answer.
6. Last call, right after the list: «Accept the default answers of the list?»
   with the options «Accept» (recommended) and «I will change some lines»
   (description: «Write the line number and the new answer, for example «3:
   a repeat is refused with a message»»). On the second option write «Write
   the line number and the new answer, one line per change.» and wait. Changed
   lines given through "Other" in the same call count as the changes. Then ask
   the same call again with only the changed lines.

Special cases:

- No critical question, and one or more ordinary questions: leave out step 2.
  Show the project check and the default answers list first. Then make one
  call with two questions: the project check question of step 3 and the
  question of step 6.
- No ordinary question: leave out steps 5 and 6.
- No question at all: write «There are no edge-case questions.» after the
  project check. The only call is the project check question. On «Correct» go to
  the contract.
- An owner answer that is a question or shows confusion gets an explanation
  with context, and then the same question again, written in the words of the
  explanation, with the same options and the same question id. The agent never
  skips a question because the owner did not understand it.
- Re-check batch after the profile changed: start with one line per question
  that no longer applies: «The answer is no longer needed, because the profile
  changed: <question>.» Then ask only the questions whose id is new or whose text or
  weight changed, in the same order.

## 4. Answers into the spec and the contract

- Each critical answer becomes a contract `decision` item with the owner's
  chosen option, verbatim, as `source`, and `"question": "<question id>"`.
- The ordinary defaults become one `decision` item each, with the owner's
  answer to the last call, verbatim, as `source` and
  `"question": "<question id>"`. A changed line uses the owner's changed text.
- The `check` of a question item reads: "The document specifies that, for
  <flow or project>, <the answer>."
- The spec gets a section "Edge cases" with every answer, per flow.

Then go on with the `contract` skill. `jev-check.mjs spec` refuses a contract
that has no item with `"question": "<id>"` for a question of the file.
