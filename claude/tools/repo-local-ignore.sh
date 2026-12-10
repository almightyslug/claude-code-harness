#!/usr/bin/env bash
# Keep a per-clone file out of the commit history without touching .gitignore.
# .git/info/exclude is local to the clone and is itself never committed, so
# neither the file nor the ignore rule can reach a commit or a PR.
#
# Usage: repo-local-ignore.sh <path> [<path> ...]
set -euo pipefail

root="$(git rev-parse --show-toplevel)"
exclude="${root}/.git/info/exclude"
mkdir -p "$(dirname "${exclude}")"
touch "${exclude}"

for p in "$@"; do
	rel="${p#"${root}/"}"
	if grep -qxF "${rel}" "${exclude}"; then
		echo "already excluded: ${rel}"
	else
		printf '%s\n' "${rel}" >>"${exclude}"
		echo "excluded (clone-local): ${rel}"
	fi
done

echo "rules live in ${exclude} — not tracked, not committed"
