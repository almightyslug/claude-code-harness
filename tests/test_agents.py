"""Tests for the named agent files and the removed harness entry."""
from __future__ import annotations

import json
import sys
import unittest

from tests.helpers import HOOKS, REPO

sys.path.insert(0, str(HOOKS))
import subagent_context  # noqa: E402
from _reports import (  # noqa: E402
    CLOSES, DAMAGES, EASES, OWNER_TOPICS, PROFILE_GAP, RESULTS, SCHEMA_AGENTS, SCHEMA_TEXT, STRIDE,
)

AGENTS = REPO / "claude" / "agents"
SANDBOX_ENTRY = "subagent-plan-sandbox-reviewer-build-the-plan-before-exec"
SECURITY_DIR = REPO / "claude" / "skills" / "security-audit"
EVIDENCE_BAR = (
    "A finding of kind security names the attacker (the lower-trust party and what it controls), "
    "the boundary that is crossed, and the result that the owner can observe. "
    "A concern that names no attacker goes into the notes. "
    "A missing best practice with no affected party is not a finding. "
    "A text rule or a prompt is not a security boundary; only a deterministic check, "
    "an isolation or a permission is."
)
FIX_SIZES = ("1 to 10", "11 to 50", "51 or more")
KEPT_ENTRY = "prompt-ui-change-look-at-it-in-a-headless-browser-befor"


def read_agent(name):
    text = (AGENTS / (name + ".md")).read_text(encoding="utf-8")
    head, body = text.split("---\n", 2)[1:]
    fields = dict(line.split(": ", 1) for line in head.strip().splitlines())
    return fields, body


class AgentFilesTest(unittest.TestCase):
    SEVERITY_RULE = (
        "A defect that can delete, overwrite or corrupt, without the intent of the user, "
        "the data that the product stores or handles, the code of the product or its tests, "
        "is at least `important`. It is `critical` when a normal run reaches it and the loss "
        "cannot be undone."
    )

    def test_reviewers_rate_destructive_defects_by_effect(self):
        for name in ("task-reviewer", "branch-reviewer", "re-reviewer"):
            with self.subTest(agent=name):
                lines = [line for line in read_agent(name)[1].splitlines() if line.startswith("- Severity:")]
                self.assertEqual(len(lines), 1)
                self.assertIn(self.SEVERITY_RULE, lines[0])

    def test_every_schema_agent_has_a_file(self):
        for name, (role, _scope) in SCHEMA_AGENTS.items():
            fields, body = read_agent(name)
            self.assertEqual(fields["name"], name)
            self.assertIn(SCHEMA_TEXT[role], body)

    def test_reviewers_know_the_form_of_a_finding_id(self):
        for name, (role, _scope) in SCHEMA_AGENTS.items():
            if role == "reviewer":
                with self.subTest(agent=name):
                    self.assertIn('"id": "<one unique word with no space, such as F1>", "title"', read_agent(name)[1])

    def test_agents_explain_the_topics_of_their_schema(self):
        for name, (role, _scope) in SCHEMA_AGENTS.items():
            if name == "proposal-reviewer":
                continue
            body = read_agent(name)[1]
            with self.subTest(agent=name):
                for topic in OWNER_TOPICS:
                    self.assertIn("`" + topic + "`", body)
                self.assertEqual("`other`" in body, role == "implementer")
                self.assertIn("The first entry of `options` is the one that you recommend.", body)

    def test_reviewer_bodies_name_their_scope(self):
        for name, (role, scope) in SCHEMA_AGENTS.items():
            if role != "implementer":
                self.assertIn('"scope": "%s"' % scope, read_agent(name)[1])

    def test_reviewers_judge_the_settled_items(self):
        sections = [read_agent(name)[1].split("## Settled items\n")[1].split("\n## ")[0]
                    for name in ("task-reviewer", "re-reviewer")]
        self.assertEqual(sections[0].strip(), sections[1].strip())
        for needle in ("`beyond-plan`", "`decided by the stage`", "`decided by the owner`",
                       "The Status comes from the prompt alone.",
                       "Report a finding when the result of a settled question contradicts the spec."):
            self.assertIn(needle, sections[0])
        self.assertIn("a `beyond-plan` finding as a new finding with `state` `open`", read_agent("re-reviewer")[1])

    def test_implementer_uses_the_settled_items(self):
        self.assertIn(
            "A prompt can list settled items. Use them as decided: hand back a request or a question only when it is "
            "not in the list. Take a change out when a `beyond-plan` finding asks for it.",
            read_agent("implementer")[1])

    def test_implementer_knows_who_settles(self):
        self.assertIn(
            "The first entry of `options` is the one that you recommend. The stage settles each question, and it "
            "refuses each protected file.",
            read_agent("implementer")[1])

    def test_reviewers_name_class_labels(self):
        for name, (role, _scope) in SCHEMA_AGENTS.items():
            if role == "reviewer":
                body = read_agent(name)[1].lower()
                self.assertIn("one class label means one fix technique", body, name)
                self.assertIn("merge", body, name)

    def test_logic_reviewer_verdict_line(self):
        body = " ".join(read_agent("spec-logic-reviewer")[1].split())
        for needle in (
            "`Verdict: Approve`",
            "`Verdict: Approve with fixes`",
            "`Verdict: Revise`",
            "the last line of the report",
        ):
            self.assertIn(needle, body)

    def test_implementer_names_fixes(self):
        body = read_agent("implementer")[1].lower()
        self.assertIn('"fixes"', body)
        self.assertIn("residual", body)

    def test_re_reviewer_reads_fixes(self):
        body = read_agent("re-reviewer")[1].lower()
        self.assertIn("fixes", body)
        self.assertIn("only adds an item to a list", body)

    def test_reviewers_name_no_report_file(self):
        for name, (role, _scope) in SCHEMA_AGENTS.items():
            has = "report_file" in read_agent(name)[1]
            self.assertEqual(has, role == "implementer", name)

    def test_reviewers_without_write_write_no_file(self):
        for name in ("task-reviewer", "re-reviewer", "branch-reviewer"):
            self.assertNotIn("report file", read_agent(name)[1], name)

    def test_plan_reviewer_reads_only(self):
        fields, body = read_agent("plan-reviewer")
        self.assertEqual(fields["tools"], "Read, Glob, Grep")
        for text in ("worktree", "code blocks", "plan-review-<N>.md"):
            self.assertNotIn(text, body)
        self.assertIn("plan-fix-round.md", body)

    def test_proposal_reviewer(self):
        fields, body = read_agent("proposal-reviewer")
        self.assertEqual(fields["tools"], "Read, Bash, Glob, Grep")
        for needle in (
            SCHEMA_TEXT["proposal-reviewer"],
            "- the fix closes a single case and the class stays open;",
            "- the residual still permits the harm of the finding, and neither the owner nor\n"
            "  a ruling accepted this residual;",
            "- the fix changes behaviour that works today and the finding does not need it;",
            "- a hint of one cause is true in the code, and the proposal does not close the\n"
            "  mechanism that both findings share;",
            "- `removes` lacks an earlier fix that becomes unnecessary, or names code that is\n"
            "  still needed.",
            "`accept` is a valid and useful answer, and a wish for another style is no reason for redo",
            "The verdict is `approve` only when each answer is `accept`",
            "When a proposal needs a decision, the answer is `redo` with this reason",
        ):
            with self.subTest(needle):
                self.assertIn(needle, body)

    def test_implementer_describes_a_fix_first(self):
        section = read_agent("implementer")[1].split("## Describe the fix first\n")[1].split("\n## ")[0]
        for field in ("finding", "class", "cause", "place", "closes", "residual", "changes", "removes"):
            with self.subTest(field):
                self.assertIn("| `" + field + "` |", section)
        for needle in ("change no file", "make no commit", "`needs_decision`"):
            with self.subTest(needle):
                self.assertIn(needle, section)

    def test_re_reviewer_compares_the_code_with_the_proposal(self):
        body = read_agent("re-reviewer")[1]
        self.assertIn("is an `important` finding of the class `beyond-proposal`", body)
        self.assertIn('"with the owner"', body)

    def test_branch_reviewer_leaves_refused_proposals_with_the_owner(self):
        rules = [line for line in read_agent("branch-reviewer")[1].splitlines() if "- Refused proposals:" in line]
        self.assertEqual(len(rules), 1)
        self.assertIn("`gone`", rules[0])
        self.assertIn("no line `- Owner answer:` and no line `- Stage answer:`", rules[0])

    def test_proposal_reviewer_sends_parked_items_into_the_notes(self):
        self.assertIn("Every item that SCOPE sends under Parked goes into `notes`",
                      subagent_context.rules_for("proposal-reviewer")[0])

    def test_implementer_test_evidence_line(self):
        self.assertNotIn("Reviewers do not re-run tests", read_agent("implementer")[1])

    def test_prose_agents_exist(self):
        for name in ("spec-logic-reviewer", "spec-ux-reviewer"):
            fields, _body = read_agent(name)
            self.assertEqual(fields["name"], name)
            self.assertTrue(fields["description"])

    def test_sandbox_entry_removed(self):
        state = json.loads((REPO / "claude/harness/global/state.json").read_text())
        ids = [i for group in state["entries"].values() for i in group]
        self.assertNotIn(SANDBOX_ENTRY, ids)
        self.assertIn(KEPT_ENTRY, ids)

    def test_reviewers_have_security_evidence_bar(self):
        for name in ("task-reviewer", "branch-reviewer"):
            self.assertIn(EVIDENCE_BAR, read_agent(name)[1])
        self.assertIn(
            "- Security: input handling, permissions, secrets, injection.",
            read_agent("task-reviewer")[1],
        )

    def test_reviewers_assess_security_findings(self):
        sections = [read_agent(name)[1].split("## Security findings\n")[1].split("\n## ")[0].strip()
                    for name in ("task-reviewer", "branch-reviewer", "re-reviewer")]
        self.assertEqual(sections, [sections[0]] * 3)
        for name in (*RESULTS, *STRIDE, *DAMAGES, *EASES, *CLOSES, PROFILE_GAP):
            with self.subTest(name):
                self.assertIn("`" + name + "`", sections[0])
        for needle in (
            *FIX_SIZES,
            "`threat-model.md`",
            "This table replaces the general rule about severity for the kind `security`",
            "For the kind `security` this section also replaces the general merge rule",
            "It has no influence on `damage`, `severity` or `changes_approved`.",
            "`approved_text` quotes this sentence of the spec or of the contract letter by letter",
        ):
            with self.subTest(needle):
                self.assertIn(needle, sections[0])

    def test_re_reviewer_says_what_a_fix_changed(self):
        self.assertIn(
            "An `addressed` finding of the kind `security` keeps `title`, `where`, `what` and `why` of the fix-round "
            "file, has no `assessment`, and says in `changed` what the fix changed, in words that need no knowledge "
            "of the code.", read_agent("re-reviewer")[1])

    def test_plan_reviewer_knows_the_size_of_a_fix(self):
        body = read_agent("plan-reviewer")[1]
        for needle in (*FIX_SIZES, "A plan review has no `assessment`"):
            self.assertIn(needle, body)

    def test_plan_reviewer_checks_the_tasks_that_an_update_left(self):
        self.assertIn(
            "When the prompt names the difference of the spec and the difference of the plan, answer one more "
            "question: does a task that stays as it was contradict the new spec? Report such a task as a finding.",
            read_agent("plan-reviewer")[1])

    def test_implementer_reads_practices(self):
        body = read_agent("implementer")[1]
        for needle in (
            "Practices:",
            "~/.claude/practices/shell.md",
            "~/.claude/practices/llm.md",
            "hand back `blocked` and change neither the check command nor an allow list",
        ):
            self.assertIn(needle, body)

    def test_reviewers_read_practices(self):
        task = read_agent("task-reviewer")[1]
        branch = read_agent("branch-reviewer")[1]
        for needle in ("Practices:", "llm.md"):
            self.assertIn(needle, task)
        for needle in ("~/.claude/practices/common.md", "llm.md", "shebang"):
            self.assertIn(needle, branch)
        for body in (task, branch):
            self.assertIn("a finding of kind `security` when the rule is a security rule", body)

    def test_each_role_keeps_the_documents_of_changed_folders_true(self):
        header = "<!-- describes:"
        plan = " ".join((REPO / "claude" / "workflow" / "plan.md").read_text(encoding="utf-8").split())
        texts = {
            "plan": (plan, "its file list names this document, and the task corrects what becomes untrue in it"),
            "implementer": (read_agent("implementer")[1], "Correct each statement that your change makes untrue"),
            "task-reviewer": (read_agent("task-reviewer")[1], "read the document against the diff"),
            "branch-reviewer": (read_agent("branch-reviewer")[1], "read the document against the diff"),
        }
        for name, (text, rule) in texts.items():
            with self.subTest(name):
                self.assertIn(header, text)
                self.assertIn(rule, text)

    def test_security_context_sources_exist(self):
        common = (REPO / "claude" / "workflow" / "common.md").read_text(encoding="utf-8")
        sectioned = ("AI-AND-LLM.md", "SUPPLY-CHAIN-AND-RELEASE.md", "DATA-ISOLATION-AND-LIFECYCLE.md",
                     "MEMORY-SAFETY-AND-BINARY.md", "WEB-PROTOCOL-AND-AUTH.md",
                     "RESOURCE-EXHAUSTION-AND-AVAILABILITY.md", "CLIENT-SIDE.md")
        for name in (*sectioned, "ATTACK-CLASSES.md"):
            self.assertIn(name, common)
        for name in sectioned:
            lines = (SECURITY_DIR / name).read_text(encoding="utf-8").splitlines()
            headings = [line for line in lines if line.startswith("## ")]
            for start in ("## Core discipline", "## Validation rules"):
                self.assertTrue(any(h.startswith(start) for h in headings), (name, start))


if __name__ == "__main__":
    unittest.main()
