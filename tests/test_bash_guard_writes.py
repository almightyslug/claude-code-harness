from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.helpers import git_repo, hook_json, run_hook, temp_home
from tests.test_focus import (
    STAGE, STAGE_DECIDES, STAGE_DENIAL, check_stage_denials, check_unreadable_focus, link,
)

PLAIN_NAME_DENIAL = (
    "{word} is not one plain name for the shell, so this command can change other files. "
    "Write the command again with the plain name of each file: letters, digits and . _ / - + @, in quotes for a "
    "space. Change a file whose real name holds another character with the Edit or Write tool."
)
CONTRACT_DENIAL = (
    "{path} is outside the focus contract. Focus files: src/a.py. Symptom: s. "
    "Write the finding as one line in PARKED.md and continue inside the focus. "
    "Only the user can widen the focus: ask, and after an explicit yes add the path to .claude/focus/A.json."
)


class BashGuardWritesTest(unittest.TestCase):
    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        self.tmpdir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmpdir, ignore_errors=True)
        git_repo(self.repo)
        focus_dir = self.repo / ".claude" / "focus"
        focus_dir.mkdir(parents=True)
        (focus_dir / "A.json").write_text(json.dumps(
            {"symptom": "s", "task": "t", "files": ["src/a.py"]}))

    def call(self, command: str, event: str = "PreToolUse", session: str = "A") -> dict:
        payload = {
            "hook_event_name": event,
            "session_id": session,
            "cwd": str(self.repo),
            "tool_name": "Bash",
            "tool_input": {"command": command},
        }
        # The repo lives under the default TMPDIR, which the guard treats as a safe location.
        cp = run_hook("bash_guard.py", payload, self.home, env={"TMPDIR": str(self.tmpdir)})
        return hook_json(cp)

    def decision(self, out: dict) -> tuple[str, str]:
        spec = out["hookSpecificOutput"]
        return spec["permissionDecision"], spec["permissionDecisionReason"]

    def test_git_add_all_denied_with_reason(self):
        decision, reason = self.decision(self.call("git add -A"))
        self.assertEqual(decision, "deny")
        self.assertIn("Stage explicit paths", reason)

    def test_redirect_into_claude_home_asks_once(self):
        command = "echo x > ~/.claude/settings.json"
        self.assertEqual(self.decision(self.call(command))[0], "ask")
        self.call(command, event="PostToolUse")
        self.assertEqual(self.call(command), {})

    def test_sed_inplace_outside_focus_denied(self):
        decision, reason = self.decision(self.call("sed -i '' 's/a/b/' src/other.py"))
        self.assertEqual(decision, "deny")
        self.assertIn(".claude/focus/A.json", reason)

    def sed_denial(self, rel: str, env: dict | None) -> str:
        return self.denial(f"sed -i '' 's/a/b/' {rel}", env)

    def denial(self, command: str, env: dict | None) -> str:
        payload = {"hook_event_name": "PreToolUse", "session_id": "A", "cwd": str(self.repo),
                   "tool_name": "Bash", "tool_input": {"command": command}}
        cp = run_hook("bash_guard.py", payload, self.home, env={"TMPDIR": str(self.tmpdir), **(env or {})})
        out = hook_json(cp)
        self.assertNotEqual(out, {}, "the write passed")
        decision, reason = self.decision(out)
        self.assertEqual((decision, reason[:len("bash_guard: ")]), ("deny", "bash_guard: "))
        return reason[len("bash_guard: "):]

    def test_stage_denial_of_a_bash_write_says_who_decides(self):
        check_stage_denials(self, self.repo, self.sed_denial)

    def test_bash_write_with_an_unreadable_focus_is_denied(self):
        check_unreadable_focus(self, self.repo, self.sed_denial)

    def set_focus(self, files: list[str], added: list[str]) -> None:
        widened = [{"path": path, "reason": "r"} for path in added]
        (self.repo / ".claude" / "focus" / "A.json").write_text(json.dumps(
            {"symptom": "s", "task": "t", "files": files, "widened": widened}))

    def test_added_file_opens_only_by_its_plain_name(self):
        rows = [(path, f"touch {path}", path) for path in (
            ".githu[b]/ci.yml", ".github/*.yml", ".github/c?.yml", ".github/{ci,x}.yml", "src/{b,c}.py",
            "src/w^x.py", "^w.py", "src/w#", "src/w~x.py", "=w.py", "src/w=x.py", "src/w!.py", "src/w%.py",
        )] + [(".githu", f"touch {word}", word) for word in (
            ".githu(b)/ci.yml", ".githu(b|c)/ci.yml", ".githu<->/ci.yml", ".githu<1-9>", "'.githu'(b)/ci.yml",
            ".git'hu'<->/ci.yml",
        )] + [
            (".githu", "echo x > .githu(b)/ci.yml", ".githu(b)/ci.yml"),
            (".githu", "dd if=src/a.py of=.githu(b)/ci.yml", ".githu(b)/ci.yml"),
            (".githu", "bash -c 'touch .githu(b)/ci.yml'", ".githu(b)/ci.yml"),
            (".githu/ci.yml", "cd .githu(b) && touch ci.yml", ".githu(b)/ci.yml"),
            (".githu/ci.yml", "cd .githu<-> && touch ci.yml", ".githu<->/ci.yml"),
            (".githu[b]/ci.yml", "cd .githu[b] && touch ci.yml", ".githu[b]/ci.yml"),
            ("tests/w.py", "cd tests src && touch w.py", "tests src/w.py"),
            ("x,.github/ci.yml}", "touch {a/../x,.github/ci.yml}", "{a/../x,.github/ci.yml}"),
            ("x,.github/ci.yml", "touch {a/../x,.github/workflows}/../ci.yml",
             "{a/../x,.github/workflows}/../ci.yml"),
            ("CLAUDE.md,z}", "cp s/{a/CLAUDE.md,z} .", "s/{a/CLAUDE.md,z}"),
            ("tests/w.py", "X=tests; cp src/w.py $X", "$X"),
            ("app/[id]/page.tsx", "touch 'app/[id]/page.tsx'", "'app/[id]/page.tsx'"),
            ("src/w*", "touch src/w'*'", "src/w'*'"),
            ("tests/w.py", "X=tests/w.py; for X in .github/ci.yml; do touch $X; done", "$X"),
            ("tests/w.py", f"HOME={self.repo}; touch ~/tests/w.py", "~/tests/w.py"),
            ("tests/a b.py", "touch tests/a\\ b.py", "tests/a\\ b.py"),
            ("tests/w.py", "env -S 'touch tests/w.py'", "env -S 'touch tests/w.py'"),
        ]
        for added, command, word in rows:
            with self.subTest(command=command):
                self.set_focus(["src/a.py"], [added])
                self.assertEqual(self.denial(command, STAGE), PLAIN_NAME_DENIAL.format(word=word))
                self.assertEqual(self.denial(command, None), CONTRACT_DENIAL.format(path=added))

    def test_stage_denial_invites_no_request_for_a_shell_pattern(self):
        for command, word in [(f"touch {word}", word) for word in (
            "src/*.py", ".githu(b)/ci.yml", ".githu<->/ci.yml", "{a/../x/,.github}/../ci.yml", "'app/[id]/page.tsx'",
        )] + [("X='src/*.py'; touch $X", "$X")]:
            with self.subTest(command=command):
                self.assertEqual(self.denial(command, STAGE), PLAIN_NAME_DENIAL.format(word=word))
        link(self.repo, "src/link.py", "b,c.py")
        for command, path in (
            ("touch 'src/a b.py'", "src/a b.py"),
            ("touch src/link.py", "src/b,c.py"),
            ("touch src/a\\ b.py", "src/a b.py"),
            ("X=src; touch ${X}/b.py", "src/b.py"),
            ('X=src; touch "$X/b.py"', "src/b.py"),
            (f"HOME={self.repo}; touch ~/src/b.py", "src/b.py"),
        ):
            with self.subTest(command=command):
                self.assertEqual(self.denial(command, STAGE), STAGE_DENIAL.format(path=path, who=STAGE_DECIDES))

    def test_plain_added_name_and_planned_pattern_pass(self):
        (self.repo / "tests").mkdir()
        self.set_focus(["src/*.py", "app/[id]/page.tsx"], ["tests/w.py", "tests/a b.py", "tests/+w@2-x.py"])
        for command in (
            "touch tests/w.py", "touch 'tests/a b.py'", "touch tests/'a b'.py", 'touch "tests/a b.py"',
            "touch tests/+w@2-x.py", "cd tests && touch w.py", "cd 'tests' && touch 'a b.py'",
            "touch tests/w.py>/dev/null", "touch tests/w.py 2>&1", "touch tests/w.py<src/a.py", "touch tests/w.py;",
            "touch tests/w.py&", "touch tests/w.py|cat", "touch tests/w.py&&ls", "(touch tests/w.py)",
            "touch tests/w.py\nls", "echo x >tests/w.py", "echo x >>tests/w.py;ls", "echo $(touch tests/w.py)",
            "bash -c 'touch tests/w.py'", "f() { touch tests/w.py; }; f", "cp src/w.py tests/",
            "sed -i '' 's/<1-2>(b)/x/' tests/w.py", "python3 -c \"open('tests/w.py', 'w')\"",
            "touch src/x.py", "sed -i '' s/a/b/ src/*.py", "touch 'app/[id]/page.tsx'",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.call(command), {})

    def test_sed_inplace_inside_focus_passes(self):
        self.assertEqual(self.call("sed -i '' 's/a/b/' src/a.py"), {})

    def test_build_folder_cleanup_under_focus_passes(self):
        self.assertEqual(self.call("rm -rf dist"), {})

    def test_write_to_cycle_workspace_under_focus_passes(self):
        self.assertEqual(self.call("cat > docs/superpowers/plans/x.md <<EOF\nplan\nEOF"), {})

    def test_unknown_target_naming_protected_path_asks(self):
        command = "python3 -c \"import os; open(os.path.expanduser('~/.claude/x'),'w')\""
        self.assertEqual(self.decision(self.call(command))[0], "ask")

    def test_unknown_target_before_a_read_of_a_protected_path_passes(self):
        for read in (
            "grep -n x ~/.claude/workflow/models.json | head",
            "cat ~/.claude/a.md 2>/dev/null",
            "ls ~/.claude/; wc -l CLAUDE.md",
        ):
            with self.subTest(read=read):
                write = "N=$(node num.mjs | tail -1); cat > \"src/$N-x.md\" <<'EOF'\ntext\nEOF\n"
                self.assertEqual(self.call(write + read, session="B"), {})

    def test_read_of_a_protected_path_that_can_feed_a_write_asks(self):
        for command in (
            'ls ~/.claude/a.md | tee "$OUT"',
            'cat ~/.claude/a.md; echo x > "$OUT"',
            'cat ~/.claude/a.md > "$OUT"',
            'echo x > "$OUT"; cat $(rm ~/.claude/a.md)',
            'while read f; do echo x > "$f"; done < <(ls ~/.claude/a.md)',
            'echo ~/.claude/a.md; F=$(cat list); echo x > "$F"',
        ):
            with self.subTest(command=command):
                self.assertEqual(self.decision(self.call(command, session="B"))[0], "ask")

    def test_unknown_target_otherwise_passes(self):
        self.assertEqual(self.call('echo x > "$OUT"'), {})

    def test_nested_shell_write_naming_protected_path_asks(self):
        # One session per row: a second ask for the same guard file in a session is a parallel edit.
        for row, command in enumerate(('bash -c "echo x > ~/.claude/settings.json"',
                                       "echo $(echo x > ~/.claude/settings.json)",
                                       "echo ~/.claude/x | xargs rm",
                                       "echo $(tee ~/.claude/x)",
                                       "sh -c 'echo > ~/.claude/x'",
                                       "CMD='echo x > ~/.claude/x'; bash -c \"$CMD\"",
                                       "bash -c \"$(cat /tmp/p)\" # .claude/",
                                       "cat <<EOF\n$(tee ~/.claude/x)\nEOF")):
            with self.subTest(command=command):
                self.assertEqual(self.decision(self.call(command, session=f"R{row}"))[0], "ask")

    def test_heredoc_fed_to_shell_is_scanned_for_writes(self):
        for command in ("bash <<EOF\ntee ~/.claude/x\nEOF",
                        "sh <<'EOF'\ntee ~/.claude/x\nEOF",
                        "cat <<EOF | sh\ntee ~/.claude/x\nEOF",
                        "bash -s <<< 'echo x > ~/.claude/x'"):
            with self.subTest(command=command):
                self.assertEqual(self.decision(self.call(command))[0], "ask")
        self.assertEqual(self.call("bash <<EOF\necho hi\nEOF"), {})

    def test_read_only_substitution_naming_protected_path_passes(self):
        for command in ("git commit -m \"$(cat <<'EOF'\nUpdate CLAUDE.md rules\nEOF\n)\"",
                        "git diff $(git merge-base main HEAD) -- .claude/settings.json",
                        "ls $(git rev-parse --show-toplevel)/.claude/",
                        "cat CLAUDE.md | head -$(echo 5)",
                        "bash -c 'cat ~/.claude/settings.json'",
                        "git commit -F - <<EOF\nDon't touch CLAUDE.md\nEOF"):
            with self.subTest(command=command):
                self.assertEqual(self.call(command), {})

    def test_mv_source_in_claude_home_asks(self):
        command = "mv ~/.claude/hooks/bash_guard.py /tmp/x"
        self.assertEqual(self.decision(self.call(command))[0], "ask")

    def test_dd_output_into_claude_home_asks(self):
        command = "dd if=/dev/zero of=$HOME/.claude/settings.json count=1"
        self.assertEqual(self.decision(self.call(command))[0], "ask")

    def test_harness_mjs_add_counts_as_config_write(self):
        command = "node ~/.claude/tools/harness.mjs add --kind memory note"
        self.assertEqual(self.decision(self.call(command))[0], "ask")

    def test_spec_record_write_asks(self):
        record = self.repo / ".superpowers" / "stages" / "c" / "spec.json"
        record.parent.mkdir(parents=True)
        record.write_text("{}")
        (record.parent / "driver.json").write_text("{}")
        grants = self.home / ".claude" / "state" / "stage-grants"
        grants.mkdir(parents=True)
        (grants / "G").write_text("")
        rows = [
            ("redirect", "echo x > .superpowers/stages/c/spec.json", "A1", "ask"),
            ("redirect under grant", "echo x > .superpowers/stages/c/spec.json", "G", "ask"),
            ("glob", "echo x > .superpowers/stages/*/spec.json", "A2", "ask"),
            ("folder above", "mv .superpowers/stages .superpowers/old", "A3", "ask"),
            ("driver record", "echo x > .superpowers/stages/c/driver.json", "A", None),
            ("driver record under grant", "echo x > .superpowers/stages/c/driver.json", "G", None),
        ]
        for name, command, session, expected in rows:
            with self.subTest(name):
                out = self.call(command, session=session)
                self.assertEqual(out.get("hookSpecificOutput", {}).get("permissionDecision"), expected)


if __name__ == "__main__":
    unittest.main()
