#!/usr/bin/env bash
# Restore the Claude Code harness from ./claude and personal/ of the main checkout into ~/.claude.
# Files that the restore overwrites are first saved to ~/.claude/backups/pre-restore-<time>.tar.gz.
# Usage: ./install.sh [--no-plugins] [--link <dir>]...
#        ./install.sh --link-only --link <dir>...   (only links; changes no existing file under ~/.claude)
# HARNESS_SKIP_DEPS=1 skips the rtk install and the dependency checks.
# Ends with install-root.sh --check: exit 3 when the root-owned sandbox files are stale.
set -euo pipefail

REPO="$(cd "$(dirname "$0")" && pwd)"
DST="${CLAUDE_DST:-$HOME/.claude}"
INSTALL_PLUGINS=1
LINK_DIRS=()
LINK_ONLY=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    --no-plugins) INSTALL_PLUGINS=0 ;;
    --link-only) LINK_ONLY=1; INSTALL_PLUGINS=0 ;;
    --link)
      [ "$#" -ge 2 ] || { echo "install.sh: --link needs a directory" >&2; exit 1; }
      LINK_DIRS+=("$2"); shift ;;
    *) echo "install.sh: unknown option $1" >&2; exit 1 ;;
  esac
  shift
done
[ "$LINK_ONLY" -eq 0 ] || [ "${#LINK_DIRS[@]}" -gt 0 ] || { echo "install.sh: --link-only needs --link <dir>" >&2; exit 1; }

MAIN="$REPO"
if common="$(git -C "$REPO" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)"; then
  MAIN="$(cd -P -- "$common/.." && pwd -P)"
fi

# The sandbox of a Claude Code session refuses writes to ~/.claude; only the absolute path of the main
# checkout is an excluded command in the managed settings.
if ! mkdir -p "$DST" 2>/dev/null || ! probe="$(mktemp "$DST/.install-probe.XXXXXX" 2>/dev/null)"; then
  echo "install.sh: cannot write ~/.claude. Inside a Claude Code session, call it by its absolute path: $MAIN/install.sh" >&2
  exit 1
fi
rm -f -- "$probe"

warn() { printf 'WARNING: %s\n' "$*" >&2; }

# Python puts the working folder first on sys.path for -c and stdin programs; only root can write /.
inline_python() { (cd / && python3 "$@"); }

command -v python3 >/dev/null || { echo "install.sh: python3 is required" >&2; exit 1; }
# fd 9 holds the lock until this shell exits; long-running children get 9>&- so that a killed run frees it.
exec 9>"$DST/.install.lock"
lock_status=0
inline_python -c 'import fcntl, sys
try:
    fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.exit(75)' || lock_status=$?
case "$lock_status" in
  0) ;;
  75) echo "install.sh: another install runs now. Wait until it ends, then run install.sh again." >&2; exit 1 ;;
  *) echo "install.sh: could not lock $DST/.install.lock with python3. Check python3, then run install.sh again." >&2; exit 1 ;;
esac

LINKED_ENTRIES=(CLAUDE.md HARNESS.md RTK.md RULES.md STYLE.md WORKFLOW.md workflow settings.json hooks tools skills
  agents harness gates plugins practices)
GLOBAL_IGNORE_LINES=(PARKED.md .claude/focus/ docs/superpowers/)

stamp="$(date +%Y%m%d-%H%M%S)"
if [ "$LINK_ONLY" -eq 0 ]; then
  if [ "${HARNESS_SKIP_DEPS:-0}" = 1 ]; then
    :
  elif ! command -v rtk >/dev/null; then
    command -v brew >/dev/null || { echo "install.sh: rtk is required for the Bash hook and Homebrew is not installed. Install rtk from https://www.rtk-ai.app/, then run ./install.sh again." >&2; exit 1; }
    echo "Installing rtk with Homebrew"
    brew install rtk 9>&-
  fi
  # `rtk gain` exists only in rtk-ai/rtk; another tool named rtk (Rust Type Kit) fails here.
  [ "${HARNESS_SKIP_DEPS:-0}" = 1 ] || rtk gain >/dev/null 2>&1 || { echo "install.sh: '$(command -v rtk)' is not rtk-ai/rtk ('rtk gain' failed). Remove it, run 'brew install rtk', then run ./install.sh again." >&2; exit 1; }
  [ "${HARNESS_SKIP_DEPS:-0}" = 1 ] || command -v node >/dev/null || warn "node is not installed: without it the Bash guard asks about each command, and the tools in ~/.claude/tools/*.mjs do not run. Install node 22 or later."
  [ "${HARNESS_SKIP_DEPS:-0}" = 1 ] || inline_python -c "import yaml" 2>/dev/null || warn "PyYAML is not installed: ~/.claude/tools/edge-questions.py needs it. Install it: python3 -m pip install pyyaml"
  [ "${HARNESS_SKIP_DEPS:-0}" = 1 ] || inline_python -c "import jsonschema" 2>/dev/null || warn "jsonschema is not installed: ~/.claude/tools/profile_check.py needs it. Install it: python3 -m pip install jsonschema"

  python3 "$REPO/install_home/main.py" install "$REPO" "$MAIN" "$DST" "$HOME" "$stamp" || exit 1

  # 1. Global git ignore lines for harness scratch files.
  ignore_file="$HOME/.config/git/ignore"
  mkdir -p "$(dirname "$ignore_file")"
  touch "$ignore_file"
  [ -z "$(tail -c1 "$ignore_file")" ] || echo >> "$ignore_file"
  for line in "${GLOBAL_IGNORE_LINES[@]}"; do
    grep -qxF -- "$line" "$ignore_file" || printf '%s\n' "$line" >> "$ignore_file"
  done
fi

# 2. Link further config folders to the copy: the harness entries and the top-level personal entries.
mkdir -p "$DST/plugins"
link_entries=("${LINKED_ENTRIES[@]}")
if [ "${#LINK_DIRS[@]}" -gt 0 ]; then
  personal_entries="$(python3 "$REPO/install_home/main.py" entries "$DST")" || exit 1
  while IFS= read -r name; do
    case "$name" in "" | . | .. | */*) continue ;; esac
    case " ${link_entries[*]} " in *" $name "*) ;; *) link_entries+=("$name") ;; esac
  done <<< "$personal_entries"
fi
for dir in ${LINK_DIRS[@]+"${LINK_DIRS[@]}"}; do
  mkdir -p "$dir"
  replaced=()
  for entry in "${link_entries[@]}"; do
    if [ -L "$dir/$entry" ] && [ "$(readlink "$dir/$entry")" = "$DST/$entry" ]; then
      continue
    fi
    if [ -e "$dir/$entry" ] || [ -L "$dir/$entry" ]; then
      replaced+=("$entry")
    fi
  done
  if [ "${#replaced[@]}" -gt 0 ]; then
    mkdir -p "$DST/backups"
    link_backup="$DST/backups/pre-restore-$stamp-link.tar.gz"
    tar -czf "$link_backup" -C "$dir" "${replaced[@]}"
    echo "Saved ${#replaced[@]} entries of $dir to $link_backup"
    for entry in "${replaced[@]}"; do rm -rf "${dir:?}/$entry"; done
  fi
  for entry in "${link_entries[@]}"; do
    [ -L "$dir/$entry" ] || ln -s "$DST/$entry" "$dir/$entry"
  done
  for path in "$dir"/* "$dir"/.[!.]*; do
    [ -L "$path" ] || continue
    name="$(basename "$path")"
    case " ${link_entries[*]} " in *" $name "*) continue ;; esac
    case "$(readlink "$path")" in
      "$DST"/*) warn "$path points into $DST and is not a harness entry; left as it is." ;;
    esac
  done
  echo "Linked $dir to $DST"
done

# 3. Plugins and their marketplaces, as listed in settings.json.
if [ "$INSTALL_PLUGINS" -eq 1 ]; then
  if ! command -v claude >/dev/null; then
    warn "claude is not installed: plugins were not installed. Install Claude Code, then run ./install.sh again."
  else
    # `claude plugin marketplace add` rewrites the marketplace entries and drops autoUpdate.
    settings_copy="$(mktemp)"
    cp "$DST/settings.json" "$settings_copy"
    while read -r kind arg; do
      if [ "$kind" = marketplace ]; then
        claude plugin marketplace add "$arg" >/dev/null 2>&1 9>&- || warn "could not add marketplace $arg (it may already exist)"
      else
        claude plugin install "$arg" >/dev/null 2>&1 9>&- && echo "Plugin installed: $arg" || warn "could not install plugin $arg"
      fi
    done < <(inline_python - "$DST/settings.json" <<'PY'
import json, sys
s = json.load(open(sys.argv[1]))
for name, m in s.get("extraKnownMarketplaces", {}).items():
    src = m["source"]
    ref = src.get("repo") or src.get("url")
    if src.get("ref"):
        ref += "#" + src["ref"]
    print("marketplace", ref)
for plugin, on in s.get("enabledPlugins", {}).items():
    if on:
        print("plugin", plugin)
PY
)
    cp "$settings_copy" "$DST/settings.json"
    rm -f "$settings_copy"
  fi
fi

# 4. Report stale root-owned sandbox files; the owner installs them with sudo ./install-root.sh.
check_out="$(mktemp)"
check_err="$(mktemp)"
trap 'rm -f "$check_out" "$check_err"' EXIT
check_status=0
bash "$REPO/install-root.sh" --check 9>&- >"$check_out" 2>"$check_err" || check_status=$?
[ "$check_status" -ne 0 ] || cat "$check_out"
echo "Done. Start a new Claude Code session to load the harness."
cat "$check_err" >&2
exit "$check_status"
