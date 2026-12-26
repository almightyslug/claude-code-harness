# Claude Code harness

The rules, hooks, tools, skills and settings of one person's `~/.claude`,
published as a reference and as a start for a fork.

`install.sh` replaces your hooks, tools and skills with the copy in this
repository. It writes `~/.claude/settings.json` again from
`claude/settings.json` merged with your `personal/claude/settings.json`; of the
live file it keeps only `autoMode.environment`. Put a setting that must stay
into `personal/claude/settings.json`. The overwritten files go to
`~/.claude/backups/pre-restore-<time>.tar.gz` first. Read `claude/` before you
install, or take only the parts that you need.

## What it does

- **Rules** (`claude/RULES.md`, `claude/STYLE.md`) go into every session: state
  the user's symptom first, make the smallest change that removes it, show
  command output as proof, and do not start a fix that costs more than the
  problem.
- **Guards** (`claude/hooks/`) deny by code: an edit outside the current task,
  a command that cannot be undone, a commit with a key or personal text, an
  edit of the agent configuration without the owner's approval, a sub-agent on
  a wrong model, and a sub-agent report that does not match its schema. The
  guards catch mistakes; they do not stop an agent that sets out to get around
  them. Only the operating system sandbox closes that.
- **Development cycle** (`claude/workflow/`, `claude/tools/stage.py`): the
  owner takes part in the design, approves the contract and the finished spec,
  reads the final report and merges. Between the spec and the report, the plan,
  the execution and the final review run alone in background sessions. They
  stop for the owner in three cases only: the same question comes up twice, the
  work needs a protected file that the plan does not list, or a dangerous
  security finding needs a decision of the owner. A task whose
  test passes the gate of the skill `test-audit` starts with this failing test,
  and reviewers read the plan, each risky task and the whole branch.
- **Short path** (`claude/tools/short-path.py`): a small change skips the
  cycle. The rules of the short path are in `claude/tools/short-path.toml`.
- **Threat model** (`claude/tools/threat_model.py`): prints, from
  `project-profile.yaml`, what an attacker can reach in each component.

## Requirements

- macOS, Homebrew, `python3` 3.11 or later, `perl`, `node` 22 or later and Claude Code.
- The `superpowers` plugin; `install.sh` installs it with the other plugins.
- `personal/claude/LANGUAGES.md` with one line such as
  `The owner's language: English.`
- Optional: `rtk` (`install.sh` installs it), `gitleaks` for the push scan, and
  a Jev key for the spec coverage check: `JEV_API_KEY`, or a file that
  `JEV_KEY_FILE` names with the line `JEV_API_KEY=<value>`.

## Restore on a new machine

```bash
git clone <this repo> ~/repos/claude-harness
cd ~/repos/claude-harness
./install.sh
sudo ./install-root.sh
```

- `./install.sh` copies the harness into `~/.claude`. Add `--no-plugins` to
  copy files only. It keeps your `~/.claude/CLAUDE.md` and adds the line
  `@HARNESS.md` to it.
- `sudo ./install-root.sh` is optional. It installs the sandbox and the colima
  mounts from `personal/root/`. With no `personal/root/managed-settings.json`
  it installs no sandbox, and the harness works without one.
- Your own files go into `personal/`, which git of this repository ignores:
  `personal/claude/` lies over `claude/`, `personal/claude/settings.json` is
  merged into the harness settings, and `personal/launchd/` goes to
  `~/Library/LaunchAgents/`. See `personal/README.md`.

## Sandbox

The sandbox limits the Bash commands of Claude Code: writes only in the
working folder, the temp folders and the package caches; no reads of `~/.ssh`,
`~/.env` and `~/.aws`; network only to the hosts in
`personal/root/managed-settings.json`. The example is
`personal/root/managed-settings.json.example`.

The harness tools, `gh`, `docker`, `brew install`, `brew upgrade` and
`install.sh` run outside the sandbox. A command that runs outside the sandbox
keeps the full rights of the owner, and so does every command it runs: `gh`,
`brew` and `docker` run the code they are given, and a harness tool such as
`stage.py` runs the `Checks:` and `Full checks:` commands of a plan outside the
sandbox.

To change the sandbox, edit `personal/root/`, run `sudo ./install-root.sh` and
start a new session. A command that the sandbox denies (`Operation not
permitted`, a blocked host) is not run again in another form. When Claude Code
cannot start because of the sandbox, set `sandbox.enabled` to `false` in
`personal/root/managed-settings.json` and run `sudo ./install-root.sh`.

Colima mounts only `~/repos` (`personal/root/colima-mounts.yaml`). Start colima
with `colima start --save-config=false`: a plain `colima start` fails, because
colima rewrites `colima.yaml` on every start and the file is owned by root.

## Dangerous commands

[`cc-safety-net`](https://github.com/kenryu42/cc-safety-net) decides which Bash command is
dangerous. Two files of its version 2.10.0 are in `claude/hooks/cc-safety-net/package/`, and
the rules of the harness for it are in `config/` beside them. `claude/hooks/_danger.py` calls
it and holds the checks that its rules cannot express. Without an answer of this program, each
Bash command asks you.

## Secret scans

- The Bash guard denies a `git commit` whose added lines hold a key (private
  key, GitHub, AWS, Anthropic or Slack token). In a repository with a
  `.public-scan` file it also denies the home path and the patterns of
  `~/.claude/local/public-deny.txt`. A line with `secret-scan: allow` is
  skipped.
- `.githooks/pre-push` runs the same scan on pushed commits, and
  `.githooks/commit-msg` requires a Conventional Commits subject. Enable them
  once per clone: `git config core.hooksPath .githooks`.

## Switch the guards off

`touch ~/.claude/harness.off` switches the guards off, and
`rm ~/.claude/harness.off` switches them on. The agent cannot do either.

## A second account

```bash
./install.sh --link ~/.claude-work
CLAUDE_CONFIG_DIR="$HOME/.claude-work" claude
```

The second config folder keeps its own login and uses the harness through
symbolic links.

## Checks of this repository

```bash
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install --require-hashes -r requirements-copy-check.txt
.venv/bin/python -m pip install pytest==9.1.1 pytest-xdist==3.8.0
npm ci
.venv/bin/python -m pytest tests -q -p no:cacheprovider -n auto && node --test 'tests/**/*.test.mjs' 'claude/tools/**/*.test.mjs' && .venv/bin/python claude/tools/copy_check.py check
```

## License

MIT, see `LICENSE`. The third-party skills `security-audit` and `test-audit` keep their own
license; `third-party-skills.json` pins its files. The files of `cc-safety-net` keep theirs too, and
`THIRD-PARTY-LICENSES/` lists every third-party license.
