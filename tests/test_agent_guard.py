from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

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

    def dispatch(self, tool_input: dict):
        payload = {
            "hook_event_name": "PreToolUse",
            "tool_name": "Agent",
            "tool_input": tool_input,
        }
        return run_hook("agent_guard.py", payload, self.home)

    def test_dispatch_table(self):
        general = {"subagent_type": "general-purpose", "model": "sonnet"}
        no_model = {"subagent_type": "general-purpose"}
        rows = [
            ("no file", self.models.unlink, general, f"agent_guard: {self.path}: the file does not exist"),
            ("no model", None, no_model, NO_MODEL),
            (
                "unknown agent type",
                None,
                {"subagent_type": "my-agent", "model": "sonnet"},
                "agent_guard: the agent type my-agent has no entry in ~/.claude/workflow/models.json.",
            ),
            (
                "model outside",
                None,
                {"subagent_type": "task-reviewer", "model": "haiku"},
                "agent_guard: the model haiku is not an allowed model of the agent type "
                "task-reviewer; allowed: sonnet, opus. See ~/.claude/workflow/models.json.",
            ),
            ("allowed model", None, {"subagent_type": "implementer", "model": "opus"}, None),
            ("fork", self.models.unlink, {"subagent_type": "fork"}, None),
            ("plugin agent", self.models.unlink, {"subagent_type": "example-plugin:builder"}, None),
        ]
        for name, setup, tool_input, expected in rows:
            with self.subTest(name):
                install_models(self.home)
                if setup:
                    setup()
                out = hook_json(self.dispatch({**tool_input, "prompt": "p"}))
                if expected is None:
                    self.assertEqual(out, {})
                else:
                    decision = out["hookSpecificOutput"]
                    self.assertEqual(decision["permissionDecision"], "deny")
                    self.assertEqual(decision["permissionDecisionReason"], expected)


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

    def test_dispatch_of_another_session_passes_without_a_mark(self):
        d = self.make()
        self.assertEqual(self.dispatch(d, self.payload(d, session_id="99999999-2222-3333-4444-555555555555")), {})
        self.assertIsNone(state(d).get("running"))

    def test_fork_is_denied_only_while_the_driver_waits_for_another_dispatch(self):
        fork = {"subagent_type": "fork", "prompt": "p"}
        d = self.make()
        before = self.driver_bytes(d)
        self.assertEqual(
            deny_reason(self.dispatch(d, self.payload(d, tool_input=fork))),
            "agent_guard: the dispatch (fork, None) differs from the issued action (implementer, sonnet). "
            "Run stage.py task next again.",
        )
        self.assertEqual(self.driver_bytes(d), before)
        d = self.make(issue=False)
        self.assertEqual(self.dispatch(d, self.payload(d, tool_input=fork)), {})


if __name__ == "__main__":
    unittest.main()
