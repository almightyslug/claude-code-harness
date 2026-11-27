#!/usr/bin/env python3
"""PreToolUse guard for Agent: reject a sub-agent dispatch whose model does not fit its agent type.

Checks, in order:
1. The models file ~/.claude/workflow/models.json loads without a defect.
2. The dispatch names a model.
3. The agent type has an entry in the models file (no type counts as general-purpose).
4. The model is one of the allowed models of the agent type.
5. In the execution stage session with a driver state, the dispatch claims the action
   that the driver issued, with exactly the issued prompt (task_driver.claim).
Any other failure of a check refuses the dispatch.

Exempt from checks 1 to 4: subagent_type "fork" (keeps the parent model) and plugin
agents ("<plugin>:<agent>", which set their own model in the agent definition).
Check 5 applies to them too.

Kill switch: ~/.claude/harness.off.
"""
import json
import os
import sys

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
        if agent != "fork" and ":" not in agent:
            check_model(agent, model)
        check_driver(payload, agent, model, str(tool_input.get("prompt") or ""))
    except Exception as error:
        deny("check did not finish: " + str(error))


if __name__ == "__main__":
    main()
