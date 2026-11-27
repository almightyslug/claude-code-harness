#!/usr/bin/env bash
# Claude Code status line: dir · branch · model (subscription) · effort · context window · rate limits · stage.
# Input is the status JSON Claude Code pipes on stdin. Every segment is optional —
# a field the payload omits drops its segment instead of printing a guess.

input=$(cat)

# One parse pass, one field per line. A blank line means the payload lacked that
# field, and the segment it feeds is dropped rather than guessed.
if command -v jq >/dev/null 2>&1; then
  fields=$(printf '%s' "$input" | jq -r '
    (.workspace.current_dir // .cwd // ""),
    (.model.display_name // ""),
    (.context_window.used_percentage // ""),
    (.context_window.total_input_tokens // ""),
    (.context_window.context_window_size // ""),
    (.rate_limits.five_hour.used_percentage // ""),
    (.rate_limits.five_hour.resets_at // ""),
    (.rate_limits.seven_day.used_percentage // ""),
    (.rate_limits.seven_day.resets_at // ""),
    (.effort.level // "")' 2>/dev/null)
else
  fields=$(printf '%s' "$input" | python3 -c '
import json, sys
try:
    payload = json.load(sys.stdin)
except Exception:
    sys.exit(0)

def get(*path):
    node = payload
    for key in path:
        if not isinstance(node, dict):
            return ""
        node = node.get(key)
        if node is None:
            return ""
    return node

for value in [
    get("workspace", "current_dir") or get("cwd"),
    get("model", "display_name"),
    get("context_window", "used_percentage"),
    get("context_window", "total_input_tokens"),
    get("context_window", "context_window_size"),
    get("rate_limits", "five_hour", "used_percentage"),
    get("rate_limits", "five_hour", "resets_at"),
    get("rate_limits", "seven_day", "used_percentage"),
    get("rate_limits", "seven_day", "resets_at"),
    get("effort", "level"),
]:
    print(value)
' 2>/dev/null)
fi

# $( ) eats trailing blank lines, so a short read just leaves the tail empty;
# pre-clearing keeps a same-named inherited variable from posing as a real value.
cwd= model= ctx_pct= ctx_used= ctx_max= h_pct= h_at= d_pct= d_at= effort=
{
  IFS= read -r cwd
  IFS= read -r model
  IFS= read -r ctx_pct
  IFS= read -r ctx_used
  IFS= read -r ctx_max
  IFS= read -r h_pct
  IFS= read -r h_at
  IFS= read -r d_pct
  IFS= read -r d_at
  IFS= read -r effort
} <<<"$fields"
[ -n "$cwd" ] || cwd=$PWD

DIM=$'\033[2m'; OFF=$'\033[0m'; CYAN=$'\033[36m'; GREEN=$'\033[32m'; YELLOW=$'\033[33m'

# The status JSON names no account; the config dir of this session holds its login.
account="${CLAUDE_CONFIG_DIR:-$HOME}/.claude.json"
org_type=""
if [ -f "$account" ]; then
  if command -v jq >/dev/null 2>&1; then
    org_type=$(jq -r '.oauthAccount.organizationType // ""' "$account" 2>/dev/null)
  else
    org_type=$(python3 -c '
import json, sys
try:
    print((json.load(open(sys.argv[1])).get("oauthAccount") or {}).get("organizationType") or "")
except Exception:
    pass
' "$account" 2>/dev/null)
  fi
fi
# Pro and Max are plans of one person; every other plan belongs to an organisation.
case "$org_type" in
  "") plan="" ;;
  claude_pro|claude_max) plan="${GREEN}personal${OFF}" ;;
  *) plan="${YELLOW}corporate${OFF}" ;;
esac

# Percent consumed -> colour: green while there is room, red once nearly spent.
sev() {
  if   (( $1 >= 90 )); then printf '\033[31m'
  elif (( $1 >= 70 )); then printf '\033[33m'
  else                      printf '\033[32m'
  fi
}

round_pct() {
  [[ $1 =~ ^[0-9]+(\.[0-9]+)?$ ]] || return 1
  printf '%.0f' "$1"
}

short_tokens() {
  local t=${1%%.*}
  [[ $t =~ ^[0-9]+$ ]] || return 1
  if (( t >= 1000 )); then printf '%dk' $(( (t + 500) / 1000 )); else printf '%d' "$t"; fi
}

# Epoch seconds -> local clock; BSD date first, GNU date as fallback.
at_time() {
  local e=${1%%.*}
  [[ $e =~ ^[0-9]+$ ]] || return 1
  date -r "$e" +"$2" 2>/dev/null || date -d "@$e" +"$2" 2>/dev/null
}

# label, percent used, reset epoch, strftime format for the reset stamp
limit_seg() {
  local pct when seg
  pct=$(round_pct "$2") || return 1
  seg="${DIM}$1${OFF} $(sev "$pct")${pct}%${OFF}"
  when=$(at_time "$3" "$4") && seg+=" ${DIM}↻${when}${OFF}"
  printf '%s' "$seg"
}

parts=()

dir=${cwd%/}; dir=${dir##*/}
parts+=("${CYAN}${dir:-/}${OFF}")

branch=$(git --no-optional-locks -C "$cwd" symbolic-ref --quiet --short HEAD 2>/dev/null \
  || git --no-optional-locks -C "$cwd" rev-parse --short HEAD 2>/dev/null)
[ -n "$branch" ] && parts+=("${GREEN}${branch}${OFF}")

if [ -n "$model" ] && [ -n "$plan" ]; then
  parts+=("${DIM}${model} (${OFF}${plan}${DIM})${OFF}")
elif [ -n "$model" ]; then
  parts+=("${DIM}${model}${OFF}")
elif [ -n "$plan" ]; then
  parts+=("$plan")
fi

[ -n "$effort" ] && parts+=("${DIM}effort${OFF} ${effort}")

# Context window: percent used plus absolute tokens, either derived from the other.
used=${ctx_used%%.*}; [[ $used =~ ^[0-9]+$ ]] || used=""
size=${ctx_max%%.*};  [[ $size =~ ^[0-9]+$ ]] || size=""
pct=$(round_pct "$ctx_pct") || pct=""
if [ -z "$pct" ] && [ -n "$used" ] && [ -n "$size" ] && (( size > 0 )); then
  pct=$(( used * 100 / size ))
fi
if [ -n "$pct" ]; then
  seg="${DIM}ctx${OFF} $(sev "$pct")${pct}%${OFF}"
  if [ -n "$used" ] && [ -n "$size" ]; then
    seg+=" ${DIM}$(short_tokens "$used")/$(short_tokens "$size")${OFF}"
  fi
  parts+=("$seg")
fi

seg=$(limit_seg 5h "$h_pct" "$h_at" '%H:%M') && parts+=("$seg")
seg=$(limit_seg 7d "$d_pct" "$d_at" '%a %H:%M') && parts+=("$seg")

# stage.py prints nothing on any problem; the repository of this script supplies it.
seg=$(cd "$cwd" 2>/dev/null && python3 "$(dirname "${BASH_SOURCE[0]}")/tools/stage.py" segment 2>/dev/null)
[ -n "$seg" ] && parts+=("$seg")

sep=" ${DIM}·${OFF} "
line=""
for part in "${parts[@]}"; do
  [ -n "$line" ] && line+="$sep"
  line+="$part"
done

printf '%s' "$line"
