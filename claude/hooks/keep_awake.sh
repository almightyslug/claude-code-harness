#!/usr/bin/env bash
# SessionStart hook: keep the Mac awake with caffeinate while the claude process lives.
set -uo pipefail

[ -f "${HOME}/.claude/harness.off" ] && exit 0
command -v caffeinate >/dev/null 2>&1 || exit 0

pid=$PPID
claude_pid=""
for _ in 1 2 3 4 5 6 7 8 9 10 11 12; do
  [ -n "${pid}" ] && [ "${pid}" -gt 1 ] 2>/dev/null || break
  comm="$(ps -o comm= -p "${pid}" 2>/dev/null)"
  if [ "$(basename "${comm:-}")" = "claude" ]; then
    claude_pid=${pid}
    break
  fi
  pid="$(ps -o ppid= -p "${pid}" 2>/dev/null | tr -d ' ')"
done
[ -n "${claude_pid}" ] || exit 0

pgrep -f "(^|/)caffeinate -i -w ${claude_pid}\$" >/dev/null 2>&1 && exit 0

nohup caffeinate -i -w "${claude_pid}" </dev/null >/dev/null 2>&1 &
exit 0
