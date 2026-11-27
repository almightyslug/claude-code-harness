#!/usr/bin/env bash
# SessionStart hook: inject the continual harness index (project + global) as
# session context. Reads ~/.claude/harness only — never touches the repo.
# Kill switches: ~/.claude/harness.off, HARNESS_CONTEXT_OFF=1
set -uo pipefail

CLAUDE_HOME="${HOME}/.claude"
[ -f "${CLAUDE_HOME}/harness.off" ] && exit 0
[ "${HARNESS_CONTEXT_OFF:-0}" = "1" ] && exit 0

payload="$(cat 2>/dev/null || true)"
cwd="$(printf '%s' "${payload}" | python3 -c "
import json,sys
try: print(json.load(sys.stdin).get('cwd','') or '')
except Exception: pass
" 2>/dev/null)"
[ -z "${cwd}" ] && cwd="${PWD}"

command -v node >/dev/null 2>&1 || exit 0
node "${CLAUDE_HOME}/tools/harness.mjs" index --cwd "${cwd}" 2>/dev/null || true
exit 0
