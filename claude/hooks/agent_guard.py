#!/usr/bin/env python3
"""PreToolUse guard for Agent and SendMessage: refuse a sub-agent dispatch or message that breaks a check.

Checks, in order:
1. An implementer gets work only in a session that stage.py started, or with the absolute path
   of a plan whose final review is done. Each absolute plan path in the text has this state.
   This is the one check of a SendMessage.
2. The models file ~/.claude/workflow/models.json loads without a defect.
3. The dispatch names a model.
4. The agent type has an entry in the models file (no type counts as general-purpose).
5. The model is one of the allowed models of the agent type.
6. In the execution stage session with a driver state, the dispatch claims the action
   that the driver issued, with exactly the issued prompt (task_driver.claim).
Any other failure of a check refuses the dispatch.

Exempt from checks 2 to 5: subagent_type "fork" (keeps the parent model) and plugin
agents ("<plugin>:<agent>", which set their own model in the agent definition).
Check 6 applies to them too.

Kill switch: ~/.claude/harness.off.
"""
import json
import os
import re
import sys
from pathlib import Path

MODELS_FILE = "~/.claude/workflow/models.json"


def deny(reason):
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "agent_guard: " + reason,
        }
    }))
    sys.exit(0)


def check_model(agent, model):
    from _models import ModelsError, allowed_models, load_models

    try:
        models = load_models()
    except ModelsError as error:
        deny(str(error))
    if not model:
        deny(
            "the Agent dispatch names no model. Pass model explicitly; "
            "the allowed models of each agent type are in " + MODELS_FILE + "."
        )
    allowed = allowed_models(models, agent)
    if allowed is None:
        deny("the agent type " + agent + " has no entry in " + MODELS_FILE + ".")
    if model not in allowed:
        deny(
            "the model " + str(model) + " is not an allowed model of the agent type " + agent
            + "; allowed: " + ", ".join(allowed) + ". See " + MODELS_FILE + "."
        )


def check_driver(payload, agent, model, prompt):
    from task_driver import claim, driver_folder

    folder = driver_folder(payload.get("cwd") or "", payload.get("session_id") or "")
    if folder is not None:
        reason = claim(folder, agent, model, prompt)
        if reason:
            deny(reason)


def check_stage(text):
    from _state import load_json

    if os.environ.get("HARNESS_STAGE_SESSION"):
        return
    plans = re.findall(r"(/[^\s`'\"()<>]*/)docs/superpowers/plans/([\w.-]+)\.md", text)
    reviews = [load_json(Path(root, ".superpowers", "stages", plan, "final-review.json"))[0] for root, plan in plans]
    if reviews and all(isinstance(review, dict) and review.get("status") == "done" for review in reviews):
        return
    deny(
        "an implementer works only inside a stage, where a reviewer checks the plan and the described fix before "
        "the code. Run: python3 ~/.claude/tools/stage.py cycle next --spec <spec>. "
        "For a correction of the owner after the final review, write the absolute path of its plan, and of no unfinished plan, "
        "into the prompt and into each message."
    )


def is_implementer(payload, to):
    from _state import load_json

    name = to.split("[")[0].strip().casefold()
    for path in Path(payload["transcript_path"]).with_suffix("").glob("subagents/agent-*.meta.json"):
        meta, _ = load_json(path)
        if isinstance(meta, dict) and meta.get("agentType") == "implementer":
            if name in (path.name[len("agent-"):-len(".meta.json")], str(meta.get("name")).casefold()):
                return True
    return False


def main():
    if os.path.exists(os.path.join(os.path.expanduser("~"), ".claude", "harness.off")):
        return
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return
    tool_input = payload.get("tool_input") or {}
    agent = tool_input.get("subagent_type") or "general-purpose"
    model = tool_input.get("model")
    hooks = os.path.dirname(os.path.realpath(__file__))
    sys.path[:0] = [hooks, os.path.join(os.path.dirname(hooks), "tools")]
    try:
        if payload.get("tool_name") == "SendMessage":
            if is_implementer(payload, tool_input["to"]):
                check_stage(str(tool_input.get("message")))
            return
        if agent == "implementer":
            check_stage(str(tool_input.get("prompt")))
        if agent != "fork" and ":" not in agent:
            check_model(agent, model)
        check_driver(payload, agent, model, str(tool_input.get("prompt") or ""))
    except Exception as error:
        deny("check did not finish: " + str(error))


if __name__ == "__main__":
    main()
