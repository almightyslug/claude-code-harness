# Shell practices

Read with `common.md`. This file gives the shell form of its rules where the form differs.

- Style standard: the Google Shell Style Guide.
- Linter: `shellcheck` on each shell file.

## Errors and quoting

- `shellcheck` finds an unquoted expansion (`SC2086`), an unquoted command substitution (`SC2046`), `$*` where `"$@"` is needed (`SC2048`), a `cd` with no exit on failure (`SC2164`), `local` that hides the exit status of a command substitution (`SC2155`) and `read` with no `-r` (`SC2162`).
- A script starts with `set -euo pipefail`.

Bad: `#!/usr/bin/env bash` and no `set` line
Good: `#!/usr/bin/env bash`, then `set -euo pipefail`

## Commands and input

- Arguments go in an array. Never give input to `eval` or to `bash -c`.
- Put `--` before a path from input.

Bad: `eval "git log $args"`
Good: `git log "${args[@]}"`

Bad: `rm -rf "$dir/$name"`
Good: `[[ "$name" != */* && -n "$name" ]] || exit 1; rm -rf -- "${dir:?}/$name"`

## Secrets

- A secret goes through the environment or a file, never on the command line, where `ps` shows it.

Bad: `curl -H "Authorization: Bearer $TOKEN" "$url"`
Good: `curl -H @"$header_file" "$url"` (the file has mode `600`)

## Files and concurrency

- A temporary file comes from `mktemp`, and a `trap` removes it on exit.
- A file that is replaced as a whole is written next to the target and moved into place with `mv -f`.
- A lock is a `mkdir`, which fails when the folder exists, or `flock`.

Bad: `tmp=/tmp/out.txt`
Good: `tmp="$(mktemp)"; trap 'rm -f "$tmp"' EXIT`

Bad: `generate > "$target"`
Good: `generate > "$target.tmp.$$" && mv -f "$target.tmp.$$" "$target"`

Bad: `[[ -e "$lock" ]] || touch "$lock"`
Good: `mkdir "$lock" 2>/dev/null || { echo "busy" >&2; exit 1; }`

## Resources and errors

- Every network call has a timeout and fails on an HTTP error.

Bad: `curl -s "$url"`
Good: `curl --fail --silent --show-error --max-time 30 "$url"`
