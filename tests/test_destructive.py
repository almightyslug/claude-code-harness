from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import HOOKS

sys.path.insert(0, str(HOOKS))

from _destructive import Verdict, classify  # noqa: E402

ROOT = "/work/repo"

DEFERRED = [
    ("git push --force", "git-force-push"),
    ("rtk git push -f origin x", "git-force-push"),
    ("git -C /r push --force-with-lease", "git-force-push"),
    ("git push origin +main", "git-force-push"),
    ("git push --forc origin x", "git-force-push"),
    ("git push --force-with", "git-force-push"),
    ("git push --delete origin x", "git-push-delete"),
    ("git push origin :x", "git-push-delete"),
    ("git push origin main", "git-push-default"),
    ("gh pr merge 3", "gh-pr-merge"),
    ("gh repo delete x", "gh-repo-delete"),
    ("gh api -X DELETE /repos/a", "gh-api-delete"),
    ("rm -rf src/old", "rm-recursive"),
    ("rm -Rf ~", "rm-recursive"),
    ("rm --recursive lib", "rm-recursive"),
    ("find . -delete", "find-delete"),
    ('psql -c "DROP TABLE users"', "sql-drop"),
    ('psql -c "DELETE FROM a; SELECT 1 WHERE x"', "sql-delete-all"),
    ("redis-cli FLUSHALL", "db-flush"),
    ("alembic downgrade -1", "db-downgrade"),
    ("terraform destroy", "terraform-destroy"),
    ("kubectl delete pod x", "kubectl-delete"),
    ("docker compose down -v", "docker-volume-delete"),
    ("aws s3 rm s3://b --recursive", "aws-delete"),
    ("ssh prod 'rm -rf /var/app/data'", "remote-rm"),
    ("ssh prod 'rm -rf /tmp/x'", "remote-rm"),
    ('ssh db psql -c "DROP TABLE users"', "sql-drop"),
    ('echo "unterminated; git push --force', "git-force-push"),
    ("rm -rf /tmp", "rm-recursive"),
    ('rm -rf "$X"', "rm-recursive"),
    ("rm -rf *", "rm-recursive"),
    ('T=$(mktemp -d) && rm -rf "$T/.."', "rm-recursive"),
    ('T=$(mktemp -d) && rm -rf "$T/../../.."', "rm-recursive"),
    ("TMPDIR=$HOME rm -rf ~/repos", "rm-recursive"),
    ("export TMPDIR=$HOME && rm -rf ~/repos", "rm-recursive"),
    ("TMPDIR=/work; rm -rf /work/repo/src", "rm-recursive"),
    ("HOME=/tmp/h rm -rf ~/repos", "rm-recursive"),
    ("HOME=/tmp/h true; rm -rf ~/repos", "rm-recursive"),
    ('T=/tmp/a true; rm -rf "$T/x"', "rm-recursive"),
    ("X=/tmp true; cd $X; rm -rf x", "rm-recursive"),
    ("cd ~ && rm -rf build", "rm-recursive"),
    ('cd "$X" && rm -rf build', "rm-recursive"),
    ("cd - && rm -rf build", "rm-recursive"),
    ("(cd /tmp/x) && rm -rf src", "rm-recursive"),
    ("cd -- ~ && rm -rf build", "rm-recursive"),
    ("pushd ~ && rm -rf build", "rm-recursive"),
    ("pushd && rm -rf build", "rm-recursive"),
    ("pushd +1 && rm -rf build", "rm-recursive"),
    ("cd /work/repo/sub && popd && rm -rf build", "rm-recursive"),
]

REJECTED = [
    ("git add -A", "git-add-all"),
    ("git add .", "git-add-all"),
    ("git commit --no-verify -m x", "git-no-verify"),
    ("git push --no-verify", "git-no-verify"),
    ("git commit --no-verif -m x", "git-no-verify"),
    ("git push --no-ver", "git-no-verify"),
    ("git reset --ha", "git-discard"),
    ("git clean --forc", "git-discard"),
    ("git add --al", "git-add-all"),
    ("git reset --hard", "git-discard"),
    ("git clean -fd", "git-discard"),
    ("git clean -xdf", "git-discard"),
    ("git checkout .", "git-discard"),
    ("git restore .", "git-discard"),
    ("git stash", "git-discard"),
]

PASSED = [
    "git push",
    "git stash list",
    "git add a.py",
    "rm -rf build",
    "rm -rf node_modules/.cache",
    'T=$(mktemp -d) && rm -rf "$T"',
    "rm -rf /tmp/pytest-*",
    "rm a.txt",
    "git commit -m \"$(cat <<'EOF'\nguard catches git push --force\nEOF\n)\"",
    'grep -rn "rm -rf" .',
    'T=$(mktemp -d) && rm -rf "$T/a/../b"',
    "cd /work/repo/sub && rm -rf build",
    "cd /tmp && rm -rf x",
    "cd -- /work/repo/sub && rm -rf build",
    "pushd /work/repo/sub && rm -rf build",
    "pushd -n /tmp && rm -rf build",
    "ssh prod ./cleanup.sh",
    "uv run pytest",
    "poetry run pytest -x",
    "npx prettier --check .",
    "watch -n 2 git status",
]

SCANNED_AS_COMMANDS = [
    ("bash -c 'rm -rf src'", "rm-recursive"),
    ("zsh -c 'git push --force'", "git-force-push"),
    ("echo $(rm -rf src)", "rm-recursive"),
    ("diff <(rm -rf src) x", "rm-recursive"),
    ("cat <<EOF | sh\ngit push --force\nEOF", "git-force-push"),
    ("bash -s <<'EOF'\nrm -rf src\nEOF", "rm-recursive"),
    ("psql <<'EOF'\nDROP TABLE users;\nEOF", "sql-drop"),
    ("python3 - <<'EOF'\nimport os; os.system('git push --force')\nEOF", "git-force-push"),
    ("cat <<EOF > notes.md\n$(rm -rf src)\nEOF", "rm-recursive"),
    ("docker exec app sh -c 'rm -rf /data'", "remote-rm"),
    ("kubectl exec pod -- rm -rf /cache", "remote-rm"),
    ("nohup rm -rf src", "rm-recursive"),
    ("exec git push --force", "git-force-push"),
    ("command git push --force", "git-force-push"),
    ("nice -n 5 rm -rf src", "rm-recursive"),
    ("timeout -s KILL 10 git push --force", "git-force-push"),
    ("time rm -rf src", "rm-recursive"),
    ("ls | xargs rm -rf", "rm-recursive"),
    ("uv run alembic downgrade -1", "db-downgrade"),
    ("uv run --with psycopg -p 3.12 alembic downgrade base", "db-downgrade"),
    ("poetry run alembic downgrade -1", "db-downgrade"),
    ("pipenv run rm -rf src", "rm-recursive"),
    ("npx --yes -p tool rm -rf src", "rm-recursive"),
    ("npx -c 'rm -rf src'", "rm-recursive"),
    ("bunx --bun rm -rf src", "rm-recursive"),
    ("watch -n 5 rm -rf src", "rm-recursive"),
    ("watch 'git push --force'", "git-force-push"),
    ("watch -x rm -rf src", "rm-recursive"),
]

DATA = [
    "echo '$(rm -rf src)'",
    "cat <<'EOF' > notes.md\n$(rm -rf src)\nEOF",
    "cat <<EOF > notes.md\ngit push --force\nEOF",
    'export T=$(mktemp -d) && rm -rf "$T"',
]


def run(command: str, cwd: str = ROOT, current_branch: str | None = "feature") -> Verdict:
    return classify(command, cwd, ROOT, "main", current_branch)


class ClassifyTest(unittest.TestCase):
    def assert_verdict(self, command: str, cls: int, rule: str, **kwargs) -> Verdict:
        verdict = run(command, **kwargs)
        self.assertEqual((verdict.cls, verdict.rule), (cls, rule), command)
        return verdict

    def test_deferred(self):
        for command, rule in DEFERRED:
            with self.subTest(command=command):
                self.assert_verdict(command, 3, rule)

    def test_bare_push_from_default_branch_is_deferred(self):
        self.assert_verdict("git push", 3, "git-push-default", current_branch="main")

    def test_rejected(self):
        for command, rule in REJECTED:
            with self.subTest(command=command):
                self.assert_verdict(command, 2, rule)

    def test_passed(self):
        for command in PASSED:
            with self.subTest(command=command):
                self.assert_verdict(command, 1, "")

    def test_scanned_as_commands(self):
        for command, rule in SCANNED_AS_COMMANDS:
            with self.subTest(command=command):
                self.assert_verdict(command, 3, rule)

    def test_data(self):
        for command in DATA:
            with self.subTest(command=command):
                self.assert_verdict(command, 1, "")

    def test_highest_class_wins(self):
        self.assert_verdict("git add -A && git push --force", 3, "git-force-push")

    def test_class_2_reasons(self):
        self.assertEqual(
            run("git add -A").reason,
            "Stage explicit paths of files you changed in this session.",
        )
        self.assertEqual(run("git commit -n -m x").reason, "Fix what the hook reports; never skip it.")
        self.assertEqual(
            run("git stash").reason,
            "These commands discard the uncommitted work of every agent in this checkout. "
            "To undo your own change, use `git restore <your file>` or `git revert <commit>`.",
        )


class LocalFileTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def write(self, name: str, text: str) -> None:
        Path(self.dir, name).write_text(text)

    def test_remote_script_on_stdin(self):
        self.write("cleanup.sh", "rm -rf /opt\n")
        verdict = run("ssh prod bash -s < cleanup.sh", cwd=self.dir)
        self.assertEqual((verdict.cls, verdict.rule), (3, "remote-rm"))

    def test_sql_file(self):
        self.write("drop.sql", "SELECT 1;\nDROP TABLE users;\n")
        for command in ("psql -f drop.sql", "psql < drop.sql"):
            with self.subTest(command=command):
                verdict = run(command, cwd=self.dir)
                self.assertEqual((verdict.cls, verdict.rule), (3, "sql-drop"))


if __name__ == "__main__":
    unittest.main()
