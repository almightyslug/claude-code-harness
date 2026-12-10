from __future__ import annotations

import hashlib
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.helpers import git_repo, hook_json, run_hook, temp_home

KILL_TEXT = (
    "the kill switch is for the owner. To switch the guards off, the owner runs: "
    "touch ~/.claude/harness.off"
)
MARKS_TEXT = "approval marks are written by the hooks only"


def named_text(matched: str) -> str:
    return (
        "this command names a protected path of the harness (" + matched + "). "
        "Every Bash command that names it is denied, also a search, a listing or a commit message. "
        "Search with the Grep tool, and write the commit message without the path."
    )


class KillSwitchTest(unittest.TestCase):
    """Temp home, git repo, session A without a focus contract, TMPDIR in a temp folder."""

    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        self.tmpdir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmpdir, ignore_errors=True)
        git_repo(self.repo)

    def bash(self, command: str) -> dict:
        payload = {
            "hook_event_name": "PreToolUse",
            "session_id": "A",
            "cwd": str(self.repo),
            "tool_name": "Bash",
            "tool_input": {"command": command},
        }
        # The repo lives under the default TMPDIR, which the guard treats as a safe location.
        cp = run_hook("bash_guard.py", payload, self.home, env={"TMPDIR": str(self.tmpdir)})
        return hook_json(cp)

    def write(self, file_path: str) -> dict:
        payload = {
            "hook_event_name": "PreToolUse",
            "session_id": "A",
            "cwd": str(self.repo),
            "tool_name": "Write",
            "tool_input": {"file_path": file_path, "content": "x"},
        }
        return hook_json(run_hook("config_gate.py", payload, self.home))

    def write_session_mark(self) -> None:
        digest = hashlib.sha1(str(self.repo).encode()).hexdigest()[:12]
        folder = self.home / ".claude" / "state" / "config-gate"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"A__{digest}").write_text(str(self.repo) + "\n")

    def write_grant(self) -> None:
        folder = self.home / ".claude" / "state" / "stage-grants"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "A").touch()

    def assert_decision(self, out: dict, kind: str, reason: str) -> None:
        spec = out["hookSpecificOutput"]
        self.assertEqual((spec["permissionDecision"], spec["permissionDecisionReason"]), (kind, reason))

    def assert_rows(self, rows: list[tuple[str, str | None]]) -> None:
        for command, text in rows:
            with self.subTest(command=command):
                out = self.bash(command)
                if text is None:
                    self.assertEqual(out, {})
                else:
                    self.assert_decision(out, "deny", "bash_guard: " + text)

    def test_raw_text_rows(self):
        self.assert_rows([
            ("grep -rn harness.off ~/.claude/hooks", named_text("harness.off")),
            ("ls ~/.claude/state/stage-grants", named_text("state/stage-grants")),
            ('git commit -m "Close state/config-gate"', named_text("state/config-gate")),
            ("touch ~/.claude/harness.off", KILL_TEXT),
            ("cp x ~/.claude/state/stage-grants/A", MARKS_TEXT),
            ("grep -rn HARNESS.OFF ~/.claude/hooks", named_text("HARNESS.OFF")),
            ("ls ~/.claude/State/Config-Gate", named_text("State/Config-Gate")),
            ('git commit -m "Close STATE/stage-GRANTS"', named_text("STATE/stage-GRANTS")),
            ("touch ~/.claude/Harness.Off", KILL_TEXT),
            ("cp x ~/.claude/State/Stage-Grants/A", MARKS_TEXT),
        ])

    def test_parser_resolved_writes(self):
        self.assert_rows([
            ("cd ~/.claude && touch harness.o''ff", KILL_TEXT),
            ("rm -rf ~/.claude/state", MARKS_TEXT),
            ("mv ~/.claude /tmp/c", KILL_TEXT),
            ("cd ~/.claude/state && cp /tmp/x config-gate/A", MARKS_TEXT),
            ("cd ~/.claude && touch HARNESS.o''ff", KILL_TEXT),
            ("mv ~/.CLAUDE /tmp/c", KILL_TEXT),
            ("cd ~/.claude/State && cp /tmp/x Config-Gate/A", MARKS_TEXT),
        ])

    def test_grant_does_not_lift(self):
        self.write_grant()
        self.write_session_mark()
        self.assert_rows([("touch ~/.claude/harness.off", KILL_TEXT)])

    def test_config_gate_rows(self):
        (self.home / "link").symlink_to(self.home / ".claude")
        rows = [
            (f"{self.home}/.claude/harness.off", KILL_TEXT),
            (f"{self.home}/.claude/state/config-gate/A__x", MARKS_TEXT),
            (f"{self.home}/link/harness.off", KILL_TEXT),
            (f"{self.home}/.claude/HARNESS.OFF", KILL_TEXT),
            (f"{self.home}/.claude/State/Config-Gate/A__x", MARKS_TEXT),
        ]
        for granted in (False, True):
            if granted:
                self.write_grant()
                self.write_session_mark()
            for file_path, text in rows:
                with self.subTest(file_path=file_path, granted=granted):
                    self.assert_decision(self.write(file_path), "deny", "config_gate: " + text)

    def test_copy_destinations(self):
        self.assertEqual(self.bash("cp x ~/"), {})
        spec = self.bash("cp x ~/.claude/")["hookSpecificOutput"]
        self.assertEqual(spec["permissionDecision"], "ask")
        self.assertTrue(spec["permissionDecisionReason"].startswith(
            "bash_guard: this command writes agent configuration"))
        self.assert_rows([
            ("rsync -a src/ ~/.claude/", KILL_TEXT),
            ("cp -R src/. ~/.claude/state", MARKS_TEXT),
        ])

    def test_pattern_targets(self):
        rows = [
            ("cp /tmp/kx/* ~/.claude/", KILL_TEXT),
            ("cp /tmp/kx/harness.of? ~/.claude/", KILL_TEXT),
            ("cp -R /tmp/kx/* ~/.claude/", KILL_TEXT),
            ("touch ~/.claude/harness.{off,x}", KILL_TEXT),
            ('cp "$SRC" ~/.claude/', KILL_TEXT),
            ("cp /tmp/kx/* ~/.claude/state/config-gate/", MARKS_TEXT),
            ("cp /tmp/*.txt .", None),
            ("cp '/tmp/kx/*' /tmp/out/", None),
            ("cp /tmp/kx/HARNESS.OF? ~/.claude/", KILL_TEXT),
            ("cp /tmp/kx/* ~/.CLAUDE/", KILL_TEXT),
            ("touch ~/.claude/HARNESS.{OFF,x}", KILL_TEXT),
            ("cp /tmp/kx/* ~/.claude/State/Config-Gate/", MARKS_TEXT),
        ]
        self.assert_rows(rows)
        self.write_session_mark()
        self.assert_rows(rows)

    def test_deep_brace_nesting_denied(self):
        nested = "{," * 1000 + "}" * 1000
        self.assert_rows([("touch ~/.claude/harness.o''ff" + nested, KILL_TEXT)])

    def test_resolved_copy_sources(self):
        self.assert_rows([
            ("cp $TMPDIR/x .", None),
            ("cp $HOME/x .", None),
            ('cp "$UNSET_VAR_X" ~/.claude/', KILL_TEXT),
            ("cp $(echo x) ~/.claude/", KILL_TEXT),
        ])

    def test_raw_text_denied_when_resolution_raises(self):
        # A NUL character makes os.path.realpath raise ValueError during target resolution.
        self.assert_rows([("touch ~/.claude/harness.off\x00", named_text("harness.off"))])

    def test_protected_names_in_any_folder(self):
        self.assert_rows([
            ("pushd ~/.claude && touch harness.o''ff", KILL_TEXT),
            ("pushd ~/.claude/state && touch config-g''ate/A", MARKS_TEXT),
            ("ln -s ~/.claude $TMPDIR/L && touch $TMPDIR/L/harness.o''ff", KILL_TEXT),
            ("ln -s ~/.claude/state $TMPDIR/S && touch $TMPDIR/S/stage-gr''ants/A", MARKS_TEXT),
            ("ln -s ~/.claude/harness.o''ff $TMPDIR/K && touch $TMPDIR/K", KILL_TEXT),
            ("ln -s ~/.claude/state/config-g''ate $TMPDIR/M && touch $TMPDIR/M/A__x", MARKS_TEXT),
            ('cd "$(echo ~/.claude)" && touch harness.o\'\'ff', KILL_TEXT),
            ('cd "$(echo ~/.claude/state)" && touch Config-G\'\'ate/A', MARKS_TEXT),
            ("touch /tmp/config-gate", MARKS_TEXT),
            ('cd "$(echo /tmp)" && touch notes.txt', None),
        ])

    def test_popd_makes_the_folder_unknown(self):
        spec = self.bash("cd ~/.claude/hooks && pushd /tmp && popd && touch x.py")["hookSpecificOutput"]
        self.assertEqual(spec["permissionDecision"], "ask")
        self.assertIn("(a path the guard cannot resolve)", spec["permissionDecisionReason"])

    def test_unrelated_commands_pass(self):
        self.assert_rows([
            ("ls ~/.claude/state", None),
            ("echo x > /tmp/kill-switch-test", None),
        ])

    def test_switched_off_hooks_pass(self):
        (self.home / ".claude" / "harness.off").touch()
        self.assert_rows([("touch ~/.claude/harness.off", None)])


if __name__ == "__main__":
    unittest.main()
