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

if __name__ == "__main__":
    unittest.main()
