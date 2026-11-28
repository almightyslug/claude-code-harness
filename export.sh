#!/usr/bin/env bash
# Copy the shared part of ~/.claude into ./claude, without machine-local config.
# The live ~/.claude is only read, never changed.
# Absolute home paths become __HOME__; install.sh puts the real $HOME back.
set -euo pipefail

SRC="${CLAUDE_SRC:-$HOME/.claude}"
REPO="$(cd "$(dirname "$0")" && pwd)"
DST="$REPO/claude"

rm -rf "$DST"
mkdir -p "$DST"

copy() { # copy <relative path> from SRC to DST
  mkdir -p "$DST/$(dirname "$1")"
  cp -R "$SRC/$1" "$DST/$1"
}

# Global instructions and small top-level files.
for f in CLAUDE.md RTK.md RULES.md STYLE.md WORKFLOW.md statusline-command.sh skills-lock.json; do
  copy "$f"
done
copy workflow
copy practices

# Hooks and tools. md2adf.py and wiki-md2conf.py are machine-local.
copy hooks
rm -rf "$DST/hooks/__pycache__"
mkdir -p "$DST/tools"
for f in "$SRC"/tools/*; do
  [ -f "$f" ] || continue
  case "$(basename "$f")" in
    md2adf.py|wiki-md2conf.py) ;;
    *) cp "$f" "$DST/tools/" ;;
  esac
done

# Skills. synced/ (account-synced) and the local-only skills stay behind.
for s in contract edge-cases focus refine ux-spec-review impeccable; do copy "skills/$s"; done
cp -RL "$SRC/skills/security-audit" "$DST/skills/security-audit"   # resolve the symlink into ~/.agents
copy .agents/skills

# Sub-agents. The impeccable skill spawns its own reviewers from here.
copy agents

# Continual harness: global entries only. Project entries and the rollback log stay behind.
mkdir -p "$DST/harness/global"
cp "$SRC/harness/global/state.json" "$DST/harness/global/state.json"

# Quality gates: the hook stays, the per-repository configs are machine-local.
mkdir -p "$DST/gates"

# settings.json: drop telemetry, extra directories, machine hooks and the machine description of auto mode.
python3 - "$SRC/settings.json" "$DST/settings.json" <<'PY'
import json, sys
src, dst = sys.argv[1], sys.argv[2]
s = json.load(open(src))

env = s.get("env", {})
for k in list(env):
    if k.startswith("OTEL_") or k == "CLAUDE_CODE_ENABLE_TELEMETRY":
        del env[k]

s.get("permissions", {}).pop("additionalDirectories", None)
# install.sh keeps the live value of this machine.
s.get("autoMode", {}).pop("environment", None)
# Emdash writes machine-local hooks that post to its own local port.
for event, groups in list(s.get("hooks", {}).items()):
    groups = [g for g in groups if not any("EMDASH_HOOK" in h.get("command", "") for h in g.get("hooks", []))]
    if groups:
        s["hooks"][event] = groups
    else:
        del s["hooks"][event]

json.dump(s, open(dst, "w"), indent=2, ensure_ascii=False)
open(dst, "a").write("\n")
PY

# Replace the absolute home path in every text file.
grep -rlI --null "$HOME" "$DST" | xargs -0 sed -i '' -e "s#$HOME#__HOME__#g" 2>/dev/null || true

# Fail if telemetry, a key or personal text is left. public-scan.py reads ~/.claude/local/public-deny.txt.
if grep -rIniE 'otel_|bearer [a-z0-9]{16}' "$DST/settings.json" "$DST/hooks" "$DST/tools" "$DST/skills" "$DST/harness"; then
  echo "export.sh: telemetry or a bearer token is left in the copy (see lines above)" >&2
  exit 1
fi
if ! python3 "$DST/tools/public-scan.py" tree "$DST"; then
  echo "export.sh: a key or personal text is left in the copy (see lines above)" >&2
  exit 1
fi
echo "Exported to $DST"
