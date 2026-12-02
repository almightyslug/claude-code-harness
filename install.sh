#!/usr/bin/env bash
# Restore the personal Claude Code harness from ./claude into ~/.claude.
# Files that the restore overwrites are first saved to ~/.claude/backups/pre-restore-<time>.tar.gz.
# Usage: ./install.sh [--no-plugins] [--link <dir>]...
#        ./install.sh --link-only --link <dir>...   (only links; changes no existing file under ~/.claude)
# HARNESS_SKIP_DEPS=1 skips the rtk install and the dependency checks.
# Ends with install-root.sh --check: exit 3 when the root-owned sandbox files are stale.
set -euo pipefail

REPO="$(cd "$(dirname "$0")" && pwd)"
SRC="$REPO/claude"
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

# The sandbox of a Claude Code session refuses writes to ~/.claude; only the absolute path of the main
# checkout is an excluded command in the managed settings.
if ! mkdir -p "$DST" 2>/dev/null || ! probe="$(mktemp "$DST/.install-probe.XXXXXX" 2>/dev/null)"; then
  harness="$REPO"
  if common="$(git -C "$REPO" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)"; then
    harness="$(cd -P -- "$common/.." && pwd -P)"
  fi
  echo "install.sh: cannot write ~/.claude. Inside a Claude Code session, call it by its absolute path: $harness/install.sh" >&2
  exit 1
fi
rm -f -- "$probe"

warn() { printf 'WARNING: %s\n' "$*" >&2; }

# The files under claude/root are installed by install-root.sh as root.
harness_sources() { find "$SRC" -path "$SRC/root" -prune -o \( -type f -o -type l \) -print0; }

LINKED_ENTRIES=(CLAUDE.md RTK.md RULES.md STYLE.md WORKFLOW.md workflow settings.json statusline-command.sh
  skills-lock.json hooks tools skills agents .agents harness gates plugins practices)
GLOBAL_IGNORE_LINES=(PARKED.md .claude/focus/ docs/superpowers/)

stamp="$(date +%Y%m%d-%H%M%S)"
if [ "$LINK_ONLY" -eq 0 ]; then
  for cmd in python3 perl; do
    command -v "$cmd" >/dev/null || { echo "install.sh: $cmd is required" >&2; exit 1; }
  done
  widened="$(python3 - "$SRC/settings.json" <<'PY'
import json, sys
with open(sys.argv[1]) as handle:
    settings = json.load(handle)
permissions = settings.get("permissions", {})
edits = [entry for entry in permissions.get("allow", []) if entry.startswith(("Edit(", "Write("))]
if "sandbox" in settings:
    print("sandbox")
elif "additionalDirectories" in permissions:
    print("permissions.additionalDirectories")
elif edits:
    print("permissions.allow: " + edits[0])
PY
)"
  if [ -n "$widened" ]; then
    echo "install.sh: claude/settings.json must not widen the sandbox ($widened); the sandbox lives in claude/root/managed-settings.json" >&2
    exit 1
  fi
  if [ "${HARNESS_SKIP_DEPS:-0}" = 1 ]; then
    :
  elif ! command -v rtk >/dev/null; then
    command -v brew >/dev/null || { echo "install.sh: rtk is required for the Bash hook and Homebrew is not installed. Install rtk from https://www.rtk-ai.app/, then run ./install.sh again." >&2; exit 1; }
    echo "Installing rtk with Homebrew"
    brew install rtk
  fi
  # `rtk gain` exists only in rtk-ai/rtk; another tool named rtk (Rust Type Kit) fails here.
  [ "${HARNESS_SKIP_DEPS:-0}" = 1 ] || rtk gain >/dev/null 2>&1 || { echo "install.sh: '$(command -v rtk)' is not rtk-ai/rtk ('rtk gain' failed). Remove it, run 'brew install rtk', then run ./install.sh again." >&2; exit 1; }
  [ "${HARNESS_SKIP_DEPS:-0}" = 1 ] || command -v node >/dev/null || warn "node is not installed: the tools in ~/.claude/tools/*.mjs need it."
  [ "${HARNESS_SKIP_DEPS:-0}" = 1 ] || python3 -c "import yaml" 2>/dev/null || warn "PyYAML is not installed: ~/.claude/tools/edge-questions.py needs it. Install it: python3 -m pip install pyyaml"
  [ "${HARNESS_SKIP_DEPS:-0}" = 1 ] || python3 -c "import jsonschema" 2>/dev/null || warn "jsonschema is not installed: ~/.claude/tools/profile_check.py needs it. Install it: python3 -m pip install jsonschema"

  # 1. Save every existing file that the restore will overwrite.
  backup="$DST/backups/pre-restore-$stamp.tar.gz"
  existing=()
  while IFS= read -r -d '' f; do
    rel="${f#"$SRC"/}"
    [ -e "$DST/$rel" ] || [ -L "$DST/$rel" ] && existing+=("$rel")
  done < <(harness_sources)
  if [ "${#existing[@]}" -gt 0 ]; then
    mkdir -p "$DST/backups"
    tar -czf "$backup" -C "$DST" "${existing[@]}"
    echo "Saved ${#existing[@]} existing files to $backup"
  fi

  # autoMode.environment describes this machine and never goes to the repository: keep the live value.
  live_environment="$(python3 - "$DST/settings.json" <<'PY' 2>/dev/null || true
import json, sys
try:
    value = json.load(open(sys.argv[1])).get("autoMode", {}).get("environment")
except Exception:
    value = None
print(json.dumps(value) if value else "")
PY
)"

  # 2. Copy files, put the real home path in place of __HOME__.
  while IFS= read -r -d '' f; do
    rel="${f#"$SRC"/}"
    out="$DST/$rel"
    mkdir -p "$(dirname "$out")"
    if [ -L "$f" ]; then
      rm -rf "$out"
      ln -s "$(readlink "$f")" "$out"
    else
      cp -p "$f" "$out"
      if grep -qI '__HOME__' "$out" 2>/dev/null; then
        perl -pi -e 's/__HOME__/$ENV{HOME}/g' "$out"
      fi
    fi
  done < <(harness_sources)
  mkdir -p "$DST/gates" "$DST/state"
  if [ -n "$live_environment" ]; then
    python3 - "$DST/settings.json" "$live_environment" <<'PY'
import json, sys
path, value = sys.argv[1], json.loads(sys.argv[2])
settings = json.load(open(path))
settings.setdefault("autoMode", {})["environment"] = value
with open(path, "w") as handle:
    json.dump(settings, handle, indent=2, ensure_ascii=False)
    handle.write("\n")
PY
  fi
  echo "Copied harness files to $DST"

  # 3. Global git ignore lines for harness scratch files.
  ignore_file="$HOME/.config/git/ignore"
  mkdir -p "$(dirname "$ignore_file")"
  touch "$ignore_file"
  [ -z "$(tail -c1 "$ignore_file")" ] || echo >> "$ignore_file"
  for line in "${GLOBAL_IGNORE_LINES[@]}"; do
    grep -qxF -- "$line" "$ignore_file" || printf '%s\n' "$line" >> "$ignore_file"
  done
fi

# 4. Link further config folders to the copy.
mkdir -p "$DST/plugins"
for dir in ${LINK_DIRS[@]+"${LINK_DIRS[@]}"}; do
  mkdir -p "$dir"
  replaced=()
  for entry in "${LINKED_ENTRIES[@]}"; do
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
  for entry in "${LINKED_ENTRIES[@]}"; do
    [ -L "$dir/$entry" ] || ln -s "$DST/$entry" "$dir/$entry"
  done
  for path in "$dir"/* "$dir"/.[!.]*; do
    [ -L "$path" ] || continue
    name="$(basename "$path")"
    case " ${LINKED_ENTRIES[*]} " in *" $name "*) continue ;; esac
    case "$(readlink "$path")" in
      "$DST"/*) warn "$path points into $DST and is not a harness entry; left as it is." ;;
    esac
  done
  echo "Linked $dir to $DST"
done

# 5. Plugins and their marketplaces, as listed in settings.json.
if [ "$INSTALL_PLUGINS" -eq 1 ]; then
  if ! command -v claude >/dev/null; then
    warn "claude is not installed: plugins were not installed. Install Claude Code, then run ./install.sh again."
  else
    # `claude plugin marketplace add` rewrites the marketplace entries and drops autoUpdate.
    settings_copy="$(mktemp)"
    cp "$DST/settings.json" "$settings_copy"
    python3 - "$DST/settings.json" <<'PY' |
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
    while read -r kind arg; do
      if [ "$kind" = marketplace ]; then
        claude plugin marketplace add "$arg" >/dev/null 2>&1 || warn "could not add marketplace $arg (it may already exist)"
      else
        claude plugin install "$arg" >/dev/null 2>&1 && echo "Plugin installed: $arg" || warn "could not install plugin $arg"
      fi
    done
    cp "$settings_copy" "$DST/settings.json"
    rm -f "$settings_copy"
  fi
fi

# 6. Start colima at login with --save-config=false: colima rewrites colima.yaml on a plain start,
#    and install-root.sh makes that file root-owned. launchd loads the agent at the next login.
if [ "$LINK_ONLY" -eq 0 ] && [ -f "$HOME/.colima/default/colima.yaml" ]; then
  agents="$HOME/Library/LaunchAgents"
  mkdir -p "$agents"
  cmp -s "$REPO/launchd/harness.colima.plist" "$agents/harness.colima.plist" ||
    cp "$REPO/launchd/harness.colima.plist" "$agents/harness.colima.plist"
  [ ! -e "$agents/homebrew.mxcl.colima.plist" ] ||
    warn "brew services also starts colima, without --save-config=false: run brew services stop colima"
fi

# 7. Report stale root-owned sandbox files; the owner installs them with sudo ./install-root.sh.
check_out="$(mktemp)"
check_err="$(mktemp)"
trap 'rm -f "$check_out" "$check_err"' EXIT
check_status=0
bash "$REPO/install-root.sh" --check >"$check_out" 2>"$check_err" || check_status=$?
[ "$check_status" -ne 0 ] || cat "$check_out"
echo "Done. Start a new Claude Code session to load the harness."
cat "$check_err" >&2
exit "$check_status"
