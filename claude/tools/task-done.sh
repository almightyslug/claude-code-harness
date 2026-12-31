#!/usr/bin/env bash
# Push the branch, open its draft pull request when it has none, wait for checks, print one result line.
# The text of a new pull request is saved as <file>-sent.md, without the .md of <file>, before it is sent.
# Usage: task-done.sh --body-file <file> [--title <title>] [--timeout-min 9] [--no-wait]
# Exit: 0 pass (or not awaited with --no-wait), 1 check failed, 2 setup error, 3 no checks, 4 checks pending.
set -u

ATTRIBUTION='🤖 Generated with [Claude Code](https://claude.com/claude-code)'
GRACE_SECONDS=60
LOG_CAP=4000
GH_LIMIT_SECONDS=10
ALARM_STATUS=142
CONNECTION_PATTERN='error connecting|could not resolve host|connection refused|connection reset|i/o timeout|dial tcp|TLS handshake'
AUTH_PATTERN='HTTP 401|Bad credentials|authentication|gh auth login|not logged in'

gh_limited() {
  perl -e 'alarm shift; exec @ARGV' "$GH_LIMIT_SECONDS" gh "$@"
}

# Runs a gh read call; sets gh_out and gh_status. Retries a failed read once, then exits 2.
gh_read() {
  local attempt err_file
  err_file="$(mktemp)"
  for attempt in 1 2; do
    gh_out="$(gh_limited "$@" 2>"$err_file")"
    gh_status=$?
    gh_err="$(cat "$err_file")"
    if [ "$gh_status" -ne "$ALARM_STATUS" ] \
      && ! printf '%s\n' "$gh_err" | grep -qiE "$CONNECTION_PATTERN|$AUTH_PATTERN"; then
      rm -f "$err_file"
      return 0
    fi
  done
  rm -f "$err_file"
  if printf '%s\n' "$gh_err" | grep -qiE "$AUTH_PATTERN"; then
    echo "task-done: GitHub refused the login; run gh auth status, then gh auth login" >&2
    exit 2
  fi
  first_line="$(printf '%s\n' "$gh_err" | head -n 1)"
  [ -n "$first_line" ] || first_line="no answer in $GH_LIMIT_SECONDS seconds"
  echo "task-done: GitHub is unavailable ($first_line); run task-done.sh again later" >&2
  exit 2
}

# Runs a gh write call once; a call ended by the time limit exits 2.
gh_write() {
  gh_limited "$@"
  local status=$?
  if [ "$status" -eq "$ALARM_STATUS" ]; then
    echo "task-done: GitHub did not answer; check the pull request before you run this again" >&2
    exit 2
  fi
  return "$status"
}

body_file=""
title=""
timeout_min=9
no_wait=0
needs_value() {
  echo "task-done: $1 needs a value" >&2
  echo "Usage: task-done.sh --body-file <file> [--title <title>] [--timeout-min 9] [--no-wait]" >&2
  exit 2
}
while [ $# -gt 0 ]; do
  case "$1" in
    --body-file) [ $# -ge 2 ] || needs_value "$1"; body_file="$2"; shift 2 ;;
    --title) [ $# -ge 2 ] || needs_value "$1"; title="$2"; shift 2 ;;
    --timeout-min) [ $# -ge 2 ] || needs_value "$1"; timeout_min="$2"; shift 2 ;;
    --no-wait) no_wait=1; shift ;;
    *) echo "task-done: unknown argument $1" >&2; exit 2 ;;
  esac
done
[ -n "$body_file" ] && [ -f "$body_file" ] || { echo "task-done: --body-file must name a file" >&2; exit 2; }
case "$timeout_min" in ''|*[!0-9]*) echo "task-done: --timeout-min must be a whole number" >&2; exit 2 ;; esac

branch="$(git symbolic-ref --short HEAD 2>/dev/null)" || { echo "task-done: detached HEAD" >&2; exit 2; }
gh_read repo view --json defaultBranchRef --jq .defaultBranchRef.name
default_branch="$gh_out"
[ "$gh_status" -eq 0 ] && [ -n "$default_branch" ] \
  || { echo "task-done: cannot read the default branch" >&2; exit 2; }
if [ "$branch" = "$default_branch" ]; then
  echo "task-done: on the default branch $default_branch" >&2
  exit 2
fi

if git rev-parse --abbrev-ref '@{u}' >/dev/null 2>&1; then
  push_out="$(git push 2>&1)"
else
  push_out="$(git push -u origin "$branch" 2>&1)"
fi
if [ $? -ne 0 ]; then
  echo "task-done: push rejected"
  echo "$push_out"
  exit 2
fi

gh_read pr list --head "$branch" --state open --json number --jq length
open_prs="$gh_out"
if [ "${open_prs:-0}" = "0" ]; then
  if [ -z "$title" ]; then
    echo "task-done: no open pull request for $branch; pass --title to open one" >&2
    exit 2
  fi
  title_file="$(mktemp)"
  trap 'rm -f "$title_file"' EXIT
  printf '%s\n' "$title" > "$title_file"
  title_hook="$(git rev-parse --show-toplevel)/.githooks/commit-msg"
  if [ -x "$title_hook" ] && ! "$title_hook" "$title_file"; then
    echo "task-done: .githooks/commit-msg refuses the pull request title \"$title\"" >&2
    exit 2
  fi
  sent_body="${body_file%.md}-sent.md"
  { cat "$body_file"; printf '\n\n%s\n' "$ATTRIBUTION"; } > "$sent_body"
  gh_write pr create --draft --base "$default_branch" --head "$branch" --title "$title" --body-file "$sent_body" \
    || { echo "task-done: cannot open the pull request" >&2; exit 2; }
fi

if [ "$no_wait" -eq 1 ]; then
  echo "checks: not awaited"
  exit 0
fi

# Sets checks to one "<bucket> <name>" line per check.
list_checks() {
  gh_read pr checks --json name,bucket --jq '.[] | .bucket + " " + .name'
  checks="$gh_out"
}

list_checks
if [ -z "$checks" ]; then
  sleep "$GRACE_SECONDS"
  list_checks
  if [ -z "$checks" ]; then
    echo "checks: none"
    exit 3
  fi
fi

deadline=$(( $(date +%s) + timeout_min * 60 ))
gh pr checks --watch >/dev/null 2>&1 &
watch_pid=$!
while kill -0 "$watch_pid" 2>/dev/null && [ "$(date +%s)" -lt "$deadline" ]; do
  sleep 1
done
kill "$watch_pid" 2>/dev/null
wait "$watch_pid" 2>/dev/null

list_checks
failed="$(printf '%s\n' "$checks" | grep -E '^(fail|cancel) ' | sed 's/^[a-z]* //')"
if [ -n "$failed" ]; then
  echo "checks: failed"
  echo "$failed"
  gh_read run list --branch "$branch" --limit 1 --json databaseId --jq '.[0].databaseId'
  run_id="$gh_out"
  if [ -n "$run_id" ]; then
    for attempt in 1 2; do
      log="$(gh_limited run view "$run_id" --log-failed 2>&1)" && { printf '%s\n' "$log" | tail -c "$LOG_CAP"; break; }
    done
  fi
  exit 1
fi
if printf '%s\n' "$checks" | grep -q '^pending '; then
  echo "checks: pending"
  exit 4
fi
echo "checks: pass"
exit 0
