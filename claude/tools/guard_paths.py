"""The paths that guard the owner's approval."""
from __future__ import annotations

from pathlib import PurePosixPath

GUARD_DIRS = {"hooks", ".github", "install_root", "install_home"}
GUARD_NAMES = {
    "settings.json", "settings.local.json", "install.sh", "stage.py", "deferred.py",
    "guard_paths.py", "task_driver.py", "task_accept.py", "report.py", "short-path.py", "short-path.toml",
    "_findings_log.py", "_settled.py", "_task_settle.py", "plan-check.mjs", "todo-check.mjs", "install-root.sh",
    "managed-settings.json", "colima-mounts.yaml", "threat_model.py", "_accepted_limits.py", "profile_check.py",
    "_assessment.py", "_debt_list.py", "_proposals.py", "spec_steps.py", "_stage_questions.py",
    "_plan_update.py", "_disk_space.py",
}


def is_guard(path: str) -> bool:
    """Return true when a folder of the POSIX path is in GUARD_DIRS or the file name is in GUARD_NAMES."""
    parts = PurePosixPath(path).parts
    return bool(GUARD_DIRS & set(parts[:-1])) or parts[-1] in GUARD_NAMES
