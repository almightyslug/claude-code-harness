from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.driver_helpers import PLAN_REL, SID, DriverRepo, driver_repo, issued_prompt, run_driver, state
from tests.helpers import hook_json, install_models, run_hook, temp_home

NO_MODEL = (
    "agent_guard: the Agent dispatch names no model. Pass model explicitly; "
    "the allowed models of each agent type are in ~/.claude/workflow/models.json."
)


class AgentGuardTest(unittest.TestCase):
    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.models = install_models(self.home)
        self.path = str(self.models)
        self.kill_switch = self.home / ".claude" / "harness.off"

    def dispatch(self, tool_input: dict):
        payload = {
            "hook_event_name": "PreToolUse",
            "tool_name": "Agent",
            "tool_input": tool_input,
        }
        return run_hook("agent_guard.py", payload, self.home)

    def test_dispatch_table(self):
        def delete():
            self.models.unlink()

        def write(text):
            return lambda: self.models.write_text(text)

        def kill_and_delete():
            self.kill_switch.touch()
            delete()

        general = {"subagent_type": "general-purpose", "model": "sonnet"}
        no_model = {"subagent_type": "general-purpose"}
        rows = [
            ("no file", delete, general, f"agent_guard: {self.path}: the file does not exist"),
            ("empty file", write(""), general, f"agent_guard: {self.path}: the file is empty"),
            ("malformed file", write("{"), general, f"agent_guard: {self.path}: not valid JSON"),
            ("no model", None, no_model, NO_MODEL),
            (
                "unknown agent type",
                None,
                {"subagent_type": "my-agent", "model": "sonnet"},
                "agent_guard: the agent type my-agent has no entry in ~/.claude/workflow/models.json.",
            ),
            ("no subagent_type", None, {"model": "fable"}, None),
            (
                "model outside",
                None,
                {"subagent_type": "task-reviewer", "model": "haiku"},
                "agent_guard: the model haiku is not an allowed model of the agent type "
                "task-reviewer; allowed: sonnet, opus. See ~/.claude/workflow/models.json.",
            ),
            ("allowed model", None, {"subagent_type": "implementer", "model": "opus"}, None),
            ("fork", delete, {"subagent_type": "fork"}, None),
            ("plugin agent", delete, {"subagent_type": "caveman:cavecrew-builder"}, None),
            ("kill switch", kill_and_delete, no_model, None),
            (
                "roles not a list",
                write('{"aliases": [], "roles": 5, "agents": []}'),
                {"subagent_type": "implementer", "model": "sonnet"},
                f"agent_guard: {self.path}: no roles list",
            ),
        ]
        for name, setup, tool_input, expected in rows:
            with self.subTest(name):
                install_models(self.home)
                self.kill_switch.unlink(missing_ok=True)
                if setup:
                    setup()
                out = hook_json(self.dispatch({**tool_input, "prompt": "p"}))
                if expected is None:
                    self.assertEqual(out, {})
                else:
                    decision = out["hookSpecificOutput"]
                    self.assertEqual(decision["permissionDecision"], "deny")
                    self.assertEqual(decision["permissionDecisionReason"], expected)

    def test_internal_error_refuses(self):
        hooks = str(self.home / ".claude" / "hooks")
        spec = importlib.util.spec_from_file_location("guard_under_test", f"{hooks}/agent_guard.py")
        guard = importlib.util.module_from_spec(spec)
        payload = {"tool_input": {"subagent_type": "implementer", "model": "opus"}}
        out = io.StringIO()
        self.addCleanup(sys.modules.pop, "_models", None)
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}), \
                mock.patch.object(sys, "path", [hooks] + sys.path), \
                mock.patch.object(sys, "stdin", io.StringIO(json.dumps(payload))), \
                contextlib.redirect_stdout(out):
            spec.loader.exec_module(guard)
            import _models
            with mock.patch.object(_models, "allowed_models", side_effect=RuntimeError("boom")):
                with self.assertRaises(SystemExit):
                    guard.main()
        reason = json.loads(out.getvalue())["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertEqual(reason, "agent_guard: check did not finish: boom")


def deny_reason(out: dict) -> str:
    decision = out["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny", decision
    return decision["permissionDecisionReason"]


class DriverCheckTest(unittest.TestCase):
    def make(self, issue: bool = True) -> DriverRepo:
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        d = driver_repo(tmp)
        self.addCleanup(shutil.rmtree, d.home, ignore_errors=True)
        if issue:
            cp = run_driver(d, "next", "--plan", PLAN_REL)
            self.assertEqual(cp.returncode, 0, cp.stderr)
        return d

    def issued_prompt(self, d: DriverRepo) -> str:
        driver = d.folder / "driver.json"
        return issued_prompt(d) if driver.is_file() and state(d).get("issued") else "p"

    def payload(self, d: DriverRepo, agent: str = "implementer", model: str = "sonnet", prompt: str | None = None,
                **fields) -> dict:
        payload = {
            "hook_event_name": "PreToolUse",
            "tool_name": "Agent",
            "tool_input": {"subagent_type": agent, "model": model,
                           "prompt": self.issued_prompt(d) if prompt is None else prompt},
            "cwd": str(d.repo),
            "session_id": SID,
        }
        payload.update(fields)
        return {key: value for key, value in payload.items() if value is not None}

    def dispatch(self, d: DriverRepo, payload: dict) -> dict:
        return hook_json(run_hook("agent_guard.py", payload, d.home, env=d.env))

    def driver_bytes(self, d: DriverRepo) -> bytes:
        return (d.folder / "driver.json").read_bytes()

    def test_matching_dispatch_sets_mark(self):
        d = self.make()
        self.assertEqual(self.dispatch(d, self.payload(d)), {})
        running = state(d)["running"]
        self.assertEqual((running["task"], running["agent"], running["model"]), (1, "implementer", "sonnet"))

    def test_dispatch_prompt_must_equal_the_issued_prompt(self):
        d = self.make()
        issued = self.issued_prompt(d)
        before = self.driver_bytes(d)
        out = self.dispatch(d, self.payload(d, prompt=issued + " Also read the whole repository."))
        self.assertEqual(
            deny_reason(out),
            "agent_guard: the dispatch prompt differs from the issued prompt. "
            f"Dispatch again with exactly this prompt: {issued}",
        )
        self.assertEqual(self.driver_bytes(d), before)
        self.assertEqual(self.dispatch(d, self.payload(d, prompt=f"  {issued}\n")), {})
        self.assertEqual(state(d)["running"]["agent"], "implementer")

    def test_driver_check_scope(self):
        def other_session(d):
            return self.payload(d, session_id="99999999-2222-3333-4444-555555555555")

        def stage_done(d):
            (d.folder / "execution.json").write_text(json.dumps({"status": "done", "session_id": SID}))
            return self.payload(d)

        rows = [
            ("another session", True, other_session, False),
            ("no driver.json", False, self.payload, False),
            ("execution done", True, stage_done, False),
            ("no cwd", True, lambda d: self.payload(d, cwd=None), False),
            ("no session_id", True, lambda d: self.payload(d, session_id=None), False),
            ("cwd in a subfolder", True, lambda d: self.payload(d, cwd=str(d.repo / "docs")), True),
        ]
        for name, issue, build, marked in rows:
            with self.subTest(name):
                d = self.make(issue)
                self.assertEqual(self.dispatch(d, build(d)), {})
                driver = d.folder / "driver.json"
                running = state(d).get("running") if driver.is_file() else None
                self.assertEqual(running is not None, marked)

    def test_exempt_dispatch_claims_in_driver_session(self):
        rows = [
            ("fork", {"subagent_type": "fork", "prompt": "p"}, "(fork, None)"),
            ("plugin agent", {"subagent_type": "caveman:cavecrew-builder", "model": "sonnet", "prompt": "p"},
             "(caveman:cavecrew-builder, sonnet)"),
        ]
        for name, tool_input, dispatch in rows:
            with self.subTest(name):
                d = self.make()
                before = self.driver_bytes(d)
                out = self.dispatch(d, self.payload(d, tool_input=tool_input))
                self.assertEqual(
                    deny_reason(out),
                    f"agent_guard: the dispatch {dispatch} differs from the issued action (implementer, sonnet). "
                    "Run stage.py task next again.",
                )
                self.assertEqual(self.driver_bytes(d), before)
            with self.subTest(name + " with no driver folder"):
                d = self.make(issue=False)
                self.assertEqual(self.dispatch(d, self.payload(d, tool_input=tool_input)), {})

    def test_no_issued_action_refused(self):
        d = self.make()
        data = state(d)
        data["issued"] = None
        (d.folder / "driver.json").write_text(json.dumps(data))
        out = self.dispatch(d, self.payload(d))
        self.assertEqual(
            deny_reason(out), "agent_guard: no dispatch is issued for this plan task. Run stage.py task next.",
        )


if __name__ == "__main__":
    unittest.main()
