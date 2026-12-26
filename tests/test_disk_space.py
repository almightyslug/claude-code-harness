"""Tests for the clean-up of stage.py: what it removes, what stays and when no session starts."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from tests.helpers import TOOLS, git_repo
from tests.stage_helpers import PLAN_REL, SPEC_REL, stage_env
from tests.test_stage_start import STAGE_DIR, StartCase, result_file, tmp_dir, writes

HOUR = 3600
# A disk of 1000 GB with 50 percent free, less the percent of each path of FAKE_DISK that exists; null breaks the disk.
RUN_WITH_FAKE_DISK = """
import json, os, runpy, shutil, sys
from types import SimpleNamespace
taken = json.loads(os.environ["FAKE_DISK"])
def disk_usage(path):
    parts = [percent for name, percent in taken.items() if os.path.lexists(name)]
    if None in parts:
        raise OSError("No space left on device")
    used = 50 + sum(parts)
    return SimpleNamespace(total=10**12, used=used * 10**10, free=(100 - used) * 10**10)
shutil.disk_usage = disk_usage
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
FAKE_DOCKER = """#!{python}
import json, os, sys
folder = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(folder, "docker-calls"), "a") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
if os.path.exists(os.path.join(folder, "docker-is-down")):
    sys.exit("Cannot connect to the Docker daemon")
images = json.load(open(os.path.join(folder, "docker-images")))
if sys.argv[1:3] == ["image", "ls"]:
    print("\\n".join(images))
if sys.argv[1:3] == ["image", "inspect"]:
    print(json.dumps(images[sys.argv[-1]]))
"""


class DiskSpaceTest(StartCase):
    def setUp(self):
        super().setUp()
        self.disk = tmp_dir(self)
        self.taken: dict[str, int] = {}
        self.install({"write": writes("plan", "result", result_file("plan"))})

    def folder_of(self, path: Path, hours: float, percent: int = 0) -> Path:
        """Make a folder with two levels below it, last changed some hours ago, that takes a part of the disk."""
        (path / "debug" / "deps").mkdir(parents=True)
        (path / "debug" / "deps" / "file").write_text("x")
        self.age(hours, path / "debug" / "deps", path / "debug", path)
        self.taken[str(path)] = percent
        return path

    def age(self, hours: float, *paths: Path) -> None:
        moment = time.time() - hours * HOUR
        for path in paths:
            os.utime(path, (moment, moment))

    def allow(self, *removable: tuple[str, int], **fields) -> None:
        rule = {"min_free_percent": 15,
                "removable": [{"path": path, "unchanged_hours": hours} for path, hours in removable], **fields}
        (self.home / ".claude" / "disk-space.json").write_text(json.dumps({str(self.repo): rule}))

    def start(self, stage: str, *extra: str) -> subprocess.CompletedProcess:
        option, value = ("--spec", SPEC_REL) if stage == "plan" else ("--plan", PLAN_REL)
        return subprocess.run(
            [sys.executable, "-c", RUN_WITH_FAKE_DISK, str(TOOLS / "stage.py"), "start", stage, option, value, *extra],
            cwd=self.repo, capture_output=True, text=True, timeout=60,
            env=stage_env(self.home, {**self.env, "FAKE_DISK": json.dumps(self.taken)}),
        )

    def test_only_an_old_folder_of_the_list_is_removed_before_the_session(self):
        old = self.folder_of(self.disk / "t_old", 3, 40)
        young = self.folder_of(self.disk / "t_young", 0.5)
        built = self.folder_of(self.disk / "t_built", 5)
        self.age(0.5, built / "debug" / "deps")
        beside = self.folder_of(self.disk / "other", 3)
        behind = self.folder_of(tmp_dir(self) / "work", 3)
        (self.disk / "t_link").symlink_to(behind)
        self.allow((f"{self.disk}/t_l*/debug", 1), (f"{self.disk}/t_*", 1), min_free_percent=50)
        done = self.start("plan")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(old.exists())
        for path in (young, built / "debug" / "deps", beside, behind / "debug"):
            self.assertTrue(path.exists(), path)
        self.assertEqual(len(self.calls()), 1)

    def test_an_old_folder_goes_also_when_much_space_is_free(self):
        old = self.folder_of(self.disk / "t_old", 3)
        self.allow((f"{self.disk}/t_*", 1))
        self.assertEqual(self.start("plan").returncode, 0)
        self.assertFalse(old.exists())

    def docker(self, **images: tuple[float, float]) -> Path:
        """Put a docker on the path; an image of `tools` has the hours since its creation and since its last tag."""
        folder = tmp_dir(self)
        program = folder / "docker"
        program.write_text(FAKE_DOCKER.format(python=sys.executable))
        program.chmod(0o755)
        now = datetime.now().astimezone()
        (folder / "docker-images").write_text(json.dumps(
            {f"tools:{tag}": [(now - timedelta(hours=age)).isoformat() for age in ages] for tag, ages in images.items()}))
        self.env["PATH"] = f"{folder}:{self.env.get('PATH', os.environ['PATH'])}"
        return folder / "docker-calls"

    def test_old_images_and_the_old_build_cache_go_before_and_after_the_stage(self):
        calls = self.docker(old=(90, 49), new=(47, 47), built_again=(90, 1))
        self.allow(docker={"images": [{"name": "tools", "unchanged_hours": 48}], "build_cache_hours": 24})
        done = self.start("plan")
        self.assertEqual(done.returncode, 0, done.stderr)
        removals = [line for line in calls.read_text().splitlines() if not line.startswith(("image ls", "image inspect"))]
        self.assertEqual(removals, ["image rm tools:old", "builder prune --all --force --filter until=24h"] * 2)

    def test_an_old_build_folder_of_the_own_repository_goes_after_the_stage(self):
        built = self.folder_of(self.repo / "target", 30)
        self.allow((str(built), 24))
        self.assertEqual(self.start("plan").returncode, 0)
        self.assertFalse(built.exists())

    def test_a_failed_clean_up_after_the_stage_leaves_its_result(self):
        self.taken[str(self.repo / "broken")] = None
        self.install({"write": {**writes("plan", "result", result_file("plan")), "broken": "x"}})
        self.allow((f"{self.disk}/t_*", 1))
        done = self.start("plan")
        self.assertEqual((done.returncode, self.state("plan")["status"]), (0, "done"), done.stderr)
        self.assertIn("did not finish: No space left on device", done.stderr)

    def test_a_docker_that_does_not_answer_stops_no_stage(self):
        calls = self.docker()
        (calls.parent / "docker-is-down").touch()
        self.allow(docker={"images": [{"name": "tools", "unchanged_hours": 48}], "build_cache_hours": 24})
        done = self.start("plan")
        self.assertEqual((done.returncode, len(self.calls())), (0, 1), done.stderr)
        self.assertIn("Cannot connect to the Docker daemon", (self.folder / "plan.log").read_text())

    def test_full_disk_refuses_the_start_and_names_what_stays(self):
        self.install({})
        own = self.folder_of(self.repo / "target", 30, 5)
        other = git_repo(tmp_dir(self))
        built = self.folder_of(other / "target", 30, 5)
        state = other / ".superpowers" / "stages" / "y" / "execution.json"
        state.parent.mkdir(parents=True)
        state.write_text(json.dumps({"status": "running", "runner_pid": os.getpid()}))
        self.folder_of(self.disk / "t_young", 0.5, 32)
        removed = self.folder_of(self.disk / "t_old", 3, 2)
        locked = self.folder_of(self.disk / "t_locked", 9)
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o700)
        self.allow((f"{self.disk}/t_*", 2), (str(own), 24), (f"{other.parent}/{other.name[:-1]}*/target", 24))
        refused = self.start("plan")
        self.assertEqual(refused.returncode, 4, refused.stdout + refused.stderr)
        self.assertEqual((self.calls(), (self.folder / "plan.json").exists()), ([], False))
        self.assertEqual([path.exists() for path in (own, built, removed)], [True, True, False])
        self.assertIn("Only 8.0 percent of the disk is free (80.0 GB), and this project needs 15 percent (150.0 GB). "
                      "Removed now: 20.0 GB. Still there from your list: ", refused.stderr)
        for item in (f"{self.disk}/t_*: 1 folder, 0.0 GB, changed in the last 2 hours",
                     f"{self.disk}/t_*: 1 folder, 0.0 GB, could not be removed",
                     f"{own}: 1 folder, 0.0 GB, a stage runs there", f"{built}: 1 folder, 0.0 GB, a stage runs there"):
            self.assertIn(item, refused.stderr)
        self.assertIn("Free 70 GB, then start the stage again.", refused.stderr)

    def test_link_in_a_listed_path_does_not_move_the_removal(self):
        outside = tmp_dir(self)
        target = self.folder_of(outside / "target", 30, 40)
        (self.disk / "srv").symlink_to(outside)
        path = f"{self.disk}/srv/target"
        self.allow((path, 24))
        refused = self.start("plan")
        self.assertEqual(refused.returncode, 4, refused.stdout + refused.stderr)
        self.assertTrue(target.exists())
        self.assertIn(f"Skipped, because a link is in the path: {path}", refused.stderr)

    def test_full_disk_after_a_plan_task_blocks_the_stage_until_space_is_free(self):
        self.put_state("plan", status="done")
        full = self.repo / "full"
        self.taken[str(full)] = 40
        self.allow()
        self.install({"write": {f"{STAGE_DIR}/driver.json": {"task": 2, "session_end": True, "tasks": {}}, "full": "x"}},
                     {"write": writes("execution", "result", result_file("execution", status="blocked"))})
        blocked = self.start("execution")
        self.assertEqual(blocked.returncode, 3, blocked.stdout + blocked.stderr)
        self.assertEqual((len(self.calls()), self.state("execution")["status"]), (1, "blocked"))
        self.assertIn("Nothing from your list is left, so something else takes the space.",
                      self.state("execution")["reason"])
        full.unlink()
        again = self.start("execution")
        self.assertEqual(len(self.calls()), 2, again.stdout + again.stderr)
        self.assertNotIn("takes the space", self.state("execution")["reason"] or "")

    def test_defect_in_the_list_stops_the_command_and_removes_nothing(self):
        old = self.folder_of(self.disk / "t_old", 3, 40)
        for field, value in (("max_age", 3), ("min_free_percent", 51),
                             ("docker", {"images": [{"name": "--force", "unchanged_hours": 1}], "build_cache_hours": 1})):
            with self.subTest(field=field):
                self.allow((f"{self.disk}/t_*", 1), **{field: value})
                refused = self.start("plan")
                self.assertEqual(refused.returncode, 4, refused.stdout + refused.stderr)
                self.assertIn(field, refused.stderr)
                self.assertEqual((old.exists(), self.calls()), (True, []))


if __name__ == "__main__":
    unittest.main()
