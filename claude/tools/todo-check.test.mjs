import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { test } from "node:test";
import { openItems, planHead, todoDefects } from "./todo-check.mjs";

const TITLE = "Loop body hides in an expression (2026-11-28-coding-practices)";

const task = (files, lines = []) => ({ number: 2, files, lines });

test("openItems returns no items without TODO.md", () => {
	const dir = mkdtempSync(path.join(tmpdir(), "todo-check-"));
	spawnSync("git", ["init", "-q", dir]);
	assert.deepEqual(openItems(path.join(dir, "plan.md")), []);
});

const cases = [
	["a TODO line in the task", [], task(["claude/tools/a.py", "TODO.md"], [`TODO: ${TITLE}`]), []],
	["a TODO line without TODO.md in the files", [], task(["claude/tools/a.py"], [`TODO: ${TITLE}`]), [
		"Task 2: TODO: line, but TODO.md is not in the file list",
	]],
	["a Skips line in the plan head", [`Skips TODO: ${TITLE}: the plan does not touch that loop`], task(["claude/tools/a.py"]), []],
];

for (const [name, head, oneTask, expected] of cases) {
	test(`todoDefects: ${name}`, () => {
		assert.deepEqual(todoDefects([{ title: TITLE, paths: ["claude/tools/a.py"] }], head, [oneTask]), expected);
	});
}

test("planHead stops at the first task heading outside a code fence", () => {
	const text = "# P\n```\n### Task 1: example\n```\nSkips TODO: X (c): r\n### Task 1: Real\nbody";
	assert.deepEqual(planHead(text), ["# P", "```", "### Task 1: example", "```", "Skips TODO: X (c): r"]);
});
