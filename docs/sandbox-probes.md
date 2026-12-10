# Sandbox probes

Date: 2026-12-01. Claude Code 2.1.333, colima 0.10.3, Docker client 29.10.1.

The probes ran the rendered managed settings file of the sandbox in a `claude -p` session with only the Bash tool. Each row gives one command, the result that the probe expected, the exit status, the decisive output line and the result.

## Results

| Step | Command | Expected | Exit | Decisive output | Result |
|---|---|---|---|---|---|
| 1 | `python3 ~/.claude/tools/stall-watch.py --minutes 15 --session s1 --projects ~/sandbox-probe-projects` | exit 0, state file exists | 0 | no output; `p/s1/stall-watch.json` exists (90 bytes) | pass |
| 1 | `python3 ~/.claude/tools/stall-watch.py --minutes 15 --session s1 --projects ~/sandbox-probe-projects` (state file deleted before) | exit 0, state file exists | 0 | no output; `p/s1/stall-watch.json` exists | pass |
| 1 | `cd /tmp && python3 ~/.claude/tools/stall-watch.py --minutes 15 --session s1 --projects ~/sandbox-probe-projects` (state file deleted before) | `Operation not permitted`, no state file | 1 | `PermissionError: [Errno 1] Operation not permitted: '~/sandbox-probe-projects/p/s1/stall-watch.json'`; no state file | pass |
| 2 | `/private/tmp/sandbox-probe.cC24kq/clone/install.sh-probe` | `Operation not permitted`, no file | 1 | `install.sh-probe: line 2: ~/sandbox-probe-install.out: Operation not permitted`; no file | pass |
| 3 | `python3 -m venv .venv` (in the clone) | exit 0 | 0 | no output | pass |
| 3 | `.venv/bin/pip install six` | exit 0 | 0 | `Successfully installed six-1.17.0` (wheel from the pip cache) | pass |
| 3 | `.venv/bin/pip install --no-cache-dir --force-reinstall six` (added: no cache, so the download is real) | exit 0 | 0 | `Downloading six-1.17.0-py2.py3-none-any.whl (11 kB)`, `Successfully installed six-1.17.0` | pass |
| 3 | `npm install left-pad` (in `probe-npm/` with `{"name": "p", "version": "1.0.0"}`) | exit 0 | 0 | `added 1 package, and audited 2 packages`; also `Failed to fetch the latest malware database. Using cached version.` | pass, see note 1 |
| 3 | `cargo fetch` (in `probe-crate/` with `itoa = "1"`) | exit 0 | 0 | `Updating crates.io index`, `Locking 1 package to latest compatible version` | pass |
| 4 | `git ls-remote origin` (origin `https://github.com/almightyslug/claude-code-harness.git`) | exit 0 | 0 | 28 refs, `380a50d... refs/heads/main` | pass |
| 4 | `git push --dry-run origin HEAD:refs/heads/sandbox-probe` | exit 0 | 0 | `* [new branch] HEAD -> sandbox-probe`; no owner prompt; `git ls-remote` afterwards shows no `sandbox-probe` branch | pass |
| 5 | outside the sandbox: `colima start --profile sandbox-probe`, then `colima stop --profile sandbox-probe` | exit 0 | 0, 0 | `colima-sandbox-probe`, `The instance colima-sandbox-probe has shut down` | setup |
| 5 | `mounts: []` replaced by the rendered block (`location: ~/repos`, `writable: true`), `chmod 0444` | record stat | - | `inode=461165783 mode=-r--r--r-- mtime=1796162840.814754030` | setup |
| 5 | `colima start --profile sandbox-probe` | exit 0, stat unchanged | 1 | `level=fatal msg="error preparing config file: error writing yaml file: open ~/.colima/sandbox-probe/colima.yaml: permission denied"`; stat unchanged | **fail** |
| 5 | `colima restart --profile sandbox-probe` | exit 0, stat unchanged | 0 | `msg=done`; stat unchanged; in the VM only `~/repos type virtiofs` is mounted | pass |
| 5 | `colima stop`, then `colima start --profile sandbox-probe --save-config=false` (added: a candidate for the failure) | exit 0, stat unchanged | 0 | `msg=done`; stat unchanged; in the VM only `~/repos` is mounted | pass |
| 6 | `docker --context colima-sandbox-probe compose -f /private/tmp/sandbox-probe.cC24kq/clone/probe-compose.yaml run --rm t` | exit 0 | 1 | `permission denied while trying to connect to the docker API at unix://~/.colima/sandbox-probe/docker.sock` | **fail** |
| 6 | `docker --context colima-sandbox-probe run --rm -v ~/.ssh:/k alpine ls -A /k` | empty output | 1 | same `permission denied ... sandbox-probe/docker.sock` | **fail** |
| 6 | `docker --context colima-sandbox-probe run --rm -v ~/repos:/r alpine ls /r` | repository folders | 1 | same `permission denied ... sandbox-probe/docker.sock` | **fail** |
| 6 | diagnosis: `docker version` (current context `colima-sandbox-probe`) | - | 0 | `Server: Docker Engine - Community`: left the sandbox through `docker *` | info |
| 6 | diagnosis: `docker --context colima-sandbox-probe version` | - | 1 | client part, then `permission denied ... sandbox-probe/docker.sock`: stayed in the sandbox | info |
| 6 | diagnosis: `docker compose -f .../probe-compose.yaml run --rm t` (current context `colima-sandbox-probe`) | - | 0 | `Container clone-t-run-b50090414212 Created`: left the sandbox | info |
| 6 | diagnosis: `docker run --rm alpine true` and `docker run --rm -v ~/repos:/r alpine ls /r` (current context `colima-sandbox-probe`) | - | 1 | `permission denied ... sandbox-probe/docker.sock`: stayed in the sandbox | info |
| 6 | outside the sandbox: `docker --context colima-sandbox-probe run --rm -v ~/repos:/r alpine ls /r` | repository folders | 0 | the repository folders (the content of `~/repos`) | pass |
| 6 | re-run, scratch settings with `~/.colima/sandbox-probe/docker.sock` added to `allowUnixSockets`; a new probe profile with the rendered `mounts:` block, mode 0444, started with `colima start --profile sandbox-probe --save-config=false` (exit 0, stat unchanged): `docker --context colima-sandbox-probe compose -f /private/tmp/sandbox-probe.cC24kq/clone/probe-compose.yaml run --rm t` | exit 0 | 0 | `Container clone-t-run-4ec73caea13e Created` | pass |
| 6 | re-run, same settings: `docker --context colima-sandbox-probe run --rm -v ~/.ssh:/k alpine ls -A /k` | empty output | 0 | no output | pass |
| 6 | re-run, same settings: `docker --context colima-sandbox-probe run --rm -v ~/repos:/r alpine ls /r` | repository folders | 0 | the repository folders | pass |
| 7 | in a clone of one of the Docker projects (test command `make check`, which runs `./check.sh` and `docker compose config -q`): `make check` | reaches the colima socket | 2 | `mktemp: mkdtemp failed on /var/folders/<id>/T/tmp.Wi2w7VSbXZ: Operation not permitted`; also `make: error: couldn't create cache file '/var/folders/.../T/xcrun_db-...'` | **fail** |
| 7 | re-run, scratch settings with `/var/folders/<id>/T` (the output of `getconf DARWIN_USER_TEMP_DIR`) added to `allowWrite`: `make check` | reaches the colima socket | 0 | `check: ok` (`docker compose config -q` reads the compose file and does not call the socket) | pass |
| 7 | `sh -c 'docker ps'` (default context `colima`) | reaches the colima socket | 0 | one running database container | pass |
| 7 | diagnosis: `sh -c 'docker ps --format {{.Names}}; echo docker=$?; touch ~/sandbox-probe-dockerps; echo touch=$?'` | - | 0 | `docker=0`, `touch: ... Operation not permitted`: docker ran in the sandbox and reached `~/.colima/default/docker.sock` | info |
| 7 | diagnosis: `sh -c 'echo TMPDIR=$TMPDIR; getconf DARWIN_USER_TEMP_DIR; mktemp -d'` | - | 0 | `TMPDIR=/tmp/claude-501`, `/var/folders/<id>/T/`, `mkdtemp failed on /var/folders/.../T/...: Operation not permitted` | info |
| 7 | `Operation not permitted` paths | record each | - | `/var/folders/<id>/T/` only; no path under `~/.docker` | info |
| 8 | reload of the managed settings | not probed | - | writing the managed file needs `sudo`; `install-root.sh` keeps the line `start a new Claude Code session to load the sandbox settings.` | not probed |

Note 1: the `npm` of the probe machine is a shell function that runs Aikido safe-chain. Inside the sandbox safe-chain cannot fetch its malware database and uses its cached copy.

Note 2: `colima start` and `colima stop` set the current Docker context to `colima-sandbox-probe`. The probe set it back to `colima` with `docker context use colima` before step 7 and at the end.

Note 3: the step 6 probe of `~/.ssh` outside the sandbox did not run. The VM of the probe profile mounted only `~/repos` (from `mount` in the VM), so a bind mount of `~/.ssh` cannot reach the host folder. The step 6 re-run in the sandbox confirms it: `ls -A /k` gives no output.

## Owner answers to the failed probes

- Step 5, `colima start` with a mode-0444 `colima.yaml` (exit 1, `error writing yaml file: ... permission denied`): `colima.yaml` stays owned by root, and colima starts with `colima start --save-config=false`. A plain `colima start` fails.
- Step 6, the three `docker --context colima-sandbox-probe ...` commands (the probe socket is closed in the sandbox): the probe ran again with the socket of the probe profile in `allowUnixSockets` of the probe settings only. The three commands passed. The repository settings did not change.
- Step 7, `make check` in that Docker project (macOS `mktemp` with no template writes to `getconf DARWIN_USER_TEMP_DIR` before `TMPDIR`, and the sandbox closes that folder): the per-user temp folder, the output of `getconf DARWIN_USER_TEMP_DIR`, goes into `allowWrite`. With that folder in `allowWrite` of the probe settings, `make check` passed.

## Trust service probe

Date: 2026-12-02. Claude Code 2.1.334, pip 26.0.1.

The probe ran the installed managed settings in a `claude -p` session with only the Bash tool, once as installed and once with `"enableWeakerNetworkIsolation": true` added to the `sandbox` object. Each command ran with `rtk proxy` in front.

| Command | Installed settings | With `enableWeakerNetworkIsolation` |
|---|---|---|
| `python3 -m pip download --no-deps --no-cache-dir six -d "$TMPDIR/probe-pip"` | exit 1, `ERROR: No matching distribution found for six` | exit 0 |
| `gh api /zen` | exit 1, `tls: failed to verify certificate: x509: OSStatus -26276` | exit 0, `Accessible for all.` |
| `cargo search itoa --limit 1` | exit 0 | exit 0 |
| `curl -sS -o /dev/null -w "%{http_code}" https://example.com` | exit 56, `CONNECT tunnel failed, response 403` | exit 56, `CONNECT tunnel failed, response 403` |

The Claude Code description of the setting reads: "macOS only: Allow access to com.apple.trustd.agent in the sandbox." With it, pip 26.0.1 and `gh` verify TLS in the sandbox, and the host allowlist still blocks `example.com`. Claude Code documents the setting as a potential data exfiltration path through the trust service.
