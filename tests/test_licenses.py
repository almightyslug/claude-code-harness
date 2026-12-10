"""Every third-party dependency has a row in the license table, and only one text is copied."""

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TABLE = (ROOT / "THIRD-PARTY-LICENSES" / "README.md").read_text(encoding="utf-8")
LICENSE_NAME = re.compile(r"\b(MIT|Apache-2\.0|BSD|ISC|GPL)\b")


def dependency_names() -> list[str]:
    dev = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["devDependencies"]
    pins = (ROOT / "requirements-copy-check.txt").read_text(encoding="utf-8")
    packages = re.findall(r"^([A-Za-z0-9_.-]+)==", pins, re.MULTILINE)
    return ["security-audit", "superpowers", "rtk", *dev, *packages]


class TestLicenses(unittest.TestCase):
    def test_every_dependency_has_a_row(self):
        rows = [line for line in TABLE.splitlines() if line.startswith("|")]
        for name in dependency_names():
            with self.subTest(name):
                self.assertTrue(
                    any(f"`{name}`" in row and LICENSE_NAME.search(row) for row in rows)
                )

    def test_copied_text_is_only_security_audit(self):
        files = sorted(p.name for p in (ROOT / "THIRD-PARTY-LICENSES").iterdir())
        self.assertEqual(files, ["README.md", "security-audit-skill.txt"])
        record = json.loads((ROOT / "third-party-skills.json").read_text(encoding="utf-8"))
        third = [name for name, entry in record.items() if entry["kind"] == "third-party"]
        self.assertEqual(third, ["claude/skills/security-audit"])


if __name__ == "__main__":
    unittest.main()
