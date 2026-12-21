<!-- describes: claude/hooks/ -->
- store of deferred irreversible commands: `claude/hooks/_deferred.py`
- classification of a Bash command as ordinary, a rule violation or irreversible: `claude/hooks/_destructive.py`
- denial of a compound Bash command that holds a sandbox-excluded program: `claude/hooks/_excluded.py`
- loader and queries for the workflow models file: `claude/hooks/_models.py`
- shared path helpers for the focus and config-gate hooks, the protected files that only the owner opens and the denial texts of the focus: `claude/hooks/_paths.py`
- harness paths that only the owner or the hooks write, and the denial texts: `claude/hooks/_protect.py`
- shared report schemas, validator and injection scan, and the record of refused reports: `claude/hooks/_reports.py`
- secret and personal text scan of the lines of a git commit: `claude/hooks/_secrets.py`
- shell command parser for the Bash guard: `claude/hooks/_shell.py`
