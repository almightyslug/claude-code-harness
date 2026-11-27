#!/usr/bin/env bash
# Global Stop-hook gate guard (repo-independent, fails open).
#
# Mechanism borrowed from prime-agent's autonomous quality gates:
#   * a failed gate is NOT re-run while the worktree fingerprint is unchanged —
#     the cached failure is replayed instead;
#   * gate output handed back to the model is capped;
#   * attempts are counted, and after MAX_RETRIES the guard stops blocking so a
#     session can never be trapped.
#
# It invents nothing. With no config for the current repo it exits 0 silently.
#
# Config, per repo, OUTSIDE the repo (never committed):
#   ~/.claude/gates/<git-root-key>.conf
#     one shell command per line; `#` comments; optional `# max-retries: N`
# Kill switches: ~/.claude/harness.off, HARNESS_GATE_GUARD_OFF=1
set -uo pipefail

CLAUDE_HOME="${HOME}/.claude"
[ -f "${CLAUDE_HOME}/harness.off" ] && exit 0
[ "${HARNESS_GATE_GUARD_OFF:-0}" = "1" ] && exit 0

payload="$(cat 2>/dev/null || true)"
[ -z "${payload}" ] && exit 0

read_json() {
	printf '%s' "${payload}" | python3 -c "
import json,sys
try: d=json.load(sys.stdin)
except Exception: sys.exit(0)
print(d.get('$1','') or '')
" 2>/dev/null
}

# A Stop hook that re-enters itself would loop.
[ "$(read_json stop_hook_active)" = "True" ] && exit 0

cwd="$(read_json cwd)"
[ -z "${cwd}" ] && cwd="${PWD}"
cd "${cwd}" 2>/dev/null || exit 0

repo_root="$(git rev-parse --show-toplevel 2>/dev/null || true)"
[ -z "${repo_root}" ] && exit 0

# A repo that ships its own gate owns the decision; do not double-run.
[ -x "${repo_root}/.claude/hooks/gate.sh" ] && exit 0

key="$(printf '%s' "${repo_root}" | tr -c 'A-Za-z0-9' '-' | sed 's/^-*//; s/-*$//')"
conf="${CLAUDE_HOME}/gates/${key}.conf"
[ -f "${conf}" ] || exit 0

max_retries="$(sed -n 's/^# *max-retries: *\([0-9][0-9]*\).*/\1/p' "${conf}" | head -1)"
max_retries="${max_retries:-3}"

# No mapfile: macOS ships bash 3.2.
cmds=()
while IFS= read -r line; do
	case "${line}" in
	"" | \#*) continue ;;
	esac
	cmds+=("${line}")
done <"${conf}"
[ "${#cmds[@]}" -eq 0 ] && exit 0

# Fingerprint, computed at the repo root: tracked status + full diff + HEAD +
# upstream + untracked file contents + the gate config itself, so editing the
# gate re-runs it instead of replaying a stale result.
fingerprint="$(
	{
		cd "${repo_root}" || exit 0
		git status --porcelain=v1 2>/dev/null
		git diff HEAD 2>/dev/null
		git rev-parse HEAD 2>/dev/null
		git rev-parse '@{upstream}' 2>/dev/null
		git ls-files -o --exclude-standard -z 2>/dev/null | xargs -0 shasum 2>/dev/null
		cat "${conf}" 2>/dev/null
	} | shasum -a 256 2>/dev/null | cut -d' ' -f1
)"
[ -z "${fingerprint}" ] && exit 0

state_dir="${CLAUDE_HOME}/state/gates"
mkdir -p "${state_dir}"
state="${state_dir}/${key}.json"

state_get() {
	[ -f "${state}" ] || { printf ''; return; }
	python3 -c "
import json,sys
try: d=json.load(open('${state}'))
except Exception: d={}
v=d.get('$1','')
sys.stdout.write(str(v))
" 2>/dev/null
}

state_put() {
	python3 - "$@" <<'PY'
import json,os,sys
path, fp, status, attempts, output = sys.argv[1:6]
json.dump(
    {"fingerprint": fp, "status": status, "attempts": int(attempts), "output": output},
    open(path, "w"),
)
PY
}

MAX_OUTPUT_CHARS=6000
cap() { python3 -c "
import sys
s=sys.stdin.read()
lim=${MAX_OUTPUT_CHARS}
sys.stdout.write(s if len(s)<=lim else s[:lim//2] + '\n…[%d chars elided]…\n' % (len(s)-lim) + s[-lim//2:])
"; }

last_fp="$(state_get fingerprint)"
last_status="$(state_get status)"
attempts="$(state_get attempts)"
attempts="${attempts:-0}"

# Retries already exhausted for this exact state: stay out of the way until the
# worktree or the gate config changes, so the session can never be re-trapped.
if [ "${last_status}" = "exhausted" ] && [ "${last_fp}" = "${fingerprint}" ]; then
	exit 0
fi

if [ "${last_status}" = "pass" ] && [ "${last_fp}" = "${fingerprint}" ]; then
	exit 0
fi

if [ "${last_status}" = "fail" ] && [ "${last_fp}" = "${fingerprint}" ]; then
	attempts=$((attempts + 1))
	if [ "${attempts}" -gt "${max_retries}" ]; then
		state_put "${state}" "${fingerprint}" "exhausted" "${attempts}" ""
		echo "gate_guard: ${max_retries} failed attempts with no worktree change — not blocking again. Gate is still red." >&2
		exit 0
	fi
	state_put "${state}" "${fingerprint}" "fail" "${attempts}" "$(state_get output)"
	{
		echo "Gate still failing and the worktree has not changed since the last run, so it was not re-run."
		echo "Change the code (or the gate config) before finishing. Cached failure, attempt ${attempts}/${max_retries}:"
		state_get output
	} >&2
	exit 2
fi

failed_cmd=""
output=""
for c in "${cmds[@]}"; do
	out="$(cd "${repo_root}" && eval "${c}" 2>&1)"
	rc=$?
	if [ "${rc}" -ne 0 ]; then
		failed_cmd="${c}"
		output="$(printf '%s' "${out}" | cap)"
		break
	fi
done

if [ -n "${failed_cmd}" ]; then
	state_put "${state}" "${fingerprint}" "fail" "1" "${output}"
	{
		echo "Gate command failed: ${failed_cmd}"
		echo "Fix the artifact — never weaken or skip the gate to go green."
		echo "---"
		printf '%s\n' "${output}"
	} >&2
	exit 2
fi

state_put "${state}" "${fingerprint}" "pass" "0" ""
exit 0
