# Claude Code harness

A Claude Code harness: the rules, hooks, tools, skills and settings of one
person's `~/.claude`, published as a reference and as a start for a fork.
Telemetry, machine-local tools and skills, MCP servers, project data and the
machine description of auto mode are not in it.

`install.sh` replaces your `~/.claude/settings.json`, hooks, tools and skills
with the copy in this repository. It saves the files that it
overwrites to `~/.claude/backups/pre-restore-<time>.tar.gz` first, but your own
setup stops working until you restore it. Personal choices (theme, status line,
plugins, model settings) live in `personal/`. Read `claude/` and
`claude/settings.json` before you install, or take only the parts that you need.

## Requirements

- macOS. The scripts use BSD `sed -i ''`, Homebrew and launchd.
- Claude Code. The harness is tested with version 2.1.332. The hooks use
  recent hook events (`SubagentStart`, `UserPromptExpansion`,
  `PostToolUseFailure`); an older version can skip them with no error.
- `python3` 3.11 or later, `perl` and `node`.
- The local checks of this repository need
  `python3 -m venv --system-site-packages .venv && .venv/bin/python -m pip install --require-hashes -r requirements-copy-check.txt && .venv/bin/python -m pip install pytest==9.1.1 pytest-xdist==3.8.0`
  and `npm ci`. The full local check is
  `.venv/bin/python -m pytest tests -q -p no:cacheprovider -n auto && node --test tests/ claude/tools/ && .venv/bin/python claude/tools/copy_check.py check`.
  `-n auto` runs the Python tests on all cores, as CI does.
- The `superpowers` plugin. The spec, plan and execution skills of the cycle
  come from it. `install.sh` installs it with the other enabled plugins.
- Optional: `rtk` (a shorter Bash output; `install.sh` installs it with
  Homebrew), a Jev key for the spec coverage check (the check is skipped
  without it), `gitleaks` (the push scan uses it
  when it is installed).
- `personal/claude/LANGUAGES.md`, a personal file that you write yourself, with
  one line such as `The owner's language: English.` `install.sh` copies it to
  `~/.claude/LANGUAGES.md`. `claude/HARNESS.md` imports it, and the rules in
  `claude/STYLE.md` use it for every message to you.

## License

MIT, see `LICENSE`. The third-party skills keep their own licenses, see
`THIRD-PARTY-LICENSES/`.

## What problem it solves

An AI coding agent writes plausible code fast. When nothing controls it, it
also goes away from the task, skips tests, says "done" with no proof, runs
commands that cannot be undone, and can commit a key or personal text. A
review by a second model finds some of these defects, but its result changes
from run to run.

The harness makes the result of an agent predictable and checkable. Code does
each check that code can do. A model does only the checks that need judgment,
and its report must match a schema. The owner decides at a small number of
known points.

The harness has three layers:

- **Rules.** `claude/RULES.md` and `claude/STYLE.md` go into every session.
  The agent writes the symptom of the user before it starts ("today the user
  sees X, after the change the user sees Y"), makes the smallest change that
  removes the symptom, and shows command output as proof.
- **Guards.** The hooks in `claude/hooks/` run before each tool call and deny
  by code:
  - an edit outside the files of the current task (`focus_guard.py`);
  - a command that cannot be undone, or a commit with a key or personal text
    (`bash_guard.py`);
  - an edit of the agent configuration without an approval of the owner
    (`config_gate.py`);
  - a sub-agent on a model that its role does not allow (`agent_guard.py`);
  - a sub-agent report that does not match its schema (`report_gate.py`).

  The guards catch the mistakes of an agent. They do not stop an agent that
  sets out to get around them: a deletion that does not look like `rm` (for
  example through `eval`, `shutil.rmtree` in `python3 -c` or `rsync --delete`)
  passes, and so does a write through `git apply` or `patch`. Only a sandbox of
  the operating system closes that class.
- **Development cycle.** `claude/workflow/` and `claude/tools/stage.py` run a
  change through four stages:
  1. **Spec.** The owner and the agent agree on the design. The agent asks the
     edge-case questions in one batch, writes a contract (each requirement
     with the exact words of its source), and checks the spec against the
     contract. A logic review and, for a change that a user sees, a UX review
     follow.
  2. **Plan.** Each task starts with a failing test. `plan-check.mjs` checks
     the plan format. A reviewer reads the plan against the spec before
     execution starts.
  3. **Execution.** Each task runs in its own session. The driver runs the
     failing test at the base of the task and makes sure that it fails before
     the code exists. A task reviewer checks risky tasks; the full test
     command runs after each task.
  4. **Final review.** A reviewer reads the whole branch against the plan and
     the spec. The owner decides on each open finding.

  The spec stage runs in the main session with the owner. The other stages
  run in separate background sessions, and each one ends with a short summary
  or with questions to the owner.

A small change takes the short path: a test first, the change, the full test
command, then `python3 claude/tools/short-path.py`. The tool gives each changed
file one kind from `claude/tools/short-path.toml`: guard, test, generated,
instructions, markup, content or code. Code, markup and instruction files
together may change at most 150 lines, and a change of code needs a test file;
tests, generated files and content have no limit. A change of at most 3 guard
files and 20 guard lines needs an approve verdict of a reviewer and the
owner's approval in a prompt. A plain revert of a commit passes at any size.

`claude/tools/cycle-stats.py close` records the tokens, the hours, the peak
context and the owner questions of each cycle in
`~/.claude/state/cycles.jsonl`. Changes to the cycle itself are measured
against these numbers.

`claude/tools/cycle-stats.py dead-weight [--days N]` prints, from the session
logs of all projects in the last N days (default 30), the share of runs of
each reviewer agent that asked for changes, the tokens of its runs, and the
refusal count of each guard hook.

## One cycle, as the owner sees it

The owner asks for a weekly check that shows when a model gets worse at
review.

1. **Spec, in the chat.** The agent tells back the request and what it found
   in the code, and asks why the check is needed. It shows two or three ways
   to build the check with a recommendation, and the owner picks one. Then
   the owner gets the edge-case questions in choice forms, for example "Two
   runs start at the same time. Proposed: the second run says that a run is
   going and stops." The contract follows: a numbered list of the
   requirements and decisions, each with the owner's own words, which the
   owner approves in one prompt. The agent writes the spec, and the logic
   and UX reviews run. The owner reads one summary of their findings and
   fixes.
2. **Plan and execution, in the background.** The agent starts each stage and
   waits. The owner gets a notification only when a stage ends or asks a
   question. Each task runs in its own session with its own failing test.
3. **Final review.** A reviewer reads the whole branch. The owner answers one
   form with a decision for each serious finding, for example "Runs where
   every item ended with an error fill the baseline. Count only runs with a
   graded result?" Then the owner gets the end message: what changed, the
   test counts, the open minor findings and the merge plan.
4. **Merge.** The owner says "merge", and the agent merges and installs the
   changed files into `~/.claude`.

The cycle in this example took 8 tasks and about 9 hours. The owner answered
about 20 questions, all at the spec stage, the plan stage and the final
review.

## Restore on a new machine

```bash
git clone <this repo> ~/repos/claude-harness
cd ~/repos/claude-harness
./install.sh            # add --no-plugins to copy files only
sudo ./install-root.sh
```

Requirements: `python3` and Homebrew or a preinstalled `rtk` (the script installs `rtk` with `brew install rtk` when it is missing); `node` for the tools;
`claude` for the plugin step. Files that the restore overwrites are saved first
to `~/.claude/backups/pre-restore-<time>.tar.gz`.

`install.sh` keeps the live `autoMode.environment` of `settings.json`.

`install.sh` installs the rules as `~/.claude/HARNESS.md` and keeps your
`~/.claude/CLAUDE.md`. It makes sure that `CLAUDE.md` imports the rules with
the line `@HARNESS.md`, and prints one line about it:

- With no `CLAUDE.md`, it creates the file with the single line `@HARNESS.md`.
- A `CLAUDE.md` that has the line `@HARNESS.md` stays as it is.
- A `CLAUDE.md` equal to an earlier version of `claude/CLAUDE.md` of this
  repository (a copy that an earlier `install.sh` wrote) becomes the single
  line `@HARNESS.md`; the backup keeps the old file.
- Any other `CLAUDE.md` gets an empty line and the line `@HARNESS.md` at the
  end.

Your own files go into `personal/` of the main checkout. `install.sh` lays
`personal/claude/` over `claude/` of the repository, merges
`personal/claude/settings.json` into the harness settings, and copies the
launch agents of `personal/launchd/` to `~/Library/LaunchAgents/`. Git of this
repository ignores `personal/`; keep it in a private repository of your own.
`personal/README.md` describes the layout.

`sudo ./install-root.sh` installs the sandbox from
`personal/root/managed-settings.json`. With no such file, no sandbox is
installed. `personal/root/managed-settings.json.example` shows the sandbox of
the harness.

## Sandbox

The sandbox limits the Bash commands of Claude Code. It allows writes only in
the working folder, the sandbox temp folder, the macOS per-user temp folder and
the package caches. It denies reads of `~/.ssh`, `~/.env` and `~/.aws`. It
allows network access only to the hosts in the list in
`personal/root/managed-settings.json`. One exception: `enableWeakerNetworkIsolation`
opens the macOS trust service (`com.apple.trustd.agent`) to every sandboxed
command of every project on this machine, so that pip, `gh` and other tools can
verify TLS certificates. Claude Code documents this service as a
possible path for data past the host list.

These commands run outside the sandbox: the harness tools, `gh`, `docker`,
`brew install`, `brew upgrade` and `install.sh` of this repository by its
absolute path. A command that runs outside the sandbox keeps the full rights of
the owner, and so does every command it runs: `gh`, `brew` and `docker` run the
code they are given, and a harness tool such as `stage.py` runs the `Checks:`
command of a plan outside the sandbox.

The colima mounts are in `personal/root/colima-mounts.yaml`. Only `~/repos` is
mounted, and the mounts are active after `colima restart`. Start colima with
`colima start --save-config=false`: a plain `colima start` fails, because colima
rewrites `colima.yaml` on every start and the file is owned by root.
A launch agent that starts colima this way at login goes into
`personal/launchd/`; `install.sh` copies it to `~/Library/LaunchAgents/`. Stop
the Homebrew service once with `brew services stop colima`.

To change the sandbox:

1. Edit the files in `personal/root/`.
2. Run `sudo ./install-root.sh`.
3. Start a new Claude Code session.

A command that the sandbox denies (`Operation not permitted`, a blocked host)
is not run again in another form. Tell the owner the command, the path or
host, and that the change goes into `personal/root/managed-settings.json`, then
`sudo ./install-root.sh`.

When Claude Code exits at startup because the sandbox cannot start: set
`sandbox.enabled` to `false` in `personal/root/managed-settings.json` and run
`sudo ./install-root.sh`.

## A second account with the same harness

A second Claude Code config folder, for example `~/.claude-work`, keeps its own
login (`.claude.json` and a keychain entry) and uses the harness through links:

```bash
./install.sh --link ~/.claude-work
CLAUDE_CONFIG_DIR="$HOME/.claude-work" claude
```

`--link <dir>` makes `<dir>` use the harness copy: it creates 16 symlinks
(`CLAUDE.md`, `HARNESS.md`, `RTK.md`, `RULES.md`, `STYLE.md`, `WORKFLOW.md`,
`workflow`, `settings.json`, `hooks`, `tools`, `skills`, `agents`, `harness`,
`gates`, `plugins`, `practices`), and one symlink for each top-level entry of
`personal/claude/` that `install.sh` copied, such as `LANGUAGES.md`.
Account files and runtime state in `<dir>` stay untouched. A real file or folder with the name of a linked
entry is saved first to `~/.claude/backups/pre-restore-<time>-link.tar.gz`.
`HARNESS_SKIP_DEPS=1` skips the `rtk` install and the dependency checks.

## New model generation

When a new model generation ships, update `modelSettings` in `personal/claude/settings.json`, `CLAUDE_CODE_SUBAGENT_MODEL` in `~/.claude/settings.json` and the models in `~/.claude/workflow/models.json`.

## Commit secret scan

The Bash guard scans the lines that a `git commit` adds. It denies the commit
when a line holds a private key header, a GitHub token (`ghp_`, `gho_`, `ghu_`,
`ghs_`, `ghr_`, `github_pat_`), an AWS access key id (`AKIA`), an Anthropic key
(`sk-ant-`) or a Slack token (`xoxb-`, `xoxa-`, `xoxp-`, `xoxr-`, `xoxs-`). The
denial names the file, the line and the key type, never the key. In a repository whose root holds the file `.public-scan`, the same scan denies
personal text in the added lines and in the commit message: the absolute home path, and each pattern of
`~/.claude/local/public-deny.txt` (one case-insensitive regular expression per
line, `#` starts a comment). That file stays on the machine and never goes to a
repository. The denial names the file and the line, never the text. A line with
`secret-scan: allow` is skipped, for test fixtures. A commit with more than 1 MB
of added lines asks the owner and runs without the scan when approved. The scan
reads the files before the command runs, so a key that an earlier step of the
same command writes into a file passes. A commit with a git index, repository or
work-tree override, or after a `git add` in another folder, is denied. A commit
made by a script or through an alias passes.

## Push scan

`.githooks/pre-push` refuses a push whose new commits add a key or personal
text, or whose commit messages hold personal text. It runs
`claude/tools/public-scan.py range` and, when it is installed, `gitleaks`.
`.githooks/commit-msg` refuses a commit whose subject does not start with a
Conventional Commits type, such as `fix:` or `feat(scope):`.
Enable both hooks once per clone:

```bash
git config core.hooksPath .githooks
```

`python3 claude/tools/public-scan.py tree <folder>` scans a folder the same way.

## Third-party skills

The record `third-party-skills.json` names each skill folder as own or
third-party. The only third-party skill is `security-audit`. A third-party entry
holds the source, the commit when it is known,
and the SHA-256 of the git-tracked files of the folder. `tests/test_skill_pins.py`
fails when a folder differs from its hash or has no entry. After a reviewed
update of a third-party skill, run `python3 tests/skill_pins.py update <folder>`.
`THIRD-PARTY-LICENSES/README.md` lists every third-party dependency with its license.

## Jev key

`jev-check.mjs` reads `JEV_API_KEY` from the environment. When the variable is
not set, it reads the file that `JEV_KEY_FILE` names: one line
`JEV_API_KEY=<value>`, file mode 600. With neither set, the check is skipped.
The tool never prints the key.

## Switch the guards off

The owner switches the guards off with this command:

```bash
touch ~/.claude/harness.off
```

The owner switches the guards on again with `rm ~/.claude/harness.off`. The
agent cannot do either. The hooks deny every agent write to a path with a part
named `harness.off`, `config-gate` or `stage-grants`, in any folder and in any
letter case, and every Bash command whose text names `harness.off`,
`state/config-gate` or `state/stage-grants`, also a search or a commit message.
A name that the command builds only when it runs, from a variable that the guard
does not know, from the output of a command or inside interpreter code, still
passes.
