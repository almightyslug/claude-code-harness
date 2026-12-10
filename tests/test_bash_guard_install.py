from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from tests.helpers import hook_json, run_hook, temp_home

REPLACE = "bash_guard: this command replaces the guards in ~/.claude with the files of the repository"


class BashGuardInstallTest(unittest.TestCase):
    """Session "A" has no focus contract and no stage grant. H holds install.sh and claude/hooks; P holds install.sh only."""

    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        base = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, base, ignore_errors=True)
        self.h = base / "H"
        self.p = base / "P"
        (self.h / "claude" / "hooks").mkdir(parents=True)
        self.p.mkdir()
        for folder in (self.h, self.p):
            (folder / "install.sh").write_text("#!/bin/sh\n")

    def call(self, command: str, cwd: Path, event: str = "PreToolUse") -> dict:
        payload = {
            "hook_event_name": event,
            "session_id": "A",
            "cwd": str(cwd),
            "tool_name": "Bash",
            "tool_input": {"command": command},
        }
        return hook_json(run_hook("bash_guard.py", payload, self.home))

    def assert_ask(self, out: dict, reason: str) -> None:
        spec = out["hookSpecificOutput"]
        self.assertEqual(spec["permissionDecision"], "ask")
        self.assertEqual(spec["permissionDecisionReason"], reason)

    def test_installer_asks_every_run(self):
        self.assert_ask(self.call("./install.sh", self.h), REPLACE)
        self.call("./install.sh", self.h, event="PostToolUse")
        self.assert_ask(self.call("./install.sh", self.h), REPLACE)

    def test_installer_forms(self):
        for command in (
            f"bash {self.h}/install.sh --no-plugins",
            f"cd {self.h} && ./install.sh",
            f'sh -c "{self.h}/install.sh"',
            f"V=1; {self.h}/install.sh",
        ):
            with self.subTest(command=command):
                self.assert_ask(self.call(command, self.p), REPLACE)

    def test_installer_context_forms(self):
        h2 = self.home / "H2"
        (h2 / "claude" / "hooks").mkdir(parents=True)
        (h2 / "install.sh").write_text("#!/bin/sh\n")
        for command in (
            "~/H2/install.sh",
            "$HOME/H2/install.sh",
            f'D={self.h}; cd "$D" && ./install.sh',
            f"pushd {self.h} && ./install.sh",
            f"cd - && {self.h}/install.sh",
            f"echo $(cd {self.h} && ./install.sh)",
            f"echo `{self.h}/install.sh`",
            "$UNSET/install.sh",
        ):
            with self.subTest(command=command):
                self.assert_ask(self.call(command, self.p), REPLACE)

    def test_installer_nested_unknown_folder(self):
        for leave in ("cd -", "popd"):
            for nested in ("echo $(./install.sh)", "echo `./install.sh`", "sh -c './install.sh --no-plugins'"):
                command = f"{leave} && {nested}"
                with self.subTest(command=command):
                    self.assert_ask(self.call(command, self.p), REPLACE)

    def test_installer_launcher_forms(self):
        for command in (
            f". {self.h}/install.sh",
            f"source {self.h}/install.sh",
            f"exec {self.h}/install.sh",
            f"nohup {self.h}/install.sh",
            f"time {self.h}/install.sh",
            f"timeout 60 {self.h}/install.sh",
            f"cat {self.h}/install.sh | bash",
            f"cat {self.h}/install.sh | sh",
            f"bash < {self.h}/install.sh",
            f"bash -o pipefail {self.h}/install.sh",
        ):
            with self.subTest(command=command):
                self.assert_ask(self.call(command, self.p), REPLACE)

    def test_readers_pass(self):
        for reader in ("cat", "less", "head", "tail", "grep x", "diff", "wc", "git add"):
            command = f"{reader} {self.h}/install.sh"
            with self.subTest(command=command):
                self.assertEqual(self.call(command, self.p), {})

    def test_link_only_reason(self):
        self.assert_ask(
            self.call(f"{self.h}/install.sh --link-only --link /tmp/cfg", self.p),
            "bash_guard: this command links ~/.claude, guards included, into /tmp/cfg; "
            "approve only if /tmp/cfg is a config folder of yours.",
        )
        self.assert_ask(
            self.call(f"{self.h}/install.sh --link-only --link /tmp/a --link /tmp/b", self.p),
            "bash_guard: this command links ~/.claude, guards included, into /tmp/a, /tmp/b; "
            "approve only if /tmp/a, /tmp/b is a config folder of yours.",
        )

    def test_other_installers_pass(self):
        self.assertEqual(self.call("./install.sh", self.p), {})
        self.assertEqual(self.call(f"cat {self.h}/install.sh", self.p), {})

    def test_grant_passes_installer(self):
        grants = self.home / ".claude" / "state" / "stage-grants"
        grants.mkdir(parents=True)
        (grants / "A").write_text("")
        self.assertEqual(self.call("./install.sh", self.h), {})
