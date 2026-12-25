# Personal layer

This folder holds the choices of one user: settings, a language file, managed settings and launch agents.
Git of this repository ignores everything here except this file and the `*.example` files.
Keep the folder in a private repository of your own.

## Folders

- `claude/`: laid over `claude/` of the repository into `~/.claude`. `settings.json` is merged with the harness `settings.json`. Every other file is copied to the same path. `practices-exceptions.json` names the analyzers that `practices-check.py` does not ask of a repository, each with a reason. `disk-space.json` names the folders that `stage.py` may remove, as the next section says.
- `root/`: `managed-settings.json`, `managed-settings.d/*.json` and `colima-mounts.yaml`. `sudo ./install-root.sh` installs them.
- `launchd/`: `*.plist` files. `install.sh` copies them to `~/Library/LaunchAgents/`.

A top-level entry other than `README.md`, `claude/`, `root/` and `launchd/` is not read.

## Free disk space

`stage.py` reads `~/.claude/disk-space.json` before it starts or resumes a stage and before the session of each next plan task. When less than `min_free_percent` of the disk is free, it removes the folders of `removable`, in the order of the list and the oldest first, until enough is free. When this is not enough, no session starts, and the text names what takes the space.

- A key is a folder. Its rule holds for each repository in this folder, and the longest key counts. A repository with no key has no check.
- `min_free_percent` is a whole number from 1 to 50.
- `path` starts with `/` or `~/` and names folders. `*` stands for any text inside one name of the path. Everything in a folder that the path names is deleted, so name only folders that a test or a build makes again.
- `unchanged_hours`, a whole number from 1 to 720, is the time since the last change of the folder and of the folders in the two levels below it. A folder changes when an entry in it is added or removed. A run that only reads a build folder, and a build that writes only deeper, such as in `target/<triple>/debug/deps`, do not count as a change, so choose a time that is longer than a break in the work.
- A folder of a working copy where a stage runs stays.
- A path with a symbolic link in it is skipped, and the text of a stop names it. Permitted are the links `/tmp`, `/var` and `/etc` of macOS and a link in the path of the home folder.

`disk-space.json.example` shows the format. Each field is required, and a file with a defect stops the start of a stage. The hooks deny an agent each write of the installed file: edit `personal/claude/disk-space.json` and run `./install.sh`.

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
