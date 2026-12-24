"""threat_model.py: the model of a project, the version that counts and the forms of the output."""
from __future__ import annotations

import contextlib
import copy
import io
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

from tests.helpers import REPO, TOOLS, git, git_repo, write

sys.path.insert(0, str(TOOLS))
import profile_check  # noqa: E402
import threat_model  # noqa: E402
from threat_model import NoModel, load_model, render  # noqa: E402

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
        subfolder, out = self.repo / "src", self.repo.parent / "model.md"
        subfolder.mkdir()
        self.assertEqual(self.run_main(str(subfolder), "--out", str(out)), (0, "", ""))
        text = out.read_text()
        self.assertEqual(self.run_main(str(self.repo)), (0, text, ""))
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
        branch = changed({"accepted": OTHER, "input_by": ["partners"]})
        branch["flows"]["send-list"] = {"from": "importer", "to": "browser"}
        text = render(load_model(self.new_repo(changed({"accepted": LIMIT, "input_by": ["customers"]}), branch)))
        self.assertIn("content by: partners, customers\n", section(text, "web"))
        self.assertIn("send-list: to browser", section(text, "importer"))
        self.assertEqual(text.count("\n## web\n"), 1)
        effective, proposed = section(text, "web").split("proposed in this branch, no effect")
        self.assertIn(f"runs-code: {LIMIT['runs-code']}", effective)
        self.assertNotIn(OTHER["runs-code"], effective)
        self.assertIn(f"runs-code: {OTHER['runs-code']}", proposed)

    def test_limits_of_a_component_with_no_section(self):
        base = copy.deepcopy(FACTS)
        base["components"]["browser"]["accepted"] = LIMIT
        changes = copy.deepcopy(FACTS)
        changes["components"]["browser"]["accepted"] = OTHER
        renames = copy.deepcopy(FACTS)
        renames["components"]["app"] = {**renames["components"].pop("browser"), "accepted": LIMIT}
        renames["flows"]["web-request"]["from"] = "app"
        effective, added = "- accepted:\n  - runs-code: ", "- proposed in this branch, no effect:\n  - runs-code: "
        old, new = LIMIT["runs-code"], OTHER["runs-code"]
        rows = [
            ("the branch changes the limit", changes, {"browser": f"{effective}{old}\n{added}{new}\n"}),
            ("the branch renames the component", renames,
             {"browser": f"{effective}{old}\n", "app": f"- accepted: none\n{added}{old}\n"}),
        ]
        for name, branch, expected in rows:
            with self.subTest(name):
                body = render(load_model(self.new_repo(base, branch))).removesuffix("\nThe profile has all facts.\n")
                self.assertEqual({component: section(body, component).strip("\n") + "\n" for component in expected}, expected)

    def test_which_version_counts(self):
        rows = [
            ("accepted only in the branch", {}, {"accepted": LIMIT},
             lambda m: m.accepted("web") == {} and m.proposed()[0].new == LIMIT["runs-code"]),
            ("changed text", {"accepted": LIMIT}, {"accepted": OTHER},
             lambda m: m.accepted("web") == LIMIT and m.proposed()[0].old == LIMIT["runs-code"]),
            ("input_by only in the branch", {"input_by": None}, {"input_by": []},
             lambda m: m.missing("web") == ["input_by of web"]),
            ("gives only in the branch", {"gives": None}, {"gives": "text"},
             lambda m: "gives of orders" in m.missing("web")),
            ("flow only in the branch", {}, {"flow": "web-hook"},
             lambda m: "web-hook" in m.flows_to("web") and "web-hook" not in m.base_flows()),
        ]
        for label, base, branch, holds in rows:
            with self.subTest(label):
                self.assertTrue(holds(load_model(self.new_repo(changed(base), changed(branch)))))

    def test_merge_base(self):
        with_limit = changed({"accepted": LIMIT})

        def on_a_branch_of_local_main():
            repo = self.new_repo(FACTS)
            git(repo, "switch", "-q", "main")
            self.commit(repo, with_limit)
            git(repo, "switch", "-q", "-c", "second")
            return repo

        def on_trunk():
            repo = self.new_repo(FACTS, with_limit)
            git(repo, "push", "-q", "origin", "feature:trunk")
            git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
            return repo

        def no_remote():
            repo = self.local_repo(with_limit)
            git(repo, "switch", "-q", "-c", "feature")
            return repo

        rows = [
            ("local main only, on a feature branch from it", on_a_branch_of_local_main, {}),
            ("origin/HEAD names trunk, entry on trunk", on_trunk, LIMIT),
            ("no remote, local main holds it, on a feature branch", no_remote, LIMIT),
        ]
        for label, build, accepted in rows:
            with self.subTest(label):
                self.assertEqual(load_model(build()).accepted("web"), accepted)

    def test_no_base(self):
        repo = self.new_repo(FACTS)
        git(repo, "update-ref", "-d", "refs/remotes/origin/main")
        line = ("There is no threat model: git finds no common commit of this branch and the default branch of origin. "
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

    def test_last_line_names_the_missing_facts(self):
        branch = without_facts()
        branch["components"]["web"]["input_by"] = []
        code, out, _ = self.run_main(str(self.new_repo(without_facts(), branch)))
        self.assertEqual((code, out.splitlines()[-1]), (0, LACKS_ALL + " This branch adds: input_by of web."))

    def test_no_profile(self):
        self.check_no_model(self.new_repo(None), ("absent", [], NO_PROFILE), (0, NO_PROFILE + "\n", ""),
                            NO_PROFILE + "\n")

    def test_broken_profile(self):
        profile = copy.deepcopy(FACTS)
        profile["components"]["web"]["kind"] = "shop"
        profile["flows"]["web-request"]["trust"] = "high"
        defects = ["components[web]: kind shop is not one of service, job, datastore, external, llm",
                   "flows[web-request]: unknown key trust"]
        line = ("There is no threat model: project-profile.yaml has 2 defects. "
                "Correct the lines above, then run threat_model.py again.")
        self.check_no_model(self.new_repo(FACTS, profile), ("broken", defects, line),
                            (1, "\n".join([*defects, line]) + "\n", ""),
                            f"There is no threat model: {'; '.join(defects)}\n")

    def test_base_profile_absent(self):
        for label, base in [("absent", None), ("components of a wrong form", "components: []\n")]:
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


if __name__ == "__main__":
    unittest.main()
