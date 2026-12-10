import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const tool = path.join(here, "..", "claude", "tools", "ux-report-check.mjs");

function check(name) {
	return spawnSync("node", [tool, path.join(here, "fixtures", "ux", name)], {
		encoding: "utf8",
	});
}

test("check passes a valid report", () => {
	const res = check("good.md");
	assert.equal(res.status, 0, res.stdout + res.stderr);
	assert.equal(res.stdout.trim(), "");
});

const defects = [
	["missing-section.md", /^Missing section: ## Checks with no findings$/m],
	["six-columns.md", /^Row 1: 6 columns, expected 7$/m],
	["sev-5.md", /^Row 1: Sev "5" is not 1 to 4$/m],
	["flag-maybe.md", /^Row 1: last column "maybe" is not yes or no$/m],
	["bad-quote.md", /^Row 1: spec quote must start with " or silent:$/m],
	["empty-rule.md", /^Row 1: Rule is empty$/m],
	["unsorted.md", /^Row 2: Sev 3 is higher than the row above$/m],
];

for (const [name, pattern] of defects) {
	test(`check reports ${name}`, () => {
		const res = check(name);
		assert.equal(res.status, 1);
		assert.match(res.stdout, pattern);
		assert.equal(res.stdout.trim().split("\n").length, 1);
	});
}
