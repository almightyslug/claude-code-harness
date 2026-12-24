"""bash_guard.py: the decision of cc-safety-net, the rules of the harness for it and the own checks beside it."""
from __future__ import annotations

import json
import unittest

from tests.helpers import HookCase, bash_guard_output, git, write

ASKED = [
    ("rm -rf ~/work", "rm.recursive-force-outside-cwd"),
    ("gh pr merge 3", "gh-pr-merge"),
    ("gh repo delete x", "gh-repo-delete"),
    ("gh release delete v1", "gh-release-delete"),
    ("gh api -X DELETE /repos/a", "gh-api-delete"),
    ("git push --force-with-lease", "git-push-force-with-lease"),
    ("git push origin main", "git-push-default"),
    ("redis-cli flushall", "redis-flushall-lowercase"),
    ("uv run alembic downgrade -1", "alembic-downgrade"),
    ("npx prisma migrate reset", "prisma-reset"),
    ("terraform destroy", "terraform-destroy"),
    ("kubectl -n a delete pod x", "kubectl-delete"),
    ("helm uninstall x", "helm-uninstall"),
    ("docker compose -f a.yml down -v", "compose-down-volumes"),
    ("aws s3 rm s3://b --recursive", "aws-s3-rm"),
    ("gcloud compute instances delete x", "gcloud-compute-delete"),
    ("docker exec -i db psql <<'EOF'\nDROP TABLE users;\nEOF", "sql-drop"),
    ('psql -c "TRUNCATE users"', "sql-truncate"),
    ('psql -c "DELETE FROM a; SELECT 1 WHERE x"', "sql-delete-all"),
    ("dropdb app", "db-drop"),
    ("ssh prod 'cd /var && rm -rf app'", "remote-rm"),
]

REJECTED = [
    ("git add -A", "Stage explicit paths"),
    ("git commit --no-verify -m x", "Fix what the hook reports"),
    ("git stash", "These commands discard the uncommitted work"),
    ("git reset --hard", "These commands discard the uncommitted work"),
]

PASSED = [
    "git push",
    "rm -r docs",
    "find docs -delete",
    "git commit -m \"$(cat <<'EOF'\nguard catches git push --force\nEOF\n)\"",
]


class DangerTest(HookCase):
    """The commands are text for the hook, and the hook runs none of them. The repository is on the branch `feature`."""

    def setUp(self):
        super().setUp()
        git(self.repo, "checkout", "-q", "-b", "feature")

    def call(self, command: str) -> dict:
        return bash_guard_output(command, self.repo, self.home)

    def assert_decision(self, command: str, decision: str, reason: str) -> None:
        spec = self.call(command).get("hookSpecificOutput", {})
        self.assertEqual(spec.get("permissionDecision"), decision)
        self.assertTrue(spec["permissionDecisionReason"].startswith(f"bash_guard: {reason}"), spec)

    def test_asked(self):
        for command, rule in ASKED:
            with self.subTest(command=command):
                self.assert_decision(command, "ask", f"destructive command ({rule}).")

    def test_push_that_names_no_branch_on_the_default_branch(self):
        git(self.repo, "checkout", "-q", "main")
        self.assert_decision("git push", "ask", "destructive command (git-push-default).")

    def test_rejected(self):
        for command, reason in REJECTED:
            with self.subTest(command=command):
                self.assert_decision(command, "deny", reason)

    def test_passed(self):
        for command in PASSED:
            with self.subTest(command=command):
                self.assertEqual(self.call(command), {})

    def test_project_file_does_not_switch_the_check_off(self):
        policy = {"version": 1, "destructive_command_protection": {"enabled": False}}
        write(self.repo, ".cc-safety-net/policy.json", json.dumps(policy))
        self.assert_decision("git reset --hard", "deny", "These commands discard the uncommitted work")

    def test_removal_of_guard_files_of_a_harness_checkout_asks(self):
        for path in ("claude/hooks/a.py", "docs/a.md"):
            write(self.repo, path, "x\n")
        git(self.repo, "add", "claude", "docs")
        for command in ("rm claude/hooks/*.py", "rm -r claude", "git rm -r claude/hooks", "mv claude/hooks /tmp/x"):
            with self.subTest(command=command):
                self.assert_decision(command, "ask", "destructive command (guard-delete).")
        self.assertEqual(self.call("git rm -r docs"), {})


if __name__ == "__main__":
    unittest.main()
