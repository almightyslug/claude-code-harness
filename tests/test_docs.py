from __future__ import annotations

import sys
import unittest
from pathlib import Path

from tests.helpers import TOOLS

sys.path.insert(0, str(TOOLS))
from _findings_log import (  # noqa: E402
    CLASS_STOP, FIXED, LIMIT_ACCEPTED, OPEN_AFTER_CAP, OWNER_DECIDED, OWNER_KEPT, OWNER_QUESTION, SECURITY_QUESTION,
    STAGE_DECIDED, STOP_ACCEPTED, TECH_DEBT,
)
from _stage_questions import (  # noqa: E402
    ACCEPT_STOP, KEEP_CLOSED, OPEN_AND_GO_ON, OPEN_FOR_FIX, OPEN_FOR_TASK, PROTECTED_QUESTION, STOP_WORK,
)
from stage import STAGES  # noqa: E402

CLAUDE = Path(__file__).resolve().parent.parent / "claude"
STAGE_FILES = ("spec.md", "plan.md", "common.md", "execution.md", "stages.md")

QUESTION_TEXTS = (
    '"<Who> can <what they get> by <what they do>. What already limits it: <controls, or "nothing was found">. You are '
    'asked because <reason>."',
    'the fix contradicts this text that you approved: "<the quoted sentence>"',
    "the defect is older than this work and outside its task", "two fix rounds did not close it",
    '"The project description does not say <missing fact>, so this is rated at its full damage."',
    '"Fix it now" (recommended): "The fix changes <what>. It is reviewed, and the merge waits for it."',
    '"It is made as a change of its own, and this merge does not wait."',
    '"Record it in the local list": "It goes into docs/superpowers/tech-debt.md on this machine. Nothing about it is '
    'published. The branch can merge with the defect. Until a fix, <what can happen>."',
    '"It is meant to be so": "The branch gets an accepted limit with this text: "<text>". You see it in the merge plan, '
    'and after the merge it is not asked again."',
    '"Reject it": "Nothing changes and nothing is recorded. A later review can ask about it again."',
    '"You recorded this on <date>, in the cycle <name>."', '"Leave it recorded"',
)
MESSAGE_TEXTS = (
    '"<Title>. <Who> could <what they got> by <what they did>. Changed: <what>. <n> lines."',
    '"<n> lines together with <titles>."',
    '"<n>. <Title>. <Who> can <what they get> by <what they do>. Why it does not block: <reason>. Fix: <easy, medium or '
    'hard>."',
    '"the most that can be lost is <result>"', '"it works only when <condition>, which the attacker cannot cause"',
    '"<control> stands in the way"', '"recorded in the local list docs/superpowers/tech-debt.md"',
    '"To have one of them fixed, reply with its number before you approve the merge. The fix is then made and reviewed, '
    "and the merge waits for it. The others are in the local list docs/superpowers/tech-debt.md. To have one fixed "
    'later, name its title."',
    '"The project description project-profile.yaml does not say whose content <n> components read (<names>), and what a '
    "person could do with <m> kinds of data (<names>). Until it does, findings there are rated at their full damage, so "
    "you can get questions about defects with little effect. An agent can draft these facts when you ask for it; they "
    'count after you merge them."',
    '"This project has no project-profile.yaml, so each security finding is rated at its full damage. An agent can draft '
    'it when you ask for it."',
    '"project-profile.yaml has a mistake (<the defect in words>), so each security finding is rated at its full damage. '
    'An agent can correct it when you ask for it."',
    '"No finding was recorded in this cycle."',
    '"The local list could not be written: <cause in words>. These findings are now only in <path of the findings log>, '
    'which stays in the main checkout."',
    '"you are asked about it after this message; the merge does not wait"',
)
MERGE_PLAN_TEXTS = (
    '"**Your merge also accepts this limit.** For <the component in plain words>: "<text>". After the merge, a finding '
    "that this limit permits is closed: you get no question and no line about it. If you do not want this, say so before "
    'you approve the merge, and the limit is taken out."',
    '"**Your merge also changes this limit.** Before: "<old text>". After: "<new text>"."',
    '"proposed in this branch, no effect"',
)

REFUSED_FIX_TEXTS = (
    "<What the defect does today, in one sentence.> The agents described a fix for it three times, and the reviewer "
    "refused each one, the last time because <reason in one sentence, in words that need no knowledge of the code>. "
    "<No code was written for it. | An earlier fix is in the branch and does not close the defect: <what it does>.> What "
    "should happen with the defect?",
    "Your answer also counts for <n> more defects with the same cause: <what each one does, a few words each>.",
    'You chose "<option label>" for this defect. It was not carried out.',
    "You ordered a fix for this defect. It was made and did not close the defect.",
    "The next work builds on this defect, so the stage waits for your answer.",
    "One more fix, for this defect and every defect with the same cause, at <place in plain words>. It differs from the "
    "refused ones: <how>. Cost: <cost>. What works today and changes: <behaviour, or nothing>. What still gets through: "
    "<residual>. It is reviewed, and the merge waits for it.",
    "The branch can merge with the defect. It is written into TODO.md with the reason of the last refusal, so that a "
    "later fix can start from there.",
    "No more fixes: the defect stays in the product<, and so does the earlier fix>. What can happen: <harm in one "
    "sentence>.",
    '"Close the class" is not the recommended option when the stage finds no fix that differs from the refused ones, or '
    "when a fix that the owner ordered has already failed.",
    'A typed answer that names a fix counts as "Close the class", and the prompt of the fix holds the text verbatim.',
    'Your answer "<owner text>" does not say what should happen with the defect, so nothing changed yet. Pick one option.',
)
REFUSED_MESSAGE_TEXTS = (
    '"deferred to TODO.md"',
    'Your choice "<option label>" was not carried out: the reviewer refused three descriptions of the fix. Your later '
    'answer: "<label>". Result: <result>.',
    '"The agents described a fix three times and the reviewer refused each one, the last time because <reason in one '
    'sentence>."',
    "Jev gave no hints in this cycle: <cause in plain words>. The reviewer checked each described fix without them.",
)
STOP_CAUSES = (
    "The fix of <n> defects has not started, because no described fix is recorded as accepted. Nothing is lost: when you "
    "go on, the agents describe these fixes again.",
    "The agent did not deliver a usable description of the fix: <what is missing>.",
    "The reviewer could not check the described fixes: <its reason in plain words>.",
)


def text(name: str) -> str:
    return (CLAUDE / name).read_text()


def joined(body: str) -> str:
    return " ".join(body.split())


def execution_part(start: str, end: str) -> str:
    """Return the part of execution.md between two texts, with each run of white space as one space."""
    return joined(text("workflow/execution.md").split(start)[1].split(end)[0])


def workflow_text() -> str:
    return "\n".join(text("workflow/" + name) for name in STAGE_FILES)


class DocsTest(unittest.TestCase):
    def test_questions_of_a_task_review_wait_for_the_end_of_the_cycle(self):
        decisions = joined(text("workflow/common.md").split("### 5. Decisions")[1].split("\n### ")[0])
        self.assertIn(
            "A question of a task reviewer or a re-reviewer of a task waits in the findings log for the end of the "
            "cycle, and the work goes on. When the implementer cannot fix a finding without the answer, it hands the "
            "question back, and the driver prints the action. The questions of the plan review and the final review go "
            "into the questions file before the next fix round, and `stage.py` decides who answers.",
            decisions,
        )

    def test_decisions_the_stage_settles(self):
        section = joined(text("workflow/execution.md").split("### Decisions the stage settles")[1].split("\n### ")[0])
        for needle in (
            "`action: settle`", "`(stage)`", "`(protected)`", "a question of any topic", "protected file",
            "stage.py task settle", "| `item` |", "| `outcome` |", "| `text` |", "| `cost` |",
            "`<choice>, because <why>`", "`done_with_concerns`",
        ):
            self.assertIn(needle, section)
        for gone in ("action: ask", "owner_answer", "(owner)"):
            self.assertNotIn(gone, section)
        for needle in ("counts as a returned report", "Open <path> and go on with the task",
                       "stage.py task answer --plan <plan> --open <path> --by-stage", "who refused",
                       f'"{OPEN_FOR_TASK.format(path="<path>")}"', f'"{KEEP_CLOSED}"', f'"{STOP_WORK}"'):
            self.assertIn(needle, section)
        rounds = joined(text("workflow/execution.md").split("### 1. Two fix rounds per task")[1].split("\n### ")[0])
        self.assertIn("the task has a settled item", rounds)

    def test_when_the_stage_stops_for_the_owner(self):
        part = execution_part("### When the stage stops for the owner", "\n### ")
        for needle in ("three cases only", "The same question came up twice", "`- Earlier stage answer:` or `- Follows:`",
                       "protected file that the plan does not list", "`file:<path>`", "`- Asked by: final review`",
                       'neither "Fix it now" nor "Close the class"', "has the same `id`",
                       "Record an answer marked `stage` as a decision of the stage."):
            with self.subTest(needle):
                self.assertIn(needle, part)
        for place in (part, execution_part("### 1. Two fix rounds per task", "\n### "),
                      execution_part("### Class stop", "\n### "),
                      execution_part("4. First part, in the final review stage session", "Second part:"),
                      joined(text("workflow/common.md").split("### 5. Decisions")[1].split("\n### ")[0])):
            with self.subTest(place[:40]):
                self.assertIn("`stage.py` decides who answers", place)

    def test_a_protected_file_in_the_final_review(self):
        part = execution_part("**A protected file.**", "After the code comes a scoped re-review")
        for needle in ("`protected file: <path>`", "fix the finding without the file",
                       "`protected file: ask with the id file:<path>`", PROTECTED_QUESTION.format(path="<path>"),
                       f'"{OPEN_FOR_FIX.format(path="<path>")}"', f'"{KEEP_CLOSED}"', f'"{STOP_WORK}"',
                       "level critical or high", "the words of the owner verbatim", "the prompt of the re-reviewer",
                       "report.py keep-closed --plan <plan> --path <path>", "`--finding <id>`", "`--entry F<n>`",
                       "the status `blocked`"):
            with self.subTest(needle):
                self.assertIn(needle, part)
        self.assertIn("report.py proposal check <report> --plan <plan> --round <r> --agent <id>",
                      joined(text("workflow/execution.md")))

    def test_only_questions_for_the_owner_reach_the_main_session(self):
        questions = joined(text("workflow/stages.md").split("## Questions")[1].split("\n## ")[0])
        for needle in ("Only the questions for the owner arrive here", "the reason that `show` prints, without the id",
                       '"already tried"', '{"answers": {"date-format": {"option": <index>}}}',
                       '{"option": 0, "text": "<the words of the owner>"}', "ask the owner again",
                       "a text alone opens nothing"):
            with self.subTest(needle):
                self.assertIn(needle, questions)
        self.assertNotIn('"q1"', questions)

    def test_the_stages_follow_each_other(self):
        stages = joined(text("workflow/stages.md"))
        plan = joined(text("workflow/plan.md"))
        for needle in (
            "After the approval of the spec, the plan stage, the execution stage and the final review stage follow "
            "each other", "starts the next stage in the same turn", "The stage decided",
            "Only the merge and the grant for `~/.claude` stay with the owner, each through its native prompt",
            "at the start of the execution stage and of the final review stage", "step: task 4 of 7",
        ):
            with self.subTest(needle):
                self.assertIn(needle, stages)
        for body in (stages, plan):
            self.assertIn(
                "The plan needs no approval of the owner: the plan check and the plan reviewer check it.", body)

    def test_plan_stage_names_depends_on_line(self):
        plan = joined(text("workflow/plan.md"))
        self.assertIn("`Depends on: none`", plan)
        self.assertIn("only earlier tasks", plan)

    def test_plan_stage_describes_the_update_of_a_plan(self):
        update = joined(text("workflow/plan.md")).split("## The update of a plan")[1]
        for needle in (
            "stage.py start plan --update --spec <spec>", "did not start", "keeps its number and its text",
            "the plan stays as it is", "`Model: orchestrator`", "spec-change.diff", "plan-change.diff",
            "plan-before.md", "the whole plan",
        ):
            with self.subTest(needle):
                self.assertIn(needle, update)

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
            "`drop` needs an answer",
            "[--owner-answer \"<the chosen option label, verbatim>\" | --stage-answer \"<the option label>\"]",
            "--owner-answer \"<the answer, verbatim>\" | --stage-answer \"<the option label>\"",
            "and none of the lines `- Owner answer:`, `- Stage answer:` and `- Ruling:`",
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
            "findings log>.",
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

    def test_the_list_of_decided_questions(self):
        end = execution_part("### 7. End of cycle", "4. First part, in the final review stage session")
        for needle in (
            '"<n>. The question was: <question>. The stage chose: <choice>, because <why>. The other options were: '
            '<labels>. If this is wrong: <cost>."',
            "`- Matter: F<n>`", '"Result: fixed."', '"Result: deferred to TODO.md."', "has no item of its own",
            '"Not done, because you kept <path> closed: <what is missing>."',
            "none of the lines `- Owner answer:`, `- Stage answer:`, `- Earlier stage answer:` and "
            "`- Refused proposals:`",
        ):
            with self.subTest(needle):
                self.assertIn(needle, end)

    def test_an_accepted_stop_on_a_closed_file_has_its_reason(self):
        self.assertIn(f'After the answer "{KEEP_CLOSED}" the entry also has the line `- Reason: {OWNER_KEPT}<path> '
                      'closed`.', joined(text("workflow/execution.md")))

    def test_a_part_that_the_owner_kept_closed_stands_in_one_place(self):
        end = execution_part("### 7. End of cycle", "4. First part, in the final review stage session")
        self.assertIn(
            f'An entry with the Status "{STOP_ACCEPTED}" whose `- Reason:` starts with "{OWNER_KEPT}" stands only under '
            '"Decided by you". Each other entry with this Status has the result "stop accepted by the owner, the cause '
            'is still open: check it before the merge".', end)

    def test_a_reply_with_a_number(self):
        for name in ("execution.md", "stages.md"):
            end = joined(text(f"workflow/{name}").split("End of cycle\n")[-1])
            for needle in (
                "an implementer changes the branch as the owner says, a re-reviewer checks the change, and the pull "
                "request becomes ready only after that",
                "This holds for a decision of the plan stage and of the final review too.",
                "`- Matter: F<n>`", "report.py answer --plan <plan> --entry F<n>", '--owner-answer "<the reply, verbatim>"',
            ):
                with self.subTest(name, needle=needle):
                    self.assertIn(needle, end)

    def test_a_dangerous_finding_in_older_code_stops_no_stage(self):
        end = joined(text("workflow/stages.md").split("## End of cycle")[1])
        for needle in ("In the same turn as the final report, and before the merge command, ask each `security question`",
                       "the merge does not wait for the fix"):
            with self.subTest(needle):
                self.assertIn(needle, end)
        self.assertLess(end.index("ask each `security question`"), end.index("follow the repo's merge path"))

    def test_the_documents_use_the_constants_of_the_code(self):
        execution, stages = joined(text("workflow/execution.md")), joined(text("workflow/stages.md"))
        for constant in (PROTECTED_QUESTION, ACCEPT_STOP, OPEN_FOR_TASK, OPEN_FOR_FIX, KEEP_CLOSED, STOP_WORK,
                         OPEN_AND_GO_ON):
            with self.subTest(constant):
                self.assertIn(f'"{constant.format(path="<path>")}', execution)
        for status in (STAGE_DECIDED, OWNER_DECIDED, OWNER_QUESTION, TECH_DEBT, SECURITY_QUESTION, STOP_ACCEPTED,
                       LIMIT_ACCEPTED, FIXED, CLASS_STOP, OPEN_AFTER_CAP):
            with self.subTest(status):
                self.assertTrue(f"`{status}`" in execution or f'"{status}"' in execution)
        for stage in STAGES:
            with self.subTest(stage):
                self.assertIn(f"`{stage}`", stages)
        self.assertIn("the reason that `show` prints", stages)
        for path in (*CLAUDE.glob("workflow/*.md"), *CLAUDE.glob("agents/*.md")):
            for gone in ("action: ask", "no-ux", "owner_answer", "until the worktree of this cycle is deleted"):
                with self.subTest(path.name, gone=gone):
                    self.assertNotIn(gone, joined(path.read_text()))

    def test_readme_says_when_the_owner_takes_part(self):
        readme = (CLAUDE.parent / "README.md").read_text()
        item = joined(readme.split("- **Development cycle**")[1].split("\n- **")[0])
        for needle in ("design", "approves the contract and the finished spec", "reads the final report", "merges",
                       "the same question comes up twice", "protected file", "dangerous security finding"):
            with self.subTest(needle):
                self.assertIn(needle, item)

    def test_end_of_cycle_security_texts(self):
        end = joined(text("workflow/execution.md").split("### 7. End of cycle")[1])
        for needle in (*QUESTION_TEXTS, *MESSAGE_TEXTS, *MERGE_PLAN_TEXTS):
            with self.subTest(needle):
                self.assertIn(needle, end)
        sections = [end.index(f'- "{name}"') for name in
                    ("Decided without you", "Fixed without a question", "Decided by you", "Recorded, not fixed")]
        self.assertEqual(sections, sorted(sections))

    def test_a_fix_that_the_owner_chose(self):
        self.assertIn('"fixed. <Who> could <what they got> by <what they did>. Changed: <what>. <n> lines."',
                      joined(text("workflow/execution.md")))

    def test_entries_with_no_question(self):
        self.assertIn(
            'An entry with the Status "accepted by the owner", "decided by the stage", "decided by the owner", "fixed" '
            'or "technical debt", with a Status that starts with "closed", with a `- Ruling:` line or with the line '
            "`- Asked by: main session` gets no question.",
            joined(text("workflow/execution.md")))

    def test_rules_exception_and_scope(self):
        rules = joined(text("RULES.md"))
        for needle in (
            "report.py closes or records", "where the profile lacks the facts",
            "loss or damage of stored data, of code or of tests that cannot be undone",
            "loss or damage of data that can be restored", "what can be reached from the place of the finding",
        ):
            with self.subTest(needle):
                self.assertIn(needle, rules)

    def test_route_needs_the_head(self):
        for name in ("execution.md", "common.md"):
            for needle in ("--head", "--fix-base", "exits 3"):
                with self.subTest(name, needle=needle):
                    self.assertIn(needle, joined(text(f"workflow/{name}")))

    def test_no_stop_for_an_open_security_finding(self):
        execution = joined(text("workflow/execution.md"))
        self.assertIn(
            "If a later task builds on the open finding, write a question with the id `F<n>` of its entry, except for a "
            "finding of the kind `security`: its question waits for the one batch at the end of the cycle.", execution)
        class_stop = execution.split("### Class stop")[1].split("### 2. Findings log")[0]
        self.assertIn("A class with a security path of the level critical or high has only the option `close`",
                      class_stop)

    def test_a_class_that_came_back(self):
        execution = joined(text("workflow/execution.md"))
        for needle in ("the line `- Earlier ids:`", '"Close the class"', '"Accept the gap"',
                       "What works today and changes: <behaviour, or nothing>."):
            self.assertIn(needle, execution.split("A class that came back: ")[1])
        self.assertIn("keep the tests of that fix", joined(text("agents/implementer.md")))
        self.assertIn("the code of the earlier fixes of this class", joined(text("agents/re-reviewer.md")))

    def test_question_for_a_refused_finding(self):
        part = execution_part("A class that came back: ", "Second part:")
        for needle in (*REFUSED_FIX_TEXTS, "two cases", "`- Earlier ids:`", "`- Refused proposals:`",
                       "An entry with both lines is the second case.", "--option leave"):
            with self.subTest(needle):
                self.assertIn(needle, part)

    def test_final_message_about_refused_fixes(self):
        end = execution_part("### 7. End of cycle", "4. First part, in the final review stage session")
        for needle in REFUSED_MESSAGE_TEXTS:
            with self.subTest(needle):
                self.assertIn(needle, end)

    def test_order_of_the_final_fix_wave(self):
        step = execution_part("2. Fix Critical and Important findings", "3. Before the message to the owner")
        places = [step.index(needle) for needle in
                  ("proposal start", "proposal check", "proposal-reviewer", "proposal answer", "report.py check")]
        self.assertEqual(places, sorted(places))
        for needle in ("--fix-round <fix-round file>", "without `--fix-round`", "no code and no re-review"):
            with self.subTest(needle):
                self.assertIn(needle, step)

    def test_fix_rounds_start_with_a_description(self):
        rounds = execution_part("### 1. Two fix rounds per task", "\n### ")
        for needle in ("the phase `propose`", "at most three proposals for each finding", "The tries are no fix rounds"):
            with self.subTest(needle):
                self.assertIn(needle, rounds)
        log = execution_part("### 2. Findings log", "\n### ")
        for needle in ("`- Refused proposals:", "`- Refused because:", "`- Counts for:"):
            with self.subTest(needle):
                self.assertIn(needle, log)

    def test_causes_of_the_new_stops(self):
        rounds = execution_part("### 1. Two fix rounds per task", "\n### ")
        for needle in (*STOP_CAUSES, '"Go on" is the first option and the recommended one'):
            with self.subTest(needle):
                self.assertIn(needle, rounds)

    def test_questions_after_the_final_message(self):
        end = joined(text("workflow/stages.md").split("## End of cycle")[1])
        for needle in ("`- Asked by: main session`", "the merge does not wait", "report.py answer",
                       '"Your merge also accepts this limit."'):
            self.assertIn(needle, end)
        self.assertLess(end.index("record-debt --unanswered"), end.rindex("remove the worktree"))
        self.assertIn("Then remove the worktree; the findings log is in the main checkout and stays there.", end)
        self.assertLess(end.index("report.py fixed"), end.index("remove its entry from docs/superpowers/tech-debt.md"))

    def test_reply_with_a_number_of_a_recorded_finding(self):
        end = joined(text("workflow/stages.md").split("## End of cycle")[1])
        self.assertIn('A reply with the number of a finding of "Recorded, not fixed" is an approved fix', end)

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
            "The log is not committed and stays in the main checkout.",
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
        self.assertIn("The last step is the approval of the finished spec", spec)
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

    def test_stages_names_the_two_approvals_of_the_spec_stage(self):
        approvals = joined(text("workflow/stages.md")).split("## Approvals")[1].split("## Questions")[0]
        for needle in (
            "The owner approves the contract and the finished spec, each in its own native prompt.",
            "Run it as its own Bash call, exactly as printed",
            "only after the reply of the owner",
            "A changed spec needs a new approval.",
            "the owner has not approved the present version of",
        ):
            self.assertIn(needle, approvals)
        self.assertIn("the owner has not approved the present version of", text("tools/stage.py"))

    def test_stages_after_a_changed_spec(self):
        stages = joined(text("workflow/stages.md"))
        self.assertIn("the start that `cycle next` prints with --grant-" + "config after an update of the plan", stages)
        changed = stages.split("## After a changed spec")[1].split("## Questions")[0]
        for needle in (
            "stage.py start plan --update --spec <spec>",
            "goes on from its place",
            "A `run:` line below a `relay:` line is the command that sends the answers",
            "A final review from before the change starts again",
        ):
            with self.subTest(needle):
                self.assertIn(needle, changed)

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

    def test_plan_leaves_the_analyzers_to_the_project(self):
        plan = joined(text("workflow/plan.md"))
        for needle in ("The project decides about its analyzers", "`Recommended:`"):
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
