# Personal layer

This folder holds the choices of one user: settings, a language file, managed settings and launch agents.
Git of this repository ignores everything here except this file and the `*.example` files.
Keep the folder in a private repository of your own.

## Folders

- `claude/`: laid over `claude/` of the repository into `~/.claude`. `settings.json` is merged with the harness `settings.json`. Every other file is copied to the same path. `practices-exceptions.json` names the analyzers that `practices-check.py` does not ask of a repository, each with a reason.
- `root/`: `managed-settings.json`, `managed-settings.d/*.json` and `colima-mounts.yaml`. `sudo ./install-root.sh` installs them.
- `launchd/`: `*.plist` files. `install.sh` copies them to `~/Library/LaunchAgents/`.

A top-level entry other than `README.md`, `claude/`, `root/` and `launchd/` is not read.

## First step

```bash
cp personal/claude/settings.json.example personal/claude/settings.json
./install.sh
```

## Merge rules of `settings.json`

- Objects merge key by key.
- A personal scalar replaces the harness value.
- A personal array is appended to the harness array. An item that is already there is not added again.
- A personal file cannot remove an array item of the harness.
- `__HOME__` is replaced by the home folder.

## Undo

Delete the personal file and run `./install.sh` again. It removes the copy and writes `settings.json` again.
