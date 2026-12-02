# TODO

Only large work items go here: one paragraph for each, with the decision and
the next step.

## A project extends the profile schema with its own fields

Found on 2026-11-28 in the Hamn product; the owner decided the same day that
a project may have its own schema ("let us explain to the harness that a
project can have its own schema"). Slice 1.4 of Hamn added two optional fields of a
component to the product copy of `project-profile.schema.json`: `schedule`
("For a component of the kind job: a cron expression of five fields, in UTC,
at whose minutes the job runs.", string) and `before_start` ("For a
component of the kind job: true when the job runs before the services
start.", boolean). The product code reads its copy as a contract, so 4 Rust
tests of the manifest fail without them. `edge-questions.py` compares the
copy byte by byte with the harness schema (`_copy_defect`), and `schema`
overwrites the copy, so each spec stage removes the two fields again; the
execution stage of Hamn slice 1.5 had to restore them by hand. On
2026-11-28 both fields were added to the harness schema (commit 43a6fe7),
so the Hamn copy is equal again; the next field of a project brings the
problem back. Class: the
harness treats the project copy of the schema as a mirror, while the project
uses it as its own contract. Candidates: (1) the copy may be a superset: the
copy check accepts a copy that keeps every definition of the harness schema
and only adds optional properties; `schema` merges a new harness schema into
the copy and keeps the additions; the profile check of the project uses the
project copy (recommended: the project keeps one schema file, which its code
already reads); (2) a separate extension file of the project that the tools
merge with the harness schema (runner-up: the product code would have to
merge two files too). Next step: a design of candidate 1 in this repository,
with tests for a copy that adds a field, changes a harness field (refused),
removes one (refused), and survives a `schema` run.

## Cycle: gaps that an outside review of the guards found

Found on 2026-11-27; one full cycle, because each change is a guard file.

1. `claude/hooks/bash_guard.py` takes the target of `cp` and `install` as a
   folder also when it is a file: with the focus `src/a.txt`, the command
   `cp other/x.txt src/a.txt` is denied with the wrong path `src/a.txt/x.txt`.
   The deny is false and opens nothing.
2. The focus guard does not see writes through `git mv` and
   `git checkout <ref> -- <path>`; check their target paths like any write.
   `git apply` and `patch` take their paths from the diff file; while a focus
   is active, ask the owner.
3. A deletion that does not look like `rm` passes: `rsync --delete`,
   `git branch -D`, `eval "rm -rf ..."` and a command name from a variable
   (`X=rm; $X -rf`). Treat the explicit commands as dangerous commands, and
   `eval` and a command name from a variable as an unknown command. Code inside
   an interpreter (`shutil.rmtree` in `python3 -c`) stays open; see the sandbox
   item.
4. A guard file can import a file that is not a guard path: `stage.py` imports
   `spec_steps.py`, `task_driver.py` imports `_models.py`, `_reports.py` and
   `_paths.py`. A short-path change of such a module changes the guard without
   the owner prompt. `GUARD_NAMES` in `claude/tools/guard_paths.py` is a
   hand-kept list; derive the guard set from the imports of the guard files.

## Research: the sandbox of Claude Code under the hooks

The built-in Bash sandbox (Seatbelt on macOS) closes writes and deletions
outside the working folder for every child process, which the hooks cannot.
It is a layer under the hooks: the Edit and Write tools run outside it, and it
allows everything inside the working folder. `stage.py`, the task driver and
`claude -p` write to `~/.claude`, which the sandbox always denies. Start with
one trial session with `--settings '{"sandbox":{"enabled":true}}'` and list
what breaks.

## One real product cycle as an example

Publish one complete cycle of a product repository next to the harness: the
spec, the contract with the owner's words, the plan, the review reports and the
cycle statistics. Today `docs/superpowers/` is never committed, so a reader of a
product repository sees no link between the harness and a change.

## Minor findings stay out of this file

At the end of each cycle `report.py todo` copies every Minor finding of the
findings log into `TODO.md` (`claude/workflow/execution.md`, "End of cycle").
This made the file grow to 62 KB of small items. Change the end of the cycle
so that Minor findings stay in the findings log of the cycle.

## A harness cycle starts from data

Decided on 2026-11-27. A cycle that changes the harness starts only when a
number in `~/.claude/state/cycles.jsonl` or a real failure in a product cycle
shows the problem. 14 of the first 22 measured cycles changed the harness. Add
the rule to `claude/RULES.md`.

## The security review starts from the project profile

Decided on 2026-11-24. The reconnaissance and the coverage ledger of the
`security-audit` skill use the flows of `project-profile.yaml` that cross a
zone as their first units; the ledger counts surface, boundary and attack
class. The reconnaissance agents check and extend the profile. The export of
the profile to the Threagile format is part of that cycle.

Decided on 2026-11-28. The full audit runs once per release, because a run on
the whole repository costs too much for each cycle. The first run covers the
whole repository; each next run covers only the changes since the last audited
release. The cycle decides what a release is in a project, where the report
goes and how its findings get to work. It is a separate cycle after the cycle
of the coding practices.

## Parallel execution of independent plan tasks

Decided on 2026-10-18, changed on 2026-11-28. Each plan task has a
`Depends on:` line, and `plan-check.mjs check` adds an edge between two
tasks that share a file. A task starts when all the tasks that it depends
on are done, so independent tasks run at the same time in separate git
worktrees. Each task keeps its own review, and one final review reads the
whole branch. Merges into the plan branch go in task order; a merge
conflict sends the task back to sequential execution. Limit in this
repository: tasks edit the shared live `~/.claude`. A later cycle decides
on the scheduler from the `Graph:` line of the plan check on the plan of
the fourth cycle.

## A queue of cycles for overnight work

The owner approves the designs of several cycles in advance. Each next cycle
builds on the unmerged branch of the previous cycle. The owner approves all
merges and deferred operations at once when the queue is done. Cost: a
rejected lower pull request makes each cycle above it do its work again.

## Integration research agent

Start when the first real integration with an external API appears in a
project. Port the `integration-researcher` agent of a third-party plugin as an
adapted copy in `claude/agents/`: it reads only the vendor documentation, backs
each value with the page URL, and puts each value that it cannot back under
`Unverified`. Add rate limits, pagination, webhooks and their signature check,
error codes, sandbox and SDK version.

## Minor findings

- Statement-position conditional expression hides a loop body (2026-11-28-coding-practices): Line 312 is a conditional expression used as a statement (`selected.update(...) if isinstance(values, list) else None`). Test line 600 uses the same form for os.mkfifo. A normal `if` is clearer. Where: claude/tools/practices-check.py:312; tests/test_practices_check.py:600.
- Tests that restate a constant and a placeholder (2026-11-28-coding-practices): test_languages_order asserts the literal value of LANGUAGES. test_called_texts_returns_the_command pins a stub that Task 2 replaces. Where: tests/test_practices_check.py:614; tests/test_practices_check.py:807.
- Non-list extends value ends in an unexpected-error exit (2026-11-28-coding-practices): `for value in [extends] if isinstance(extends, str) else extends` raises TypeError when `extends` is a number or an object. The exit-2 line then reads 'unexpected error: TypeError'. Where: claude/tools/practices-check.py:250.
- The refusal test repeats the loop body of test_refusals and adds a redundant assertion (2026-11-28-coding-practices): test_no_analyzers_needs_contract repeats the body of the test_refusals table (build_spec_cycle, read the bytes before, approve, assert (4, '', error), assert the bytes are unchanged). A row ('no contract approval', 2, None, 'no-analyzers', 'stage.py: the cycle has no approved contract\n') in test_refusals gives the same coverage. The last assertion, assertNotIn('no-analyzers', ...), cannot fail when the byte comparison above it passes. Plan-mandated: the brief names a separate test with this name. Where: tests/test_spec_approve.py:143.
- Skip line is offered when the exit-1 output holds only unreadable lines (2026-11-28-coding-practices): When the script exits 1, analyzerDefects returns skippable true for every exit-1 output. checkPlan then prints the skip line when `found.defects.length > 0`. Those defects can be only `practices-check: unexpected output: <line>` entries. The brief prints the skip line only when the missing-item rule gives at least one defect. With the current code, an exit 1 that prints only lines in an unknown form still gets the line that invites the owner to decline the check. Where: claude/tools/plan-check.mjs:204; claude/tools/plan-check.mjs:255.
- Exit 0 with stdout lines passes (2026-11-28-coding-practices): `if (done.status === 0) return { defects: [], skippable: false };` ignores stdout. Exit 0 with stdout lines counts as a pass. The brief says: "The check never passes on an output that it cannot read." The real script prints nothing when it exits 0, so only a changed or replaced script reaches this path. Where: claude/tools/plan-check.mjs:202.
- The test for an unknown output line does not assert the exit status (2026-11-28-coding-practices): The test "check fails on a practices-check line that matches no form" checks only the stdout line. It does not assert `res.status === 1`, although its title says that the check fails. Where: tests/plan-check.test.mjs:555.
- git rev-parse runs on every phase_action call (2026-11-28-coding-practices): The git top-level lookup and practices_sentence run for every phase, including decision, ruling, checks and complete, which do not use the sentence. A failure of git in these phases now raises a Refusal. Where: claude/tools/task_driver.py:198.
- Over-long RISKY_NOTE source line (2026-11-28-coding-practices): The line with 'for limits, queues and timeouts; CLIENT-SIDE.md ... ATTACK-CLASSES.md whose title' is much longer than its neighbours. The brief mandates the text, not the line break. Where: claude/tools/task_driver.py:159.
- A tracked binary or large script as the first word of the Checks command stops the plan check with a wrong instruction (2026-11-28-coding-practices): A tracked file that is the first word of a simple command must pass the configuration file rules. A tracked binary gives exit 2 'cannot read: the file is not UTF-8 text; check the file permissions', and a tracked script over 1 MB gives 'the file is larger than 1 MB'. The same wrong permissions advice also applies to a configuration file that is not UTF-8. Part of this is plan-mandated: the plan says that a called file passes the configuration rules. Where: claude/tools/practices-check.py:150-152; claude/tools/practices-check.py:229-236.
- Analyzer ids in backticks are not read (2026-11-28-coding-practices): The values of the Analyzers: line are split at commas and trimmed. Backticks are not removed. A plan writer who writes ids in backticks, as plans write paths in the Modify lines next to it, gets 'does not name the missing item <id>' for every id that the line does name. Where: claude/tools/plan-check.mjs:89-91.
- tsconfig extends a package subpath: resolved more narrowly than tsc does (2026-11-28-coding-practices): For extends values that do not end in .json, the code reads only node_modules/<value>/tsconfig.json. For 'pkg/sub', tsc also tries node_modules/pkg/sub.json, and for a bare package it reads the tsconfig or exports field of package.json. When node_modules exists, these forms give 'extends <value>: the file does not exist' and a missing typescript-tsconfig-strict item. Plan-mandated: the plan gives this rule. Where: claude/tools/practices-check.py:337.
- Subprocess calls without a timeout break the practice rule that the branch adds (2026-11-28-coding-practices): spawnSync of git and of practices-check.py, and subprocess.run of git ls-files, have no timeout. The branch adds the rule 'Every external call has a timeout' (common.md), and python.md shows timeout=30. _paths.main_repo_root already uses timeout=5. Where: claude/tools/plan-check.mjs:335.
- Subprocess calls without a timeout break the practice rule that the branch adds (2026-11-28-coding-practices): spawnSync of git and of practices-check.py, and subprocess.run of git ls-files, have no timeout. The branch adds the rule 'Every external call has a timeout' (common.md), and python.md shows timeout=30. _paths.main_repo_root already uses timeout=5. Where: claude/tools/plan-check.mjs:149; claude/tools/plan-check.mjs:214; claude/tools/practices-check.py:474.
- Analyzer exception without a reason (2026-11-28-coding-practices): '# type: ignore[return-value]' names the code but gives no reason. The ignore exists only because _parsed is typed dict[..., object]. Typing the cache as dict[tuple[str, str], dict | None] removes the need for it. Where: claude/tools/practices-check.py:243.
- Implementer step order puts the practice reading after the code step (2026-11-28-coding-practices): Step 2 says to write the failing test and then the code. Step 3 then says 'Before the first code, read the practice files'. In a numbered sequence, this tells the agent to read the files after it has written the code. Where: claude/agents/implementer.md:18-19.
- Plan Task 2 rule still says empty text when the script is absent (2026-11-28-coding-practices): The fix deviates from the plan sentence 'its text is scripts.<name> (empty when absent)'. No test pins the old reading. With empty text no analyzer is found either way, so the only observable difference is the called-file tail, and the new reading is the correct one for the symptom. The plan file is untracked scratch, so only its wording is stale. Where: docs/superpowers/plans/2026-11-28-coding-practices.md:188.
- A guard line shows only the new path of a move, so a hook moved out of a guard folder reads as a non-guard path (2026-11-29-short-path-scenarios): The exit 3 line is built as `guard {e.path} {e.lines}`. For a move such as claude/hooks/a.py to src/a.py, the entry is kind guard because one of its paths is a guard path (line 211), but the line prints `guard src/a.py 0`. The guard path that was removed does not appear in the output. The Task 1 refusal printed every guard path of `entry.paths`. Where: claude/tools/short-path.py:329.
- No test shows that guard lines stay out of code_lines (2026-11-29-short-path-scenarios): The brief says that guard lines do not count toward `code_lines`. Every guard row has at most 21 guard lines and few other lines, far below the limit of 150. So the exclusion is never tested. The code does exclude them, because `LINE_KINDS` does not contain guard (short-path.py:303), but a test row would pin it, for example 20 guard lines plus 140 code lines that still exit 3. Where: tests/test_short_path.py:206.
- A guard file name with an ASCII space always gives the unreadable prompt (2026-11-29-short-path-scenarios): Each stdout line is split with `line.split(" ")` and must give exactly 3 parts. The line `guard claude/hooks/a b.py 3` gives 4 parts, so the whole result is None and the owner sees the '?' prompt, even though short-path.py exits 3 with correct counts. Where: claude/hooks/bash_guard.py:836.
- The prompt counts come from the hook cwd when the command changes the folder itself (plan-mandated) (2026-11-29-short-path-scenarios): The folder is the --repo value, else the hook cwd. For `cd /other/proj && python3 ~/.claude/tools/short-path.py approve`, the prompt names the cwd repository and shows its counts, but approve runs on /other/proj. The brief names only run-time word construction as a residual. It does not name a `cd` or `git -C` prefix. Where: claude/hooks/bash_guard.py:853.
- Free-text test row repeats the existing field-count check (2026-11-29-short-path-scenarios): The 'a guard path with free text' row, and the ASCII separator row, contain spaces. The existing `len(row) != 3` check after `split(" ")` already rejects them, so they did not fail before the fix. The report's red run lists only the no-break space and fullwidth colon rows, which agrees. Where: tests/test_bash_guard_short_path.py:127.
- The exit 3 line and the owner prompt show only the new path of a move, so a hook moved out of a guard folder shows as a non-guard path (2026-11-29-short-path-scenarios): The line is built as `guard {e.path} {e.lines}`, and e.path is paths[-1]. A move from claude/hooks/a.py to src/a.py shows in the native prompt as `src/a.py: 0 changed lines`. The spec says the prompt names each guard file. Where: claude/tools/short-path.py:392.
- No test row shows that guard lines stay out of the code line limit (2026-11-29-short-path-scenarios): Each guard row has few non-guard lines. No row has, for example, 20 guard lines plus 140 code lines and still expects exit 3. The code excludes guard lines because LINE_KINDS does not hold guard, but no test pins this. Where: tests/test_short_path.py:221.
- A guard file name with a space gives the unreadable prompt (2026-11-29-short-path-scenarios): The owner chose the fix: the prompt shows a guard file name only when it holds ASCII letters, digits, dot, underscore, hyphen and slash. Any other name, a space included, now gives the '?' prompt on purpose. Where: claude/hooks/bash_guard.py:206.
- The prompt counts come from the hook cwd when the command changes the folder itself (2026-11-29-short-path-scenarios): The folder is the --repo value, else the hook cwd. For `cd /other && python3 ~/.claude/tools/short-path.py approve`, the prompt shows the counts of the cwd repository, but the command runs approve in /other. Neither the spec nor the plan names this residual. The plan names only a word that a command builds at run time. Where: claude/hooks/bash_guard.py:216.
- text-lint.mjs check-attr has no HEAD source (2026-11-29-short-path-scenarios): Parked by the implementer. text-lint.mjs runs check-attr without --source=HEAD, so work-tree attributes and info/attributes can mark files as generated or vendored for the lint skip. It is the same class, attribute-source-outside-head, in another tool. Where: claude/tools/text-lint.mjs:126.
- bash_guard.py raises a RuntimeError on a compound command with git commit (2026-11-29-short-path-scenarios): Parked by the implementer of the final fix wave. On a probe command such as `cd /tmp && ... git commit ...`, the hook raised `RuntimeError: git diff ... --cached failed: unknown option cached`. Not investigated. Where: claude/hooks/bash_guard.py.
- Unused import in the test file (2026-12-01-dead-weight): `timedelta` is imported and never used. The `ruff` `F` rules would flag it, but the practice set only enables E, W, B, S and ASYNC. Where: tests/test_dead_weight.py:8.
- The window excludes its end time (2026-12-01-dead-weight): The plan says an event is in the window when `start <= time <= end`. The code uses `start <= t < end`, so an event at exactly `end` (now) is left out. Where: claude/tools/_dead_weight.py:177 and claude/tools/_dead_weight.py:192.
- INTERPRETERS dict order chosen to slip past the test_interpreter regex (2026-12-01-sandbox): The implementer reordered INTERPRETERS to {".mjs": "node", ".sh": "bash", ".py": "python3"} only so that the text '"python3",' does not occur, because tests/test_interpreter.py matches the regex '"python3"\s*(,|if\b)' on every test line. Here "python3" is expected pattern data, not an argv that starts a process, so the check is a false positive that the order hides. Where: tests/test_root_files.py:10.
- sudo ./install-root.sh --check runs git and getconf as root (2026-12-01-sandbox): run_as is set only when mode is install. When the owner types sudo ./install-root.sh --check, every git call (rev-parse, status) runs as root in the owner's repository. Git 2.37 and later accept the repository under sudo because SUDO_UID matches its owner, so git reads the repository config (core.fsmonitor runs during git status). getconf also runs as root, so __USER_TEMP__ renders to the temp folder of root and the managed settings show as differs from the repository. Where: install-root.sh:39.
- New stdin Python program in install.sh imports modules from the caller's working folder (2026-12-01-sandbox): The new settings check runs `python3 - "$SRC/settings.json" <<'PY'`. For a program read from stdin, Python puts '' (the current folder) first on sys.path; I confirmed this with a run in an empty temporary folder, which printed ''. So `import json, sys` loads a `json.py` from whatever folder install.sh is called from. The same mechanism already exists in the older python3 calls of install.sh (listed in outside), so this diff adds one instance and opens no new path. Where: install.sh:83; install.sh:84; install.sh:100; install.sh:127; install.sh:191.
- New stdin Python program in install.sh imports modules from the caller's working folder (2026-12-01-sandbox): The new settings check runs `python3 - "$SRC/settings.json" <<'PY'`. For a program read from stdin, Python puts '' (the current folder) first on sys.path; I confirmed this with a run in an empty temporary folder, which printed ''. So `import json, sys` loads a `json.py` from whatever folder install.sh is called from. The same mechanism already exists in the older python3 calls of install.sh (listed in outside), so this diff adds one instance and opens no new path. Where: install.sh:55.
- Stdin Python program of install.sh imports modules from the caller's working folder, and install.sh runs outside the sandbox (2026-12-01-sandbox): The new settings check runs `python3 - "$SRC/settings.json" <<'PY'` with `import json, sys`. For a program read from stdin (and for `-c`), Python puts the current folder first on sys.path. The branch makes `<harness>/install.sh *` an excluded command, so the script runs outside the sandbox with the working folder of the caller. F10 of the findings log is the same entry, so it is merged here. Where: install.sh:83; install.sh:84; install.sh:100; install.sh:127; install.sh:191.
- Stdin Python program of install.sh imports modules from the caller's working folder, and install.sh runs outside the sandbox (2026-12-01-sandbox): The new settings check runs `python3 - "$SRC/settings.json" <<'PY'` with `import json, sys`. For a program read from stdin (and for `-c`), Python puts the current folder first on sys.path. The branch makes `<harness>/install.sh *` an excluded command, so the script runs outside the sandbox with the working folder of the caller. F10 of the findings log is the same entry, so it is merged here. Where: install.sh:55.
- sudo ./install-root.sh --check runs git and getconf as root (2026-12-01-sandbox): run_as is set only when mode is install. With `sudo ./install-root.sh --check`, git (rev-parse, status) runs as root in the owner's repository. getconf DARWIN_USER_TEMP_DIR also runs as root, so __USER_TEMP__ renders to root's temp folder, and the managed file is reported as 'differs from the repository'. Where: install-root.sh:21.
- INTERPRETERS dict order dodges the test_interpreter regex (2026-12-01-sandbox): INTERPRETERS is ordered {".mjs": "node", ".sh": "bash", ".py": "python3"} only so that the text '"python3",' does not occur. The regex of tests/test_interpreter.py would flag that text, but here "python3" is expected pattern data and starts no process. Where: tests/test_root_files.py:10.
- New analyzer exceptions give no reason (2026-12-01-sandbox): The branch adds `# noqa: E402` lines around the `_sandbox_hint.install(...)` calls. Each one names the code and gives no reason. The practices file says that every analyzer exception names the finding and a reason. Where: claude/tools/cycle-stats.py:22; claude/tools/deferred.py:21; claude/tools/golden.py:29; claude/tools/stage.py:23; claude/tools/stall-watch.py:17.
- Test helpers duplicated between test_install_root.py and helpers.py and test_install.py (2026-12-01-sandbox): test_install_root.py defines its own MANAGED_REL (the same value as tests/helpers.py:15), its own git() (the same body as tests/test_install.py:27), its own make_repo() (close to tests/test_install.py:32), and its own user_temp() (the same logic as matching_root_prefix in helpers.py). Where: tests/test_install_root.py:18; tests/test_install_root.py:37; tests/test_install_root.py:43.
- read_source lets a stat error escape as a raw OSError (2026-12-01-copy-checks): path.stat() and read_bytes() can raise OSError (file deleted between git ls-files and read, permission denied). The error is not turned into a CopyCheckError, so the exit-2 contract (str(err) is the whole line) would not hold for that case. Where: claude/tools/copy_check.py:247.
- .gitignore also gets .venv/ (2026-12-01-copy-checks): The brief asks only for node_modules/. The diff also adds .venv/. Where: .gitignore:4.
- Malformed duplicate entries in a report raise KeyError or TypeError (2026-12-01-copy-checks): parse_report guards against bad JSON and a missing duplicates list. It indexes duplicate['firstFile'], side['name'], side['start'] and side['end'] without a check. A report whose entry lacks one of these keys raises KeyError, not the report CopyCheckError. jscpd_findings also calls report.read_text without handling OSError or UnicodeDecodeError. Where: claude/tools/copy_check.py:147-155.
- A map path with a NUL character ends the check with exit 2 and the unexpected-error line (2026-12-01-copy-checks): _map_finding calls (repo / path).resolve() on text taken from a KNOWLEDGE.md line. A backticked path that holds a NUL byte raises ValueError. main turns it into the generic 'unexpected error' exit 2, so the whole check stops instead of printing one 'map line names a missing file' finding. Where: claude/tools/copy_check.py:346-348.
- Map line numbers can differ from editor line numbers (2026-12-01-copy-checks): text.splitlines() also splits on \x0b, \x0c, \x1c-\x1e, \x85 and \u2028/\u2029. A map that holds one of these characters gets line numbers in findings that differ from the numbers an editor shows. split('\n') would match. Where: claude/tools/copy_check.py:366.
- The help step 2 points at an install command that the help does not print (2026-12-01-copy-checks): SETUP_HELP step 2 says 'Install the Python packages with the command above.' In the spec, 'above' refers to the paragraph that gives `<sys.executable> -m pip install --require-hashes -r requirements-copy-check.txt`. The --help output has usage, the subcommand list and then the epilog, so no install command appears above step 2. Plan-mandated: the brief requires the five spec steps word for word. Where: docs/superpowers/specs/2026-12-01-copy-checks-design.md:119.
- The help step 2 points at an install command that the help does not print (2026-12-01-copy-checks): SETUP_HELP step 2 says 'Install the Python packages with the command above.' In the spec, 'above' refers to the paragraph that gives `<sys.executable> -m pip install --require-hashes -r requirements-copy-check.txt`. The --help output has usage, the subcommand list and then the epilog, so no install command appears above step 2. Plan-mandated: the brief requires the five spec steps word for word. Where: claude/tools/copy_check.py:56.
- write_list gives known-copies.json the mode 0600 of the temporary file (2026-12-01-copy-checks): tempfile.NamedTemporaryFile creates the file with mode 0600, and os.replace keeps that mode. After init, keep, prune or move, known-copies.json is -rw------- in place of the umask mode (usually 0644). Where: claude/tools/copy_check.py:150.
- tests/context-budget.json changed but not in the task file list (2026-12-01-copy-checks): stage_rules rose from 27132 to 27260 because of the new plan.md paragraph. The brief's Files list and its git add line do not name this file. Where: tests/context-budget.json:9.
- Two noqa directives suppress no finding (2026-12-01-copy-checks): hamn ruff with --extend-select RUF100 reports: line 182 'Unused noqa directive (unused: S607)' (the call passes the variable command, so S607 does not fire), and line 1018 'Unused noqa directive (non-enabled: BLE001)' (BLE is not in the E, W, B, S, ASYNC rule set). Where: claude/tools/copy_check.py:182; claude/tools/copy_check.py:1018.
- A file name that starts with '-' is parsed by jscpd as an option (2026-12-01-copy-checks): _run_jscpd appends the code paths to the jscpd argument list with no '--' and no './' prefix. Verified: a repository with a tracked file named '--min-lines=500.py' makes check exit 2 with 'jscpd report is empty or not valid JSON: jscpd exit 2: For more information, try '--help'.; run the check again, and report the error if it repeats'. Where: claude/tools/copy_check.py:403.
- Exit-2 line 'cannot run jscpd: <err>' has no way out (2026-12-01-copy-checks): When Popen raises OSError (for example E2BIG 'Argument list too long' on a large file list, or a jscpd file that is not executable), the line is 'cannot run jscpd: <err>'. The spec says that each exit-2 error text gives a way out, and the spec and plan do not list this text. Where: claude/tools/copy_check.py:414.
- test_repo_before_the_subcommand does not assert the expected result (2026-12-01-copy-checks): The test compares the exit code and stdout of the '--repo X check' form with the 'check --repo X' form. It does not assert that the status is 1 and that the stdout holds the new copy. When both forms fail in the same way (both exit 2 with the same line), the test passes. Where: tests/test_copy_check.py:647-661.
- read_source lets a stat or read OSError escape (2026-12-01-copy-checks): path.stat() and read_bytes() can raise OSError. In the final code main() turns this into the generic 'copy check: unexpected error: ...' exit-2 line, so the one-line exit-2 contract holds, but the line names no file and no way out. Where: claude/tools/copy_check.py:203.
- A malformed duplicate entry in the jscpd report ends in the unexpected-error line (2026-12-01-copy-checks): parse_report indexes duplicate['firstFile'], side['name'], side['start'] and side['end'] with no check, and report.read_text has no handling for OSError or UnicodeDecodeError. In the final code these errors give the generic unexpected-error exit 2, not the report error of the spec. Where: claude/tools/copy_check.py:370-377; claude/tools/copy_check.py:440.
- A map path with a NUL character stops the whole check (2026-12-01-copy-checks): (repo / path).resolve() raises ValueError on an embedded NUL. main() turns it into the unexpected-error exit 2, so one bad map line hides all other findings. Where: claude/tools/copy_check.py:698.
- Map line numbers use splitlines (2026-12-01-copy-checks): text.splitlines() also splits on \x0b, \x0c, \x1c-\x1e, \x85, \u2028 and \u2029. For such a map, the line numbers differ from the numbers that an editor shows. Where: claude/tools/copy_check.py:717.
- Help step 2 points at an install command that --help does not print (plan-mandated) (2026-12-01-copy-checks): SETUP_HELP step 2 reads 'Install the Python packages with the command above.' --help prints only the usage, the subcommands and the epilog, so no pip command appears above step 2. The text is the spec text word for word. F19 in the findings log is the same finding and is merged here. Where: docs/superpowers/specs/2026-12-01-copy-checks-design.md:119.
- Help step 2 points at an install command that --help does not print (plan-mandated) (2026-12-01-copy-checks): SETUP_HELP step 2 reads 'Install the Python packages with the command above.' --help prints only the usage, the subcommands and the epilog, so no pip command appears above step 2. The text is the spec text word for word. F19 in the findings log is the same finding and is merged here. Where: claude/tools/copy_check.py:61.
- write_list leaves known-copies.json with mode 0600 (2026-12-01-copy-checks): NamedTemporaryFile creates the file with mode 0600, and os.replace keeps that mode. After init, keep, prune or move, the list is -rw-------. Where: claude/tools/copy_check.py:861-868.
