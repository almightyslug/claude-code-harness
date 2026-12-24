from __future__ import annotations

import json
import unittest

from tests.helpers import HookCase, bash_guard_output

STAGE = {"HARNESS_STAGE_SESSION": "1"}


class BashGuardWritesTest(HookCase):
    def setUp(self):
        super().setUp()
        self.focus = self.repo / ".claude" / "focus" / "A.json"
        self.focus.parent.mkdir(parents=True)
        self.set_focus(["src/a.py"], [])

    def set_focus(self, files: list[str], added: list[str]) -> None:
        widened = [{"path": path, "reason": "r"} for path in added]
        self.focus.write_text(json.dumps({"symptom": "s", "task": "t", "files": files, "widened": widened}))

    def call(self, command: str, env: dict | None = None) -> dict:
        # The repo lives under the default TMPDIR, which the guard treats as a safe location.
        return bash_guard_output(command, self.repo, self.home, {"TMPDIR": str(self.tmpdir), **(env or {})})

    def decision(self, out: dict) -> tuple[str, str]:
        spec = out["hookSpecificOutput"]
        return spec["permissionDecision"], spec["permissionDecisionReason"]

    def test_sed_inplace_outside_focus_denied(self):
        decision, reason = self.decision(self.call("sed -i '' 's/a/b/' src/other.py"))
        self.assertEqual(decision, "deny")
        self.assertIn(".claude/focus/A.json", reason)

    def test_added_file_opens_only_by_its_plain_name(self):
        rows = [
            (".githu[b]/ci.yml", "touch .githu[b]/ci.yml", ".githu[b]/ci.yml"),
            ("x,.github/ci.yml", "touch {a/../x,.github/workflows}/../ci.yml",
             "{a/../x,.github/workflows}/../ci.yml"),
            (".githu", "touch .githu(b)/ci.yml", ".githu(b)/ci.yml"),
        ]
        for added, command, word in rows:
            with self.subTest(command=command):
                self.set_focus(["src/a.py"], [added])
                decision, reason = self.decision(self.call(command, STAGE))
                self.assertEqual(decision, "deny")
                self.assertTrue(reason.startswith(f"bash_guard: {word} is not one plain name for the shell"), reason)

    def test_files_of_the_task_and_build_folders_pass(self):
        self.set_focus(["src/*.py"], ["tests/w.py"])
        for command in ("touch tests/w.py", "sed -i '' s/a/b/ src/*.py", "rm -rf dist"):
            with self.subTest(command=command):
                self.assertEqual(self.call(command), {})

    def test_unknown_target_naming_protected_path_asks(self):
        command = "python3 -c \"import os; open(os.path.expanduser('~/.claude/x'),'w')\""
        self.assertEqual(self.decision(self.call(command))[0], "ask")

    def test_unknown_target_before_a_read_of_a_protected_path_passes(self):
        self.focus.unlink()
        command = (
            "N=$(node num.mjs | tail -1); cat > \"src/$N-x.md\" <<'EOF'\ntext\nEOF\n"
            "grep -n x ~/.claude/workflow/models.json | head"
        )
        self.assertEqual(self.call(command), {})

    def test_harness_mjs_add_counts_as_config_write(self):
        command = "node ~/.claude/tools/harness.mjs add --kind memory note"
        self.assertEqual(self.decision(self.call(command))[0], "ask")

    def test_write_to_the_record_of_owner_approvals_asks_under_a_grant(self):
        self.focus.unlink()
        record = self.repo / ".superpowers" / "stages" / "c" / "spec.json"
        record.parent.mkdir(parents=True)
        record.write_text("{}")
        grants = self.home / ".claude" / "state" / "stage-grants"
        grants.mkdir(parents=True)
        (grants / "A").write_text("")
        self.assertEqual(self.decision(self.call("echo x > .superpowers/stages/c/spec.json"))[0], "ask")


if __name__ == "__main__":
    unittest.main()
