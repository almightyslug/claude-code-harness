import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { test } from "node:test";
import { openItems, planHead, todoDefects } from "./todo-check.mjs";

const TITLE = "Loop body hides in an expression (2026-11-28-coding-practices)";
const ITEM_LINE = `- ${TITLE}: Line 312 is an expression. Where: claude/tools/a.py:312; tests/test_a.py:600.`;

function repoWith(todo) {
	const dir = mkdtempSync(path.join(tmpdir(), "todo-check-"));
	spawnSync("git", ["init", "-q", dir]);
	if (todo !== null) writeFileSync(path.join(dir, "TODO.md"), todo);
	mkdirSync(path.join(dir, "docs", "plans"), { recursive: true });
	return path.join(dir, "docs", "plans", "plan.md");
}

const item = (paths) => ({ title: TITLE, paths });
const task = (files, lines = []) => ({ number: 2, files, lines });

test("openItems reads the title and the Where paths of each item", () => {
	const plan = repoWith(
		`# To do\n\n## Minor findings\n\n${ITEM_LINE}\n- Other (c): see ~/.claude/x. Where: \`src/b.py:2-4\`; ~/.claude/x; /etc/y; docs/.\n- No where line (c): text.\n`,
	);
	assert.deepEqual(openItems(plan), [
		{ title: TITLE, paths: ["claude/tools/a.py", "tests/test_a.py"] },
		{ title: "Other (c)", paths: ["src/b.py", "docs/"] },
	]);
});

test("openItems returns no items without TODO.md", () => {
	assert.deepEqual(openItems(repoWith(null)), []);
});

const cases = [
	["no answer for a changed file", [], task(["claude/tools/a.py"]), [
		`Task 2: changes claude/tools/a.py, named by the open TODO.md item "${TITLE}": add "TODO: ${TITLE}" to the task that fixes it and removes the item from TODO.md, or "Skips TODO: ${TITLE}: <reason>" to the plan head`,
	]],
	["a file under a named folder", [], task(["docs/x.md"]), [
		'Task 2: changes docs/x.md, named by the open TODO.md item "Docs (c)": add "TODO: Docs (c)" to the task that fixes it and removes the item from TODO.md, or "Skips TODO: Docs (c): <reason>" to the plan head',
	]],
	["a file that no item names", [], task(["claude/tools/b.py"]), []],
	["a TODO line in the task", [], task(["claude/tools/a.py", "TODO.md"], [`TODO: ${TITLE}`]), []],
	["a bold TODO line in a list", [], task(["claude/tools/a.py", "TODO.md"], [`- **TODO:** ${TITLE}`]), []],
	["a TODO line without TODO.md in the files", [], task(["claude/tools/a.py"], [`TODO: ${TITLE}`]), [
		"Task 2: TODO: line, but TODO.md is not in the file list",
	]],
	["a TODO line with an unknown title", [], task(["TODO.md"], ["TODO: Gone (c)"]), [
		'Task 2: TODO: "Gone (c)" is not an open item of TODO.md',
	]],
	["a TODO line in a code fence", [], task(["claude/tools/a.py", "TODO.md"], ["```", `TODO: ${TITLE}`, "```"]), null],
	["a Skips line in the plan head", [`Skips TODO: ${TITLE}: the plan does not touch that loop`], task(["claude/tools/a.py"]), []],
	["a Skips line without a reason", [`Skips TODO: ${TITLE}:`], task(["claude/tools/a.py"]), null],
	["a Skips line with an unknown title", ["**Skips TODO:** Gone (c): old"], task(["src/x.py"]), [
		'Plan head: Skips TODO: "Gone (c)" is not an open item of TODO.md',
	]],
];

for (const [name, head, oneTask, expected] of cases) {
	test(`todoDefects: ${name}`, () => {
		const items = [item(["claude/tools/a.py", "tests/test_a.py"]), { title: "Docs (c)", paths: ["docs/"] }];
		const defects = todoDefects(items, head, [oneTask]);
		if (expected === null) assert.equal(defects.length, 1, defects.join("\n"));
		else assert.deepEqual(defects, expected);
	});
}

test("todoDefects reports an item once when two tasks change its files", () => {
	const items = [item(["claude/tools/a.py", "tests/test_a.py"])];
	const tasks = [
		{ number: 1, files: ["claude/tools/a.py"], lines: [] },
		{ number: 3, files: ["tests/test_a.py"], lines: [] },
	];
	const defects = todoDefects(items, [], tasks);
	assert.equal(defects.length, 1);
	assert.match(defects[0], /^Task 1: changes claude\/tools\/a\.py,/);
});

test("planHead stops at the first task heading outside a code fence", () => {
	const text = "# P\n```\n### Task 1: example\n```\nSkips TODO: X (c): r\n### Task 1: Real\nbody";
	assert.deepEqual(planHead(text), ["# P", "```", "### Task 1: example", "```", "Skips TODO: X (c): r"]);
});
