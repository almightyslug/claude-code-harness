from __future__ import annotations

import unittest
from pathlib import Path

CLAUDE = Path(__file__).resolve().parent.parent / "claude"
STAGE_FILES = ("spec.md", "plan.md", "common.md", "execution.md", "stages.md")


def text(name: str) -> str:
    return (CLAUDE / name).read_text()


def joined(body: str) -> str:
    return " ".join(body.split())


def workflow_text() -> str:
    return "\n".join(text("workflow/" + name) for name in STAGE_FILES)


class DocsTest(unittest.TestCase):
    def test_questions_of_a_task_review_wait_for_the_end_of_the_cycle(self):
        decisions = joined(text("workflow/common.md").split("### 5. Decisions")[1].split("\n### ")[0])
        self.assertIn(
            "A question of a task reviewer or a re-reviewer of a task waits in the findings log for the end of the "
            "cycle, and the work goes on. When the implementer cannot fix a finding without the answer, it hands the "
            "question back, and the driver prints the action. The plan review and the final review print their "
            "questions under `Decisions:`; the stage asks the owner before the next fix round.",
            decisions,
        )

    def test_decisions_the_stage_settles(self):
        section = joined(text("workflow/execution.md").split("### Decisions the stage settles")[1].split("\n### ")[0])
        for needle in (
            "`action: settle`", "`action: ask`", "`behaviour`", "`access`", "`data`", "`dependency`", "`safeguard`",
            "protected file", "stage.py task settle", "| `item` |", "| `outcome` |", "| `text` |", "| `cost` |",
            "| `owner_answer` |", "`<choice>, because <why>`", "at most four questions", "`done_with_concerns`",
        ):
            self.assertIn(needle, section)
        for needle in ("counts as a returned report", "Open <path> and go on with the task",
                       "stage.py task answer --plan <plan> --open <path>", "who refused"):
            self.assertIn(needle, section)
        rounds = joined(text("workflow/execution.md").split("### 1. Two fix rounds per task")[1].split("\n### ")[0])
        self.assertIn("the task has a settled item", rounds)

    def test_plan_stage_names_depends_on_line(self):
        plan = joined(text("workflow/plan.md"))
        self.assertIn("`Depends on: none`", plan)
        self.assertIn("only earlier tasks", plan)

    def test_workflow_describes_injected_rules_as_the_hook_gives_them(self):
        workflow = workflow_text()
        self.assertNotIn("English only", workflow)
        self.assertIn("the compressed report style", workflow)
        section = workflow.split("## Sub-agents")[1].split("\n## ")[0]
        self.assertIn("spec-logic-reviewer", section)
        self.assertIn("spec-ux-reviewer", section)

    def test_rules_fix_the_class(self):
        rules = " ".join(text("RULES.md").split())
        for needle in ("## Fix the class, not the instance", "point of control", "input variants"):
            self.assertIn(needle, rules)

    def test_workflow_check_command_lines_name_fix_round(self):
        workflow = workflow_text()
        end = workflow.split("### 7. End of cycle")[1]
        self.assertIn("--fix-round <fix-round file>", " ".join(end.split()))

    def test_workflow_class_stop(self):
        workflow = joined(workflow_text())
        for needle in (
            "class-stop:",
            "report.py rule",
            "--fix-round",
            "Close the class",
            "Accept the residual",
            "Drop the check",
            "records a decision already made at a class stop: by the owner when the entry has an"
            " `- Owner answer:` line",
            "`drop` needs an owner answer",
            "--owner-answer",
            "What happens to this check?",
            "Remove the check",
            "Keep the check and accept the gap",
            "does not pick one of the three options, so the check stays unchanged for now",
        ):
            self.assertIn(needle, workflow)

    def test_end_of_cycle_lists_owner_decisions(self):
        end = joined(workflow_text().split("### 7. End of cycle")[1])
        self.assertIn("as an owner decision", end)
        self.assertIn('your choice "<option label>". Result:', end)

    def test_owner_list(self):
        end = joined(text("workflow/execution.md").split("### 7. End of cycle")[1])
        for needle in (
            "The stage made <N> decisions without you: <F> files and <Q> questions. The full record is in <path of the "
            "findings log>, until the worktree of this cycle is deleted.",
            "<n>. The stage let the agent change <path>, because <reason>. If this is wrong: <cost>.",
            "did not let the agent change",
            "<n>. The agent asked: <question>. The stage chose: <choice>, because <why>. If this is wrong: <cost>.",
            "The change is in the branch.", "The review took the change out.",
            "The review still objects: see the open finding <title>.",
            "Each entry whose decision led to a change ends with its final state:",
            "An entry whose decision led to no change ends with its cost sentence and has no final state: a refused "
            "file, an added file that the agent left as it was, a choice that keeps the code, or a ruling that accepts "
            "the gap.",
            "To reverse a decision, reply with its number before you approve the merge. The change is then corrected "
            "and reviewed, and the merge waits for it.",
            "<question in one sentence> Your answer: <label or text as you saw it>.",
            "If one of these answers is not yours, say so before you approve the merge.",
            "The branch now does this: <current behaviour>.",
            "Nothing changes.", "One more fix and a review before the merge.",
        ):
            with self.subTest(needle):
                self.assertIn(needle, end)
        self.assertIn("reply with its number", joined(text("workflow/stages.md")))

    def test_logic_review_point_of_control(self):
        review = " ".join(text("skills/contract/logic-review.md").split())
        self.assertIn("point of control", review)

    def test_rules_have_project_knowledge_section(self):
        self.assertIn("Project knowledge lives in the project", text("RULES.md"))

    def test_rules_name_memory_location(self):
        rules = text("RULES.md")
        for needle in (
            "~/claude-memory/<project>/",
            '"autoMemoryDirectory": "~/claude-memory/<project>"',
            ".claude/settings.local.json",
        ):
            self.assertIn(needle, rules)

    def test_workflow_names_new_tools_and_models(self):
        workflow = workflow_text()
        for needle in ("plan-check.mjs check", "deferred.py list", "models.json"):
            self.assertIn(needle, workflow)
        self.assertNotIn("Haiku 4.5", workflow)

    def test_driver_replaces_rule_text(self):
        common = text("workflow/common.md")
        execution = text("workflow/execution.md")
        stages = text("workflow/stages.md")
        for needle in (
            "## Models by role", "| Alias | Starts |", "task-<N>-report.json",
            "task-<N>-review-<R>.json", "report.py check <workspace>",
        ):
            self.assertNotIn(needle, common)
        for needle in (
            "plan-check.mjs focus", "Round 1: resume the original implementer",
            "Round 2: dispatch a fresh implementer", "Exit 4: the checks are still pending",
        ):
            self.assertNotIn(needle, execution)
        self.assertNotIn("## Stage flow", stages)
        self.assertNotIn("`needs.config` in `plan-result.json` is true", stages)

    def test_workflow_names_driver_and_models_file(self):
        common = joined(text("workflow/common.md"))
        execution = joined(text("workflow/execution.md"))
        stages = joined(text("workflow/stages.md"))
        plan = joined(text("workflow/plan.md"))
        for needle in ("~/.claude/workflow/models.json", "stage.py task reset", "stage.py task next"):
            self.assertIn(needle, common)
        for needle in ("stage.py task next", "stage.py task accept", "report.py rule", "class-stop:"):
            self.assertIn(needle, execution)
        self.assertIn("stage.py cycle next", stages)
        for needle in ("~/.claude/workflow/models.json", "orchestrator", "Review: risky"):
            self.assertIn(needle, plan)
        self.assertNotIn('"Models by role" in', plan)

    def test_contract_skill_names_models_file(self):
        skill = joined(text("skills/contract/SKILL.md"))
        self.assertIn("models.json", skill)
        self.assertIn("spec-logic-reviewer", skill)
        self.assertNotIn("common.md", skill)

    def test_workflow_deferred_prompt_is_the_approval(self):
        workflow = joined(workflow_text())
        self.assertIn("The native prompt at the replay is the owner's approval", workflow)
        self.assertNotIn("operations the user approved", workflow)
        self.assertNotIn("deferred.py release", workflow)

    def test_workflow_names_report_tools_and_agents(self):
        workflow = workflow_text()
        for needle in (
            "report.py check",
            "report.py route",
            "stall-watch.py",
            "TaskStop",
            "--agent-type",
            "subagent_type: task-reviewer",
            "subagent_type: plan-reviewer",
        ):
            self.assertIn(needle, workflow)

    def test_install_hooks_removed(self):
        self.assertFalse((CLAUDE / "tools" / "install-hooks.mjs").exists())

    def test_prompt_entry_removed_from_global_harness(self):
        state = (CLAUDE / "harness" / "global" / "state.json").read_text()
        self.assertNotIn("prompt-evidence-before-completion", state)

    def test_workflow_names_real_commands_and_keys(self):
        workflow = workflow_text()
        self.assertNotIn("update `model` and", workflow)
        self.assertNotIn("(`model` and", workflow)

    def test_ux_review_interface_language(self):
        skill = text("skills/ux-spec-review/SKILL.md")
        self.assertIn("interface language that the spec states", skill)
        self.assertIn("asks the owner for the interface language", skill)

    def test_edge_cases_skill(self):
        raw = text("skills/edge-cases/SKILL.md")
        front = raw.split("---")[1]
        self.assertIn("name: edge-cases", front)
        self.assertIn("description:", front)
        skill = " ".join(raw.split())
        needles = (
            "edge-questions.py select",
            "-inputs.yaml",
            "-questions.json",
            "`project-profile.yaml` describes this project: its zones, people, data, components and flows. A change that adds or changes one of them updates it. Its format is `project-profile.schema.json`.",
        )
        for needle in needles:
            self.assertIn(needle, skill)

    def test_skill_names_the_reference_page(self):
        skill = " ".join(text("skills/edge-cases/SKILL.md").split())
        self.assertGreaterEqual(skill.count("profile-format.md"), 2)
        self.assertIn("edge-questions.py schema", skill)
        self.assertIn("edge-questions.py validate", skill)
        self.assertNotIn("checks the draft", skill)
        self.assertNotIn("verified_at", skill)
        self.assertNotIn("profile-format.yaml", skill)
        self.assertFalse((CLAUDE / "skills/edge-cases/profile-format.yaml").exists())

    def test_contract_skill_question_items(self):
        skill = " ".join(text("skills/contract/SKILL.md").split())
        self.assertIn('"question"', skill)
        self.assertIn("The document specifies that, for", skill)
        self.assertIn("skip the approval step", skill)

    def test_contract_check_runs_without_zsh(self):
        skill = text("skills/contract/SKILL.md")
        self.assertIn("node ~/.claude/tools/jev-check.mjs spec <spec.md> --contract <contract.json>", skill)
        self.assertNotIn("zsh -ic", skill)

    def test_claude_md_points_to_stage_files(self):
        claude_md = joined(text("HARNESS.md"))
        self.assertNotIn("@WORKFLOW.md", claude_md)
        self.assertIn("Main session only", claude_md)
        self.assertIn("~/.claude/workflow/", claude_md)

    def test_stage_files_hold_their_sections(self):
        anchors = {
            "spec.md": ("1. Spec:",),
            "plan.md": ("2. Plan:", "3. Plan check:"),
            "common.md": (
                "## Orchestrator", "## Sub-agents",
                "### 4. Reports and checks", "### 5. Decisions", "### 6. Stall watch",
                "never committed",
            ),
            "execution.md": (
                "4. Execution:", "5. End of cycle:", "### 1. Two fix rounds per task",
                "### Class stop", "### 2. Findings log", "### 3. One plan branch",
                "### 7. End of cycle",
            ),
        }
        bodies = {name: joined(text("workflow/" + name)) for name in STAGE_FILES}
        for name, needles in anchors.items():
            for needle in needles:
                holders = [other for other, body in bodies.items() if needle in body]
                self.assertEqual(holders, [name], needle)

    def test_stage_files_carry_precedence(self):
        for name in STAGE_FILES:
            with self.subTest(file=name):
                self.assertIn("A repo's own CLAUDE.md wins on conflict.", joined(text("workflow/" + name)))

    def test_workflow_md_is_index(self):
        index = text("WORKFLOW.md")
        for name in STAGE_FILES:
            self.assertIn("~/.claude/workflow/" + name, joined(index))
        self.assertLess(len(index.encode()), 2000)

    def test_edge_cases_batch_is_concrete(self):
        skill = joined(text("skills/edge-cases/SKILL.md"))
        for needle in (
            "The frame comes first",
            "how it happens",
            "never stands alone",
            "the case as a concrete situation of this design",
            "in the words of the explanation",
            "never skips a question",
        ):
            self.assertIn(needle, skill)
        self.assertGreater(
            skill.index("First I ask N important questions"),
            skill.index("edge-questions.py select"),
        )
        for gone in (
            "the case in the words of the input kind",
            "A change that adds or changes an input, a store or an external service updates it.",
        ):
            self.assertNotIn(gone, skill)

    def test_end_of_cycle_keeps_minor_findings_in_the_log(self):
        execution = joined(text("workflow/execution.md"))
        end_of_cycle = execution.split("### 7. End of cycle")[1]
        self.assertIn("cycle-stats.py close --plan", end_of_cycle)
        self.assertIn(
            "Minor findings are recorded in the findings log <path of the log>. They need no decision. "
            "The log is not committed and is deleted together with the worktree of this cycle.",
            end_of_cycle,
        )
        self.assertIn("does not start with `- Source: plan review`", end_of_cycle)
        self.assertNotIn("report.py todo", execution)
        self.assertNotIn("Commit `TODO.md`", execution)
        findings_log = execution.split("### 2. Findings log")[1].split("### 3.")[0]
        self.assertIn("it stays in the findings log", findings_log)
        self.assertNotIn("copied to `TODO.md`", findings_log)

    def test_spec_stage_runs_the_step_machine(self):
        spec = joined(text("workflow/spec.md"))
        self.assertIn(
            "python3 ~/.claude/tools/stage.py spec next --spec docs/superpowers/specs/<date>-<topic>-design.md",
            spec,
        )
        self.assertIn("do what it prints", spec)
        self.assertNotIn("jev-check", spec)
        self.assertNotIn("spec-ux-reviewer", spec)

    def test_stages_main_session_rules(self):
        stages = joined(text("workflow/stages.md"))
        needles = (
            "stage.py cycle next",
            "run_in_background",
            "timeout: 7200000",
            "state: running (interrupted)",
            "stage.py show",
            "stage.py resume",
            "stage.py stop",
            "--grant-config",
            "A continuation `start` never carries --grant-config",
            "A `resume` carries it only when the stage started without the grant and its answers need an edit of agent configuration",
            "final-review-message.md",
            "deferred.py",
            "`0` with `state: done`", "`0` with `state: questions`", "`1`", "`3`", "`4`", "`64`",
            "`show` prints a `stopped:` line with the stage, the task, the cause, the finished tasks and the full command",
        )
        for needle in needles:
            self.assertIn(needle, stages)

    def test_end_of_cycle_splits_between_stage_and_main_session(self):
        execution = joined(text("workflow/execution.md"))
        end_of_cycle = execution.split("### 7. End of cycle")[1]
        for needle in (
            "final-review-message.md",
            "questions file",
            "from all transcripts of the repository",
            "The main session runs the deferred operations, the pull request state and the merge",
        ):
            self.assertIn(needle, end_of_cycle)

    def test_branch_reviewer_profile_check(self):
        reviewer = text("agents/branch-reviewer.md")
        self.assertIn("project-profile.yaml", reviewer)
        self.assertIn("a zone, a group of people, a data item, a component or a flow", reviewer)

    def test_plan_names_analyzers_rule(self):
        plan = joined(text("workflow/plan.md"))
        for needle in ("Analyzers: <item id>, ...", "practices-check.py", "`CLAUDE.md` or `AGENTS.md`"):
            self.assertIn(needle, plan)

    def test_short_path_guarded_entry_steps(self):
        body = joined(text("HARNESS.md"))
        for needle in ("Exit 3:", "python3 ~/.claude/tools/short-path.py approve",
                       "`task-reviewer` sub-agent on its model from `~/.claude/workflow/models.json`",
                       "the full cycle, or a change of the diff and a new run"):
            self.assertIn(needle, body)

    def test_common_has_the_bare_command_rule(self):
        self.assertIn(
            "- A harness tool call is one bare command, with no `cd`, `;`, `&&`, `|`, `>`, loop or `$(...)`; "
            "the working folder of the session is the repository.",
            text("workflow/common.md"),
        )

    def test_short_path_comes_before_process_skills(self):
        body = text("HARNESS.md")
        section = body.split("# Short path for a small change")[1].split("\n# ")[0]
        self.assertIn(
            "The short path takes precedence over the superpowers process skills (brainstorming, "
            "writing-plans and the other process skills): a small change on the short path starts none "
            "of them, and a question with no code change gets a direct answer.",
            joined(section),
        )

    def test_orchestrator_does_its_own_tasks(self):
        self.assertIn(
            "It does not edit project files, write code or fix findings, except in a plan task with "
            "`Model: orchestrator`, which it does itself.",
            joined(text("workflow/common.md")),
        )

    def test_sandbox_guidance(self):
        rules = joined(text("RULES.md"))
        readme_text = (CLAUDE.parent / "README.md").read_text()
        readme = joined(readme_text)
        self.assertIn(
            "A command that the sandbox denies (`Operation not permitted`, a blocked host) is not run again "
            "in another form. Tell the owner the command, the path or host, and that the change goes into "
            "`personal/root/managed-settings.json`, then `sudo ./install-root.sh`.",
            rules,
        )
        self.assertIn("## Sandbox", readme_text)
        for needle in (
            "A command that the sandbox denies (`Operation not permitted`, a blocked host) is not run again "
            "in another form.",
            "Start colima with `colima start --save-config=false`: a plain `colima start` fails, because colima "
            "rewrites `colima.yaml` on every start and the file is owned by root.",
            "A command that runs outside the sandbox keeps the full rights of the owner, and so does every "
            "command it runs: `gh`, `brew` and `docker` run the code they are given, and a harness tool such as "
            "`stage.py` runs the `Checks:` command of a plan outside the sandbox.",
        ):
            self.assertIn(needle, readme)
        section = readme_text.split("## Restore on a new machine")[1].split("\n## ")[0]
        lines = [line.strip() for line in section.splitlines()]
        index = next(i for i, line in enumerate(lines) if line.startswith("./install.sh"))
        self.assertEqual(lines[index + 1], "sudo ./install-root.sh")

    def test_workflow_tool_calls_are_one_line(self):
        files = list(CLAUDE.glob("workflow/*.md")) + list(CLAUDE.glob("skills/*/SKILL.md"))
        for path in files:
            for number, line in enumerate(path.read_text().splitlines(), 1):
                if "~/.claude/tools/" in line:
                    with self.subTest(file=path.name, line=number):
                        self.assertFalse(line.endswith("\\"))


if __name__ == "__main__":
    unittest.main()
