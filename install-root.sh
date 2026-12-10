#!/usr/bin/env bash
# Install the root-owned sandbox files from personal/root: the managed settings of Claude Code and the colima mounts.
# Usage: sudo ./install-root.sh    (shows a diff and asks before each install)
#        ./install-root.sh --check (any user, writes nothing; exit 3 when a file is stale)
# HARNESS_ROOT_PREFIX=<folder> puts the managed settings under <folder> and skips the root checks and chown.
# With it, HARNESS_ROOT_UID=<uid> sets the owner that counts as root (default: the effective user).
set -euo pipefail

mode=install
if [ "${1:-}" = --check ]; then
  mode=check
fi
script_dir="$(cd -- "$(dirname -- "$0")" && pwd)"

if [ "$(uname -s)" != Darwin ]; then
  [ "$mode" = check ] || echo "install-root.sh: macOS only, nothing installed."
  exit 0
fi

run_as=""
if [ "$mode" = install ] && [ -z "${HARNESS_ROOT_PREFIX:-}" ]; then
  if [ "$(id -u)" != 0 ]; then
    echo "install-root.sh: run it with sudo" >&2
    exit 2
  fi
  if [ -z "${SUDO_USER:-}" ] || [ "$SUDO_USER" = root ]; then
    echo "install-root.sh: run it with sudo from your own account" >&2
    exit 2
  fi
  run_as="$SUDO_USER"
fi

# The root-owned, empty pycache_prefix keeps root from loading bytecode that a user could plant.
exec /usr/bin/python3 -I -B -X pycache_prefix=/var/empty "$script_dir/install_root/main.py" "$mode" "$script_dir" "$run_as"
