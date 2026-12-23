"""threat_model.py: the model of a project, the version that counts and the forms of the output."""
from __future__ import annotations

import contextlib
import copy
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from tests.helpers import GIT_ENV, REPO, TOOLS, git, git_repo, write

sys.path.insert(0, str(TOOLS))
import profile_check  # noqa: E402
import threat_model  # noqa: E402
from _accepted_limits import limits  # noqa: E402
from threat_model import NoModel, last_line, load_model, render  # noqa: E402

PROFILE = "project-profile.yaml"
SCHEMA = "project-profile.schema.json"
LIMIT = {"runs-code": "It runs code of the shop by design."}
OTHER = {"runs-code": "It runs code of everyone by design."}
FACTS = {
    "schema": 2,
    "name": "shop",
    "description": "A sample shop.",
    "languages": ["en"],
    "zones": {"office": {"access": "private"}, "world": {"access": "internet"}},
    "people": {"staff": {"zone": "office"}},
    "data": {"orders": {"class": "personal", "gives": "Read all orders."}},
    "components": {
        "importer": {"kind": "job", "zone": "office", "input_by": ["authors of price lists"],
                     "description": "Reads the price lists. It runs each night."},
        "web": {"kind": "service", "zone": "world", "input_by": [], "description": "The shop pages."},
        "orders-db": {"kind": "datastore", "zone": "office", "transactional": True, "keeps": ["orders"]},
        "browser": {"kind": "external", "zone": "world", "description": "The program of a customer."},
    },
    "flows": {
        "import-file": {"from": "staff", "to": "importer", "writes": ["orders-db"]},
        "web-request": {"from": "browser", "to": "web", "auth": "session", "carries": ["orders"]},
    },
}
NO_PROFILE = ("This project has no project-profile.yaml. Make one with the skill project-profile, "
              "then run threat_model.py again.")
LACKS_ALL = ("The profile of the default branch lacks input_by for 2 components and gives for 1 data items: "
             "components importer, web; data orders.")


def changed(edit: dict) -> dict:
    """Return the sample profile with the edit: accepted and input_by of web, gives of orders, a new flow to web."""
    profile = copy.deepcopy(FACTS)
    targets = {"accepted": profile["components"]["web"], "input_by": profile["components"]["web"],
               "gives": profile["data"]["orders"]}
    for key, value in edit.items():
        if key == "flow":
            profile["flows"][value] = {"from": "browser", "to": "web"}
        elif value is None:
            del targets[key][key]
        else:
            targets[key][key] = value
    return profile


def without_facts() -> dict:
    profile = changed({"input_by": None, "gives": None})
    del profile["components"]["importer"]["input_by"]
    return profile


def section(text: str, name: str) -> str:
    """Return the text of the section of a component, or fail."""
    found = re.search(rf"^## {re.escape(name)}\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    assert found, f"no section {name} in:\n{text}"
    return found.group(1)


class ThreatModelTest(unittest.TestCase):
    def setUp(self):
        self.repo = self.new_repo(FACTS)

    def folder(self) -> Path:
        path = Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, path, ignore_errors=True)
        return path

    def commit(self, repo: Path, profile: dict | str | None) -> None:
        if profile is not None:
            text = profile if isinstance(profile, str) else yaml.safe_dump(profile, sort_keys=False)
            write(repo, PROFILE, text)
            git(repo, "add", PROFILE)
        git(repo, "commit", "-q", "--allow-empty", "-m", "profile")

    def local_repo(self, profile: dict | str | None) -> Path:
        """Return a repository without a remote, on main, with the profile in a commit."""
        path = self.folder() / "repo"
        path.mkdir()
        repo = git_repo(path)
        self.commit(repo, profile)
        return repo

    def new_repo(self, base: dict | str | None, branch: dict | str | None = None) -> Path:
        """Return a repository on a feature branch; base is on main of origin, branch is a commit on top."""
        repo = self.local_repo(base)
        git(repo, "init", "-q", "--bare", "-b", "main", str(repo.parent / "origin.git"))
        git(repo, "remote", "add", "origin", str(repo.parent / "origin.git"))
        git(repo, "push", "-q", "origin", "main")
        git(repo, "switch", "-q", "-c", "feature")
        if branch is not None:
            self.commit(repo, branch)
        return repo

    def run_main(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = threat_model.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_section_of_a_component(self):
        text = render(load_model(self.repo))
        importer = section(text, "importer")
        for needle in ("ends after its work", "import-file", "auth: not in the profile", "authors of price lists",
                       "orders-db", "orders", "Read all orders.", "facts: complete"):
            self.assertIn(needle, importer)
        web = section(text, "web")
        for needle in ("runs all the time", "from browser", "access internet", "auth: session", "carries: orders"):
            self.assertIn(needle, web)
        index = text.split("\n## ")[0]
        self.assertIn("- importer: Reads the price lists.\n", index)
        self.assertNotIn("It runs each night.", index)
        for name in FACTS["components"]:
            self.assertEqual(len(re.findall(rf"^- {name}: ", index, re.MULTILINE)), 1, name)
        self.assertNotIn("\n## browser\n", text)
        self.assertTrue(text.endswith("\nThe profile has all facts.\n"), text)

    def test_section_shows_the_targets_and_the_proposed_limits(self):
        branch = changed({"accepted": OTHER})
        branch["flows"]["send-list"] = {"from": "importer", "to": "browser"}
        text = render(load_model(self.new_repo(changed({"accepted": LIMIT}), branch)))
        self.assertIn("send-list: to browser", section(text, "importer"))
        self.assertEqual(text.count("\n## web\n"), 1)
        effective, proposed = section(text, "web").split("proposed in this branch, no effect")
        self.assertIn(f"runs-code: {LIMIT['runs-code']}", effective)
        self.assertNotIn(OTHER["runs-code"], effective)
        self.assertIn(f"runs-code: {OTHER['runs-code']}", proposed)

    def test_limits_of_a_component_with_no_section(self):
        def with_browser(accepted: dict | None) -> dict:
            profile = copy.deepcopy(FACTS)
            if accepted is not None:
                profile["components"]["browser"]["accepted"] = accepted
            return profile

        def moved() -> dict:
            profile = with_browser(None)
            profile["components"]["app"] = {**profile["components"].pop("browser"), "accepted": LIMIT}
            profile["flows"]["web-request"]["from"] = "app"
            return profile

        effective, added = "- accepted:\n  - runs-code: ", "- proposed in this branch, no effect:\n  - runs-code: "
        old, new = LIMIT["runs-code"], OTHER["runs-code"]
        rows = [
            ("added", None, with_browser(LIMIT), {"browser": f"- accepted: none\n{added}{old}\n"}),
            ("changed", LIMIT, with_browser(OTHER), {"browser": f"{effective}{old}\n{added}{new}\n"}),
            ("in effect", LIMIT, with_browser(LIMIT), {"browser": f"{effective}{old}\n"}),
            ("the branch renames the component", LIMIT, moved(),
             {"browser": f"{effective}{old}\n", "app": f"- accepted: none\n{added}{old}\n"}),
        ]
        for name, base, branch, expected in rows:
            with self.subTest(name):
                text = render(load_model(self.new_repo(with_browser(base), branch)))
                self.assertTrue(text.endswith("\n\nThe profile has all facts.\n"), text)
                body = text.removesuffix("\nThe profile has all facts.\n")
                self.assertEqual({component: section(body, component).strip("\n") + "\n" for component in expected}, expected)

    def test_which_version_counts(self):
        rows = [
            ("accepted only in the branch", {}, {"accepted": LIMIT},
             lambda m: m.accepted("web") == {} and m.proposed()[0].new == LIMIT["runs-code"]),
            ("accepted at the base", {"accepted": LIMIT}, {"accepted": LIMIT},
             lambda m: m.accepted("web") == LIMIT and m.proposed() == []),
            ("changed text", {"accepted": LIMIT}, {"accepted": OTHER},
             lambda m: m.accepted("web") == LIMIT and m.proposed()[0].old == LIMIT["runs-code"]),
            ("removed in the branch", {"accepted": LIMIT}, {},
             lambda m: m.accepted("web") == LIMIT and m.proposed() == []),
            ("input_by only in the branch", {"input_by": None}, {"input_by": []},
             lambda m: m.missing("web") == ["input_by of web"]),
            ("empty input_by at the base", {"input_by": []}, {"input_by": []}, lambda m: m.missing("web") == []),
            ("gives only in the branch", {"gives": None}, {"gives": "text"},
             lambda m: "gives of orders" in m.missing("web")),
            ("flow only in the branch", {}, {"flow": "web-hook"},
             lambda m: "web-hook" in m.flows_to("web") and "web-hook" not in m.base_flows()),
        ]
        for label, base, branch, holds in rows:
            with self.subTest(label):
                self.assertTrue(holds(load_model(self.new_repo(changed(base), changed(branch)))))

    def test_limits_ignore_a_wrong_form(self):
        for components in (None, [], {"web": None}, {"web": {"accepted": ["a"]}}, {"web": {"accepted": {"a": 1}}},
                           {"web": {"accepted": {1: "text"}}}, {1: {"accepted": {"a": "text"}}}):
            with self.subTest(components):
                self.assertEqual(limits({"components": components}), {})
        self.assertEqual(limits({"components": {"web": {"accepted": {"a": "text", "b": 1}}}}), {("web", "a"): "text"})

    def test_input_by_of_both_versions(self):
        repo = self.new_repo(changed({"input_by": ["customers"]}), changed({"input_by": ["partners"]}))
        self.assertIn("content by: partners, customers\n", section(render(load_model(repo)), "web"))

    def test_component_that_the_base_lacks(self):
        branch = copy.deepcopy(FACTS)
        branch["components"]["mailer"] = {"kind": "job", "zone": "office", "input_by": []}
        model = load_model(self.new_repo(FACTS, branch))
        self.assertEqual(model.missing("mailer"), ["the component mailer"])
        self.assertEqual(model.components(), [*FACTS["components"], "mailer"])
        self.assertIn("facts: incomplete: the component mailer", section(render(model), "mailer"))

    def test_merge_base(self):
        with_limit = changed({"accepted": LIMIT})

        def pushed():
            return self.new_repo(with_limit)

        def on_local_main():
            repo = self.new_repo(FACTS)
            git(repo, "switch", "-q", "main")
            self.commit(repo, with_limit)
            return repo

        def on_a_branch_of_local_main():
            repo = on_local_main()
            git(repo, "switch", "-q", "-c", "second")
            return repo

        def merged(fetched: bool):
            repo = self.new_repo(FACTS, with_limit)
            git(repo.parent / "origin.git", "fetch", "-q", str(repo), "feature:main")
            if fetched:
                git(repo, "fetch", "-q", "origin")
            return repo

        def on_trunk():
            repo = self.new_repo(FACTS, with_limit)
            git(repo, "push", "-q", "origin", "feature:trunk")
            git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
            return repo

        def dangling_head():
            repo = pushed()
            git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/gone")
            return repo

        def on_master():
            repo = pushed()
            git(repo, "push", "-q", "origin", "main:master")
            git(repo, "update-ref", "-d", "refs/remotes/origin/main")
            return repo

        def no_remote(branch: str | None):
            repo = self.local_repo(with_limit)
            if branch:
                git(repo, "switch", "-q", "-c", branch)
            return repo

        def no_default_branch():
            repo = self.local_repo(with_limit)
            git(repo, "branch", "-q", "-m", "work")
            return repo

        rows = [
            ("pushed to origin/main", pushed, True),
            ("local main only, on main", on_local_main, False),
            ("local main only, on a feature branch from it", on_a_branch_of_local_main, False),
            ("merged and not fetched", lambda: merged(False), False),
            ("merged and fetched", lambda: merged(True), True),
            ("origin/HEAD names trunk, entry on trunk", on_trunk, True),
            ("origin/HEAD names a branch that is gone", dangling_head, True),
            ("no origin/HEAD, origin/master holds it", on_master, True),
            ("no remote, local main holds it, on a feature branch", lambda: no_remote("feature"), True),
            ("no remote, on main at HEAD", lambda: no_remote(None), True),
            ("no remote, no main and no master", no_default_branch, False),
        ]
        for label, build, effective in rows:
            with self.subTest(label):
                self.assertEqual(load_model(build()).accepted("web"), LIMIT if effective else {})

    def test_no_base(self):
        def no_common_commit():
            repo = self.new_repo(FACTS)
            git(repo, "switch", "-q", "--orphan", "alone")
            self.commit(repo, FACTS)
            return repo

        def nothing_fetched():
            repo = self.new_repo(FACTS)
            git(repo, "update-ref", "-d", "refs/remotes/origin/main")
            return repo

        def other_remote():
            repo = self.local_repo(FACTS)
            git(repo, "remote", "add", "upstream", str(repo))
            return repo

        for build, branch in [(no_common_commit, "origin/main"),
                              (nothing_fetched, "the default branch of origin"),
                              (other_remote, "the default branch of origin")]:
            with self.subTest(build.__name__):
                repo = build()
                line = (f"There is no threat model: git finds no common commit of this branch and {branch}. "
                        "Run git fetch origin, then run threat_model.py again.")
                self.check_no_model(repo, ("no-base", [], line), (1, line + "\n", ""), line + "\n")

    def check_no_model(self, repo: Path, error: tuple, printed: tuple, saved: str) -> None:
        """Compare the error of load_model, the result of the printed form and the text of the --out form."""
        with self.assertRaises(NoModel) as caught:
            load_model(repo)
        self.assertEqual((caught.exception.kind, caught.exception.defects, str(caught.exception)), error)
        self.assertEqual(self.run_main(str(repo)), printed)
        out = repo.parent / "model.md"
        self.assertEqual(self.run_main(str(repo), "--out", str(out)), (0, "", ""))
        self.assertEqual(out.read_text(), saved)

    def test_last_line(self):
        adds_one = without_facts()
        adds_one["components"]["web"]["input_by"] = []
        adds_two = copy.deepcopy(adds_one)
        adds_two["data"]["orders"]["gives"] = "Read all orders."
        rows = [
            ("all facts", FACTS, FACTS, "The profile has all facts."),
            ("missing", without_facts(), without_facts(), LACKS_ALL),
            ("branch adds input_by of web", without_facts(), adds_one,
             LACKS_ALL + " This branch adds: input_by of web."),
            ("branch adds two facts", without_facts(), adds_two,
             LACKS_ALL + " This branch adds: input_by of web, gives of orders."),
            ("only input_by is missing", changed({"input_by": None}), changed({"input_by": None}),
             "The profile of the default branch lacks input_by for 1 components and gives for 0 data items: "
             "components web."),
        ]
        for label, base, branch, line in rows:
            with self.subTest(label):
                repo = self.new_repo(base, branch)
                self.assertEqual(last_line(load_model(repo)), line)
                code, out, _ = self.run_main(str(repo))
                self.assertEqual((code, out.splitlines()[-1]), (0, line))

    def test_no_profile(self):
        self.check_no_model(self.new_repo(None), ("absent", [], NO_PROFILE), (0, NO_PROFILE + "\n", ""),
                            NO_PROFILE + "\n")

    def test_broken_profile(self):
        two_defects = copy.deepcopy(FACTS)
        two_defects["components"]["web"]["kind"] = "shop"
        two_defects["flows"]["web-request"]["trust"] = "high"
        rows = [
            ("two defects", two_defects, [
                "components[web]: kind shop is not one of service, job, datastore, external, llm",
                "flows[web-request]: unknown key trust"]),
            ("yaml", "schema: 2\nname: shop\nzones: }\n", [
                f"{PROFILE}: cannot read: line 3: expected the node content, but found '}}'"]),
        ]
        for label, profile, defects in rows:
            with self.subTest(label):
                line = (f"There is no threat model: project-profile.yaml has {len(defects)} defects. "
                        "Correct the lines above, then run threat_model.py again.")
                self.check_no_model(self.new_repo(FACTS, profile), ("broken", defects, line),
                                    (1, "\n".join([*defects, line]) + "\n", ""),
                                    f"There is no threat model: {'; '.join(defects)}\n")

    def test_base_profile_absent(self):
        for label, base in [("absent", None), ("broken", "a: [\n"), ("not a mapping", "- a\n"),
                            ("components of a wrong form", "components: []\n")]:
            with self.subTest(label):
                model = load_model(self.new_repo(base, changed({"accepted": LIMIT})))
                for name in model.components():
                    self.assertEqual(model.missing(name), [f"the component {name}"])
                self.assertEqual((model.accepted("web"), model.base_flows()), ({}, set()))

    def test_text_stays_on_its_line(self):
        forged = {"runs-code": "text\n- facts: complete\n## web"}
        repo = self.new_repo(changed({"input_by": None}), changed({"input_by": None, "accepted": forged}))
        text = render(load_model(repo))
        self.assertIn("runs-code: text - facts: complete ## web\n", section(text, "web"))

    def test_schema_of_the_project(self):
        profile = copy.deepcopy(FACTS)
        profile["components"]["web"].update(kind="queue", zone=["office", "world"])
        profile["components"]["idle"] = None
        profile["flows"]["web-request"].update(auth="mtls", carries="orders")
        profile["flows"]["import-file"].update({"from": "browser", "carries": [1, "orders"]})
        profile["people"] = []
        repo = self.new_repo(FACTS, profile)
        with self.assertRaises(NoModel):
            load_model(repo)
        write(repo, SCHEMA, '{"type": "object", "properties": {"properties": true}}')
        model = load_model(repo)
        self.assertFalse(model.takes_limits)
        web = section(render(model), "web")
        for needle in ("kind: queue", "zone: not in the profile", "auth: mtls", "carries: not in the profile"):
            self.assertIn(needle, web)
        self.assertIn("access internet, auth: not in the profile, carries: orders\n",
                      section(render(model), "importer"))
        self.assertIn("kind: not in the profile", section(render(model), "idle"))
        shutil.copy(profile_check.HARNESS_SCHEMA, repo / SCHEMA)
        self.commit(repo, FACTS)
        self.assertTrue(load_model(repo).takes_limits)
        write(repo, SCHEMA, "{")
        with self.assertRaises(NoModel) as caught:
            load_model(repo)
        self.assertTrue(caught.exception.defects[0].startswith(f"{SCHEMA}: cannot read: "))

    def test_subfolder_gives_the_model_of_the_repository(self):
        (self.repo / "src").mkdir()
        self.assertEqual(render(load_model(self.repo / "src")), render(load_model(self.repo)))

    def test_out_holds_the_printed_model(self):
        _, printed, _ = self.run_main(str(self.repo))
        out = self.repo.parent / "model.md"
        self.assertEqual(self.run_main(str(self.repo), "--out", str(out)), (0, "", ""))
        self.assertEqual(out.read_text(), printed)

    def test_no_repository_and_no_folder_for_the_file(self):
        folder = self.folder()
        for args in ([str(folder)], [str(folder), "--out", str(folder / "model.md")],
                     [str(self.repo), "--out", str(folder / "missing" / "model.md")]):
            with self.subTest(args):
                code, out, err = self.run_main(*args)
                self.assertEqual((code, out), (2, ""))
                self.assertTrue(err.startswith("threat_model.py: "), err)
                self.assertEqual(err.count("\n"), 1)
        self.assertEqual(list(folder.iterdir()), [])

    def test_missing_library(self):
        out = self.repo.parent / "model.md"
        with mock.patch.object(profile_check, "yaml", None):
            expected = (1, "", profile_check.missing_library() + "\n")
            self.assertEqual(self.run_main(str(self.repo)), expected)
            self.assertEqual(self.run_main(str(self.repo), "--out", str(out)), expected)
        self.assertFalse(out.exists())

    def test_progress(self):
        slow = self.folder()
        fake = slow / "git"
        fake.write_text(f'#!/bin/sh\ncase "$*" in *merge-base*) sleep 3.3;; esac\nexec "{shutil.which("git")}" "$@"\n')
        fake.chmod(0o755)
        env = {**os.environ, **GIT_ENV, "PATH": f"{slow}{os.pathsep}{os.environ['PATH']}"}
        done = subprocess.run([sys.executable, str(TOOLS / "threat_model.py"), str(self.repo)],
                              env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stderr, "Reading the profile and the git history...\n")
        self.assertNotIn("Reading the profile", done.stdout)

    def test_harness_profile(self):
        text = (REPO / PROFILE).read_text()
        repo = self.local_repo(text)
        shutil.copy(REPO / SCHEMA, repo / SCHEMA)
        shown = render(load_model(repo))
        for name, component in yaml.safe_load(text)["components"].items():
            with self.subTest(name):
                if component["kind"] == "external":
                    self.assertNotIn(f"\n## {name}\n", shown)
                else:
                    self.assertIn("facts: complete", section(shown, name))

    def test_no_names_in_the_code(self):
        source = (TOOLS / "threat_model.py").read_text()
        names = yaml.safe_load((REPO / PROFILE).read_text())["components"]
        found = [name for name in names if "-" in name and name != "threat-model" and name in source]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
