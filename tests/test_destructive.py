"""bash_guard.py: one example of each irreversible, forbidden and ordinary kind of command."""
from __future__ import annotations

import unittest

from tests.helpers import HookCase, bash_guard_output, git

DEFERRED = [
    ("zsh -c 'git push --force'", "git-force-push"),
    ("git push --delete origin x", "git-push-delete"),
    ("git push origin main", "git-push-default"),
    ("gh pr merge 3", "gh-pr-merge"),
    ("gh repo delete x", "gh-repo-delete"),
    ("gh release delete v1", "gh-release-delete"),
    ("gh api -X DELETE /repos/a", "gh-api-delete"),
    ('rm -rf "$X"', "rm-recursive"),
    ("rm -rf /work/repo/src", "rm-recursive"),
    ("bash <<'EOF'\nrm -rf /work/repo/src\nEOF", "rm-recursive"),
    ("env X=1 sudo rm -rf /work/repo/src", "rm-recursive"),
    ("echo `rm -rf /work/repo/src`", "rm-recursive"),
    ("cd /work && { rm -rf repo; }", "rm-recursive"),
    ("find . -delete", "find-delete"),
    ("ssh prod 'rm -rf /var/app/data'", "remote-rm"),
    ("psql <<'EOF'\nDROP TABLE users;\nEOF", "sql-drop"),
    ('psql -c "TRUNCATE users"', "sql-truncate"),
    ('psql -c "DELETE FROM a; SELECT 1 WHERE x"', "sql-delete-all"),
    ("redis-cli FLUSHALL", "db-flush"),
    ("dropdb app", "db-drop"),
    ("uv run alembic downgrade -1", "db-downgrade"),
    ("npx prisma migrate reset", "db-reset"),
    ("terraform destroy", "terraform-destroy"),
    ("kubectl delete pod x", "kubectl-delete"),
    ("helm uninstall x", "helm-uninstall"),
    ("docker compose down -v", "docker-volume-delete"),
    ("aws s3 rm s3://b --recursive", "aws-delete"),
    ("gcloud compute instances delete x", "gcloud-delete"),
]

REJECTED = [
    ("git add -A", "Stage explicit paths"),
    ("git commit --no-verify -m x", "Fix what the hook reports"),
    ("git reset --hard", "These commands discard the uncommitted work"),
    ("git clean -fd", "These commands discard the uncommitted work"),
    ("git checkout .", "These commands discard the uncommitted work"),
    ("git stash", "These commands discard the uncommitted work"),
]

PASSED = [
    "git push",
    "git add a.py",
    "rm -rf build",
    'T=$(mktemp -d) && rm -rf "$T"',
    "git commit -m \"$(cat <<'EOF'\nguard catches git push --force\nEOF\n)\"",
]


class DestructiveCommandTest(HookCase):
    """The commands are text for the hook, and the hook runs none of them. The repository is on the branch `feature`."""

    def setUp(self):
        super().setUp()
        git(self.repo, "checkout", "-q", "-b", "feature")

    def call(self, command: str) -> dict:
        # The repo lives under the default TMPDIR, which the guard treats as a safe location.
        return bash_guard_output(command, self.repo, self.home, {"TMPDIR": str(self.tmpdir)})

    def assert_decision(self, command: str, decision: str, reason: str) -> None:
        spec = self.call(command)["hookSpecificOutput"]
        self.assertEqual(spec["permissionDecision"], decision)
        self.assertTrue(spec["permissionDecisionReason"].startswith(f"bash_guard: {reason}"), spec)

    def test_deferred(self):
        for command, rule in DEFERRED:
            with self.subTest(command=command):
                self.assert_decision(command, "ask", f"destructive command ({rule}).")
        with self.subTest("bare push on the default branch"):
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


if __name__ == "__main__":
    unittest.main()
