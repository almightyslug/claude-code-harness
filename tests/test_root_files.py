"""Tests of the root file sources: the managed settings and the colima mounts."""
from __future__ import annotations

import json
import unittest

from tests.helpers import REPO, TOOLS

ROOT = REPO / "claude" / "root"
INTERPRETERS = {".mjs": "node", ".sh": "bash", ".py": "python3"}
FIXED_EXCLUDED = {
    "gh *",
    "__HARNESS__/install.sh *",
    "brew install *",
    "brew upgrade *",
    "docker *",
    "node generate-pdf.mjs *",
    "node check-liveness.mjs *",
    "playwright screenshot *",
    "npx playwright screenshot *",
}


def tool_files() -> list[str]:
    """Return the names of the tool files that need a sandbox exclusion."""
    return sorted(
        p.name
        for p in TOOLS.iterdir()
        if p.is_file()
        and p.suffix in INTERPRETERS
        and not p.name.startswith("_")
        and not p.name.endswith(".test.mjs")
        # The copy check runs inside the sandbox and writes only in the project folder and the
        # temporary folder; each project runs its own copy.
        and p.name != "copy_check.py"
    )


def sandbox() -> dict:
    return json.loads((ROOT / "managed-settings.json").read_text())["sandbox"]


class ManagedSettingsTest(unittest.TestCase):
    def test_sandbox_flags(self):
        data = json.loads((ROOT / "managed-settings.json").read_text())
        self.assertEqual(set(data), {"sandbox"})
        box = data["sandbox"]
        self.assertIs(box["enabled"], True)
        self.assertIs(box["failIfUnavailable"], True)
        self.assertIs(box["allowUnsandboxedCommands"], False)
        self.assertIs(box["autoAllowBashIfSandboxed"], False)
        # pip 26, gh and other tools verify TLS through com.apple.trustd.agent.
        self.assertIs(box["enableWeakerNetworkIsolation"], True)
        self.assertEqual(
            set(box),
            {
                "enabled",
                "failIfUnavailable",
                "allowUnsandboxedCommands",
                "autoAllowBashIfSandboxed",
                "enableWeakerNetworkIsolation",
                "excludedCommands",
                "network",
                "filesystem",
            },
        )

    def test_network(self):
        net = sandbox()["network"]
        self.assertEqual(
            net["allowedDomains"],
            [
                "github.com",
                "api.github.com",
                "codeload.github.com",
                "objects.githubusercontent.com",
                "pypi.org",
                "files.pythonhosted.org",
                "registry.npmjs.org",
                "crates.io",
                "index.crates.io",
                "static.crates.io",
                "api.anthropic.com",
                "api.cloudflare.com",
                "dash.cloudflare.com",
            ],
        )
        self.assertIs(net["allowManagedDomainsOnly"], True)
        # Project tests open local ports and connect to a local test database.
        self.assertIs(net["allowLocalBinding"], True)
        self.assertEqual(net["allowUnixSockets"], ["__HOME__/.colima/default/docker.sock"])

    def test_filesystem(self):
        fs = sandbox()["filesystem"]
        self.assertEqual(fs["denyRead"], ["__HOME__/.ssh", "__HOME__/.env", "__HOME__/.aws"])
        self.assertEqual(fs["allowRead"], ["__HOME__/.env/credentials/jev"])
        self.assertEqual(
            fs["allowWrite"],
            [
                "__HOME__/Library/Caches/pip",
                "__HOME__/.cache",
                "__HOME__/.npm",
                "__HOME__/.cargo/registry",
                "__HOME__/.cargo/git",
                "__HOME__/.cargo/.package-cache",
                "__HOME__/.cargo/.package-cache-mutate",
                "__HOME__/.cargo/.global-cache",
                "__HOME__/.cargo/advisory-dbs",
                "__HOME__/.docker/buildx",
                "__HOME__/.docker/desktop-build",
                "__HOME__/Library/Preferences/.wrangler",
                "__USER_TEMP__",
            ],
        )

    def test_excluded_commands_name_each_tool_file(self):
        excluded = sandbox()["excludedCommands"]
        self.assertEqual(len(excluded), len(set(excluded)))
        expected = set(FIXED_EXCLUDED)
        for name in tool_files():
            interpreter = INTERPRETERS[name[name.rindex(".") :]]
            for base in ("~", "__HOME__"):
                expected.add(f"{interpreter} {base}/.claude/tools/{name} *")
                expected.add(f"{base}/.claude/tools/{name} *")
        self.assertEqual(set(excluded), expected)


class ColimaMountsTest(unittest.TestCase):
    def test_colima_mounts(self):
        text = (ROOT / "colima-mounts.yaml").read_text()
        self.assertEqual(text, "mounts:\n  - location: __HOME__/repos\n    writable: true\n")


if __name__ == "__main__":
    unittest.main()
