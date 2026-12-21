"""`stage.py task settle`: record the outcomes of the items of a decision and resume the implementer."""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import task_driver  # noqa: E402
from _settled import IMPLEMENTER_ITEMS, prompt_text, read_outcomes  # noqa: E402
from spec_steps import Refusal  # noqa: E402


def checked_records(ctx: task_driver.Context, state: dict, task: dict, outcomes: str) -> list[dict]:
    """Return the records of the outcomes file; raise Refusal when the phase, the plan or an outcome does not fit."""
    again = f"Nothing was written. Run {task_driver.CMD} next --plan {ctx.plan_arg}."
    if task["phase"] != "decision":
        raise Refusal(f"The phase of task {state['task']} is {task['phase']}, "
                      f"and task settle runs in the phase decision. {again}")
    if task_driver.read_plan(ctx)[1] != state["plan_sha256"]:
        raise Refusal(f"The plan changed since task next. {again}")
    items = task_driver.decision_items(ctx, task)
    try:
        return read_outcomes(ctx.cwd / outcomes, items)
    except ValueError as error:
        raise Refusal(f"{error}. Nothing was written. Correct {outcomes} and run the same command again.") from None


def task_settle(plan_arg: str, cwd: Path, outcomes: str) -> int:
    """Run `task settle`: write the state, the log and the focus, print the resume action, return the exit code."""
    ctx = task_driver.open_context(plan_arg, cwd)
    with task_driver.accept_lock(ctx.folder):
        state, before, task = task_driver.current_task(ctx)
        records = checked_records(ctx, state, task, outcomes)
        task["settled"] = task.get("settled", []) + records
        task["phase"] = task["return_phase"]
        message = f"Continue task {state['task']}. {IMPLEMENTER_ITEMS.format(json=prompt_text(records))}"
        found = task_driver.resume_agent(ctx, state, task, "implementer", message)
        task_driver.finish(ctx, before, state)
        task_driver.sync_task(ctx, state)
    print("\n".join(found))
    return 0
