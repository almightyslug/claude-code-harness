from __future__ import annotations

import json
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


IN_STAGE = {"HARNESS_STAGE_SESSION": SID}
OUTSIDE_STAGE = (
    "agent_guard: an implementer works only inside a stage, where a reviewer checks the plan and the described fix "
    "before the code. Run: python3 ~/.claude/tools/stage.py cycle next --spec <spec>. "
    "For a correction of the owner after the final review, write the absolute path of its plan, and of no unfinished plan, "
    "into the prompt and into each message."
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
        return run_hook("agent_guard.py", payload, self.home, env=IN_STAGE)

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
        return hook_json(run_hook("agent_guard.py", payload, d.home, env={**d.env, **IN_STAGE}))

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


class ImplementerOutsideStageTest(unittest.TestCase):
    def setUp(self):
        self.home = temp_home()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        install_models(self.home)
        for name, status in (("open", "running"), ("reviewed", "done")):
            folder = self.home / "repo/.superpowers/stages" / name
            folder.mkdir(parents=True)
            (folder / "final-review.json").write_text(json.dumps({"status": status}))
        agents = self.home / "session/subagents"
        agents.mkdir(parents=True)
        for agent_id, kind in (("a1", "implementer"), ("a2", "task-reviewer"), ("a3", "task-reviewer")):
            meta = {"agentType": kind, "name": "name-" + agent_id.replace("3", "1")}
            (agents / f"agent-{agent_id}.meta.json").write_text(json.dumps(meta))
        (agents / "agent-a0.meta.json").write_text("")

    def reason(self, tool: str, tool_input: dict, env: dict | None = None) -> str | None:
        payload = {
            "tool_name": tool,
            "tool_input": tool_input,
            "cwd": str(self.home),
            "transcript_path": str(self.home / "session.jsonl"),
        }
        out = hook_json(run_hook("agent_guard.py", payload, self.home, env=env))
        return deny_reason(out) if out else None

    def test_start_and_message_need_a_stage_or_a_plan_after_its_final_review(self):
        plan = (str(self.home / "repo") + "/docs/superpowers/plans/{}.md").format
        start = {"subagent_type": "implementer", "model": "opus"}
        rows = [
            ("start", "Agent", {**start, "prompt": "Write it."}, OUTSIDE_STAGE),
            ("start with a plan before its final review", "Agent", {**start, "prompt": plan("open")}, OUTSIDE_STAGE),
            ("new plan with a finished one as its example", "Agent", {**start, "prompt": f"{plan('open')}, like {plan('reviewed')}"}, OUTSIDE_STAGE),
            ("correction after the final review", "Agent", {**start, "prompt": f"Fix `{plan('reviewed')}`."}, None),
            ("message by id", "SendMessage", {"to": "a1", "message": "Fix F1."}, OUTSIDE_STAGE),
            ("message by a name that a reviewer has too", "SendMessage", {"to": "Name-a1 [3fa9c1]", "message": "Fix F1."}, OUTSIDE_STAGE),
            ("message to a reviewer", "SendMessage", {"to": "a2", "message": "Read it again."}, None),
            ("message to another session", "SendMessage", {"to": "other", "message": "Hello."}, None),
        ]
        for name, tool, tool_input, expected in rows:
            with self.subTest(name):
                self.assertEqual(self.reason(tool, tool_input), expected)
                self.assertIsNone(self.reason(tool, tool_input, IN_STAGE))


if __name__ == "__main__":
    unittest.main()
